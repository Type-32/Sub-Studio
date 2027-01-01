import { $, copyText, entityType, popup, tipEvent } from './ui.js'
import { clamp } from './math.js'
import { openDevice, usableInventory, canOpenDevice, openDevicePair, instrumentKind } from './devices.js'
import { requestStore, slotAccepts, slotRule } from './inventory.js'
import { canArrangeCircuit, guns, hasMount } from './design-inspect.js'

function menu(app, ev) {
  const items = []
  const commands = new Map()
  function add(id, icon, title, run, key) {
    items.push([id, icon, title, key])
    if (run) commands.set(id, run)
  }
  function divide() {
    if (items.at(-1)) items.push(null)
  }
  function show(title) {
    ev.preventDefault()
    if (!items.length) return
    tipEvent()
    popup(null, items, {
      title,
      x: ev.clientX,
      y: ev.clientY,
      command: (id) => (commands.has(id) ? commands.get(id)() : app.action(id)),
    })
  }
  return { add, divide, show }
}

function sameParts(view, key) {
  return view.order.filter((e) => e.key === key && view.selectable(e)).map((e) => e.id)
}

export function wirePoint(view, wire, point) {
  if (!wire?.wire || !wire.nodes?.length) return
  const [x, y] = point
  let nearest,
    distance = Infinity
  const nodes = wire.nodes.slice()
  for (let i = 0; i < nodes.length; i++) {
    const [a, b] = nodes[i]
    if (Math.hypot(x - a, y - b) * view.zoom < 7) {
      if (i === 0 || i === nodes.length - 1) return
      nodes.splice(i, 1)
      return { remove: true, nodes }
    }
    if (!i) continue
    const [c, d] = nodes[i - 1],
      dx = a - c,
      dy = b - d
    const length = dx * dx + dy * dy
    if (!length) continue
    const t = clamp(((x - c) * dx + (y - d) * dy) / length, 0, 1)
    const px = c + dx * t,
      py = d + dy * t
    const dist = Math.hypot(x - px, y - py)
    if (dist < distance) {
      nearest = { index: i, point: [Math.round(px), Math.round(py)] }
      distance = dist
    }
  }
  if (!nearest || distance * view.zoom > 8) return
  nodes.splice(nearest.index, 0, nearest.point)
  return { remove: false, nodes }
}

function wireInspection(app, add, id) {
  if (app.view.analysis?.mode === 'wire' && app.view.analysis.report.id === id)
    add('restore-wires', 'eye', '显示全部电线', () => app.clearAnalysis(true), 'Esc')
  else add('wire-only', 'eye', '只看这条线', () => app.showAnalysis('wire', [id]))
  add('trace', 'route', '追踪来源', () => app.showAnalysis('trace', [id]))
}

function wireOptions(app, actions, e, point) {
  const { add } = actions
  wireInspection(app, add, e.id)
  actions.divide()
  const patch = point && wirePoint(app.view, e, point)
  if (patch) {
    const label = patch.remove ? '移除折点' : '添加折点'
    add(patch.remove ? 'remove-node' : 'insert-node', patch.remove ? 'minus' : 'plus', label, () =>
      app.edit([{ op: 'route', id: e.id, nodes: patch.nodes }], label)
    )
  }
  add('route', 'route', '编辑线路节点')
  for (const t of e.endpoints || []) {
    const target = app.view.byId[t.id]
    if (target && app.view.selectable(target))
      add('endpoint-' + t.id, 'cable', '定位到 ' + target.name + ' #' + t.id, () =>
        app.select([t.id], { focus: true })
      )
  }
}

