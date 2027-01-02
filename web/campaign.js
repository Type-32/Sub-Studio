import { $, dialog, esc, icon, actionBtn, copyText } from './ui.js'
import { call, readResponse } from './client.js'

const cancel = actionBtn('close', '', '取消', '取消', 'outline')
const modes = { singleplayer: '单人战役', multiplayer: '联机战役', unknown: '战役存档' }
let pending

export function releaseCampaign() {
  if (!pending) return
  const url = pending
  pending = null
  fetch(url, { method: 'DELETE', keepalive: true }).catch(() => {})
}

export function importDialog() {
  releaseCampaign()
  const m = dialog(
    '导入文件',
    `
    <div class="import-choices">
      <button type="button" id="choose-file">
        ${icon('file', 23)}<span><b>选择文件</b><small>.sub / .save / .xml</small></span>${icon('chevron-right')}
      </button>
      <button type="button" id="choose-folder">
        ${icon('folder-open', 23)}<span><b>选择存档文件夹</b><small>仅限一份 .save</small></span>${icon('chevron-right')}
      </button>
      <button type="button" id="choose-assembly" data-action="game-assemblies">
        ${icon('boxes', 23)}<span><b>从游戏导入组合</b><small>原版 · 本地 Mod · 创意工坊</small></span>${icon('chevron-right')}
      </button>
    </div>`,
    `<span class="import-note">单人和联机存档均可以w</span><i class="spacer"></i>${cancel}`,
    'import-dialog'
  )
  m.querySelector('#choose-file').onclick = () => $('#input').click()
  m.querySelector('#choose-folder').onclick = () => {
    const host = window.chrome?.webview
    if (host) host.postMessage('choose-campaign-folder')
    else $('#save-folder').click()
  }
}

async function drawShip(token, node) {
  try {
    const { png } = await call('snapshot', {
      campaign: token,
      mode: 'clean',
      width: 980,
      height: 300,
      pad: 0.055,
      transparent: true,
    })
    if (!node.isConnected) return
    const image = new Image()
    image.src = 'data:image/png;base64,' + png
    image.alt = '当前主艇预览'
    node.replaceChildren(image)
  } catch (error) {
    if (node.isConnected) {
      node.textContent = '无法显示主艇预览'
      node.title = error.message
    }
  }
}

function outputChoice(value, glyph, text, name) {
  return `<label class="campaign-option">
    <input type="radio" name="destination" value="${value}" ${value === 'desktop' ? 'checked' : ''}>
    ${icon(glyph, 20)}
    <span><b>${text}</b><small>${esc(name)}</small></span>
  </label>`
}

function complete(app, result, local, openDoc) {
  const open = result.key
    ? `<button class="solid" id="campaign-open">${icon('folder-open')}打开蓝图</button>`
    : ''
  const m = dialog(
    '提取完成',
    `
    <div class="campaign-result">${icon('circle-check', 24)}
      <span><b>${local ? '已创建本地 Mod' : '已保存到桌面'}</b><code>${esc(result.path)}</code></span>
    </div>`,
    `<button id="campaign-copy" class="outline">${icon('copy', 16)}复制路径</button><i class="spacer"></i>
      ${actionBtn('close', '', '完成', '完成', 'outline')}${open}`,
    'campaign-dialog'
  )
  const copy = m.querySelector('#campaign-copy')
  copy.onclick = () =>
    app.run(async () => {
      await copyText(result.path)
      copy.textContent = '已复制路径'
    })
  if (result.key)
    m.querySelector('#campaign-open').onclick = () => app.run(() => openDoc('open', { key: result.key }))
}

export async function inspectCampaign(app, file, openDoc) {
  const m = dialog(
    '提取潜艇',
    `<div id="campaign-reading" role="status"><span>${icon('file')}${esc(file.name)}</span>
    <div class="campaign-progress" aria-hidden="true"></div><b>正在读取战役存档…</b></div>`,
    cancel,
    'campaign-dialog'
  )
  const reading = m.querySelector('#campaign-reading')
  let info
  try {
    info = await readResponse(
      await fetch('/api/campaign?' + new URLSearchParams({ name: file.name }), {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream' },
        body: file,
      })
    )
  } catch (error) {
    if (!reading.isConnected || !m.open) return
    importDialog()
    throw error
  }
  const url = '/api/campaign/' + info.token
  if (!reading.isConnected || !m.open) {
    await fetch(url, { method: 'DELETE' })
    return
  }
  pending = url
  dialog(
    '提取潜艇',
    `
    <div class="campaign-info">
      <div><span>${modes[info.mode]}</span><code>${esc(info.save)}</code></div>
      <strong>${esc(info.name)}</strong>
    </div>
    <div id="campaign-preview" class="scan-window">${icon('ship', 42)}</div>
    <fieldset class="campaign-output"><legend>提取位置</legend>
      ${outputChoice('desktop', 'file-down', '桌面', info.desktopName)}
      ${outputChoice('local', 'package', '本地 Mod', 'LocalMods\\' + info.modName)}
    </fieldset>`,
    `<button id="campaign-reselect">${icon('arrow-left', 16)}重新选择</button><i class="spacer"></i>${cancel}
    <button class="solid" id="campaign-submit">${icon('download', 17)}提取潜艇</button>`,
    'campaign-dialog'
  )
  drawShip(info.token, m.querySelector('#campaign-preview'))
  m.querySelector('#campaign-reselect').onclick = importDialog
  const submit = m.querySelector('#campaign-submit')
  submit.onclick = () =>
    app.run(async () => {
      const destination = m.querySelector('[name=destination]:checked').value
      const lock = [...m.querySelectorAll('input,button')]
      const prevent = (event) => event.preventDefault()
      m.addEventListener('cancel', prevent)
      lock.forEach((el) => (el.disabled = true))
      const html = submit.innerHTML
      submit.textContent = '正在提取…'
      try {
        const result = await readResponse(
          await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ destination }),
          })
        )
        pending = null
        if (submit.isConnected && m.open) complete(app, result, destination === 'local', openDoc)
      } finally {
        m.removeEventListener('cancel', prevent)
        lock.forEach((el) => (el.disabled = false))
        submit.innerHTML = html
      }
    })
}
