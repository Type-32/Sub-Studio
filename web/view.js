import { line } from './art.js'
import { LightMap } from './lighting.js'
import { arcFor, arcHandles, arcInfo, drawArc } from './turret.js'
import { rangeGuide, rangeBounds } from './ranges.js'
import { transformHandle } from './transform.js'
import { center, clamp, rotate } from './math.js'
import { layoutContext, layoutOverlay } from './layout-overlay.js'
import { analyzeCoverage, mountChoices } from './coverage.js'
import { wireView } from './wire-focus.js'
import { wireOrigin, wireStep } from './wire-grid.js'

export { center }
export const inside = ([x, y, w, h], a, b, pad = 0) =>
  a >= x - pad && a <= x + w + pad && b <= y + pad && b >= y - h - pad
export const intersects = ([x, y, w, h], [a, b, c, d]) => a <= x + w && a + c >= x && b >= y - h && b - d <= y
export function bounds(list) {
  const x = Math.min(...list.map((r) => r[0])),
    y = Math.max(...list.map((r) => r[1]))
  return [x, y, Math.max(...list.map((r) => r[0] + r[2])) - x, y - Math.min(...list.map((r) => r[1] - r[3]))]
}
function coverageLayer(view, ids, trial = {}, existing) {
  if (trial === null || typeof trial !== 'object' || Array.isArray(trial))
    throw Error('试装按炮座编号指定武器标识符')
  const selection = ids?.length ? ids : undefined
  const baseline = existing || analyzeCoverage(view, selection)
  if (!baseline) throw Error('未找到可分析的炮塔或预留炮座')
  const installed = Object.keys(trial).length
  const next = installed ? analyzeCoverage(view, selection, trial) : baseline
  const mounts = mountChoices(view)
  const before = baseline.report
  const report = { ...next.report, mounts }
  if (installed) {
    const diff = (a, b) => Number((a - b).toFixed(2))
    report.comparison = {
      before: {
        coveredPercent: before.coveredPercent,
        blindPercent: before.blindPercent,
        overlapPercent: before.overlapPercent,
        blind: before.blind,
      },
      coveredDelta: diff(report.coveredPercent, before.coveredPercent),
      blindDelta: diff(report.blindPercent, before.blindPercent),
      overlapDelta: diff(report.overlapPercent, before.overlapPercent),
    }
  }
  return { mode: 'coverage', ids, report, draw: next.draw, bounds: next.bounds, baseline, trial }
}

export function analysisFor(view, mode, ids, trace, trial, baseline) {
  if (mode === 'coverage') return coverageLayer(view, ids, trial, baseline)
  if (mode === 'wire' || mode === 'trace') {
    if (mode === 'trace' && !trace) throw Error('缺少来源数据')
    const layer = wireView(view, ids, trace)
    layer.bounds = layer.rects.length ? bounds(layer.rects) : view.scene.bounds
    return layer
  }
  return null
}
export const between = (a, b) => [
  Math.min(a[0], b[0]),
  Math.max(a[1], b[1]),
  Math.abs(a[0] - b[0]),
  Math.abs(a[1] - b[1]),
]
const indexOf = (rows) => Object.fromEntries(rows.map((e) => [e.id, e]))
const yellow = '#ffcc00',
  cyan = '#7af2ff',
  ink = '#03090d'
const types = { Hull: cyan, Gap: '#ff9651', WayPoint: '#c7f665' }
const text = '12px "Segoe UI", "Microsoft YaHei UI", sans-serif'
const mono = '11px Consolas, monospace'
const priority =
  /^(reactor\d*|engine|largeengine|navterminal|pump|smallpump|junctionbox|fabricator|deconstructor|supercapacitor|coilgun|chaingun|railgun|oxygengenerator|battery|sonarmonitor|dockinghatch|dockingport|medfabricator|shuttleengine|shuttlenavterminal)$/
function box(g, [x, y, w, h], color, width = 1, fill) {
  if (fill) {
    g.fillStyle = fill
    g.fillRect(x, y, w, h)
  }
  g.strokeStyle = color
  g.lineWidth = width
  g.strokeRect(x, y, w, h)
}
function point(g, x, y, r, color, edge = ink) {
  g.beginPath()
  g.arc(x, y, r, 0, Math.PI * 2)
  g.fillStyle = color
  g.fill()
  g.strokeStyle = edge
  g.lineWidth = 1.5
  g.stroke()
}
function label(g, str, x, y, bg = ink, fg = '#fff', font = text) {
  g.font = font
  const w = Math.ceil(g.measureText(str).width) + 12
  g.fillStyle = bg
  g.fillRect(Math.round(x - w / 2), Math.round(y) - 10, w, 20)
  g.fillStyle = fg
  g.textAlign = 'center'
  g.textBaseline = 'middle'
  g.fillText(str, Math.round(x), Math.round(y) + 0.5)
}
function wirePath(g, view, nodes, color, width) {
  if (!nodes?.length) return
  g.beginPath()
  nodes.forEach((p, i) => g[i ? 'lineTo' : 'moveTo'](...view.screen(...p)))
  g.strokeStyle = color
  g.lineWidth = width
  g.stroke()
}
export const modes = {
  design: '设计',
  rooms: '舱室',
  wires: '接线',
  paths: '路径',
  agent: 'Agent 标注',
  clean: '纯净预览',
}

