"""One pending human review per live editor, with bounded idempotent receipts."""
import hashlib
import json
import secrets
from collections import deque
from time import monotonic
from xml.etree import ElementTree as ET

from changes import actor, change_details


def _stamp(studio):
    return studio.session, studio.document, studio.scope, studio.revision, studio.catalog_revision


def _selection(studio, token):
    if token is None:
        return None
    current = studio.collaboration.selection(studio, {})
    if current.get('selectionToken') != token:
        raise ValueError('选区已变化，请重新读取 selection')
    return current['ids']


def _effect(root, scene, textures):
    # The display report truncates after 80 fields; it must never authorize a commit.
    digest = hashlib.sha256(ET.tostring(root, encoding='utf-8'))
    for name, skin in sorted(textures.skins.items()):
        digest.update(name.encode())
        digest.update(hashlib.sha256(skin.png).digest())
    digest.update(json.dumps(scene.checks, sort_keys=True, ensure_ascii=False).encode())
    return digest.digest()


def _shape(entity):
    if not entity:
        return None
    return {key: entity[key] for key in ('rect', 'nodes', 'layer', 'kind', 'hidden', 'wire') if key in entity}


class Reviews:
    def __init__(self):
        self.pending = None
        self.receipts = deque(maxlen=32)

    def _finish(self, state, **extra):
        receipt = dict(id=self.pending['id'], state=state, **extra)
        self.receipts.appendleft(receipt)
        self.pending = None
        return receipt.copy()

    def current(self, studio):
        item = self.pending
        if item:
            if _stamp(studio) != item['stamp']:
                self._finish('stale')
            elif monotonic() >= item['until'] or not studio.collaboration.active():
                self._finish('expired')
            elif item['clipboard'] and (not studio.clipboard or studio.clipboard.info['token'] != item['clipboard']):
                self._finish('stale')
            elif item['selectionToken'] is not None:
                try:
                    _selection(studio, item['selectionToken'])
                except ValueError:
                    self._finish('stale')
        return self.pending

    def propose(self, studio, args):
        studio._guard(args)
        studio._require_document()
        if self.current(studio):
            raise ValueError('已有待审修改，请先应用或放弃')
        if not any(v['revision'] == studio.revision for v in studio.collaboration.active()):
            return dict(state='unavailable', hint='没有可审阅的编辑窗口，请使用 edit(dryRun=true)')
        token = args.get('selectionToken')
        selected = _selection(studio, token)
        raw = json.dumps(args['operations'], ensure_ascii=False, allow_nan=False).encode()
        if len(raw) > 2**20:
            raise ValueError('提案超过 1 MiB，请分批提交')
        request = dict(operations=json.loads(raw), label=str(args.get('label') or 'Agent 修改')[:100],
                       by=args.get('by'), impact=True)
        item = dict(id=secrets.token_hex(12), stamp=_stamp(studio), request=request, clipboard=None,
                    selectionToken=token, selected=selected, until=monotonic()+600)
        for op in request['operations']:
            if isinstance(op, dict) and op.get('op') == 'paste' and 'module' not in op:
                if not studio.clipboard:
                    raise ValueError('剪贴板中没有可粘贴的蓝图对象')
                item['clipboard'] = studio.clipboard.info['token']
                op.setdefault('clipboard', item['clipboard'])

        def capture(root, scene, textures):
            item['effect'] = _effect(root, scene, textures)

        result, _, _ = studio._edit(request, False, review=capture)
        if result['noChange']:
            raise ValueError('提案没有修改蓝图')
        if 'module' in result:
            for op in request['operations']:
                if op['op'] == 'paste':
                    op['token'] = result['module']['token']
        self.pending = item
        return dict(id=item['id'], state='pending', impact=result['impact'], revision=studio.revision,
                    **{k: len(result[k]) for k in ('created', 'changed', 'deleted')})

    def resolve(self, studio, args):
        item = self.current(studio)
        key = args['id']
        if not item or key != item['id']:
            return next((row.copy() for row in self.receipts if row['id'] == key), dict(id=key, state='expired'))
        action = args['action']
        if action == 'proposal_status':
            return dict(id=key, state='pending')
        if not any(v['window'] == args.get('window') and v['revision'] == studio.revision
                   for v in studio.collaboration.active()):
            raise ValueError('请从当前编辑窗口审阅修改')
        if action == 'proposal_reject':
            return self._finish('rejected')
        apply = action == 'proposal_apply'
        request = item['request']

        def verify(root, scene, textures):
            if _effect(root, scene, textures) != item['effect']:
                raise ValueError('预演结果已改变')

        try:
            result, next_scene, _ = studio._edit(request, apply, review=verify)
        except (ValueError, OSError, KeyError, TypeError, IndexError, OverflowError) as exc:
            return self._finish('stale' if isinstance(exc, (ValueError, FileNotFoundError)) else 'failed')
        if apply:
            if not result['committed']:
                return self._finish('stale')
            return self._finish('applied', revision=studio.revision)
        selected = set(item['selected'] or [])
        shapes = []
        outside = []
        for kind in ('deleted', 'changed', 'created'):
            for n in result[kind]:
                if selected and n not in selected:
                    outside.append(n)
                shapes.append(dict(id=n, before=_shape(studio.scene.entities.get(n)),
                                   after=_shape(next_scene.entities.get(n))))
        return dict(id=key, state='pending', label=request['label'], source=actor(request),
                    revision=studio.revision, impact=result['impact'], shapes=shapes,
                    outside=outside, details=change_details(studio.scene, next_scene, result))
