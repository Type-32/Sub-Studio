import { esc } from './ui.js'
import { componentName, propertyName } from './zh.js'

const harborFields = {
  enabled: 'HarborSale',
  category: 'HarborCategory',
  price: 'HarborPrice',
  timeStepsToBuild: 'BuildSteps',
  maxCountPerCategory: 'BuildLimit',
  materials: 'BuildMaterials',
  requiredResearch: 'BuildResearch',
}

function fieldName(path) {
  const parts = path.split('.')
  const field = parts.pop()
  if (parts[0] === 'harbor') return propertyName(harborFields[field] ?? field)
  if (['ship', 'main', 'meta'].includes(parts[0])) return propertyName(field)
  const groups = parts.map((part) => {
    const [, name, index] = part.match(/^(.+)\[(\d+)\]$/) || []
    if (!name) return part
    if (name === 'linked') return '关联艇 ' + (+index + 1)
    return componentName(name) + (+index ? ' ' + (+index + 1) : '')
  })
  return [...groups, propertyName(field, parts.at(-1)?.split('[')[0])].join(' · ')
}

function show(value) {
  if (value == null || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object' && 'start' in value) return `${value.start}…${value.end}（共 ${value.length} 字符）`
  if (Array.isArray(value)) return value.map((p) => p?.pin ? `#${p.id}.${p.pin}` : p).join(', ')
  return String(value)
}

export function changeDetails(entry, preview = false) {
  const actions = { created: '新增', deleted: '删除', changed: '修改' }
  const diff = ([a, b]) => `${esc(show(a))} → ${esc(show(b))}`
  const fields = new Map()
  for (const c of entry.changes) {
    if (!fields.has(c.id)) fields.set(c.id, [])
    fields.get(c.id).push(c)
  }
  function attributes(id, hasRect) {
    const changes = fields.get(id) || []
    fields.delete(id)
    return changes
      .filter((c) => !hasRect || c.path.toLowerCase() !== 'rect')
      .map((c) => `<div>${esc(fieldName(c.path))}　${diff([c.before, c.after])}</div>`)
      .join('')
  }
  const objects = entry.objects.map((obj) => {
    const title = `${esc(obj.name)} #${obj.id}`
    return `<div>${actions[obj.action]} ${obj.available || preview ? `<button data-locate-change="${obj.id}">${title}</button>` : title}
      ${obj.rect ? `<div>位置与尺寸 ${diff(obj.rect)}</div>` : ''}
      ${obj.endpoints ? `<div>接线 ${diff(obj.endpoints)}</div>` : ''}
      ${attributes(obj.id, obj.rect)}</div>`
  }).join('')
  const rest = [...fields.keys()].map((id) =>
    `<div>${id == null ? '' : '#' + id}${attributes(id)}</div>`
  ).join('')
  const omitted = [
    entry.omittedObjects && `${entry.omittedObjects} 个对象`,
    entry.omittedChanges && `${entry.omittedChanges} 处属性变化`,
  ].filter(Boolean).join('、')
  return `<div class="change-details">${objects}${rest}${omitted ? `<div>另有 ${omitted} 未展开</div>` : ''}</div>`
}
