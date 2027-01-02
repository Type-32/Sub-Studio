"""Transient editor context. Call under Studio.lock, never serialize into a blueprint."""

import math
import secrets
from time import monotonic

from scene import page, summary, union
from survey import Survey


class Collaboration:
    def __init__(self):
        self.windows = {}
        self.pin = None
        self.notes = None

    def _expire(self):
        # Hidden editors poll every 2.4s. Allow several missed polls before retiring a window.
        now = monotonic()
        for key, view in list(self.windows.items()):
            if now - view['seen'] > 12:
                del self.windows[key]
        if self.pin and self.pin['window'] not in self.windows:
            self.pin = None

    def update(self, studio, args, camera):
        self._expire()
        key = args['window']
        seq = args.get('sequence')
        if not isinstance(key, str) or not 1 <= len(key) <= 64 or type(seq) is not int:
            raise ValueError('无效的窗口或视图序号')
        old = self.windows.get(key)
        if old and seq <= old['sequence']:
            return
        if not old and len(self.windows) >= 64:
            raise ValueError('编辑窗口过多')
        ids = camera.get('selected', [])
        if not isinstance(ids, list) or any(type(n) is not int or n not in studio.scene.entities for n in ids):
            raise ValueError('选区中有不存在的对象')
        same = old and old['ids'] == ids and old['revision'] == studio.revision
        now = monotonic()
        view = dict(window=key, sequence=seq, seen=now, reported=now, revision=studio.revision,
                    camera=camera, ids=ids, closed=bool(args.get('closed')),
                    token=old['token'] if same else secrets.token_hex(12))
        self.windows[key] = view
        if view['closed']:
            if self.pin and self.pin['window'] == key:
                self.pin = None
        elif args.get('pin') and ids:
            self.pin = dict(view, token=secrets.token_hex(12))

    def status(self, studio, args):
        self._expire()
        view = self.windows.get(args['window'])
        if view and not view['closed']:
            view['seen'] = monotonic()
        result = dict(reportView=not view or view['closed'] or view['revision'] != studio.revision
                      or view['sequence'] < args.get('sequence', 0))
        if self.annotations(studio):
            result['annotations'] = self.notes['handle']
        if self.pin and self.pin['revision'] == studio.revision:
            result['pinned'] = dict(count=len(self.pin['ids']), token=self.pin['token'])
        return result

    def annotations(self, studio):
        if self.notes and (self.notes['revision'] != studio.revision or monotonic() >= self.notes['until']):
            self.notes = None
        return self.notes

    def annotate(self, studio, args):
        studio._guard(args)
        studio._require_document()
        if 'clear' in args:
            if 'items' in args:
                raise ValueError('请单独清除标注')
            cleared = bool(self.annotations(studio) and args['clear'] == self.notes['handle'])
            if cleared:
                self.notes = None
            return dict(cleared=cleared)
        items = args.get('items')
        if not isinstance(items, list) or not 1 <= len(items) <= 12:
            raise ValueError('请提供 1 至 12 个标注')

        def anchor(row):
            if not isinstance(row, dict) or ('id' in row) == ('point' in row):
                raise ValueError('标注需指定对象编号或世界坐标')
            if 'point' in row:
                xy = row['point']
                if ('pin' in row or not isinstance(xy, list) or len(xy) != 2 or
                        not all(type(v) in (float, int) and math.isfinite(v) and abs(v) <= 2147483647 for v in xy)):
                    raise ValueError('世界坐标需要有效的 [x,y]')
                return dict(point=xy.copy())
            if type(row['id']) is not int:
                raise ValueError('对象编号需要整数')
            entity = studio.scene.get(row['id'])
            target = dict(id=row['id'])
            if 'pin' in row:
                if not any(p['name'] == row['pin'] for p in entity.get('pins', ())):
                    raise ValueError('找不到指定的设备端口')
                target['pin'] = row['pin']
            return target

        labels = []
        for item in items:
            target = anchor(item)
            label = item.get('label')
            severity = item.get('severity', 'info')
            if (not isinstance(label, str) or not 1 <= len(label.strip()) <= 100
                    or len(label) > 100 or not label.isprintable() or severity not in ('info', 'warning')):
                raise ValueError('请用 1 至 100 个可见字符，级别为 info 或 warning')
            if 'to' in item:
                target['to'] = anchor(item['to'])
            labels.append(dict(target, label=label, severity=severity))
        handle = secrets.token_hex(12)
        self.notes = dict(handle=handle, items=labels, until=monotonic()+120, revision=studio.revision)
        return dict(handle=handle, count=len(labels), expiresIn=120)

    def active(self):
        self._expire()
        return [v for v in self.windows.values() if not v['closed']]

    def selection(self, studio, args):
        windows = self.active()
        result = dict(session=studio.session, revision=studio.revision, document=studio.document,
                      scope=studio.scope, ids=[], count=0, pinned=False)
        if not studio.scene or not windows:
            return dict(result, state='noWindow' if studio.scene else 'noDocument')
        pin = self.pin
        if pin and pin['revision'] != studio.revision:
            self.pin = pin = None
        if pin:
            view = pin
        else:
            view = windows[0]
            if any(v['revision'] != studio.revision for v in windows):
                missing = sorted({n for v in windows for n in v['ids'] if n not in studio.scene.entities})
                return dict(result, state='missing' if missing else 'stale', missing=missing)
            if any(monotonic() - v['seen'] > 5 for v in windows):
                return dict(result, state='delayed')
            if any(v['ids'] != view['ids'] for v in windows):
                return dict(result, state='ambiguous', windows=[v['window'] for v in windows])
        ids = view['ids']
        result.update(window=view['window'], ageMs=int((monotonic()-view['reported'])*1000),
                      pinned=bool(pin), count=len(ids), ids=ids)
        if not ids:
            return dict(result, state='empty')
        entities = studio.scene.entities
        result.update(state='ready', selectionToken=view['token'],
                      bounds=union([entities[entities[n].get('host', n)]['rect'] for n in ids]))
        opts = dict(ids=ids, offset=args.get('offset', 0), limit=min(100, int(args.get('limit', 20))))
        if args.get('details') or args.get('image'):
            result.update(Survey(studio.scene).read(dict(opts, details=True)))
        else:
            result.update(page(ids, opts))
            result['items'] = [summary(entities[n]) for n in result['items']]
        result['omitted'] = len(ids) - len(result['items'])
        return result
