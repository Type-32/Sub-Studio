import { color } from './art.js'
import { clamp } from './math.js'
import { wireAnchor, wireOriginPoint } from './wiring.js'
import { wireOrigin, wireStep } from './wire-grid.js'

function wireTint(app, key, wireEntity) {
  const attrs = wireEntity?.attrs
  const [r, g, b] = color(attrs?.SpriteColor ?? attrs?.spritecolor, app.catalog.prefabs[key]?.color)
  return [r, g, b, 255]
}

function hex(rgb) {
  const byte = (c) =>
    Math.round(clamp(c, 0, 255))
      .toString(16)
      .padStart(2, '0')
  return '#' + rgb.slice(0, 3).map(byte).join('')
}

export function wireColor(app, key, wireEntity) {
  return hex(wireTint(app, key, wireEntity))
}

function snapGrid(g, view, [x, y]) {
  const spacing = wireStep(view) * view.zoom
  const pitch = spacing * 2 ** Math.max(0, Math.ceil(Math.log2(6 / spacing)))
  const radius = Math.min(7 * pitch, 200, view.w / 3, view.h / 3)
  const [ox, oy] = view.screen(...wireOrigin(view))
  g.save()
  g.strokeStyle = '#d8e8fa'
  g.lineWidth = clamp(2.2 * view.zoom, 1.2, 3.5)
  function lines(origin, pos, vertical) {
    const start = origin + Math.ceil((pos - radius - origin) / pitch) * pitch
    for (let k = start; k <= pos + radius; k += pitch) {
      const fade = 1 - Math.abs(k - pos) / radius
      const size = radius * (1 + 0.23 * fade)
      g.globalAlpha = 0.28 * fade
      g.beginPath()
      if (vertical) {
        g.moveTo(k, y - size)
        g.lineTo(k, y + size)
      } else {
        g.moveTo(x - size, k)
        g.lineTo(x + size, k)
      }
      g.stroke()
    }
  }
  lines(ox, x, true)
  lines(oy, y, false)
  g.restore()
}

export function wireGuides(g, view, pointer) {
  if (!pointer) return
  const pos = view.screen(...pointer.world)
  if (pointer.snapped) snapGrid(g, view, pos)
  if (!pointer.guides?.length) return
  g.save()
  g.lineWidth = 1.6
  g.strokeStyle = '#74eff8'
  g.setLineDash([6, 4])
  for (const guide of pointer.guides) {
    g.beginPath()
    g.moveTo(...view.screen(...guide.from))
    g.lineTo(...view.screen(...guide.to))
    g.stroke()
  }
  g.setLineDash([])
  g.strokeRect(pos[0] - 8, pos[1] - 8, 16, 16)
  g.restore()
}

function cable(g, view, points, tint, edge) {
  const width = clamp(view.zoom * 2.2, 2.5, 7)
  g.beginPath()
  for (const [x, y] of points) g.lineTo(x, y)
  g.lineJoin = 'round'
  g.strokeStyle = edge
  g.lineWidth = width + 2
  g.stroke()
  g.strokeStyle = tint
  g.lineWidth = width
  g.stroke()
  const size = Math.round(width + 4)
  g.fillStyle = tint
  g.strokeStyle = edge
  g.lineWidth = 1
  for (const [x, y] of points) {
    const left = Math.round(x - size / 2),
      top = Math.round(y - size / 2)
    g.fillRect(left, top, size, size)
    g.strokeRect(left - 0.5, top - 0.5, size + 1, size + 1)
  }
}

function highlightTarget(g, view, target) {
  const [x, y, w, h] = view.pixels(target.rect)
  const len = clamp(Math.min(w, h) / 3, 4, 14)
  g.beginPath()
  for (const i of [1, -1])
    for (const j of [1, -1]) {
      const a = x + (i === 1 ? 0 : w) - 4 * i
      const b = y + (j === 1 ? 0 : h) - 4 * j
      g.moveTo(a + len * i, b)
      g.lineTo(a, b)
      g.lineTo(a, b + len * j)
    }
  g.strokeStyle = '#04090d'
  g.lineWidth = 5
  g.stroke()
  g.strokeStyle = '#ffce48'
  g.lineWidth = 2.5
  g.stroke()
}

export function drawRouting(g, app, pointer) {
  const { view, connecting: route } = app
  if (!route) return
  const source = view.byId[route.id]
  if (!source) return
  const wire = view.byId[route.wireId]
  const prefab = app.catalog.prefabs[route.wire]
  const rgba = wireTint(app, route.wire, wire)
  const edge = Math.max(...rgba.slice(0, 3)) < 110 ? '#99abb6' : '#04090d'
  const points = [wireOriginPoint(view, route), ...route.nodes].map((p) => view.screen(...p))
  const pin = !pointer && document.querySelector('[data-entity][data-pin]:not(:disabled):hover')?.dataset
  const hover = pointer ? view.byId[view.hover] : pin ? view.byId[pin.entity] : app.device?.pane === 'pins' && view.byId[app.device.id]
  const target = !pointer?.bend && hover?.pins?.length && hover.id !== source.id ? hover : null
  g.save()
  if (target) {
    points.push(view.screen(...wireAnchor(target, pin?.pin)))
    highlightTarget(g, view, target)
  } else if (pointer) {
    points.push(view.screen(...pointer.world))
    wireGuides(g, view, pointer)
  }
  cable(g, view, points, hex(rgba), edge)
  if (pointer && prefab) {
    const size = clamp(38 * view.zoom, 34, 62)
    const x = pointer[0] + size + 14 < view.w ? pointer[0] + 10 : pointer[0] - size - 10
    const y = clamp(pointer[1] - size / 2, view.rulers ? 22 : 0, view.h - size)
    g.shadowColor = edge
    g.shadowBlur = 3
    view.art.icon(g, { ...prefab, iconColor: rgba, color: rgba }, x, y, size, size)
  }
  g.restore()
}
