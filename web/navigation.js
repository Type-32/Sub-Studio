import { $, $$, dialog, esc, icon, searchBox } from './ui.js'

const preference = 'substudio.wasd'
const directions = { KeyW: 'w', KeyA: 'a', KeyS: 's', KeyD: 'd' }
let enabled = localStorage.getItem(preference) !== 'false'

function shortcutGroups() {
  return [
    [
      '设备与画布',
      'compass',
      [
        ['打开或关闭设备', 'E'],
        ['双选设备并排查看', 'E'],
        ...(enabled
          ? [
              ['移动视野', 'WASD'],
              ['加速移动', 'Shift + WASD'],
            ]
          : []),
        ['临时平移', '空格 + 拖动'],
        ['聚焦选区', 'F'],
        ['适应全图', 'Home'],
        ['灯光预览', 'I'],
        ['纯净预览', 'P'],
        ['进入或退出画布专注模式', 'Tab'],
      ],
    ],
    [
      '编辑',
      'move',
      [
        ['撤销 / 重做', 'Ctrl + Z / Y'],
        ['复制 / 粘贴到指针', 'Ctrl + C / V'],
        ['原位粘贴', 'Ctrl + Shift + V'],
        ['创建副本', 'Ctrl + D'],
        ['全选', 'Ctrl + A'],
        ['删除选区', 'Delete'],
        ['微调位置', '方向键'],
        ['旋转 / 缩放选区', 'T / Shift + T'],
        ['取消当前操作', 'Esc'],
      ],
    ],
    [
      '布线与选择',
      'cable',
      [
        ['接线工具', 'C'],
        ['沿水平或垂直方向布线', '接线时按住 Shift'],
        ['在设备上放折点', '接线时 Ctrl + 单击'],
        ['撤回折点', 'Backspace'],
        ['放置路径点', 'N', !enabled && 'W'],
        ['吸附', 'B', !enabled && 'S'],
        ['临时关闭吸附', 'Alt'],
        ['加选', 'Shift + 单击'],
        ['轮选重叠对象', 'Alt + 单击'],
        ['从对象上框选', 'Ctrl + 拖动'],
        ['临时交叉框选', '框选时按住 Alt'],
        ['追加框选', '框选时按住 Shift'],
      ],
    ],
    [
      '文件与搜索',
      'folder-open',
      [
        ['新建 / 打开', 'Ctrl + N / O'],
        ['保存', 'Ctrl + S'],
        ['另存为', 'Ctrl + Shift + S'],
        ['关闭蓝图', 'Ctrl + W'],
        ['搜索部件', '/'],
        ['搜索对象', 'Ctrl + F'],
        ['快捷键', 'F1'],
      ],
    ],
  ]
    .map(
      ([name, glyph, rows], i) => `<section style="--group: ${i}">
    <h3>${icon(glyph, 16)}${name}</h3>
    <dl>${rows
      .map(
        ([label, ...keys]) => `<div><dt>${label}</dt>
      <dd>${keys
        .filter(Boolean)
        .map((k) => '<kbd>' + esc(k) + '</kbd>')
        .join('')}</dd></div>`
      )
      .join('')}</dl>
  </section>`
    )
    .join('')
}

function updateSwitches() {
  for (const button of $$('[data-pan-switch]')) {
    button.setAttribute('aria-pressed', String(enabled))
    button.title = enabled ? '关闭 WASD 移动视野' : '启用 WASD 移动视野'
    button.innerHTML = `<i aria-hidden="true"></i><b>WASD</b><span>${enabled ? '已启用' : '已关闭'}</span>`
  }
  if ($('#shortcut-groups')) {
    $('#shortcut-groups').innerHTML = shortcutGroups()
    filterShortcuts()
  }
}

