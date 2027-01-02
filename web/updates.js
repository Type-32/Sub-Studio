import { $ } from './ui.js'

export function installUpdates(host) {
  const button = $('#updates')
  const panel = $('#update-panel')
  const action = $('#update-action')
  const cancel = $('#cancel-update')
  const mode = $('#update-mode')
  const progress = $('#update-progress')
  const status = $('#update-status')

  function position() {
    const { right, bottom } = button.getBoundingClientRect()
    panel.style.right = Math.max(10, Math.min(innerWidth - right, innerWidth - panel.offsetWidth - 10)) + 'px'
    panel.style.top = bottom + 9 + 'px'
  }

  function display({ state, portable, mode: selected, latest, current, size, progress: percent, error }) {
    const available = state === 'available'
    const ready = state === 'ready'
    const busy = ['checking', 'downloading', 'preparing', 'installing', 'cancelling'].includes(state)
    const labels = {
      idle: '检查更新',
      checking: '正在检查…',
      available: '有新版本',
      downloading: `下载中 ${percent}%`,
      preparing: '正在准备…',
      ready: '重启更新',
      installing: '正在安装…',
      cancelling: '正在取消…',
    }
    button.hidden = false
    button.dataset.state = state
    button.title = button.ariaLabel = button.querySelector('span').textContent = labels[state] || '检查更新'
    panel.querySelector('code').textContent = current
    const messages = {
      idle: '',
      checking: '正在检查更新…',
      current: '已是最新版本',
      available: `发现新版本 ${latest} · ${Math.ceil(size / 1024 / 1024)} MB`,
      downloading: `正在下载 ${latest} · ${percent}%`,
      preparing: '正在校验并解压',
      ready: `${latest} 已就绪，退出时安装`,
      installing: '正在安装更新',
      cancelling: '正在取消更新…',
      downloaded: '发行包已保存',
    }
    status.textContent = error || messages[state] || ''
    status.hidden = !status.textContent
    status.classList.toggle('update-error', !!error)
    progress.hidden = state !== 'downloading'
    if (!progress.hidden) progress.value = percent
    mode.querySelector('[value="auto"]').hidden = !portable
    mode.value = selected
    mode.disabled = (busy && state !== 'checking') || ready
    cancel.hidden = !['downloading', 'preparing', 'ready'].includes(state)
    action.disabled = busy
    action.hidden = busy
    action.dataset.command = ready ? 'restart' : available ? 'download' : 'check'
    action.textContent = ready ? '重启更新' :
      available ? (portable ? '下载更新' : '另存发行包') : '检查更新'
  }

  action.onclick = () => {
    if (action.dataset.command === 'restart') panel.hidePopover()
    host.postMessage('update-' + action.dataset.command)
  }
  cancel.onclick = () => host.postMessage('update-cancel')
  mode.onchange = () => host.postMessage('update-mode:' + mode.value)
  panel.addEventListener('toggle', () => {
    if (panel.matches(':popover-open')) position()
  })
  panel.addEventListener('keydown', (event) => event.stopPropagation())
  window.addEventListener('resize', () => {
    if (panel.matches(':popover-open')) position()
  })
  host.addEventListener('message', ({ data }) => {
    if (data?.update) display(data.update)
  })
}
