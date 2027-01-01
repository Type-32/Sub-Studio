import { $, esc } from './ui.js'
import { call, guard } from './client.js'
import { center, clamp } from './math.js'

// Only mounted by the human editor. Snapshot and export renderers never see this overlay.
export function installAnnotations(app) {
  const view = app.view
  const layer = $('#agent-notes')
  const clear = $('#clear-notes')
  let current, expires
  function reset() {
    clearTimeout(expires)
    current = null
    layer.replaceChildren()
    layer.hidden = clear.hidden = true
  }
  function dismiss() {
    if (!current || layer.hidden) return false
    const handle = current.handle
    reset()
    app.run(() => call('annotate', { ...guard(app.scene), clear: handle }))
    return true
  }
  clear.onclick = dismiss
  app.dismissNotes = dismiss
  app.syncNotes = async (state) => {
    if (current && (current.handle !== state.annotations || current.revision !== state.revision)) reset()
    if (!state.annotations || current || app.scene.revision !== state.revision) return
    let result
    try {
      result = await call('annotations', guard(state))
    } catch (error) {
      if (error.status === 409) return
      throw error
    }
    if (!result.handle || app.scene.revision !== result.revision) return
    current = result
    expires = setTimeout(reset, result.remainingMs)
    app.draw()
  }
  function point(target) {
    if (target.point) return view.screen(...target.point)
    const entity = view.byId[target.id]
    if (!entity || !view.visible(entity) || view.isLocked(entity)) return null
    return view.screen(...center(entity.rect))
  }
  return () => {
    if (!current) return
    if (current.revision !== app.scene.revision) return reset()
    const hide = !!(app.draft || view.mode === 'clean' || app.layout || view.marquee || view.preview || view.transformDrag)
    layer.hidden = clear.hidden = hide
    if (hide) return
    const frame = [view.cx, view.cy, view.zoom, view.w, view.h, ...view.hidden, '|', ...view.locked].join('/')
    if (current.frame === frame) return
    current.frame = frame
    const placed = []
    let paths = ''
    let labels = ''
    for (const item of current.items) {
      const pos = point(item)
      const end = item.to && point(item.to)
      if (!pos || (item.to && !end)) continue
      const [x, y] = pos
      if (x < 0 || y < 0 || x > view.w || y > view.h) continue
      const title = (item.to ? '建议 · ' : '') + item.label + (item.pin ? ` · ${item.pin}` : '')
      const width = Math.min(220, view.w - 12, 28 + 12 * title.length)
      const left = clamp(x + 14, 6, view.w - width - 6)
      let top = clamp(y - 38, 6, view.h - 32)
      for (let i = 0; i < placed.length; i++) {
        if (!placed.some(p => Math.abs(p.top - top) < 28 && left < p.right && left + width > p.left)) break
        top = top + 28 < view.h - 30 ? top + 28 : 6
      }
      placed.push({ top, left, right: left + width })
      if (end) paths += `<path class="suggestion" d="M${x} ${y}L${end[0]} ${end[1]}"/>`
      paths += `<path d="M${x} ${y}L${left + 6} ${top + 12}"/><circle cx="${x}" cy="${y}" r="5"/>`
      labels += `<span class="truncate ${item.severity}" style="top:${top}px;left:${left}px;max-width:${width}px">${esc(title)}</span>`
    }
    layer.innerHTML = `<svg width="100%" height="100%" aria-hidden="true">${paths}</svg>` + labels
  }
}