export function objectMenu(app, ev, entity, { point, snapped, hits = [] } = {}) {
  const actions = menu(app, ev),
    { add, divide, show } = actions
  const { view } = app
  if (view.analysis?.wires) {
    const wire = app.analysisWire(hits, ev.altKey)
    if (wire) wireInspection(app, add, wire.id)
    else if (entity?.pins?.length)
      add('trace', 'route', '追踪来源', () => app.showAnalysis('trace', [entity.id]))
    if (wire?.id !== view.analysis.report.id || view.analysis.mode !== 'wire')
      add('restore-wires', 'eye', '显示全部电线', () => app.clearAnalysis(true), 'Esc')
    return show(wire ? '#' + wire.id + ' · ' + wire.name : undefined)
  }
  if (!entity) {
    if (app.canPaste()) {
      add('paste-here', 'copy', '粘贴到此处', () => app.paste(snapped), 'Ctrl+V')
      add('paste-in-place', 'crosshair', '原位粘贴', null, 'Ctrl+Shift+V')
    }
    add('insert-module', 'boxes', '插入组合', () => app.modules(snapped))
    if (app.scene.canUndo) add('undo', 'undo-2', '撤销', null, 'Ctrl+Z')
    if (app.scene.canRedo) add('redo', 'redo-2', '重做', null, 'Ctrl+Y')
    divide()
    add('fit', 'maximize', '适应全图', null, 'Home')
    if (guns(view).length || hasMount(view)) add('coverage-all', 'radar', '全艇射界')
    if (app.generate) add('generate', 'generate', '生成')
    add('grid', 'grid-3x3', view.grid ? '隐藏网格' : '显示网格')
    add('snap', 'magnet', app.snap ? '关闭吸附' : '启用吸附', null, 'B')
    return show()
  }
  if (app.prefab) app.tool('select')
  if (!view.selection.has(entity.id)) app.select([entity.id])
  const ids = app.getIds(),
    multi = ids.length > 1
  if (!multi) {
    const e = entity
    if (app.generate && e.kind === 'Hull')
      add('generate-paths', 'generate', '为此舱室生成路径点', () => app.generate('waypoints', e.rect))
    const slots = usableInventory(e)
    const pins = e.pins?.length
    const wiring = view.mode === 'wires'
    if (guns(view, [e]).length || hasMount(view, [e])) add('coverage-all', 'radar', '全艇射界')
    if (!e.wire && e.pins?.some((p) => p.wires.length))
      add('trace', 'route', '追踪来源', () => app.showAnalysis('trace', [e.id]))
    const control = instrumentKind(e)
    if (e.circuit)
      add('device-circuit', 'cpu', '打开电路盒', () => openDevice(app, e, 'circuit'), wiring && pins ? '' : 'E')
    if (control)
      add(
        'device-control',
        'sliders-horizontal',
        '打开仪表',
        () => openDevice(app, e, 'control'),
        wiring && pins ? '' : 'E'
      )
    if (pins)
      add(
        'device-pins',
        'cable',
        '打开接线端口',
        () => openDevice(app, e, 'pins'),
        wiring || (!slots && !control && !e.circuit) ? 'E' : ''
      )
    if (slots)
      add(
        'device-inventory',
        'box',
        '打开库存',
        () => openDevice(app, e, 'inventory'),
        !control && (!wiring || !pins) ? 'E' : ''
      )
    if (e.wire) wireOptions(app, actions, e, point)
    if (!e.wire && (slots || pins || control)) divide()
    if (!e.wire && e.key) {
      const matches = sameParts(view, e.key)
      if (matches.length > 1)
        add('select-same', 'scan', '选择同类 · ' + matches.length, () => app.select(matches))
    }
    if (hits.length > 1) {
      const next = hits[(hits.indexOf(e) + 1) % hits.length]
      add('select-under', 'layers-2', '改选 ' + next.name + ' #' + next.id, () => app.select([next.id]))
    }
  } else {
    const pair = ids.map((id) => view.byId[id])
    if (canArrangeCircuit(pair)) add('arrange-circuit', 'cpu', '整理电路')
    if (guns(view, pair).length) add('coverage', 'crosshair', '射界分析')
    if (pair.length === 2 && pair.every(canOpenDevice))
      add('device-pair', 'panel-right', '并排查看', () => openDevicePair(app, ...pair), 'E')
    add('batch', 'sliders-horizontal', '批量修改属性')
  }
  add('focus', 'focus', '聚焦', null, 'F')
  if (app.pinSelection) add('pin-selection', 'scan', '提供给 Agent', () => app.pinSelection(ids))
  const canDuplicate = ids.every(
    (id) => !view.byId[id].wire || view.byId[id].endpoints.every((t) => view.selection.has(t.id))
  )
  if (canDuplicate || ids.some((id) => !view.byId[id].wire)) {
    divide()
    add('copy-selection', 'copy', '复制', null, 'Ctrl+C')
    if (ids.some((id) => !view.byId[id].wire)) add('save-module', 'boxes', '存为组合')
    if (canDuplicate) add('duplicate', 'plus', '创建副本', null, 'Ctrl+D')
    if (ids.some((id) => !view.byId[id].wire && !view.byId[id].parent))
      add('mirror', 'flip-horizontal-2', '镜像复制', () => app.mirror())
  }
  if (snapped && app.canPaste()) add('paste-here', 'copy', '粘贴到此处', () => app.paste(snapped), 'Ctrl+V')
  if (!multi && !entity.wire && ['Item', 'Structure'].includes(entity.kind)) {
    divide()
    add('flipX', 'flip-horizontal-2', '水平翻转')
    add('flipY', 'flip-vertical-2', '垂直翻转')
    const prefab = app.catalog.prefabs[entity.key]
    if (prefab?.sprite && prefab.skinBase !== '') add('skin', 'image', '更换贴图')
  }
  divide()
  add('delete', 'trash-2', !multi && entity.wire ? '断开并删除电线' : '删除', null, 'Del')
  show(multi ? '已选 ' + ids.length + ' 个对象' : entity.name + '  #' + entity.id)
}

