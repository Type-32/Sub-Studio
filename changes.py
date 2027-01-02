from collections import Counter, deque

from scene import metadata


def _values(node, prefix=""):
    for k, v in node.attrib.items():
        yield prefix + k, v
    indexes = Counter()
    for part in node:
        if not isinstance(part.tag, str):
            continue
        key = f"{prefix}{part.tag}[{indexes[part.tag]}]"
        indexes[part.tag] += 1
        if not part.attrib and not len(part):
            yield key, True
        yield from _values(part, key + ".")


def _diff(before, after):
    for key in sorted(before.keys() | after.keys()):
        if before.get(key) != after.get(key):
            yield key, before.get(key), after.get(key)


def _short(value):
    if isinstance(value, str) and len(value) > 192:
        return dict(start=value[:96], end=value[-48:], length=len(value))
    return value


def describe_changes(before, after, result, root, updated, limit=80):
    changes = []
    count = 0

    def note(n, path, old, new):
        nonlocal count
        count += 1
        if len(changes) < limit:
            changes.append(dict(id=n, path=path, before=_short(old), after=_short(new)))

    for key, old, new in _diff(before.meta, after.meta):
        note(None, "meta." + key, old, new)
    if before.root is not root:
        for key, old, new in _diff(metadata(root), metadata(updated)):
            note(None, "main." + key, old, new)
    for i, (a, b) in enumerate(zip(root.findall("LinkedSubmarine"), updated.findall("LinkedSubmarine"))):
        if a is not before.root:
            for key, old, new in _diff(metadata(a), metadata(b)):
                note(None, f"linked[{i}]." + key, old, new)
    changed = []
    for n in result["changed"]:
        old_node, new_node = before.elements[n], after.elements[n]
        previous = count
        for key, a, b in _diff(dict(_values(old_node)), dict(_values(new_node))):
            note(n, key, a, b)
        if count > previous:
            changed.append(n)
    result["changed"] = changed
    result["changes"] = changes
    if count > limit:
        result["omittedChanges"] = count - limit
    removed = []
    for n in result["deleted"][:limit]:
        e = before.entities[n]
        removed.append(
            dict(
                id=n,
                name=e["name"],
                kind="Wire" if e.get("wire") else e["kind"],
                rect=e["rect"],
                **{k: e[k] for k in ("room", "parent", "endpoints") if k in e},
            )
        )
    if removed:
        result["removed"] = removed
    result["noChange"] = not (count or result["created"] or result["deleted"])


def change_details(before, after, result, limit=80):
    objects = []
    for kind in ("deleted", "created", "changed"):
        for n in result[kind][:limit - len(objects)]:
            old = before.entities.get(n)
            new = after.entities.get(n)
            row = dict(id=n, action=kind, name=(old or new)["name"][:100])
            for key in ("rect", "endpoints"):
                a, b = (old or {}).get(key), (new or {}).get(key)
                if a != b:
                    row[key] = [a, b]
            objects.append(row)
    affected = sum(len(result[k]) for k in ("created", "changed", "deleted"))
    return dict(objects=objects, omittedObjects=affected-len(objects),
                changes=result["changes"], omittedChanges=result.get("omittedChanges", 0))


def _targets(operations, aliases):
    targets = set()
    for op in operations:
        refs = [*op.get("ids", []), op.get("id"), op.get("container")]
        if op["op"] in ("connect", "rewire", "link", "circuit"):
            for key in ("from", "to"):
                value = op.get(key)
                refs.append(value[0] if isinstance(value, list) and value else value)
        for ref in refs:
            if isinstance(ref, str):
                ref = int(ref) if ref.isdecimal() else aliases.get(ref)
            if type(ref) is int:
                targets.add(ref)
    return targets


def _batch(items, limit=80):
    return dict(count=len(items), items=items[:limit], omitted=max(0, len(items)-limit))