export class View {
  constructor(canvas, art) {
    this.canvas = canvas
    this.art = art
    this.base = document.createElement('canvas')
    this.ctx = canvas.getContext('2d')
    this.dirty = true
    this.cx = 0
    this.cy = 0
    this.zoom = 1
    this.mode = 'design'
    this.lighting = false
    this.transform = null
    this.lightTime = 0
    this.grid = true
    this.rulers = true
    this.step = 16
    this.selection = new Set()
    this.hidden = new Set()
    this.locked = new Set()
    this.shown = new Set()
    this.w = canvas.width
    this.h = canvas.height
    this.ratio = 1
    this.labels = []
  }
  bind(scene, catalog, reset = true) {
    if (this.scene?.document !== scene.document || this.prefabs !== catalog.prefabs) this.batch?.clear()
    this.scene = scene
    this.navigating = false
    this.ships = null
    this.panLayer = null
    this.analysis = null
    this.availableMounts = null
    this.turretArc = null
    this.controlHandles = []
    this.lightMap = null
    this.prefabs = catalog.prefabs
    this.byId = indexOf(scene.entities)
    this.rooms = scene.entities.filter((e) => e.kind === 'Hull')
    this.children = scene.attached.map((s) => ({ ...s, byId: indexOf(s.entities) }))
    this.order = scene.entities
      .filter((e) => !e.parent)
      .sort((a, b) => a.depth - b.depth || (a.id % 100) - (b.id % 100))
    if (reset) {
      this.transform = null
      this.hidden = new Set(
        (scene.meta.layerhiddenbydefault || '')
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean)
      )
      this.locked.clear()
      this.shown.clear()
      this.selection.clear()
      this.hover = null
    }
    this.dirty = true
  }
  get rect() {
    return [
      this.cx - this.w / (2 * this.zoom),
      this.cy + this.h / (2 * this.zoom),
      this.w / this.zoom,
      this.h / this.zoom,
    ]
  }
  get activeStep() {
    return this.mode === 'wires' ? wireStep(this) : this.step
  }
  screen(x, y) {
    return [(x - this.cx) * this.zoom + this.w / 2, (this.cy - y) * this.zoom + this.h / 2]
  }
  world(x, y) {
    return [(x - this.w / 2) / this.zoom + this.cx, this.cy - (y - this.h / 2) / this.zoom]
  }
  pixels(rect) {
    return [...this.screen(...rect), rect[2] * this.zoom, rect[3] * this.zoom]
  }
  selectionFrame(e) {
    if (e.kind === 'Item' || e.kind === 'Structure') {
      const part = this.art.selectionFrame(e, this.prefabs[e.key])
      if (part) return part
    }
    const [x, y, width, height] = e.rect
    return { cx: x + width / 2, cy: -y + height / 2, width, height, angle: 0 }
  }
  outline(g, e, color, selected, dx = 0, dy = 0) {
    const { cx, cy, width, height, angle } = this.selectionFrame(e)
    const w = width * this.zoom
    const h = height * this.zoom
    g.save()
    g.translate(...this.screen(cx + dx, -cy + dy))
    g.rotate(angle)
    box(g, [-w / 2 - 1, -h / 2 - 1, w + 2, h + 2], ink, 2)
    box(g, [-w / 2, -h / 2, w, h], color, selected ? 2 : 1, selected ? '#ffcc0018' : '#ffffff15')
    g.restore()
  }
  handles(e) {
    if (e.wire || e.parent || e.kind === 'WayPoint' || this.transform) return []
    const frame = this.selectionFrame(e)
    const { cx, cy, width, height, angle } = frame
    const p = this.prefabs[e.key]
    const result = []
    const add = (i, j, scale = false) => {
      const [dx, dy] = rotate((i - 0.5) * width, (j - 0.5) * height, angle)
      const axis = Math.round(Math.atan2(dy, dx) * 4 / Math.PI)
      result.push({
        id: e.id,
        dir: [i, j],
        pt: this.screen(cx + dx, -cy - dy),
        frame,
        scale,
        cursor: ['ew-resize', 'nwse-resize', 'ns-resize', 'nesw-resize'][(axis + 4) % 4],
      })
    }
    for (const [i, j] of [
      [0, 0],
      [1, 0],
      [0, 1],
      [1, 1],
    ])
      add(i, j, !!p)
    if (height * this.zoom >= 30 && (!p || p.resizeX)) {
      add(0, 0.5)
      add(1, 0.5)
    }
    if (width * this.zoom >= 30 && (!p || p.resizeY)) {
      add(0.5, 0)
      add(0.5, 1)
    }
    return result
  }
  resize(w, h, ratio = 1) {
    this.w = w
    this.h = h
    this.ratio = ratio
    this.canvas.width = Math.round(w * ratio)
    this.canvas.height = Math.round(h * ratio)
    this.base.width = this.canvas.width
    this.base.height = this.canvas.height
    this.dirty = true
  }
  fit(rect = this.scene.bounds, pad = 0.11, maxZoom = 4) {
    ;[this.cx, this.cy] = center(rect)
    this.zoom = clamp(
      Math.min(this.w / Math.max(1, rect[2]), this.h / Math.max(1, rect[3])) * (1 - 2 * pad),
      0.001,
      maxZoom
    )
    this.dirty = true
  }
  scale(k, x = this.w / 2, y = this.h / 2) {
    const a = this.world(x, y)
    this.zoom = clamp(this.zoom * k, 0.003, 12)
    const b = this.world(x, y)
    this.cx += a[0] - b[0]
    this.cy += a[1] - b[1]
    this.refine = true
  }
  focus(ids) {
    const list = ids
      .map((id) => this.byId[id])
      .filter(Boolean)
      .map((e) => this.host(e))
    if (!list.length) return
    const rects = list.map((e) => this.art.bounds(e, this.prefabs[e.key]))
    if (list.length === 1 && ['design', 'paths', 'agent'].includes(this.mode)) {
      const e = list[0]
      const area = rangeBounds(e, this.prefabs[e.key], this.lighting)
      if (area) rects.push(area)
    }
    const r = bounds(rects)
    this.fit([r[0] - 68, r[1] + 68, r[2] + 136, r[3] + 136], 0.12, 2)
  }
  isLocked(e) {
    return (
      this.locked.has(e.layer) ||
      this.locked.has('@' + (e.wire ? 'Wire' : e.kind)) ||
      (e.hidden && this.locked.has('@Hidden'))
    )
  }
  layerHidden(e) {
    return (
      this.hidden.has(e.layer) ||
      this.hidden.has('@' + (e.wire ? 'Wire' : e.kind)) ||
      (e.hidden && this.hidden.has('@Hidden'))
    )
  }
  host(entity) {
    const seen = new Set()
    while (entity.parent && this.byId[entity.parent] && !seen.has(entity.parent)) {
      seen.add(entity.parent)
      entity = this.byId[entity.parent]
    }
    return entity
  }
  visible(e) {
    return !e.parent && !this.layerHidden(e) && !(e.hidden && this.mode === 'clean')
  }
  selectable(e) {
    return this.visible(e) && this.overlay(e) && !this.isLocked(e)
  }
  layerVisible(key) {
    if (this.hidden.has(key)) return false
    if (this.shown.has(key)) return true
    const overlay = { '@Hull': 'rooms', '@Gap': 'rooms', '@Wire': 'wires', '@WayPoint': 'paths' }[key]
    return !overlay || this.mode === overlay
  }
  overlay(e) {
    return this.layerVisible('@' + (e.wire ? 'Wire' : e.kind))
  }
  pick(x, y, cycle = false) {
    const [wx, wy] = this.world(x, y)
    const tag = !cycle && this.labels.find((l) => x >= l.x && x <= l.x + l.w && y >= l.y && y <= l.y + l.h)
    if (tag) {
      const e = this.byId[tag.id]
      return e && this.visible(e) && !this.isLocked(e) ? [e] : []
    }
    const hits = []
    const transparent = []
    for (const e of this.order) {
      if (!this.selectable(e)) continue
      const pad = (e.wire ? 4 : e.kind === 'WayPoint' ? 6 : 1) / this.zoom
      if (types[e.kind]) {
        if (inside(e.rect, wx, wy, pad)) hits.push(e)
        continue
      }
      const part = this.art.hit(e, this.prefabs[e.key], wx, wy, pad)
      if (!part) continue
      if (part.tint[3]) hits.push(e)
      else if (this.mode !== 'clean') transparent.push(e)
    }
    const rank = (e) =>
      e.kind === 'Gap' || e.kind === 'WayPoint'
        ? 0
        : e.kind === 'Hull'
          ? 1
          : this.mode === 'wires'
            ? e.pins?.length
              ? 1
              : e.wire
                ? 2
                : 3
            : e.kind === 'Item'
              ? 2
              : 3
    hits.sort((a, b) => rank(a) - rank(b))
    if (!transparent.length) return hits
    const start = cycle ? -1 : transparent.findIndex((e) => this.selection.has(e.id))
    return start < 0 ? hits.concat(transparent) : transparent.slice(start).concat(hits, transparent.slice(0, start))
  }
  background(g) {
    const { w, h, zoom: z } = this
    if (this.transparent) return
    g.fillStyle = this.wiring ? '#0e2543' : '#11232b'
    g.fillRect(0, 0, w, h)
    if (this.mode === 'clean' || !this.grid) return
    const [ox, oy] = this.screen(0, 0)
    const wiring = this.mode === 'wires'
    const [gx, gy] = wiring ? this.screen(...wireOrigin(this)) : [ox, oy]
    const pitch = (wiring ? wireStep(this) : 16) * z
    const step = pitch * 2 ** (wiring ? Math.max(0, Math.ceil(Math.log2(6 / pitch))) : Math.ceil(Math.log2(15 / pitch)))
    for (let i = 0; i < 2; i++) {
      const d = step * (i ? 4 : 1)
      g.beginPath()
      for (let x = gx % d; x < w; x += d) {
        g.moveTo(Math.round(x) + 0.5, 0)
        g.lineTo(Math.round(x) + 0.5, h)
      }
      for (let y = gy % d; y < h; y += d) {
        g.moveTo(0, Math.round(y) + 0.5)
        g.lineTo(w, Math.round(y) + 0.5)
      }
      g.strokeStyle = this.wiring ? (i ? '#162e49' : '#112944') : i ? '#29404a' : '#1a3039'
      g.lineWidth = 1
      g.stroke()
    }
    g.setLineDash([4, 6])
    line(g, [0, oy], [w, oy], '#62808a99')
    line(g, [ox, 0], [ox, h], '#62808a99')
    g.setLineDash([])
  }
  drawRulers(g) {
    if (!this.rulers || this.mode === 'clean') return
    const [ox, oy] = this.screen(0, 0),
      { w, h, zoom: z } = this
    const step = 16 * Math.pow(2, Math.ceil(Math.log2(70 / (16 * z))))
    g.fillStyle = '#0a191fef'
    g.fillRect(0, 0, w, 21)
    g.fillRect(0, 21, 21, h)
    g.font = mono
    g.textAlign = 'left'
    g.textBaseline = 'middle'
    for (let i = 0; i < 2; i++) {
      const d = (step * z) / 4,
        o = i ? oy : ox
      for (let n = Math.ceil((21 - o) / d); n * d + o < (i ? h : w); n++) {
        const p = Math.round(o + n * d) + 0.5,
          l = n % 4 ? 4 : 8
        line(g, i ? [21 - l, p] : [p, 21 - l], i ? [21, p] : [p, 21], n === 0 ? yellow : '#748e99')
        if (n % 4 === 0) {
          g.save()
          g.translate(i ? 10 : p + 4, i ? p - 4 : 10)
          if (i) g.rotate(-Math.PI / 2)
          g.fillStyle = n === 0 ? yellow : '#a9c0c8'
          g.fillText(String(((n * step) / 4) * (i ? -1 : 1)), 0, 0)
          g.restore()
        }
      }
    }
    line(g, [6, 10], [15, 10], '#6a8893')
    line(g, [10, 6], [10, 15], '#6a8893')
  }
  compose() {
    const visuals = (entities) =>
      entities.filter(
        (e) =>
          this.visible(e) &&
          (!e.wire || (!this.analysis?.wires && e.id !== this.movingWire && this.layerVisible('@Wire')))
      )
    const group = (entities, byId, pos) => {
      const lights = this.lighting ? [] : null
      const parts = this.art.compose(entities, this.prefabs, byId, this.wiring, lights)
      return { entities, byId, pos, lights, parts }
    }
    const ships = this.children.map((ship) => group(visuals(ship.entities), ship.byId, ship.pos))
    const scene = this.draftScene ?? this.transformed ?? this.scene
    const display = visuals(scene.entities)
    const i = this.preview ? display.findIndex((e) => e.id === this.preview.id) : -1
    if (i >= 0) display[i] = this.preview
    ships.push(group(display, scene.byId ?? this.byId, [0, 0]))
    return ships
  }
  paintShips(g, ships = this.ships, regions) {
    if (ships === this.ships) this.art.beginFrame()
    for (const { parts, pos: [x, y] } of ships) {
      g.save()
      g.translate(x, -y)
      this.art.paint(g, parts, this.zoom * this.ratio, this.navigating ? null : this.textTime, regions)
      g.restore()
    }
  }
  pan(g) {
    if (this.batch?.draw(this, g)) {
      this.panLayer = null
      return
    }
    const { w, h, cx, cy, zoom, ratio } = this
    if (this.preview || this.transformed) {
      g.translate(...this.screen(0, 0))
      g.scale(zoom, zoom)
      g.imageSmoothingQuality = 'low'
      this.paintShips(g)
      return
    }
    let layer = this.panLayer
    if (
      !layer ||
      zoom < layer.minZoom ||
      zoom >= layer.maxZoom ||
      w / zoom + 2 * Math.abs(cx - layer.cx) > layer.width ||
      h / zoom + 2 * Math.abs(cy - layer.cy) > layer.height
    ) {
      const pad = 1.5
      const density = Math.min(ratio, 4096 / (pad * Math.max(w, h)), Math.sqrt(6000000 / (w * h)) / pad)
      const scale = density * zoom
      const image = layer?.image ?? new OffscreenCanvas(Math.ceil(w * pad * density), Math.ceil(h * pad * density))
      const ctx = image.getContext('2d', { willReadFrequently: true })
      ctx.resetTransform()
      ctx.clearRect(0, 0, image.width, image.height)
      ctx.setTransform(scale, 0, 0, scale, image.width / 2 - cx * scale, image.height / 2 + cy * scale)
      this.paintShips(ctx)
      let minZoom = 0
      let maxZoom = zoom * 1.65
      if (this.layerVisible('@Wire')) {
        for (const ship of this.ships) {
          for (const part of ship.parts) {
            if (!part.wire) continue
            const limit = 1 / (part.height * ratio)
            if (zoom >= limit) minZoom = Math.max(minZoom, limit)
            else maxZoom = Math.min(maxZoom, limit)
          }
        }
      }
      layer = this.panLayer = {
        image,
        cx,
        cy,
        minZoom,
        maxZoom,
        width: image.width / scale,
        height: image.height / scale,
      }
    }
    const [x, y] = this.screen(layer.cx, layer.cy)
    const width = layer.width * zoom
    const height = layer.height * zoom
    g.drawImage(layer.image, x - width / 2, y - height / 2, width, height)
  }
  artwork(g, ships = this.ships, regions) {
    g.setTransform(this.ratio, 0, 0, this.ratio, 0, 0)
    g.clearRect(0, 0, this.w, this.h)
    this.background(g)
    g.save()
    if (this.navigating) this.pan(g)
    else {
      g.translate(...this.screen(0, 0))
      g.scale(this.zoom, this.zoom)
      g.imageSmoothingQuality = this.zoom < 1 ? 'high' : 'low'
      this.paintShips(g, ships, regions)
    }
    g.restore()
    this.dirty = false
  }
  cacheArtwork() {
    const regions = this.textTime != null ? [] : null
    this.artwork(this.base.getContext('2d'), this.ships, regions)
    this.scrolling = null
    if (!regions?.length) return
    const ships = this.ships.map(({ parts, pos }) => {
      const [x, y] = this.screen(...pos)
      const scale = this.zoom * this.ratio
      const visible = parts.filter((p) =>
        regions.some(([l, t, w, h]) =>
          p.right * scale + x * this.ratio >= l && p.left * scale + x * this.ratio <= l + w &&
          p.bottom * scale + y * this.ratio >= t && p.top * scale + y * this.ratio <= t + h
        )
      )
      return { parts: visible, pos }
    })
    this.scrolling = { regions, ships }
  }
  overlays(g) {
    if (!this.wiring && !this.shown.size && !['rooms', 'paths', 'wires'].includes(this.mode)) return
    const { order, byId } = this.transformed ?? this
    if (this.wiring) {
      for (const e of order) {
        if (e.kind !== 'Item' || !e.links.length || !this.visible(e)) continue
        const a = this.screen(...center(e.rect))
        for (const id of e.links) {
          const to = byId[id]
          if (!to || !this.visible(to) || to.kind !== 'Item') continue
          const pair = e.sideBySide?.includes(to.id) || to.sideBySide?.includes(e.id)
          const b = this.screen(...center(to.rect))
          line(g, a, b, pair ? '#a366c924' : '#8fee8f20', 3)
          line(g, a, b, pair ? '#b977d591' : '#90ee9085', 1)
        }
      }
    }
    for (const e of order) {
      if (!this.visible(e) || !this.overlay(e)) continue
      if (e.kind === 'Hull' || e.kind === 'Gap') {
        const c = types[e.kind]
        box(g, this.pixels(e.rect), c, e.kind === 'Gap' ? 2 : 1.5, c + (e.kind === 'Gap' ? '45' : '19'))
      } else if (e.kind === 'WayPoint') {
        const a = this.screen(...center(e.rect))
        for (const other of e.links) {
          const t = byId[other]
          if (t && this.visible(t)) line(g, a, this.screen(...center(t.rect)), '#bce66c9e', 1.5)
        }
        const spawn = e.attrs.spawn !== 'Path'
        point(g, ...a, spawn ? 5 : 3, spawn ? yellow : types.WayPoint)
      } else if (e.wire) {
        if (this.wiring) {
          if (e.id !== this.movingWire) {
            g.fillStyle = 'rgb(' + (e.attrs.SpriteColor || '180,192,204').split(',').slice(0, 3).join(',') + ')'
            const size = clamp(4 * this.zoom, 3, 8)
            for (const p of e.nodes) {
              const [x, y] = this.screen(...p)
              g.fillRect(x - size / 2, y - size / 2, size, size)
            }
          }
          continue
        }
        const tint = (e.attrs.SpriteColor || '245,205,85').split(',').slice(0, 3).join(',')
        wirePath(g, this, e.nodes, 'rgb(' + tint + ')', Math.max(1.5, 3 * this.zoom))
      }
    }
    if (this.mode === 'wires' && !this.wiring) {
      for (const e of order)
        if (e.pins?.length && this.visible(e)) point(g, ...this.screen(...center(e.rect)), 3.5, cyan)
    }
  }
  highlight(g, e, selected = true) {
    if (!e) return
    if (e.parent) e = this.host(e)
    if (this.wiring && e.wire && e.id === this.movingWire) return
    const color = selected ? yellow : '#fff'
    if (e.wire) {
      if (
        this.wiring &&
        e.endpoints.length === 2 &&
        e.nodes.length &&
        e.nodes.every((p) => p[0] === e.nodes[0][0] && p[1] === e.nodes[0][1])
      ) {
        const ends = e.endpoints.map((t) => this.byId[t.id]).filter(Boolean)
        if (ends.length === 2) {
          const [a, b] = ends.map((target) => this.screen(...center(target.rect)))
          g.setLineDash([6, 4])
          line(g, a, b, '#e8cb72', 2)
          g.setLineDash([])
          for (const target of ends) box(g, this.pixels(target.rect), '#e8cb72', 1.5)
        }
      }
      wirePath(g, this, e.nodes, ink, 5)
      wirePath(g, this, e.nodes, color, 2.5)
      if (selected) for (const node of e.nodes) point(g, ...this.screen(...node), 4, color)
      return
    }
    this.outline(g, e, color, selected)
    if (!selected || this.selection.size > 1) return
    if (!this.wiring)
      for (const {
        pt: [px, py],
        dir,
      } of this.handles(e)) {
        const side = dir.includes(0.5)
        box(g, [px - 4, py - 4, 8, 8], ink, 1.5, side ? '#fff' : color)
      }
    if (this.mode !== 'agent' && this.mode !== 'rooms' && !this.annotateIds?.length) {
      const [x, y, w, h] = this.pixels(this.art.bounds(e, this.prefabs[e.key]))
      const caption = '#' + e.id + '  ' + e.name.slice(0, 22)
      g.font = text
      const min = g.measureText(caption).width / 2 + 28
      const below = this.turretArc && Math.sin((this.turretArc.center * Math.PI) / 180) < -0.1
      label(
        g,
        caption,
        clamp(x + w / 2, min, this.w - min),
        clamp(below ? y + h + 19 : y - 19, 35, this.h - 18),
        color,
        ink
      )
    }
    for (const id of e.links) {
      const target = this.transformed?.byId[id] ?? this.byId[id]
      if (target) {
        g.setLineDash([4, 3])
        line(g, this.screen(...center(e.rect)), this.screen(...center(target.rect)), color, 1.5)
        g.setLineDash([])
        this.outline(g, target, color, false)
      }
    }
    if (!this.wiring && (this.mode === 'wires' || this.mode === 'agent')) {
      for (const pin of e.pins || [])
        for (const id of pin.wires) {
          const t = this.transformed?.byId[id] ?? this.byId[id]
          if (t && this.visible(t)) wirePath(g, this, t.nodes, pin.power ? yellow : cyan, 2)
        }
    }
  }
  annotate(g) {
    const { order, byId } = this.transformed ?? this
    const roomMode = this.mode === 'rooms',
      agent = this.mode === 'agent'
    if (!agent && !roomMode && !this.annotateIds?.length) return
    let rows = order.filter(
      (e) =>
        this.visible(e) &&
        intersects(this.rect, e.rect) &&
        (this.annotateIds?.length
          ? this.annotateIds.includes(e.id)
          : this.selection.has(e.id) ||
            (roomMode
              ? e.kind === 'Hull'
              : e.kind === 'Item' &&
                !e.wire &&
                (this.zoom >= 0.6 ||
                  priority.test(e.identifier) ||
                  (this.zoom >= 0.37 && e.pins?.length && e.rect[2] >= 55))))
    )
    const score = (e) =>
      (this.selection.has(e.id) ? 1e8 : 0) + (priority.test(e.identifier) ? 1e7 : 0) + e.rect[2] * e.rect[3]
    rows.sort((a, b) => score(b) - score(a) || a.id - b.id)
    const { w, h } = this
    g.font = text
    for (const e of rows) {
      let anchor = center(e.rect)
      if (e.wire && e.nodes?.length) {
        let longest = -1
        anchor = e.nodes[0]
        for (let i = 1; i < e.nodes.length; i++) {
          const a = e.nodes[i - 1],
            b = e.nodes[i],
            length = Math.hypot(b[0] - a[0], b[1] - a[1])
          if (length > longest) {
            longest = length
            anchor = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
          }
        }
      }
      const [px, py] = this.screen(...anchor)
      const str = '#' + e.id + ' ' + e.name.slice(0, 14)
      const tw = Math.ceil(g.measureText(str).width) + 14,
        th = 21
      if (px < 0 || py < 0 || px > w || py > h) continue
      const dx = tw / 2 + 9
      const slots = [
        [0, 0],
        [0, -29],
        [0, 29],
        [dx, 0],
        [-dx, 0],
        [dx, -29],
        [-dx, -29],
        [dx, 29],
        [-dx, 29],
        [0, -58],
        [0, 58],
        [dx, -58],
        [-dx, -58],
        [dx, 58],
        [-dx, 58],
        [0, -87],
        [0, 87],
        [dx, -87],
        [-dx, 87],
        [0, -116],
        [0, 116],
      ]
      const candidates = slots.slice(roomMode ? 0 : 1)
      if (this.turretArc?.id === e.id) {
        const offset = (e.rect[3] * this.zoom) / 2 + 23
        const side = Math.sin((this.turretArc.center * Math.PI) / 180) < 0 ? 1 : -1
        candidates.unshift([0, side * offset], [dx, side * offset], [-dx, side * offset])
      }
      for (const [a, b] of candidates) {
        const x = Math.round(px + a - tw / 2),
          y = Math.round(py + b - th / 2)
        if (x < 24 || y < 24 || x + tw > w - 5 || y + th > h - 5) continue
        if (this.turretArc) {
          const [tx, ty] = this.turretArc.origin
          if (tx >= x - 14 && tx <= x + tw + 14 && ty >= y - 14 && ty <= y + th + 14) continue
        }
        if (
          this.controlHandles.some(
            ({ pt: [hx, hy] }) => hx >= x - 13 && hx <= x + tw + 13 && hy >= y - 13 && hy <= y + th + 13
          )
        )
          continue
        if (
          this.labels.some(
            (l) => x + tw + 4 > l.x && x - 4 < l.x + l.w && y + th + 3 > l.y && y - 3 < l.y + l.h
          )
        )
          continue
        this.labels.push({
          id: e.id,
          name: e.name,
          identifier: e.identifier,
          rect: e.rect,
          world: anchor,
          x,
          y,
          w: tw,
          h: th,
          point: [Math.round(px), Math.round(py)],
        })
        break
      }
      if (
        !this.annotateIds?.length &&
        this.labels.length >= Math.min(80, Math.max(10, Math.floor((w * h) / 31000)))
      )
        break
    }
    for (const { id, x, y, w, h, point: p } of this.labels) {
      const c = this.selection.has(id) ? yellow : roomMode ? cyan : '#fff'
      const q = [clamp(p[0], x, x + w), clamp(p[1], y, y + h)]
      line(g, p, q, ink, 3)
      line(g, p, q, c, 1)
      point(g, ...p, 3, c)
    }
    for (const { id, x, y, w, h } of this.labels) {
      const c = this.selection.has(id) ? yellow : roomMode ? cyan : '#fff'
      const e = byId[id]
      box(g, [x, y, w, h], ink, 1.5, c)
      g.fillStyle = ink
      g.font = text
      g.textAlign = 'center'
      g.textBaseline = 'middle'
      g.fillText('#' + id + ' ' + e.name.slice(0, 14), x + w / 2, y + h / 2)
    }
  }
  drawCheck(g) {
    if (!this.checkFocus) return
    const { issue, alpha } = this.checkFocus
    const objects = (issue.rect ? [] : issue.ids)
      .map((id) => this.byId[id])
      .filter(Boolean)
      .map((e) => this.host(e))
    const tint = issue.severity === 'error' ? '#ff5651' : '#ffd246'
    g.save()
    g.globalAlpha = alpha
    g.lineJoin = 'round'
    const highlight = ([x, y, w, h]) => {
      const dx = Math.max(3, (16 - w) / 2),
        dy = Math.max(3, (16 - h) / 2)
      const r = [x - dx, y - dy, w + 2 * dx, h + 2 * dy]
      box(g, r, '#160a06', 5)
      box(g, r, tint, 3, tint + '33')
    }
    if (issue.rect) highlight(this.pixels(issue.rect))
    for (const rect of issue.rects || []) highlight(this.pixels(rect))
    for (const e of objects) {
      if (e.wire) {
        const nodes = e.nodes || []
        const ends = e.endpoints.map((t) => this.byId[t.id]).filter(Boolean)
        const path = nodes.some((p) => p[0] !== nodes[0][0] || p[1] !== nodes[0][1])
          ? nodes
          : ends.map((d) => center(d.rect))
        if (path.length > 1) {
          wirePath(g, this, path, ink, 8)
          wirePath(g, this, path, tint, 4)
        }
        for (const d of ends) highlight(this.pixels(d.rect))
        if (path.length) for (const p of [path[0], path.at(-1)]) point(g, ...this.screen(...p), 6, tint)
      } else highlight(this.pixels(e.rect))
    }
    if (issue.code === 'overlap' && objects.length === 2) {
      const [[x, y, w, h], [a, b, c, d]] = objects.map((e) => this.pixels(e.rect))
      const left = Math.max(x, a),
        top = Math.max(y, b)
      g.fillStyle = '#ff5146'
      g.fillRect(left - 2, top - 2, Math.min(x + w, a + c) - left + 4, Math.min(y + h, b + d) - top + 4)
    }
    g.restore()
  }
  shade(g) {
    if (!this.wiring && ['wires', 'rooms', 'paths'].includes(this.mode)) {
      g.fillStyle = '#03090f69'
      g.fillRect(0, 0, this.w, this.h)
    }
    this.analysis?.background?.(g, this)
  }
  draw(lightBudget = Infinity) {
    if (!this.scene || !this.w || !this.h) return
    const g = this.ctx
    if (this.dirty) {
      this.panLayer = null
      this.ships = this.compose()
    }
    if (this.navigating) {
      this.artwork(g)
    } else {
      if (this.dirty || this.refine) {
        this.cacheArtwork()
        this.batch?.prepare(this)
      } else if (this.scrolling) {
        const base = this.base.getContext('2d')
        base.save()
        base.resetTransform()
        base.beginPath()
        for (const rect of this.scrolling.regions) base.rect(...rect)
        base.clip()
        this.artwork(base, this.scrolling.ships)
        base.restore()
      }
      this.refine = false
      g.setTransform(1, 0, 0, 1, 0, 0)
      g.clearRect(0, 0, this.canvas.width, this.canvas.height)
      g.drawImage(this.base, 0, 0)
    }
    g.setTransform(this.ratio, 0, 0, this.ratio, 0, 0)
    const map = this.lighting ? (this.lightMap ??= new LightMap()) : null
    if (map) {
      try {
        if (!this.ships[0].lights) this.ships = this.compose()
        map.prepare(this, lightBudget)
        if (map.animated || this.transparent) this.shade(g)
        if (!map.pending) map.apply(this, g)
      } catch (error) {
        if (!this.onLightError) throw error
        this.onLightError(error)
        return
      }
    }
    if (!map || (!map.animated && !this.transparent)) this.shade(g)
    this.labels = []
    this.turretArc = null
    this.controlHandles = []
    if (this.layout) {
      this.layout(g, this)
      this.guide(g, this)
      return this.drawRulers(g)
    }
    if (this.mode === 'clean' && !this.marquee) return this.drawCheck(g)
    if (this.draftScene) {
      this.draftGuide(g, this)
      return this.drawRulers(g)
    }
    if (this.analysis?.wires) {
      this.analysis.draw(g, this, this.animationTime)
      this.guide?.(g, this)
      return this.drawRulers(g)
    }
    this.overlays(g)
    this.analysis?.draw(g, this)
    if (this.marquee) {
      this.guide(g, this)
      return this.drawRulers(g)
    }
    if (
      this.selection.size === 1 &&
      this.allowGuides !== false &&
      !this.wiring &&
      !this.transform &&
      !this.draftGuide
    ) {
      const id = this.selection.values().next().value
      const e = this.preview?.id === id ? this.preview : this.byId[id]
      if (
        e &&
        this.selectable(e) &&
        (['design', 'agent'].includes(this.mode) || (this.mode === 'paths' && e.kind === 'WayPoint'))
      ) {
        if (e.kind === 'Item') this.turretArc = arcFor(this, e)
        this.controlHandles = [...arcHandles(this.turretArc), ...rangeGuide(this, e, g)]
      }
    }
    if (this.hover && !this.selection.has(this.hover)) this.highlight(g, this.byId[this.hover], false)
    for (const id of this.selection)
      this.highlight(g, this.preview?.id === id ? this.preview : (this.transformed?.byId[id] ?? this.byId[id]))
    if (this.transform && this.allowGuides && !this.wiring) {
      const handle = transformHandle(this, g)
      if (handle) this.controlHandles.push(handle)
    }
    if (!this.analysis) this.annotate(g)
    if (this.turretArc) drawArc(g, this, this.turretArc)
    if (this.guide) this.guide(g, this)
    this.draftGuide?.(g, this)
    this.drawCheck(g)
    this.drawRulers(g)
  }
  async finish() {
    this.navigating = false
    this.draw()
    await this.art.ready()
    this.dirty = true
    this.draw()
    if (this.art.pending.size) {
      await this.art.ready()
      this.dirty = true
      this.draw()
    }
  }
}

