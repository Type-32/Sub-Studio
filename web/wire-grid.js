import { center, clamp } from './math.js'

export const wireStep = (view) => view.wireStep ?? Math.min(8, view.step ?? 16)
export const wireOrigin = (view) => view.scene?.wireGrid ?? [0, 0]

const indexes = new WeakMap()

function split(lines) {
  const low = [Infinity, Infinity], high = [-Infinity, -Infinity]
  for (const { from, to } of lines) {
    for (let i = 0; i < 2; i++) {
      low[i] = Math.min(low[i], from[i], to[i])
      high[i] = Math.max(high[i], from[i], to[i])
    }
  }
  if (lines.length <= 12) return { low, high, lines }
  const i = high[0] - low[0] >= high[1] - low[1] ? 0 : 1
  lines.sort((a, b) => a.from[i] + a.to[i] - b.from[i] - b.to[i])
  const mid = lines.length >> 1
  return { low, high, left: split(lines.slice(0, mid)), right: split(lines.slice(mid)) }
}

function index(view) {
  const cached = indexes.get(view.order)
  if (cached) return cached
  const lines = []
  for (const e of view.order) {
    if (e.parent || e.disabled) continue
    if (e.wire && e.nodes?.length) {
      const count = Math.max(1, e.nodes.length - 1)
      for (let i = 0; i < count; i++) {
        lines.push({ entity: e, kind: 'wire', from: e.nodes[i], to: e.nodes[i + 1] ?? e.nodes[i] })
      }
    } else if (view.prefabs?.[e.key]?.door) {
      const [x, y, w, h] = e.rect
      const [cx, cy] = center(e.rect)
      const horizontal = view.prefabs[e.key].door.horizontal ?? w > h
      const from = horizontal ? [x, cy] : [cx, y]
      const to = horizontal ? [x + w, cy] : [cx, y - h]
      lines.push({ entity: e, kind: 'door', from, to })
    }
  }
  const tree = split(lines)
  indexes.set(view.order, tree)
  return tree
}

function visit(node, p, radius, test) {
  for (let i = 0; i < 2; i++) {
    if (p[i] < node.low[i] - radius || p[i] > node.high[i] + radius) return
  }
  if (node.lines) node.lines.forEach(test)
  else {
    visit(node.left, p, radius, test)
    visit(node.right, p, radius, test)
  }
}

function onGrid(value, origin, step) {
  const scaled = (value - origin) / step
  const low = Math.floor(scaled)
  const n = scaled - low === 0.5 && low % 2 ? low : Math.round(scaled)
  return origin + n * step
}

export function wirePointAt(view, raw, { previous, next, ignore, settings = {}, active = true, straight } = {}) {
  const origin = wireOrigin(view)
  const point = raw.map((n, i) => active && settings.grid !== false
    ? onGrid(n, origin[i], wireStep(view))
    : +n.toFixed(2) || 0)
  const guides = []
  let fixed = -1
  if (straight && previous) {
    fixed = Math.abs(raw[0] - previous[0]) < Math.abs(raw[1] - previous[1]) ? 0 : 1
    point[fixed] = previous[fixed]
    guides.push({ kind: 'axis', from: previous, to: point })
  }
  if (!active || settings.wires === false) return { point, guides }

  const radius = Math.min(24, (settings.tolerance ?? 6) / view.zoom)
  const best = [null, null]
  let nearest
  function attach(target, distance, line) {
    if (distance <= radius && (!nearest || distance < nearest.distance)) nearest = { target, distance, line }
  }
  function align(i, at, line) {
    if (i === fixed) return
    const distance = Math.abs(raw[i] - at)
    if (distance > radius || (best[i] && distance >= best[i].distance)) return
    best[i] = { at, distance, line }
  }
  if (fixed < 0) {
    for (const neighbor of [previous, next]) {
      if (!neighbor) continue
      const line = { from: neighbor, to: point, kind: 'axis' }
      for (let i = 0; i < 2; i++) align(i, neighbor[i], line)
    }
  }
  const query = fixed < 0 ? raw : raw.map((v, i) => i === fixed ? point[i] : v)
  if (view.order?.length) visit(index(view), query, radius, (line) => {
    const { entity, kind, from, to } = line
    if (entity.id === ignore || (view.visible && !view.visible(entity))) return
    if (kind === 'wire') {
      const a = Math.hypot(query[0] - from[0], query[1] - from[1])
      const b = Math.hypot(query[0] - to[0], query[1] - to[1])
      const end = a < b ? from : to
      if (Math.min(a, b) <= radius && (fixed < 0 || end[fixed] === point[fixed])) {
        attach(end, Math.min(a, b), line)
        return
      }
    }
    const dx = to[0] - from[0], dy = to[1] - from[1]
    if (!dx || !dy) {
      const axis = dx ? 1 : 0
      const other = 1 - axis
      const pos = query[other]
      if (pos >= Math.min(from[other], to[other]) && pos <= Math.max(from[other], to[other]))
        align(axis, from[axis], line)
      return
    }
    const t = fixed < 0
      ? clamp(((query[0] - from[0]) * dx + (query[1] - from[1]) * dy) / (dx * dx + dy * dy))
      : (point[fixed] - from[fixed]) / (to[fixed] - from[fixed])
    if (t < 0 || t > 1) return
    const projection = [from[0] + dx * t, from[1] + dy * t]
    attach(projection, Math.hypot(projection[0] - query[0], projection[1] - query[1]), line)
  })
  const hits = new Set()
  if (nearest && !best.some((m, i) => m && m.at !== nearest.target[i] && m.distance + 1e-8 < nearest.distance)) {
    for (let i = 0; i < 2; i++) if (i !== fixed) point[i] = nearest.target[i]
    hits.add(nearest.line)
  } else {
    for (let i = 0; i < 2; i++) {
      if (!best[i]) continue
      point[i] = best[i].at
      hits.add(best[i].line)
    }
  }
  for (const { entity, kind, from, to } of hits) {
    guides.push(entity ? { kind, from, to, id: entity.id } : { kind, from, to })
  }
  return { point, guides }
}