function slotMenu(app, ev, cell) {
  const { add, divide, show } = menu(app, ev)
  const { stow, index, slot, item } = cell.dataset
  const host = app.view.byId[+stow],
    e = app.view.byId[+item]
  const stack = host.containers[+index].slots[+slot]
  if (e) {
    if (app.catalog.prefabs[e.key])
      add('restock', 'plus', '补充同类物品', () => requestStore(app, host, +index, +slot, { key: e.key }))
    add('inspect-item', 'sliders-horizontal', '查看物品属性', () => app.select([e.id]))
    add('take-one', 'arrow-up-from-line', '取出一件', () =>
      app.edit([{ op: 'contain', id: e.id, container: null }], '取出 ' + e.name, { select: [e.id] })
    )
    divide()
    const remove = (ids) => app.edit([{ op: 'remove', ids }], '删除 ' + e.name + ' ×' + ids.length)
    add('delete-one', 'trash-2', '删除一件', () => remove([e.id]))
    if (stack.length > 1)
      add('delete-stack', 'trash-2', '删除整叠 · ' + stack.length + ' 件', () => remove(stack))
  } else add('stow', 'box', '放入物品', () => app.stow(+stow, +index, +slot))
  show('槽位 ' + (+slot + 1) + (e ? ' · ' + e.name + ' ×' + stack.length : ''))
}

function portMenu(app, ev, port) {
  const { add, divide, show } = menu(app, ev)
  const pin = port.querySelector('[data-pin]')
  const row = ev.target.closest('.wire-link')
  if (!row) {
    add('trace', 'route', '追踪来源', () => app.showAnalysis('trace', [+pin.dataset.entity], pin.dataset.pin))
    if (!pin.disabled)
      add(
        'pin',
        'cable',
        pin.classList.contains('active') ? '取消接线' : app.connecting ? '接到此端口' : '从此端口接线',
        () => pin.click()
      )
  }
  const links = row ? [row] : [...port.querySelectorAll('.wire-link')]
  for (const link of links) {
    const wire = app.view.byId[link.querySelector('[data-disconnect]').dataset.disconnect]
    if (!wire) continue
    if (row) wireInspection(app, add, wire.id)
    if (app.view.layerHidden(wire) || app.view.isLocked(wire)) continue
    add('wire-' + wire.id, 'cable', '定位电线 #' + wire.id, () => app.select([wire.id], { focus: true }))
    if (row) {
      const end = row.querySelector('.terminal')
      if (end) add('terminal', 'focus', '定位到对端设备', () => end.click())
      divide()
      add('delete-wire', 'unlink', '断开并删除电线', () => row.querySelector('[data-disconnect]').click())
    }
  }
  show(pin.title)
}

function patchMenu(app, ev) {
  const { add, divide, show } = menu(app, ev)
  const unit = ev.target.closest('[data-device-id]')
  const entity = app.view.byId[+(unit?.dataset.deviceId || app.device.id)]
  const layout = unit?.layout
  const socket = ev.target.closest('[data-pin]')
  const hit = ev.target.closest('[data-cable]')
  const c = hit && layout?.cables[hit.dataset.cable]
  if (app.connecting) {
    add('cancel-wire', 'x', '取消接线', app.cancelWire)
    if (socket && !socket.disabled) add('pin', 'cable', '接到此端口', () => socket.click())
    return show()
  }
  if (c) {
    wireInspection(app, add, c.id)
    divide()
    if (c.canMove) add('rewire', 'cable', '改接这一端', () => app.liftWire(entity.id, c.p.name, c.id))
    if (c.peer) add('peer', 'focus', '定位对端设备', () => app.select([c.peer.id], { focus: true }))
    if (c.canMove) {
      add('locate-wire', 'route', '定位电线 #' + c.id, () => app.select([c.id], { focus: true }))
      divide()
      add('delete-wire', 'unlink', '断开并删除电线', () =>
        app.edit([{ op: 'remove', ids: [c.id] }], '断开电线 #' + c.id)
      )
    }
    return show('#' + c.id + ' · ' + c.name)
  }
  if (socket) {
    add('trace', 'route', '追踪来源', () => app.showAnalysis('trace', [entity.id], socket.dataset.pin))
    if (!socket.disabled) add('pin', 'cable', '从此端口接线', () => socket.click())
    for (const link of layout.cables.filter((c) => c.p.name === socket.dataset.pin && c.canMove)) {
      add('wire-' + link.id, 'route', '#' + link.id + ' ' + link.name, () =>
        app.select([link.id], { focus: true })
      )
    }
    return show(socket.title)
  }
  add('device-close', 'x', '关闭设备', null, 'E')
  show(entity.name + ' #' + entity.id)
}