export async function snapshot(scene, catalog, options, art) {
  if (scene.custom && Object.keys(scene.custom).length) {
    catalog = { ...catalog, prefabs: { ...catalog.prefabs, ...scene.custom } }
  }
  if (options.mode === 'palette') return palette(scene, catalog, options.keys, art)
  if (scene.hasDocument === false) throw Error('当前没有打开的蓝图，请先新建或打开蓝图。')
  const view = new View(document.createElement('canvas'), art)
  view.resize(clamp(+options.width || 1600, 128, 6000), clamp(+options.height || 900, 128, 4000))
  view.bind(scene, catalog)
  const layoutOnly = !scene.counts.Item && !scene.counts.Structure && !!scene.counts.Hull
  const ids = options.ids?.map((id) => scene.result?.aliases?.[id] ?? Number(id))
  for (const id of ids || []) if (!view.byId[id]) throw Error('找不到目标 #' + id)
  const trial = options.hypothetical
  if (trial != null && (options.mode !== 'coverage' || typeof trial !== 'object' || Array.isArray(trial)))
    throw Error('请在射界分析中按炮座编号指定武器')
  const swaps =
    trial &&
    Object.fromEntries(Object.entries(trial).map(([id, key]) => [scene.result?.aliases?.[id] ?? id, key]))
  view.analysis = analysisFor(view, options.mode, ids, scene.trace, swaps)
  const report = view.analysis ? { [options.mode]: view.analysis.report } : {}
  if (view.analysis && options.image === false)
    return { ...report, revision: scene.revision, renderedMode: options.mode }
  view.mode = view.analysis
    ? view.analysis.wires
      ? 'wires'
      : 'design'
    : layoutOnly && (!options.mode || options.mode === 'agent')
      ? 'rooms'
      : options.mode || 'agent'
  if (!modes[view.mode]) throw Error('视图名称无效')
  view.grid = options.grid !== false
  view.rulers = options.rulers !== false
  view.transparent = !!options.transparent
  view.lighting = options.lighting === true
  view.lightTime = options.lightTime ?? 0
  if (!Number.isFinite(view.lightTime) || view.lightTime < 0) throw Error('灯光时间应为非负秒数')
  const generation = !view.analysis && scene.result?.generation
  if (generation && view.mode !== 'clean') {
    const autoLabels = !options.annotate?.length && !options.ids?.length
    view.guide = layoutOverlay(scene, autoLabels)
    if (autoLabels) {
      const context = layoutContext(scene)
      view.layout = (g, v) => context(g, v, generation.target)
    }
  }
  const affected = scene.result && !generation ? [...scene.result.created, ...scene.result.changed] : []
  view.selection = new Set(
    view.analysis ? [] : ids || (view.mode === 'agent' && affected.length <= 8 ? affected : [])
  )
  for (const id of view.selection) if (!view.byId[id]) throw Error('找不到目标 #' + id)
  const targets = view.analysis
    ? null
    : (options.annotate ?? (['wires', 'paths', 'agent'].includes(view.mode) ? ids : null))
  if (targets?.length) {
    view.annotateIds = [
      ...new Set(
        targets.map((id) => {
          const e = view.byId[id]
          if (!e) throw Error('找不到标注目标 #' + id)
          return view.host(e).id
        })
      ),
    ]
  }
  if (
    options.rect &&
    (!Array.isArray(options.rect) ||
      options.rect.length !== 4 ||
      !options.rect.every(Number.isFinite) ||
      Math.min(...options.rect.slice(2)) <= 0)
  )
    throw Error('rect 应为 [左,上,宽,高]，宽高须为正数')
  if (options.rect) view.fit(options.rect, 0, 16)
  else if (view.analysis) view.fit(view.analysis.bounds, view.analysis.wires ? 0.115 : 0.035, 5)
  else if (view.selection.size) view.focus([...view.selection])
  else if (generation) {
    const waypoints = scene.entities.filter((e) => e.kind === 'WayPoint').map((e) => e.rect)
    const region = generation.rect
      ? bounds([generation.rect, ...generation.rooms.map((room) => room.rect), ...generation.excludedHulls])
      : bounds([scene.bounds, ...waypoints])
    view.fit(region, options.pad ?? 0.055, 8)
  } else view.fit(scene.bounds, options.pad ?? 0.055, 8)
  await view.finish()
  const { w, h, rect, zoom, labels } = view
  if (scene.result && view.mode === 'agent') {
    const changes = scene.result.changes || []
    const first = !generation && changes[0]
    const info = first
      ? (first.id ? '#' + first.id + '  ' : '') +
        first.path +
        '   ' +
        String(first.before ?? '—') +
        '  →  ' +
        String(first.after ?? '—')
      : '新增 ' +
        scene.result.created.length +
        '   修改 ' +
        scene.result.changed.length +
        '   删除 ' +
        scene.result.deleted.length
    const g = view.ctx
    const note = generation
      ? `预演   舱室 +${generation.hulls}   间隙 +${generation.gaps}   路径点 +${generation.waypoints}`
      : '预演   ' + info.slice(0, 90) + (changes.length > 1 ? '    +' + (changes.length - 1) + ' 项' : '')
    g.font = 'bold 15px "Microsoft YaHei UI",sans-serif'
    g.fillStyle = yellow
    g.fillRect(24, h - 40, Math.min(w - 32, g.measureText(note).width + 28), 32)
    g.fillStyle = ink
    g.textAlign = 'left'
    g.textBaseline = 'middle'
    g.fillText(note, 36, h - 24, Math.max(1, w - 56))
  }
  return {
    width: w,
    height: h,
    rect,
    zoom,
    renderedMode: view.analysis?.mode || view.mode,
    ...report,
    ...(view.turretArc ? { turretArc: arcInfo(view.turretArc) } : {}),
    ...(view.controlHandles.length
      ? { controls: view.controlHandles.map(({ key, title, pt }) => ({ key, title, point: pt })) }
      : {}),
    lighting: view.lighting,
    ...(view.lighting ? { lightTime: view.lightTime } : {}),
    ...(layoutOnly ? { note: '此蓝图仅包含舱室等空间定义。使用 rooms 查看范围和开口。' } : {}),
    labels,
    ...(targets?.length
      ? {
          unlabeled: targets
            .filter((id) => !labels.some((l) => l.id === id))
            .map((id) => {
              const owner = view.host(view.byId[id])
              return {
                id,
                reason:
                  owner.id !== id
                    ? 'contained'
                    : !view.visible(owner)
                      ? 'hidden'
                      : !intersects(rect, owner.rect)
                        ? 'outside'
                        : 'no-space',
                owner: owner.id,
              }
            }),
        }
      : {}),
    failed: [...view.art.failed],
    revision: scene.revision,
    png: view.canvas.toDataURL('image/png').split(',')[1],
  }
}

