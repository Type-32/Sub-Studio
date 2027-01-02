import { center } from './math.js'

export const pinLabel = (p) =>
  /[\u3400-\u9fff]/.test(p.label) ? p.label.replace(/_(?=\d)/g, ' ').replaceAll('_', '') : p.label || p.name

export function defaultWire(power) {
  return power ? 'redwire' : 'bluewire'
}

export function pinOf(view, end) {
  return view.byId[end?.id]?.pins?.find((p) => p.name === end.pin)
}

export function atPin(end, e, pin) {
  return end?.id === e.id && end.pin === pin.name
}

export function wireAnchor(device, pin) {
  return device.wireAnchors?.[pin] ?? device.wireAnchor ?? center(device.rect)
}

export function wireOriginPoint(view, start) {
  return start.origin || wireAnchor(view.byId[start.id], start.pin)
}

export function pinStatus(app, e, p) {
  const start = app.connecting
  if (e.parent) return '取出设备后可接线'
  if (atPin(start?.rewire, e, p) || (!start?.rewire && atPin(start, e, p))) return ''
  if (p.wires.length >= p.maxWires) return '端口已满'
  if (!start) return ''
  if (atPin(start, e, p)) return '另一端已接在这里'
  if (start.power !== p.power) return start.power ? '需要供电端口' : '需要信号端口'
  const anchor = pinOf(app.view, start)
  if (anchor?.wires.some((n) => p.wires.includes(n))) return '已连接'
  return ''
}

export function canMoveEnd(view, wire) {
  return !!wire?.nodes?.length && !wire.parent && !view.isLocked(wire) && !view.layerHidden(wire)
}

export function otherEnd(wire, device, pin) {
  return wire?.endpoints?.find((t) => !atPin(t, device, pin))
}

function movingIndex(view, wire, here, other) {
  if (here.end != null) return here.end
  if (other?.end != null) return 1 - other.end
  const pinCenter = ({ id }) => {
    const [x, y, w, h] = view.byId[id].rect
    return [x + Math.floor(w / 2), y - Math.floor(h / 2)]
  }
  const [x, y] = pinCenter(here)
  const far = other && pinCenter(other)
  const cost = (p, q) => Math.hypot(p[0] - x, p[1] - y) + (far ? Math.hypot(q[0] - far[0], q[1] - far[1]) : 0)
  const a = wire.nodes[0],
    b = wire.nodes.at(-1)
  return cost(a, b) > cost(b, a) ? 1 : 0
}

export function liftEnd(app, id, name, wireId) {
  const { view } = app
  const wire = view.byId[wireId],
    device = view.byId[id],
    pin = pinOf(view, { id, pin: name })
  if (!canMoveEnd(view, wire)) throw Error('这条电线已锁定或不能改接')
  const here = wire.endpoints.find((t) => atPin(t, device, pin))
  const other = otherEnd(wire, device, pin)
  const end = movingIndex(view, wire, here, other)
  const points = end === 1 ? wire.nodes : wire.nodes.toReversed()
  return {
    id: other?.id ?? id,
    pin: other?.pin,
    power: other?.power ?? pin.power,
    rewire: { id, pin: name, end },
    wireId,
    wire: wire.key,
    origin: points[0],
    nodes: points.slice(1, -1),
    originalNodes: wire.nodes,
  }
}

export function routeValid(app) {
  const { connecting: start, view } = app
  if (!start) return true
  const anchored = pinOf(view, start)
  if (start.pin && (!anchored || view.isLocked(view.byId[start.id]) || view.layerHidden(view.byId[start.id])))
    return false
  if (!start.rewire) return anchored.wires.length < anchored.maxWires
  const wire = view.byId[start.wireId],
    moving = pinOf(view, start.rewire)
  return (
    canMoveEnd(view, wire) &&
    moving?.wires.includes(wire.id) &&
    !view.isLocked(view.byId[start.rewire.id]) &&
    !view.layerHidden(view.byId[start.rewire.id]) &&
    (!start.pin || anchored.wires.includes(wire.id)) &&
    JSON.stringify(wire.nodes) === JSON.stringify(start.originalNodes)
  )
}

export function connectionOps(view, start, device, pin) {
  const to = [device.id, pin.name]
  const { rewire, wireId } = start
  if (!rewire) {
    const op = { op: 'connect', from: [start.id, start.pin], to, wire: start.wire }
    if (start.nodes.length) op.via = start.nodes
    return [op]
  }
  const ops = [{ op: 'rewire', id: wireId, from: [rewire.id, rewire.pin], to }]
  const old = start.originalNodes.slice(1, -1)
  if (!rewire.end) old.reverse()
  if (old.length !== start.nodes.length || start.nodes.some((p, i) => p !== old[i])) {
    const nodes = [start.origin, ...start.nodes, wireAnchor(device, pin.name)]
    ops.push({ op: 'route', id: wireId, nodes: rewire.end ? nodes : nodes.reverse() })
  }
  return ops
}