function layerMenu(app, ev, layer) {
  const { add, show } = menu(app, ev)
  const eye = layer.querySelector('[data-eye]'),
    lock = layer.querySelector('[data-lock]')
  const key = eye.dataset.eye
  const { view } = app
  const ids = view.order
    .filter(
      (e) =>
        view.selectable(e) && (key === '@Hidden' ? e.hidden : key === '@' + entityType(e) || key === e.layer)
    )
    .map((e) => e.id)
  if (ids.length)
    add('select-layer', 'scan', '选择图层中的对象 · ' + ids.length, () => {
      if (app.prefab) app.tool('select')
      app.select(ids)
    })
  const visible = view.layerVisible(key),
    locked = view.locked.has(key)
  add('toggle-layer', visible ? 'eye-off' : 'eye', visible ? '隐藏图层' : '显示图层', () => eye.click())
  add('lock-layer', locked ? 'lock-open' : 'lock', locked ? '解锁图层' : '锁定图层', () => lock.click())
  show(layer.querySelector('span').textContent)
}

function offerStorage(app, add, prefab) {
  const hosts = [
    ...new Set(
      [...document.querySelectorAll('.inventory [data-stow]')]
        .filter((c) => c.getClientRects().length)
        .map((cell) => app.view.byId[+cell.dataset.stow])
    ),
  ]
  for (const host of hosts)
    for (const c of host.containers) {
      if (!c.allowDragAndDrop || !c.drawInventory) continue
      const slot = c.slots.findIndex(
        (stack, i) => i < c.capacity && !stack.length && slotAccepts(slotRule(c, i), prefab)
      )
      if (slot < 0) continue
      const prefix =
        (hosts.length > 1 ? host.name + ' #' + host.id + ' · ' : '') +
        (host.containers.length > 1 ? '容器 ' + (c.index + 1) + ' · ' : '')
      add(
        hosts.length > 1 ? 'store-' + host.id : 'store-here',
        'box',
        '放入' + prefix + '槽位 ' + (slot + 1),
        () => requestStore(app, host, c.index, slot, { key: prefab.key })
      )
      break
    }
}

export function panelMenus(app) {
  $('#studio').addEventListener('contextmenu', (ev) => {
    if (
      (app.busy && !app.copying) ||
      ev.defaultPrevented ||
      ev.target.closest('input,select,textarea,[contenteditable]')
    )
      return
    const cell = ev.target.closest('[data-stow]')
    if (cell) return slotMenu(app, ev, cell)
    if (ev.target.closest('#device')) return patchMenu(app, ev)
    const layer = ev.target.closest('.layer-row')
    if (layer) return layerMenu(app, ev, layer)
    const issue = ev.target.closest('.check-row')
    if (issue) {
      const { add, show } = menu(app, ev)
      const { check, unimportant } = issue.dataset
      if (check !== undefined) add('mark-unimportant', 'eye-off', '不重要', () => app.markIssue(+check, true))
      else add('restore-issue', 'eye', '恢复提醒', () => app.markIssue(+unimportant, false))
      return show()
    }
    const part = ev.target.closest('[data-prefab]')
    if (part) {
      const key = part.dataset.prefab,
        prefab = app.catalog.prefabs[key]
      const { add, divide, show } = menu(app, ev)
      const favorite = part.querySelector('.fav')
      offerStorage(app, add, prefab)
      add('place', 'plus', '放置部件', () => app.place(key))
      add('favorite', 'star', favorite.classList.contains('on') ? '取消收藏' : '添加收藏', () =>
        favorite.click()
      )
      const ids = sameParts(app.view, key)
      if (ids.length)
        add('select-same', 'scan', '选择蓝图中的同类 · ' + ids.length, () => {
          if (app.prefab) app.tool('select')
          app.select(ids)
        })
      divide()
      add('copy-identifier', 'copy', '复制标识符', () => copyText(prefab.identifier))
      return show(prefab.name)
    }
    const port = ev.target.closest('.port')
    if (port) return portMenu(app, ev, port)
    const row = ev.target.closest('[data-select]')
    if (row) {
      const e = app.view.byId[row.dataset.select]
      if (e && !e.parent && !app.view.isLocked(e) && !app.view.layerHidden(e)) objectMenu(app, ev, e)
    }
  })
}