function filterShortcuts() {
  const query = $('#shortcut-search').value.trim().toLowerCase().replace(/\s/g, '')
  let any = false
  for (const group of $$('#shortcut-groups section')) {
    const title = group.querySelector('h3').textContent.toLowerCase()
    let matches = false
    for (const row of group.querySelectorAll('dl > div')) {
      row.hidden = !title.includes(query) && !row.textContent.toLowerCase().replace(/\s/g, '').includes(query)
      if (!row.hidden) matches = true
    }
    group.hidden = !matches
    if (matches) any = true
  }
  $('#shortcut-empty').hidden = any
  $('#shortcut-scroll').scrollTop = 0
}

export function help() {
  dialog(
    '快捷键',
    `
    <div class="navigation-summary">
      ${searchBox('shortcut-search', '搜索操作或按键')}
      <div class="pan-pad" aria-hidden="true"><kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd></div>
      <strong>键盘移动视野</strong>
      <button type="button" aria-label="WASD 移动视野" data-pan-switch></button>
    </div>
    <div id="shortcut-scroll" class="scroll">
      <div id="shortcut-groups"></div>
      <p id="shortcut-empty" class="empty" role="status" hidden>没有匹配的快捷键</p>
    </div>`,
    '',
    'keyboard-help'
  )
  $('#shortcut-search').oninput = filterShortcuts
  updateSwitches()
}

function movementKey(event) {
  return directions[event.code] || event.key.toLowerCase()
}

export function installNavigation(app, canPan, updatePointer) {
  const { view } = app
  const held = new Set()
  let frame = 0,
    last = 0,
    fast = false

  function stop() {
    held.clear()
    cancelAnimationFrame(frame)
    frame = 0
    fast = false
  }
  function move(seconds) {
    const dx = Number(held.has('d')) - Number(held.has('a'))
    const dy = Number(held.has('w')) - Number(held.has('s'))
    const length = Math.hypot(dx, dy)
    if (!length) return
    const distance = ((fast ? 1200 : 480) * seconds) / (view.zoom * length)
    view.cx += dx * distance
    view.cy += dy * distance
    updatePointer()
    app.navigate()
  }
  function blocked() {
    return (
      !app.scene?.hasDocument ||
      !canPan() ||
      document.hidden ||
      document.querySelector('dialog[open]') ||
      document.activeElement?.closest('input,textarea,select,[contenteditable]')
    )
  }
  function tick(now) {
    if (blocked()) return stop()
    if (now > last) {
      move(Math.min(now - last, 100) / 1000)
      last = now
    }
    frame = requestAnimationFrame(tick)
  }

  updateSwitches()
  document.addEventListener('click', (event) => {
    if (!event.target.closest('[data-pan-switch]')) return
    stop()
    enabled = !enabled
    localStorage.setItem(preference, String(enabled))
    updateSwitches()
  })
  window.addEventListener('storage', (event) => {
    if (event.key !== preference) return
    stop()
    enabled = event.newValue !== 'false'
    updateSwitches()
  })
  window.addEventListener('blur', stop)
  document.addEventListener('visibilitychange', stop)
  document.addEventListener('compositionstart', stop)
  document.addEventListener('focusin', () => {
    if (blocked()) stop()
  })
  window.addEventListener('keyup', (event) => {
    fast = event.shiftKey
    if (held.delete(movementKey(event)) && !held.size) stop()
  })

  return (event) => {
    const key = event.key.toLowerCase()
    if (event.ctrlKey || event.metaKey || event.altKey) {
      stop()
      return key
    }
    if (key === 'shift') {
      fast = true
      return key
    }
    const direction = movementKey(event)
    if (enabled && ['w', 'a', 's', 'd'].includes(direction)) {
      event.preventDefault()
      if (!event.repeat && !blocked()) {
        held.add(direction)
        fast = event.shiftKey
        if (!frame) {
          move(1 / 60)
          last = performance.now() + 1000 / 60
          frame = requestAnimationFrame(tick)
        }
      }
      return null
    }
    stop()
    if (!enabled && direction === 'w') return 'n'
    if (!enabled && direction === 's') return 'b'
    return key
  }
}
