import { esc } from './ui.js'

function show(value) {
  if (value == null) return '—'
  if (typeof value === 'object' && 'start' in value) return `${value.start}…${value.end}（共 ${value.length} 字符）`
  if (Array.isArray(value)) return value.map((p) => p?.pin ? `#${p.id}.${p.pin}` : p).join(', ')
  return String(value)
}

export function changeDetails(entry) {
  const actions = { created: '新增', deleted: '删除', changed: '修改' }
  const diff = ([a, b]) => `${esc(show(a))} → ${esc(show(b))}`
  const objects = entry.objects.map((obj) => {
    const title = `#${obj.id} ${esc(obj.name)}`
    return `<div>${actions[obj.action]} ${obj.available ? `<button data-locate-change="${obj.id}">${title}</button>` : title}
      ${obj.rect ? `<div>位置与尺寸 ${diff(obj.rect)}</div>` : ''}
      ${obj.endpoints ? `<div>接线 ${diff(obj.endpoints)}</div>` : ''}</div>`
  }).join('')
  const fields = entry.changes.map((c) =>
    `<div>${c.id == null ? '' : '#' + c.id} ${esc(c.path)}<br>${diff([c.before, c.after])}</div>`
  ).join('')
  const omitted = entry.omittedObjects || entry.omittedChanges
    ? `<div>另有 ${entry.omittedObjects} 个对象、${entry.omittedChanges} 处属性变化未展开</div>` : ''
  return `<div class="change-details">${objects}${fields}${omitted}</div>`
}
