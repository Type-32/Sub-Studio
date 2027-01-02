"""Short-lived bridge activity, separate from document edits and undo."""
from collections import deque
from time import monotonic


ACTIONS = {
    'properties': '查询属性限制', 'propose': '提交审阅', 'annotate': '更新临时标注',
    'overview': '查看蓝图', 'diagnose': '检查蓝图', 'survey': '调查设备', 'inspect': '读取属性',
    'selection': '读取选区', 'find': '查找对象', 'prefabs': '查找部件', 'library': '查找蓝图',
    'trace': '追踪线路', 'wire': '查看接线', 'coverage': '分析射界', 'snapshot': '绘制预览',
    'focus': '定位对象', 'copy': '复制选区', 'preview': '预演修改', 'edit': '编辑蓝图',
    'save': '保存项目', 'publish': '发布本地 Mod', 'export': '导出蓝图', 'apply_mods': '加载 Mod',
    'undo': '撤销', 'redo': '重做', 'open': '打开蓝图', 'import': '导入蓝图', 'new': '新建蓝图',
    'extract_submarine': '读取战役', 'texture': '导入贴图', 'capacity': '查询容量', 'generate': '生成布局',
    'save_options': '保存设置', 'settings': '编辑器偏好', 'mods': '查询 Mod', 'packages': '查询内容包',
    'module_insert': '插入组合', 'module_save': '保存组合', 'module_delete': '删除组合',
}


class AgentActivity:
    def __init__(self):
        self.serial = 0
        self.pending = {}
        self.recent = deque(maxlen=20)

    def expire(self):
        now = monotonic()
        for key, row in list(self.pending.items()):
            if now - row['at'] > 120:
                self.finish(key, 'interrupted')

    def start(self, args):
        self.expire()
        key = args['callId']
        if not isinstance(key, str) or not 1 <= len(key) <= 48 or key in self.pending:
            raise ValueError('无效的调用编号')
        if len(self.pending) >= 32:
            self.finish(next(iter(self.pending)), 'interrupted')
        source = args.get('by')
        self.pending[key] = dict(at=monotonic(), source=source if source in ('MCP', 'CLI') else 'Agent',
                                 name=ACTIONS.get(args.get('kind'), '访问编辑器'),
                                 count=max(0, int(args.get('count', 0))), state='running')
        self.serial += 1

    def finish(self, key, outcome):
        row = self.pending.pop(key, None)
        if not row:
            return
        row.update(at=monotonic(), state=outcome if outcome in ('done', 'invalid', 'failed') else 'interrupted')
        if self.recent:
            last = self.recent[0]
            if (row['at'] - last['at'] < 2 and 'revision' not in row and 'revision' not in last
                    and all(row[k] == last[k] for k in ('source', 'name', 'state', 'count'))):
                row['repeat'] = self.recent.popleft().get('repeat', 1) + 1
        self.recent.appendleft(row)
        self.serial += 1

    def read(self):
        self.expire()
        now = monotonic()
        rows = [*reversed(self.pending.values()), *self.recent]
        return dict(serial=self.serial, items=[dict(row, ageMs=int(1000*(now-row['at']))) for row in rows])
