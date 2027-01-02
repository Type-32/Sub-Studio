import { drawRouting, wireGuides } from './routing.js'
import { wireOriginPoint } from './wiring.js'
import { wirePointAt } from './wire-grid.js'
import { unpack } from './inventory.js'
import { dropFile } from './import-files.js'
import { $, toast } from './ui.js'
import { between, bounds, center, inside, intersects } from './view.js'
import { clamp, rotate } from './math.js'
import { line, scaleOf, storedRect } from './art.js'
import { installNavigation } from './navigation.js'
import { closeDevice, deviceTarget, openDevice, canOpenDevice, openDevicePair } from './devices.js'
import { objectMenu, panelMenus, wirePoint } from './context.js'
import { adjustArc, angleAt } from './turret.js'
import { syncArcControls, syncRangeControls, syncRotation } from './panels.js'
import { adjustRange } from './ranges.js'
import { adjustSelection, moveTargets, previewSelection } from './transform.js'
import { createSnapper, drawSnapGuides, installSnapping, selectionGuides } from './snapping.js'

export const tools = {
  select: ['mouse-pointer-2', '选择与移动'],
  hand: ['hand', '平移'],
  Hull: ['square-dashed', '绘制舱室'],
  Gap: ['square-split-horizontal', '绘制间隙'],
  WayPoint: ['waypoints', '放置路径点', 'N'],
  wire: ['cable', '接线', 'C'],
  link: ['link-2', '关联对象'],
  ruler: ['ruler', '测量距离'],
}
const color = '#ffcc00'
function round(view, value, free = false) {
  const step = free ? 1 : view.step
  return Math.round(value / step) * step
}
function inBox(view, e, rect, partial) {
  if (!e.wire && (e.kind === 'Item' || e.kind === 'Structure'))
    return view.art.inBox(e, view.prefabs[e.key], rect, partial, view.mode === 'clean')
  if (!intersects(rect, e.rect)) return false
  if (!e.wire) {
    const [x, y, w, h] = e.rect
    return partial || (inside(rect, x, y) && inside(rect, x + w, y - h))
  }
  if (!e.nodes?.length) return false
  if (!partial) return e.nodes.every((p) => inside(rect, ...p))
  const [x, y, w, h] = rect
  return e.nodes.some(([a, b], i) => {
    if (inside(rect, a, b)) return true
    if (!i || !intersects(rect, between(e.nodes[i - 1], [a, b]))) return false
    const [c, d] = e.nodes[i - 1]
    const side = (u, v) => (u - a) * (d - b) - (v - b) * (c - a)
    const corners = [side(x, y), side(x + w, y), side(x, y - h), side(x + w, y - h)]
    return Math.min(...corners) <= 0 && Math.max(...corners) >= 0
  })
}
function frame(g, r, fill = false) {
  if (fill) {
    g.fillStyle = '#ffcc0025'
    g.fillRect(...r)
  }
  g.strokeStyle = color
  g.lineWidth = 1.5
  g.strokeRect(...r)
}
function badge(g, x, y, str) {
  g.font = 'bold 12px Consolas, "Microsoft YaHei UI", monospace'
  const w = g.measureText(str).width + 16
  g.fillStyle = color
  g.fillRect(x - w / 2, y - 12, w, 24)
  g.fillStyle = '#000'
  g.textAlign = 'center'
  g.textBaseline = 'middle'
  g.fillText(str, x, y)
}
export function gestures(app) {
  const view = app.view,
    board = view.canvas
  let drag = null,
    space = false,
    pointer = null,
    measure = null
  let cycle = null
  let cursor = null
  let rightPress = null
  let placementCache
  const snapOptions = installSnapping(app)
  const pos = (ev) => {
    const r = board.getBoundingClientRect()
    return [ev.clientX - r.left, ev.clientY - r.top]
  }
  const snapGrid = (ev) => app.snap && app.snapSettings.grid && !ev.altKey
  const snap = (p, ev) => p.map((n) => round(view, n, !snapGrid(ev)))
  const pworld = (ev) => view.world(...pos(ev))
  const guidesEnabled = () =>
    !app.layout && !app.draft && !app.connecting && ['design', 'agent', 'wires'].includes(view.mode)
  const movable = (e) => !e.wire && !e.parent && (e.kind === 'Item' || e.kind === 'Structure')
  function placement(key, ev, item = null) {
    const p = app.catalog.prefabs[key]
    const w = item?.rect[2] ?? p.width
    const h = item?.rect[3] ?? p.height
    const point = pworld(ev)
    const origin = ([x, y]) => [x - w / 2, y + h / 2]
    const grid = origin(snap(point, ev)).map(Math.round)
    if (!guidesEnabled()) return { rect: [...grid, w, h], guides: [] }
    if (placementCache?.p !== p || placementCache.item !== item || placementCache.scene !== view.scene) {
      const e = { id: 0, kind: p.kind, attrs: {}, key, ...item, rect: [0, 0, w, h] }
      placementCache = { p, item, scene: view.scene, solve: createSnapper(view, [e]) }
    }
    const { delta, guides } = placementCache.solve(
      origin(point),
      grid,
      app.snapSettings,
      app.snap && !ev.altKey
    )
    return { rect: [...delta, w, h], guides }
  }
  function copyAt(x, y, ev) {
    const copy = app.recentCopy
    if (!copy) return
    if (copy.selection !== view.selection || performance.now() >= copy.until) {
      app.recentCopy = null
      return
    }
    if (app.toolName !== 'select' || view.mode === 'clean' || ev.ctrlKey || ev.shiftKey) return
    const point = view.world(x, y)
    const rects = []
    let first
    for (const id of copy.selection) {
      const e = view.byId[id]
      if (!e || e.wire || !view.selectable(e)) continue
      if (inside(e.rect, ...point)) return e
      first ??= e
      rects.push(e.rect)
    }
    if (rects.length > 1 && inside(bounds(rects), ...point)) return first
  }
  const controlAt = (x, y) =>
    app.toolName === 'select' && view.controlHandles?.find(({ pt }) => Math.hypot(pt[0] - x, pt[1] - y) <= 12)
  const corner = (x, y) => {
    if (view.selection.size !== 1 || app.toolName !== 'select' || view.wiring) return null
    const e = view.byId[app.getIds()[0]]
    if (!e || view.mode === 'clean' || !view.selectable(e)) return null
    const [, , w, h] = view.pixels(e.rect)
    return view
      .handles(e)
      .find(({ pt }) => Math.hypot(pt[0] - x, pt[1] - y) < clamp(Math.min(w, h) * 0.32, 3.5, 8))
  }
  function ghostRect(start, current, key) {
    const p = app.catalog.prefabs[key]
    const [x, y, w, h] = between(start, current)
    const rx = p?.resizeX && w > 3,
      ry = p?.resizeY && h > 3
    if (!p) return [x, y, w || 16, h || 16]
    return [
      rx ? x : Math.round(start[0] - p.width / 2),
      ry ? y : Math.round(start[1] + p.height / 2),
      rx ? w : p.width,
      ry ? h : p.height,
    ]
  }
  function sizeRect(d, ev) {
    const e = view.byId[d.id],
      p = app.catalog.prefabs[e.key]
    let [x, y, w, h] = e.rect
    const [i, j] = d.dir
    const [px, py] = pworld(ev)
    const [dx, dy] = rotate(px - d.world0[0], py - d.world0[1], d.frame.angle)
    if (d.scale) {
      const u = (i ? 1 : -1) * d.frame.width
      const v = (j ? -1 : 1) * d.frame.height
      const ratio = 1 + (dx * u + dy * v) / (u * u + v * v)
      const initial = scaleOf(e, p)
      const scale = +clamp(
        initial * ratio,
        e.kind === 'Structure' ? 0.1 : (p.minScale ?? 0.01),
        p.maxScale ?? 10
      ).toFixed(3)
      const raw = storedRect(e)
      const sw = Math.max(
        1,
        p.resizeX ? Math.round((w * scale) / initial) : Math.trunc(((raw[2] || p.width) * scale) / p.scale)
      )
      const sh = Math.max(
        1,
        p.resizeY ? Math.round((h * scale) / initial) : Math.trunc(((raw[3] || p.height) * scale) / p.scale)
      )
      d.nextScale = scale
      return [i ? x : x + w - sw, j ? y : y - h + sh, sw, sh]
    }
    const [a, b] = snap([x + i * w + dx, y - j * h + dy], ev)
    if (i !== 0.5 && (!p || p.resizeX)) {
      if (i) w = Math.max(1, a - x)
      else {
        const end = x + w
        x = Math.min(end - 1, a)
        w = end - x
      }
    }
    if (j !== 0.5 && (!p || p.resizeY)) {
      if (j) h = Math.max(1, y - b)
      else {
        const end = y - h
        y = Math.max(end + 1, b)
        h = y - end
      }
    }
    return [x, y, w, h]
  }
  function resizeAnchor(frame, [i, j]) {
    const [dx, dy] = rotate((0.5 - i) * frame.width, (0.5 - j) * frame.height, frame.angle)
    return [frame.cx + dx, frame.cy + dy]
  }
  async function insert(key, r, keep = false) {
    const p = app.catalog.prefabs[key]
    const op = p
      ? { op: 'add', kind: p.kind, identifier: p.identifier, rect: r }
      : key === 'WayPoint'
        ? { op: 'add', kind: key, x: r[0] - 8, y: r[1] + 8 }
        : { op: 'add', kind: key, rect: r }
    await app.edit([op], '放置' + (p?.name || tools[key][1]), { selectCreated: true })
    if (!keep) app.tool('select')
    else if (p) app.place(key)
    else app.tool(key)
  }
  const boxCount = $('#box-count')
  function boxModifiers(ev) {
    drag.crossing = app.crossing || ev.altKey
    drag.keep = ev.shiftKey
  }
  function boxSelection(d) {
    const ids = d.ids
    ids.clear()
    if (d.keep) for (const id of view.selection) ids.add(id)
    for (const e of view.order) {
      if (d.devices && !e.pins?.length) continue
      if (view.selectable(e) && inBox(view, e, d.rect, d.crossing)) ids.add(e.id)
    }
    return ids
  }
  function drawBox(g, d, [x, y, w, h]) {
    const ids = boxSelection(d)
    g.save()
    g.strokeStyle = '#7af2ff'
    g.lineWidth = 2
    for (const id of ids) {
      const e = view.byId[id]
      if (e.wire || (e.kind !== 'Item' && e.kind !== 'Structure')) {
        g.save()
        view.highlight(g, e, false)
        g.restore()
        continue
      }
      for (const part of view.art.selectionParts(e, view.prefabs[e.key], view.mode === 'clean')) {
        g.save()
        g.translate(...view.screen(part.cx, -part.cy))
        g.rotate(part.angle)
        const pw = part.width * view.zoom
        const ph = part.height * view.zoom
        g.strokeRect(-pw / 2, -ph / 2, pw, ph)
        g.restore()
      }
    }
    g.restore()
    const size = `${Math.round(d.rect[2])} × ${Math.round(d.rect[3])}`
    const label = `${d.crossing ? '交叉' : '包含'} · ${ids.size} 个 · ${size}`
    if (boxCount.value !== label) boxCount.value = label
    boxCount.style.left = clamp(x + w / 2, 120, view.w - 120) + 'px'
    boxCount.style.top = clamp(y + h + 19, 36, view.h - 22) + 'px'
    boxCount.hidden = false
  }
  function drawGuide(g) {
    let guides = drag?.guides
    if (drag?.rect) {
      const r = view.pixels(drag.rect)
      if (drag.type === 'place' && app.prefab) ghost(g, drag.rect)
      if (drag.type !== 'resize') frame(g, r, true)
      if (drag.type === 'box') return drawBox(g, drag, r)
      badge(
        g,
        clamp(r[0] + r[2] / 2, 92, view.w - 92),
        clamp(r[1] + r[3] + 19, 36, view.h - 22),
        (drag.nextScale ? '缩放 ' + drag.nextScale + '   ·  ' : '') + drag.rect[2] + ' × ' + drag.rect[3]
      )
    } else if (drag?.type === 'move' && drag.delta) {
      const [dx, dy] = drag.delta
      let top = pointer[1] - 32
      for (const target of drag.targets) {
        const [x, y, w, h] = target.rect
        const rect = [x + dx, y + dy, w, h]
        const pixels = view.pixels(rect)
        if (guidesEnabled() && !view.preview && movable(target) && drag.targets.length <= 48)
          ghost(g, rect, target.key, target)
        if (target.id === drag.item) top = Math.min(top, pixels[1] - 18)
        if (!view.preview && movable(target)) view.outline(g, target, color, true, dx, dy)
        else if (!view.preview) frame(g, pixels, true)
        if (view.mode === 'rooms' && target.gapId != null) {
          const [gx, gy, gw, gh] = view.byId[target.gapId].rect
          frame(g, view.pixels([gx + dx, gy + dy, gw, gh]), true)
        }
      }
      badge(g, clamp(pointer[0], 80, view.w - 80), Math.max(36, top), 'Δ ' + dx + ' , ' + dy)
    } else if (!drag && pointer && (app.prefab || app.dragItem)) {
      const key = app.dragItem?.key || app.prefab
      if (app.catalog.prefabs[key] && pointer.drop) {
        const r = pointer.drop.rect
        ghost(g, r, key, view.byId[app.dragItem?.id])
        frame(g, view.pixels(r))
        guides = pointer.drop.guides
      }
    } else if (
      !drag &&
      app.toolName === 'select' &&
      app.snapSettings.distances &&
      guidesEnabled() &&
      !view.transform &&
      !view.analysis &&
      view.selection.size > 1 &&
      view.selection.size <= 12
    ) {
      const selected = moveTargets(view, app.getIds()).filter((e) => movable(e) && view.selectable(e))
      guides = selectionGuides(view, selected)
    }
    if (guides?.length) drawSnapGuides(g, view, guides)
    if (drag?.type === 'node') {
      wireGuides(g, view, pointer)
      const nodes = view.byId[drag.id].nodes.map((p, i) => (i === drag.index ? drag.world : p))
      for (let i = 1; i < nodes.length; i++) line(g, view.screen(...nodes[i - 1]), view.screen(...nodes[i]), color, 2)
    }
    if (measure && app.toolName === 'ruler') {
      const [p, q] = measure,
        [a, b] = [view.screen(...p), view.screen(...q)]
      line(g, a, b, color, 2)
      const dx = q[0] - p[0],
        dy = q[1] - p[1]
      badge(
        g,
        (a[0] + b[0]) / 2,
        (a[1] + b[1]) / 2 - 15,
        Math.hypot(dx, dy).toFixed(1) + ' px   ΔX ' + dx + '   ΔY ' + dy
      )
    }
    drawRouting(g, app, pointer)
    if (app.toolName === 'link' && pointer && view.selection.size === 1) {
      g.setLineDash([6, 5])
      line(g, view.screen(...center(view.byId[app.getIds()[0]].rect)), pointer, color, 2)
      g.setLineDash([])
    }
  }
  function ghost(g, rect, key = app.prefab, item) {
    const p = app.catalog.prefabs[key]
    const e = item
      ? { ...item, rect }
      : {
          id: 0,
          rect,
          attrs: { Scale: String(p.scale) },
          depth: p.depth,
          kind: p.kind,
          components: [],
          identifier: p.identifier,
          key: p.key,
        }
    g.save()
    g.globalAlpha = 0.75
    g.translate(...view.screen(0, 0))
    g.scale(view.zoom, view.zoom)
    view.art.draw(g, e, p)
    g.restore()
  }
  function updatePointer(ev) {
    cursor = { clientX: ev.clientX, clientY: ev.clientY, altKey: ev.altKey, shiftKey: ev.shiftKey, ctrlKey: ev.ctrlKey }
    pointer = pos(ev)
    const raw = pworld(ev)
    const start = app.connecting
    if (start || drag?.type === 'node') {
      const wire = start ? null : view.byId[drag.id]
      const { point, guides } = wirePointAt(view, raw, {
        previous: start ? start.nodes.at(-1) ?? wireOriginPoint(view, start) : wire?.nodes[drag.index - 1],
        next: wire?.nodes[drag.index + 1],
        ignore: start?.wireId ?? wire?.id,
        settings: app.snapSettings,
        active: app.snap && !ev.altKey,
        straight: !!start && ev.shiftKey && !ev.altKey,
      })
      pointer.world = point
      pointer.guides = guides
    } else pointer.world = snap(raw, ev)
    pointer.snapped = snapGrid(ev)
    pointer.bend = ev.shiftKey || (start && ev.ctrlKey)
    const key = app.dragItem?.key || app.prefab
    if (key && app.catalog.prefabs[key] && (!drag || drag.type === 'place')) {
      pointer.drop = placement(key, ev, view.byId[app.dragItem?.id])
    }
    const [x, y] = start || drag?.type === 'node'
      ? pointer.world.map((v) => +v.toFixed(2))
      : raw.map(Math.round)
    $('#pointer').textContent = 'X ' + x + '   Y ' + y
  }
  function reset() {
    rightPress = null
    view.marquee = null
    boxCount.hidden = true
    if (drag?.handle?.arc) syncArcControls(view.byId[drag.id]?.turret?.limits)
    if (drag?.handle?.key.startsWith('range:') && drag.change)
      syncRangeControls(drag.change.operations[0], true)
    if (view.transformDrag) syncRotation()
    view.transformDrag = null
    if (view.transformed && !app.draft) {
      view.transformed = null
      view.dirty = true
    }
    view.activeHandle = null
    board.removeAttribute('title')
    if (view.preview) {
      view.preview = null
      view.dirty = true
    }
    drag = null
    placementCache = null
    view.hover = null
    app.layout?.hover(null)
    board.style.cursor =
      space || app.toolName === 'hand' || (app.layout && !app.layout.local)
        ? 'grab'
        : app.toolName === 'select'
          ? 'default'
          : 'crosshair'
    app.draw()
  }
  app.resetDrag = () => {
    pointer = null
    measure = null
    reset()
  }
  view.guide = drawGuide
  app.dragging = () => !!(drag || app.dragItem || app.movingDevice || view.transformDrag)
  panelMenus(app)
  board.addEventListener(
    'wheel',
    (ev) => {
      ev.preventDefault()
      if (drag?.type === 'control') return
      view.scale(Math.exp(-clamp(ev.deltaY, -250, 250) * 0.0019), ...pos(ev))
      pointerMove(ev)
      app.navigate()
    },
    { passive: false }
  )
  board.addEventListener('contextmenu', (ev) => {
    ev.preventDefault()
    const press = rightPress
    rightPress = null
    if ((app.busy && !app.copying) || !app.scene) return
    if (drag) return reset()
    if (app.draft) return app.cancel()
    if (app.connecting) return app.cancelWire()
    if (app.prefab || !['select', 'wire'].includes(app.toolName)) return app.tool('select')
    board.focus({ preventScroll: true })
    const samePixel =
      press &&
      press.pointerId === ev.pointerId &&
      Math.trunc(press.clientX) === ev.clientX &&
      Math.trunc(press.clientY) === ev.clientY
    const at = samePixel
      ? { clientX: press.clientX, clientY: press.clientY, altKey: ev.altKey, shiftKey: ev.shiftKey }
      : ev
    updatePointer(at)
    const hits = view.pick(...pointer)
    const target = hits.find((e) => view.selection.has(e.id)) || hits[0]
    objectMenu(app, ev, target, { hits, point: pworld(at), snapped: pointer.world })
  })
  board.addEventListener('pointerdown', (ev) =>
    app.run(async () => {
      rightPress = ev.button === 2 ? ev : null
      if (rightPress || app.busy) return
      board.focus({ preventScroll: true })
      updatePointer(ev)
      const [x, y] = pointer
      board.setPointerCapture(ev.pointerId)
      const d = { pos: [x, y], world0: pworld(ev), start: pointer.world, revision: app.scene.revision }
      if (ev.button === 1 || space || app.toolName === 'hand') {
        drag = { ...d, type: 'pan', cx: view.cx, cy: view.cy }
        board.style.cursor = 'grabbing'
        return
      }
      if (app.layout) {
        drag = { ...d, type: app.layout.local ? 'layout' : 'pan', layout: app.layout, cx: view.cx, cy: view.cy }
        board.style.cursor = app.layout.local ? 'crosshair' : 'grabbing'
        return
      }
      if (app.draft?.pick?.(d.world0)) return
      app.draft?.close()
      if (app.pickAnalysis?.(x, y, ev)) return
      const tool = app.toolName
      const handle = !ev.ctrlKey && controlAt(x, y)
      if (handle) {
        const h = { ...handle, pt: [x, y] }
        if (h.key === 'transform') {
          h.last = angleAt(h.origin, [x, y])
        } else if (h.arc) {
          h.last = angleAt(h.arc.origin, [x, y])
          h.angle = h.part === 'center' ? h.arc.center : h.part === 'min' ? h.arc.start : h.arc.end
        }
        drag = { ...d, type: 'control', handle: h, id: app.getIds()[0] }
        if (h.key === 'transform') view.transformDrag = drag
        view.activeHandle = h.key
        view.hover = null
        board.style.cursor = 'grabbing'
        app.draw()
        return
      }
      if (app.prefab || ['Hull', 'Gap', 'WayPoint'].includes(tool)) {
        drag = { ...d, type: 'place', key: app.prefab || tool, drop: pointer.drop }
        return
      }
      if (tool === 'ruler') {
        drag = { ...d, type: 'measure' }
        measure = [d.start, d.start]
        app.draw()
        return
      }
      const devices = tool === 'wire' && ev.ctrlKey && !app.connecting
      const box = (tool === 'select' && ev.ctrlKey) || devices
      const resize = !box && !ev.shiftKey && corner(x, y)
      if (resize) {
        drag = { ...d, ...resize, type: 'resize' }
        return
      }
      if (tool === 'select' && !box && !ev.shiftKey && view.mode === 'wires' && view.selection.size === 1) {
        const e = view.byId[app.getIds()[0]]
        const node =
          e?.wire && view.selectable(e)
            ? e.nodes?.findIndex((p) => {
                const [a, b] = view.screen(...p)
                return Math.hypot(x - a, y - b) < 7
              })
            : -1
        if (node >= 0) {
          drag = { ...d, type: 'node', index: node, id: e.id, world: d.start }
          return
        }
      }
      const copy = copyAt(x, y, ev)
      const hits = copy && !ev.altKey ? [] : view.pick(x, y, ev.altKey)
      let e = copy || hits[0]
      if (ev.altKey && hits.length) {
        const index = cycle && Math.hypot(cycle.x - x, cycle.y - y) < 5 ? (cycle.index + 1) % hits.length : 0
        if (copy) d.cycleId = hits[index].id
        else e = hits[index]
        cycle = { x, y, index }
      } else cycle = null
      if (tool === 'wire' && !devices) {
        const obj = deviceTarget(app, hits)
        if (obj && !pointer.bend) {
          openDevice(app, obj)
        } else if (app.connecting) {
          const previous = app.connecting.nodes.at(-1) || wireOriginPoint(view, app.connecting)
          if (d.start[0] !== previous[0] || d.start[1] !== previous[1]) app.connecting.nodes.push(d.start)
          app.draw()
        } else if (e?.wire) {
          app.tool('select')
          app.select([e.id])
        }
        return
      }
      if (tool === 'link') {
        if (!e) return
        const a = app.getIds()[0]
        if (!a) {
          app.select([e.id])
          app.hint('#' + e.id + '  ↔  …')
          return
        }
        if (a === e.id) return
        const linked = (a, b) => a.links.includes(b.id) || +a.attrs.gap === b.id || +a.attrs.ladders === b.id
        const remove = linked(view.byId[a], e) || linked(e, view.byId[a])
        await app.edit([{ op: 'link', from: a, to: e.id, remove }], remove ? '取消关联' : '关联对象')
        app.tool('select')
        if (!remove && [view.byId[a], view.byId[e.id]].every(canOpenDevice)) app.select([a, e.id])
        return
      }
      if (!e || box) {
        drag = { ...d, type: 'box', keep: ev.shiftKey, devices, ids: new Set() }
        if (!devices && box && view.mode === 'wires' && view.selection.size === 1) {
          const wire = hits.find((item) => item.wire && view.selection.has(item.id))
          const change = wirePoint(view, wire, d.world0)
          if (change && !change.remove) drag.insert = { op: 'route', id: wire.id, nodes: change.nodes }
        }
        view.hover = null
        return
      }
      const ids = new Set(view.selection)
      if (ev.shiftKey) {
        if (ids.has(e.id)) ids.delete(e.id)
        else ids.add(e.id)
        app.select([...ids])
        return
      }
      if (!ids.has(e.id)) app.select([e.id])
      drag = { ...d, type: 'move', item: e.id, targets: moveTargets(view, app.getIds()) }
      view.hover = null
    })
  )
  function pointerMove(ev) {
    if (!app.scene) return
    updatePointer(ev)
    const [x, y] = pointer
    if (drag) {
      if (drag.revision !== app.scene.revision) {
        reset()
        return
      }
      const dx = x - drag.pos[0],
        dy = y - drag.pos[1]
      if (!drag.moved && Math.hypot(dx, dy) < 3) return
      drag.moved = true
      switch (drag.type) {
        case 'control': {
          if (drag.handle.key === 'transform') {
            const op = adjustSelection(view, drag.handle, pointer, ev)
            const last = drag.change?.operations[0]
            if (op.rotation === last?.rotation && op.scale === last?.scale) return
            drag.change = { operations: [op], label: '变换选区' }
            drag.rotation = op.rotation
            drag.scale = op.scale
            if (op.rotation !== undefined && op.ids.length === 1) syncRotation(op.rotation)
            if (ev.type === 'pointerup') return
            drag.next = op
            const active = drag
            app.run(() => previewSelection(app, active))
            break
          }
          const e = view.byId[drag.id]
          const change = drag.handle.arc
            ? adjustArc(view, e, drag.handle, pointer, ev)
            : adjustRange(view, e, drag.handle, pworld(ev), ev)
          if (change) {
            drag.change = change
            view.preview = change.preview
            if (drag.handle.arc) syncArcControls(change.preview.turret.limits)
            else syncRangeControls(change.operations[0])
            return app.previewChange()
          }
          break
        }
        case 'pan':
          view.cx = drag.cx - dx / view.zoom
          view.cy = drag.cy + dy / view.zoom
          return app.navigate()
        case 'move': {
          board.style.cursor = 'move'
          const raw = pworld(ev).map((v, i) => v - drag.world0[i])
          drag.delta = snap(raw, ev)
          if (
            guidesEnabled() &&
            drag.targets.every((e) => e.wire || movable(e)) &&
            drag.targets.some(movable)
          ) {
            drag.solve ??= createSnapper(view, drag.targets.filter(movable))
            const solved = drag.solve(raw, drag.delta, app.snapSettings, app.snap && !ev.altKey)
            drag.delta = solved.delta
            drag.guides = solved.guides
          }
          if (drag.targets.length === 1) {
            const e = drag.targets[0]
            const p = view.prefabs[e.key]
            if (
              e.turret ||
              e.ranges ||
              (view.lighting && (p?.lights || p?.door || e.kind === 'Structure' || e.kind === 'Hull'))
            ) {
              const [x, y, w, h] = e.rect
              view.preview = { ...e, rect: [x + drag.delta[0], y + drag.delta[1], w, h] }
              return app.previewChange()
            }
          }
          break
        }
        case 'place': {
          const p = app.catalog.prefabs[drag.key]
          if (pointer.drop && !p.resizeX && !p.resizeY) {
            drag.rect = pointer.drop.rect
            drag.guides = pointer.drop.guides
          } else drag.rect = ghostRect(drag.start, pointer.world, drag.key)
          break
        }
        case 'layout':
          drag.rect = between(drag.world0, pworld(ev)).map(Math.round)
          break
        case 'box':
          drag.rect = between(drag.world0, pworld(ev))
          boxModifiers(ev)
          view.marquee = drag
          break
        case 'measure':
          measure = [drag.start, pointer.world]
          break
        case 'resize': {
          drag.rect = sizeRect(drag, ev)
          const e = view.byId[drag.id]
          view.preview = {
            ...e,
            rect: drag.rect,
            ...(e.turret && drag.scale ? { turret: { ...e.turret, scale: drag.nextScale } } : {}),
            attrs: { ...e.attrs, ...(drag.scale ? { Scale: drag.nextScale } : {}) },
          }
          const [ax, ay] = resizeAnchor(drag.frame, drag.dir)
          const [bx, by] = resizeAnchor(view.selectionFrame(view.preview), drag.dir)
          const shiftX = Math.round(ax - bx)
          const shiftY = Math.round(by - ay)
          if (shiftX || shiftY) {
            drag.rect[0] += shiftX
            drag.rect[1] += shiftY
            view.preview = { ...view.preview, rect: drag.rect }
          }
          return app.previewChange()
        }
        case 'node':
          drag.world = pointer.world
          break
      }
    } else if (!space && app.layout) {
      app.layout.hover(pworld(ev))
    } else if (!space && app.draft?.hover) {
      view.hover = null
      view.activeHandle = null
      board.removeAttribute('title')
      board.style.cursor = 'crosshair'
      app.draft.hover(pworld(ev))
    } else if (!space && !app.prefab && ['select', 'wire', 'link'].includes(app.toolName)) {
      const handle = controlAt(x, y)
      view.activeHandle = handle?.key
      if (handle) {
        board.title = handle.title
        board.style.cursor = handle.cursor
        view.hover = null
        app.draw()
        return
      }
      board.removeAttribute('title')
      const edge = corner(x, y)
      const copy = copyAt(x, y, ev)
      const hits = copy ? [copy] : view.pick(x, y, ev.altKey)
      const e =
        app.toolName === 'wire'
          ? deviceTarget(app, hits) || (!app.connecting && hits.find((el) => el.wire))
          : hits[0]
      view.hover = e?.id
      board.style.cursor = edge?.cursor || (copy ? 'move' : e ? 'pointer' : 'default')
    }
    app.draw()
  }
  board.addEventListener('pointermove', pointerMove)
  app.routePointer = (event) => {
    if (event) pointerMove(event)
    else {
      pointer = cursor = null
      view.hover = null
      app.draw()
    }
  }
  board.addEventListener('pointerup', (ev) =>
    app.run(async () => {
      if (ev.button === 2 || !drag) return
      pointerMove(ev)
      const d = drag
      if (d?.handle?.key === 'transform') {
        drag = view.transformDrag = null
        try {
          if (d.change && d.revision === app.scene.revision && (d.rotation % 360 || (d.scale ?? 1) !== 1))
            await app.edit(d.change.operations, d.change.label)
        } finally {
          syncRotation()
          reset()
        }
        return
      }
      reset()
      if (!d || app.scene.revision !== d.revision) return
      if (d.layout && d.layout === app.layout) {
        if (!d.moved) d.layout.toggle(d.world0)
        else if (d.rect && d.rect[2] && d.rect[3]) d.layout.range(d.rect)
        return
      }
      if (d.type === 'control') {
        if (d.moved && d.change) await app.edit(d.change.operations, d.change.label)
      } else if (d.type === 'move') {
        const [dx, dy] = d.delta || [0, 0]
        if (dx || dy) await app.edit([{ op: 'move', ids: app.getIds(), dx, dy }], '移动对象')
        else if (!d.moved && d.cycleId != null) app.select([d.cycleId])
        else if (!d.moved && view.selection.size > 1) app.select([d.item])
      } else if (d.type === 'place') {
        const r = d.rect || d.drop?.rect || ghostRect(d.start, d.start, d.key)
        if ((d.key === 'Hull' || d.key === 'Gap') && !d.moved) {
          toast('拖动绘制范围')
          return
        }
        await insert(d.key, r, ev.shiftKey)
      } else if (d.type === 'box' && d.insert && !d.moved) {
        await app.edit([d.insert], '添加折点')
      } else if (d.type === 'box') {
        if (d.rect) app.select([...boxSelection(d)])
        else if (!d.keep) app.select([])
      } else if (d.type === 'resize' && d.rect) {
        const e = view.byId[d.id],
          p = app.catalog.prefabs[e.key]
        const rect = d.rect,
          raw = storedRect(e)
        if (p && !p.resizeX) rect[2] = raw[2]
        if (p && !p.resizeY) rect[3] = raw[3]
        const attrs = d.scale ? { rect, Scale: d.nextScale } : { rect }
        await app.edit([{ op: 'set', id: d.id, attrs }], d.scale ? '等比例缩放' : '调整尺寸')
      } else if (d.type === 'node' && d.moved) {
        const nodes = view.byId[d.id].nodes.map((p, i) => (i === d.index ? d.world : p))
        await app.edit([{ op: 'route', id: d.id, nodes }], '移动线路节点')
      }
    })
  )
  board.addEventListener('pointercancel', reset)
  board.addEventListener('pointerleave', () => {
    cursor = null
    if (!drag) {
      pointer = null
      view.activeHandle = null
      view.hover = null
      app.layout?.hover(null)
      app.draft?.hover?.(null)
      placementCache = null
      app.draw()
    }
  })
  board.addEventListener('dblclick', (ev) => {
    if (controlAt(...pos(ev))) return
    if (view.selection.size === 1 && app.toolName === 'select') app.action('focus')
  })
  window.addEventListener('dragover', (ev) => {
    ev.preventDefault()
    if (ev.target === board && app.dragItem) {
      ev.dataTransfer.dropEffect = app.dragItem.id ? 'move' : 'copy'
      updatePointer(ev)
      app.draw()
    } else if (app.dragItem && pointer) {
      pointer = null
      app.draw()
    }
  })
  board.addEventListener('drop', (ev) =>
    app.run(async () => {
      if (ev.dataTransfer.files.length) return
      ev.preventDefault()
      const source = app.dragItem
      if (source && source.revision !== app.scene.revision) throw Error('蓝图已变更，请重新拖动部件')
      if (source?.id) {
        const e = view.byId[source.id]
        const point = app.catalog.prefabs[e.key] ? center(placement(e.key, ev, e).rect) : snap(pworld(ev), ev)
        return unpack(app, source, point)
      }
      const key = ev.dataTransfer.getData('application/x-substudio')
      if (key && app.catalog.prefabs[key]) await insert(key, placement(key, ev).rect, ev.shiftKey)
    })
  )
  window.addEventListener('drop', (ev) =>
    app.run(async () => {
      ev.preventDefault()
      const point = ev.target === board ? snap(pworld(ev), ev) : null
      const file = await dropFile(ev.dataTransfer)
      if (file) await app.importFile(file, point)
    })
  )
  const navigate = installNavigation(
    app,
    () => !drag && !app.dragItem && !app.movingDevice && !space && !app.busy,
    () => {
      if (cursor) pointerMove(cursor)
    }
  )
  window.addEventListener('keydown', (ev) =>
    app.run(async () => {
      if (!app.scene || ev.isComposing || document.querySelector('dialog[open]')) return
      if (
        $('#agent-activity').matches(':popover-open') ||
        snapOptions.matches(':popover-open') ||
        $('#update-panel').matches(':popover-open') ||
        $('#arrange-options')?.matches(':popover-open') ||
        (ev.target.id === 'snap-settings' && [' ', 'Enter'].includes(ev.key))
      )
        return
      if (drag?.type === 'box') {
        if (ev.key === 'Escape') {
          ev.preventDefault()
          reset()
        } else if (!ev.repeat && (ev.key === 'Alt' || ev.key === 'Shift')) {
          boxModifiers(ev)
          app.draw()
        }
        return
      }
      if (!ev.repeat && cursor && (app.connecting || drag?.type === 'node') && ['Alt', 'Shift', 'Control'].includes(ev.key))
        pointerMove({ ...cursor, altKey: ev.altKey, shiftKey: ev.shiftKey, ctrlKey: ev.ctrlKey })
      else if (ev.key === 'Alt' && !ev.repeat && cursor && (drag?.type === 'move' || app.prefab))
        pointerMove({ ...cursor, altKey: true })
      const menu = $('#popup')
      if (!menu.hidden) {
        if (ev.key === 'Escape') {
          ev.preventDefault()
          menu.hidden = true
          board.focus({ preventScroll: true })
          return
        }
        if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
          ev.preventDefault()
          const entries = [...menu.querySelectorAll('button')]
          const n = entries.indexOf(document.activeElement)
          const index = ev.key === 'ArrowDown' ? n + 1 : (n > 0 ? n : entries.length) - 1
          entries[index % entries.length].focus()
          return
        }
        if (menu.contains(ev.target) && ['Enter', ' ', 'Tab'].includes(ev.key)) return
        menu.hidden = true
      }
      const cmd = ev.ctrlKey || ev.metaKey
      const fileShortcut = cmd && !ev.altKey && ['s', 'w'].includes(ev.key.toLowerCase())
      if (app.layout && ev.key === 'Escape') {
        ev.preventDefault()
        if (!app.busy) app.tool('select')
        return
      }
      const instrumentShortcut =
        !ev.altKey &&
        ev.target.matches?.('input[type=range],input[type=checkbox]') &&
        (cmd ? ['z', 'y'] : ['e', 'escape']).includes(ev.key.toLowerCase())
      if (
        !fileShortcut &&
        !instrumentShortcut &&
        ev.target.closest?.('input,select,textarea,[contenteditable]')
      ) {
        if (ev.key === 'Escape' || (ev.key === 'Enter' && ev.target.matches('input') && !ev.target.form))
          ev.target.blur()
        return
      }
      const box = ev.target.closest?.('.box-editor') || document.querySelector('#device:not([hidden]) .box-editor')
      if (box?.shortcut?.(ev)) {
        ev.preventDefault()
        return
      }
      const key = navigate(ev)
      if (
        (app.draft || view.analysis?.wires) &&
        (key?.startsWith('arrow') ||
          key === 'delete' ||
          key === 'backspace' ||
          (cmd && ['x', 'v', 'd', 'z', 'y'].includes(key)))
      ) {
        ev.preventDefault()
        return
      }
      if (
        app.layout &&
        !(cmd ? ['o', 'n', 's', 'w'] : ['home', 'i', 'b', ' ', 'f1', '?', '？']).includes(key)
      ) {
        if (cmd && ['v', 'z', 'y', 'd', 'a', 'f'].includes(key)) ev.preventDefault()
        return
      }
      if (!app.scene.hasDocument && !(cmd ? ['o', 'n'] : ['f1', '?', '？']).includes(key)) {
        if (cmd && ['s', 'w'].includes(key)) ev.preventDefault()
        return
      }
      if (cmd && key === 'v') {
        ev.preventDefault()
        if (ev.repeat || drag || app.dragItem || app.movingDevice) return
        const point = cursor ? pworld(cursor) : [view.cx, view.cy]
        await app.paste(ev.shiftKey ? null : snap(point, ev))
        return
      }
      if (!key || ev.altKey) return
      if (!cmd && key === 'e') {
        ev.preventDefault()
        if (
          ev.repeat ||
          drag ||
          app.busy ||
          app.dragItem ||
          app.movingDevice ||
          !['select', 'wire', 'hand'].includes(app.toolName)
        )
          return
        const pair = app.getIds().map((id) => view.byId[id])
        if (pair.length === 2 && pair.every(canOpenDevice)) return openDevicePair(app, ...pair)
        const hits = cursor
          ? view.pick(...pos(cursor))
          : view.selection.size === 1
            ? [view.byId[app.getIds()[0]]]
            : []
        const target =
          deviceTarget(app, hits) ||
          (!app.device && pair.length === 1 && canOpenDevice(pair[0]) ? pair[0] : null)
        if (app.device && (!target || target.id === app.device.id)) closeDevice(app)
        else if (target) openDevice(app, target)
        return
      }
      if (key === ' ' && ev.target.closest?.('.navigation-footer, #layout-panel')) return
      if (key === ' ' && !ev.repeat) {
        ev.preventDefault()
        space = true
        board.style.cursor = 'grab'
        return
      }
      if (key === 'escape') {
        ev.preventDefault()
        if (drag) return reset()
        if (app.connecting?.rewire) return app.cancelWire()
        app.cancel()
        return
      }
      if (key === 'backspace' && app.connecting) {
        ev.preventDefault()
        app.connecting.nodes.pop()
        if (cursor) pointerMove(cursor)
        app.draw()
        return
      }
      const a = cmd
        ? {
            s: ev.shiftKey ? 'save-as' : 'save',
            z: ev.shiftKey ? 'redo' : 'undo',
            y: 'redo',
            d: 'duplicate',
            o: 'library',
            n: 'new',
            w: 'close-document',
            f: 'object-search',
            a: 'all',
            c: 'copy-selection',
          }[key]
        : {
            delete: 'delete',
            backspace: 'delete',
            b: 'snap',
            home: 'fit',
            f: 'focus',
            p: 'clean',
            i: 'lighting',
            t: ev.shiftKey ? 'transform-scale' : 'transform-rotation',
            f1: 'help',
            '?': 'help',
            '？': 'help',
            '/': 'search',
          }[key]
      if (key === 'tab' && !cmd && !ev.shiftKey && ev.target === board) {
        ev.preventDefault()
        if (!ev.repeat && !drag) app.action('panels')
        return
      }
      if (a) {
        ev.preventDefault()
        if (!ev.repeat) await app.action(a)
        if (a === 'snap' && cursor && (drag?.type === 'move' || drag?.type === 'node' || app.connecting || app.prefab))
          pointerMove(cursor)
        return
      }
      const tool = Object.keys(tools).find((k) => tools[k][2]?.toLowerCase() === key)
      if (!cmd && tool) {
        ev.preventDefault()
        if (!ev.repeat) app.tool(tool)
        return
      }
      if (key.startsWith('arrow') && view.selection.size) {
        ev.preventDefault()
        const dist = ev.shiftKey ? view.step : 1
        const [dx, dy] = {
          arrowleft: [-dist, 0],
          arrowright: [dist, 0],
          arrowup: [0, dist],
          arrowdown: [0, -dist],
        }[key]
        await app.edit([{ op: 'move', ids: app.getIds(), dx, dy }], '微调位置')
      }
    })
  )
  window.addEventListener('keyup', (ev) => {
    if (drag?.type === 'box' && (ev.key === 'Alt' || ev.key === 'Shift')) {
      boxModifiers(ev)
      app.draw()
    }
    if (cursor && (app.connecting || drag?.type === 'node') && ['Alt', 'Shift', 'Control'].includes(ev.key))
      pointerMove({ ...cursor, altKey: ev.altKey, shiftKey: ev.shiftKey, ctrlKey: ev.ctrlKey })
    else if (ev.key === 'Alt' && cursor && (drag?.type === 'move' || app.prefab))
      pointerMove({ ...cursor, altKey: false })
    if (ev.key === ' ') {
      space = false
      if (!drag) reset()
    }
  })
  window.addEventListener('blur', () => {
    snapOptions.hidePopover()
    $('#popup').hidden = true
    space = false
    reset()
  })
}
