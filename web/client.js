import { setColorNames } from './art.js'

export async function call(action, args = {}) {
  const response = await fetch('/api', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...args, action, ...(['undo', 'redo', 'module_insert', 'save', 'save_options'].includes(action) ? { by: 'ui' } : {}) }),
  })
  return readResponse(response, action === 'export')
}
export async function readResponse(response, binary = false) {
  if (!response.ok) {
    const body = await response.text()
    let message
    try {
      message = JSON.parse(body)?.error ?? body
    } catch {
      message = body
    }
    const err = Error(message)
    err.status = response.status
    throw err
  }
  return binary ? response.blob() : response.json()
}
export async function loadCatalog() {
  const r = await fetch('/api/catalog')
  if (!r.ok) throw Error('无法读取游戏资源')
  const catalog = await r.json()
  setColorNames(catalog.colors)
  return catalog
}
export async function waitForStudio() {
  for (;;) {
    const r = await fetch('/health')
    if (!r.ok) throw Error('无法连接本地编辑器')
    const status = await r.json()
    if (status.error) throw Error(status.error)
    if (status.ready) return
    await new Promise((resolve) => setTimeout(resolve, 300))
  }
}
export function guard(s) {
  return { revision: s.revision, session: s.session }
}

export async function changeScene(base, operations, edit) {
  const next = await call(edit ? 'edit' : 'scene', {
    ...guard(base),
    operations,
    sceneDelta: true,
    ...edit,
  })
  if (next.entityUpdates) {
    next.entities = Object.assign(base.entities.slice(), next.entityUpdates)
    next.attached ??= base.attached
    delete next.entityUpdates
  }
  return next
}