def impact_report(before, after, result, operations, root, updated, marks, scope):
    targets = _targets(operations, result["aliases"])
    created = set(result["created"])
    direct = set(result.get("pasted", [])) | targets
    attached = {after.entities[n].get("gapId") for n in created}
    direct.update(n for n in created if n not in attached and
                  (not after.entities[n].get("parent") or after.entities[n].get("parent") in targets))
    groups = {"direct": [], "collateral": []}
    for action in ("deleted", "changed", "created"):
        for n in result[action]:
            old = before.entities.get(n)
            new = after.entities.get(n)
            obj = old or new
            group = groups["direct" if n in direct else "collateral"]
            group.append(dict(id=n, action=action, name=obj["name"][:100],
                              kind="Wire" if obj.get("wire") else obj["kind"],
                              **{k: obj[k] for k in ("parent", "room") if k in obj}))
    old, new = before.checks, after.checks
    issues = {
        "new": result["newIssues"],
        "resolved": [old[k] for k in old if k not in new and k not in marks],
        "remaining": [new[k] for k in new if k in old and k not in marks],
        "dismissed": [new[k] for k in new if k in marks],
        "dismissedGone": [old[k] for k in old if k in marks and k not in new],
    }
    def packages(node):
        return [p.strip() for p in node.get("requiredcontentpackages", "").split(",") if p.strip()]

    existing = {name.casefold() for name in packages(root)}
    return dict(scope=scope, noChange=result["noChange"],
                addedPackages=[name for name in packages(updated) if name.casefold() not in existing],
                diagnostics={key: _batch(rows, 20) for key, rows in issues.items()},
                **{key: _batch(rows) for key, rows in groups.items()})


def settings_details(before, after, purchase, updated):
    fields = []
    for prefix, old, new in (("ship", before.attrib, after.attrib), ("harbor", purchase or {}, updated or {})):
        for key, a, b in _diff(old, new):
            if key.lower() != "previewimage":
                fields.append(dict(id=None, path=f"{prefix}.{key}", before=_short(str(a)), after=_short(str(b))))
    return dict(objects=[], changes=fields[:80], omittedObjects=0, omittedChanges=max(0, len(fields)-80))


def actor(args):
    source = args.get("by")
    if source == "ui":
        return "界面"
    return source if source in ("CLI", "MCP") else "未知"


class History:
    def __init__(self):
        self.rows = deque(maxlen=40)
        self.records = {}
        self.evicted = 0

    def record(self, row, details, ids=(), added=()):
        if len(self.rows) == self.rows.maxlen:
            self.records.pop(self.rows[-1]["revision"])
            self.evicted += 1
        self.rows.appendleft(row)
        self.records[row["revision"]] = (details, frozenset(ids), frozenset(added))

    def read(self, args, scene, scope):
        result = []
        ids = set(args.get("ids", []))
        replaced = set()
        applied = {}
        for row in self.rows:
            revision = row["revision"]
            details, affected, added = self.records[revision]
            if "batch" in row:
                applied.setdefault(row["batch"], row["action"] == "redo")
            active = row["scope"] == scope and applied.get(revision, True)
            if ((not args.get("source") or args["source"] == row["by"])
                    and revision >= args.get("sinceRevision", 0)
                    and revision == args.get("entry", revision)
                    and (not ids or (row["scope"] == scope and not affected.isdisjoint(ids)))):
                item = row.copy()
                if args.get("details") and details:
                    item.update(details)
                    item["objects"] = [
                        dict(obj, available=active and obj["id"] not in replaced
                             and obj["id"] in scene.entities and obj["action"] != "deleted")
                        for obj in details["objects"]
                    ]
                result.append(item)
            if active:
                replaced.update(added)
        limit = max(1, min(int(args.get("limit", 40)), 40))
        return dict(items=result[:limit], omitted=max(0, len(result)-limit), evicted=self.evicted,
                    oldest=self.rows[-1]["revision"] if self.rows else None,
                    newest=self.rows[0]["revision"] if self.rows else None)
