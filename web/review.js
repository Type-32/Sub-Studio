import { $, esc, icon, toast } from './ui.js'
import { call } from './client.js'
import { changeDetails } from './change-details.js'
import { bounds } from './view.js'

function drawChanges(g, view, shapes) {
  const green = '#76f3ad', red = '#ff8585', amber = '#ffcb54'
  function outline(shape, color, dash, symbol) {
    const [x, y, w, h] = view.pixels(shape.rect)
    g.strokeStyle = g.fillStyle = color
    g.setLineDash(dash)
    if (shape.nodes?.length) {
      g.beginPath()
      for (const pt of shape.nodes) g.lineTo(...view.screen(...pt))
      g.stroke()
    } else g.strokeRect(x, y, w, h)
    g.fillText(symbol, x, y - 3)
    return [x + w / 2, y + h / 2]
  }
  g.save()
  g.font = 'bold 15px sans-serif'
  g.lineWidth = 2
  g.textAlign = 'left'
  g.textBaseline = 'bottom'
  for (const { id, before, after } of shapes) {
    if (view.layerHidden(view.byId[id] || after)) continue
    if (!before) outline(after, green, [6, 3], '+')
    else if (!after) outline(before, red, [3, 4], '−')
    else if (before.wire || after.wire) {
      outline(before, red, [3, 4], '−')
      outline(after, green, [8, 3], '+')
    } else {
      const [x, y] = outline(after, amber, [], 'Δ')
      if (before.rect.some((n, i) => n !== after.rect[i])) {
        const [a, b] = outline(before, amber, [2, 4], '')
        if (x === a && y === b) continue
        g.setLineDash([])
        g.beginPath()
        g.moveTo(a, b)
        g.lineTo(x, y)
        const angle = Math.atan2(y - b, x - a)
        for (const turn of [-0.5, 0.5]) {
          g.moveTo(x, y)
          g.lineTo(x - 9 * Math.cos(angle + turn), y - 9 * Math.sin(angle + turn))
        }
        g.stroke()
      }
    }
  }
  g.restore()
}

const outcome = {
  applied: '已应用修改',
  rejected: '已放弃修改',
  stale: '蓝图或选区已变化，请重新预览',
  expired: '修改已过期',
  failed: '应用修改失败',
}

export function installReview(app, windowId) {
  const button = $('#agent-proposal')
  const { view } = app
  let pending, active
  const blocked = () =>
    app.busy || app.dragging() || app.layout || app.draft || app.connecting || app.prefab ||
    view.analysis || view.mode === 'clean' || document.querySelector('dialog[open]')
  const request = (action, id) => call('proposal_' + action, { window: windowId, id })
  function show(review) {
    const { id, impact, details, outside } = review
    const panel = document.createElement('section')
    panel.id = 'agent-review'
    panel.setAttribute('aria-label', '审阅修改')
    const warnings = impact.diagnostics.new
    const caution = [
      outside.length && `选区外 ${outside.length} 个`,
      warnings.count && `新增警告 ${warnings.count} 项`,
      impact.collateral.count && `连带变化 ${impact.collateral.count} 个`,
    ].filter(Boolean).join(' · ')
    const count = impact.direct.count + impact.collateral.count
    panel.innerHTML = `<div class="review-buttons"><strong>${esc(review.label)}</strong>
      <button data-decision="reject">放弃</button><button class="solid" data-decision="apply">应用修改</button>
      <button data-hide aria-label="收起" title="收起 (Esc)">${icon('x', 16)}</button></div>
      ${caution ? `<b>${caution}</b>` : ''}
      <details><summary>修改详情${count ? ` · ${count} 个对象` : ''}</summary><div class="scroll">
      ${outside.length ? `<div>选区外：${outside.map(n => '#' + n).join('、')}</div>` : ''}
      ${warnings.items.map(w => `<div>${esc(w.text)}</div>`).join('')}
      ${warnings.omitted ? `<div>另有 ${warnings.omitted} 项警告</div>` : ''}
      ${impact.addedPackages.length ? `<div>新增依赖：${esc(impact.addedPackages.join('、'))}</div>` : ''}
      ${impact.diagnostics.resolved.count ? `<div>已解决 ${impact.diagnostics.resolved.count} 项警告</div>` : ''}
      ${changeDetails(details, true)}</div></details>`
    const draft = {
      id,
      pick: () => true,
      close() {
        if (active !== draft) return
        active = app.draft = view.draftGuide = null
        panel.remove()
        app.draw()
      },
    }
    active = app.draft = draft
    view.draftGuide = (g, v) => drawChanges(g, v, review.shapes)
    panel.querySelector('[data-hide]').onclick = draft.close
    panel.onclick = (ev) => app.run(async () => {
      const data = ev.target.closest('button')?.dataset
      if (!data || panel.inert || active !== draft) return
      if (data.locateChange) {
        const { before, after } = review.shapes.find((shape) => shape.id === +data.locateChange)
        const rects = [before, after].filter(Boolean).map((shape) => shape.rect)
        view.fit(bounds(rects), 0.2, 2)
        app.autoFit = false
        app.draw()
        return
      }
      const action = data.decision
      if (!action) return
      panel.inert = true
      try {
        const result = await request(action, id)
        draft.close()
        if (pending === id) button.hidden = true
        if (result.state === 'applied') await app.refresh()
        toast(outcome[result.state], !['applied', 'rejected'].includes(result.state))
      } finally {
        panel.inert = false
      }
    })
    $('#stage').append(panel)
    app.draw()
  }
  button.onclick = () => app.run(async () => {
    if (blocked()) return toast(view.mode === 'clean' ? '请先退出纯净预览' : '请先结束当前操作')
    const id = pending
    button.disabled = true
    try {
      const review = await request('review', id)
      if (review.state !== 'pending') {
        if (pending === id) button.hidden = true
        return toast(outcome[review.state])
      }
      if (id !== pending || blocked() || app.scene.revision !== review.revision) return
      show(review)
    } finally {
      button.disabled = false
    }
  })
  return ({ proposal }) => {
    pending = proposal
    button.hidden = !proposal
    if (active && active.id !== pending) active.close()
  }
}