async function palette(scene, catalog, keys, art) {
  if (!Array.isArray(keys) || keys.length < 1 || keys.length > 24) throw Error('请传入 1 到 24 个部件 key')
  const cols = Math.min(4, keys.length),
    cw = 330,
    ch = 244
  const canvas = document.createElement('canvas'),
    g = canvas.getContext('2d')
  canvas.width = cols * cw
  canvas.height = ch * Math.ceil(keys.length / cols)
  const labels = keys.map((key, i) => {
    const p = catalog.prefabs[key]
    if (!p?.key) throw Error('部件不存在 · ' + key)
    const x = (i % cols) * cw,
      y = Math.floor(i / cols) * ch
    return {
      key,
      name: p.name,
      package: p.package,
      size: [p.width, p.height],
      x,
      y,
      w: cw,
      h: ch,
      point: [x + cw / 2, y + 90],
    }
  })
  function paint() {
    g.fillStyle = '#fff'
    g.fillRect(0, 0, canvas.width, canvas.height)
    g.textBaseline = 'middle'
    g.textAlign = 'left'
    g.imageSmoothingQuality = 'high'
    labels.forEach(({ key, name, x, y, point: [cx, cy] }, i) => {
      const p = catalog.prefabs[key]
      const e = {
        kind: p.kind,
        id: i + 1,
        identifier: p.identifier,
        key,
        rect: [0, 0, p.width, p.height],
        attrs: {},
        components: [],
      }
      const [left, top, w, h] = art.bounds(e, p)
      g.fillStyle = '#11232b'
      g.fillRect(x, y, cw, ch - 66)
      g.save()
      const ratio = Math.min((cw - 48) / Math.max(1, w), 124 / Math.max(1, h), 6)
      g.translate(cx, cy)
      g.scale(ratio, ratio)
      g.translate(-left - w / 2, top - h / 2)
      art.draw(g, e, p)
      g.restore()
      g.fillStyle = '#ffcc00'
      g.fillRect(x + 12, y + 12, 28, 20)
      g.fillStyle = '#000'
      g.font = 'bold 13px Consolas,monospace'
      g.fillText(String(i + 1).padStart(2, '0'), x + 19, y + 22)
      g.textAlign = 'right'
      g.fillStyle = '#fff'
      g.font = '13px Consolas,monospace'
      g.fillText(p.width + ' × ' + p.height + ' px', x + cw - 14, y + ch - 82)
      g.fillStyle = '#000'
      g.textAlign = 'left'
      g.font = 'bold 17px Microsoft YaHei UI, sans-serif'
      g.fillText(name, x + 14, y + ch - 44, cw - 28)
      g.font = '14px Consolas,monospace'
      g.fillText(key, x + 14, y + ch - 19, cw - 28)
      box(g, [x + 1, y + 1, cw - 2, ch - 2], '#000', 2)
    })
  }
  art.beginFrame()
  paint()
  await art.ready()
  paint()
  return {
    width: canvas.width,
    height: canvas.height,
    rect: [0, 0, canvas.width, canvas.height],
    zoom: 1,
    labels,
    revision: scene.revision,
    failed: [...art.failed],
    png: canvas.toDataURL().split(',')[1],
  }
}
