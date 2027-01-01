"""Search edit operations without sending the full agent schema to the client."""

import re
from typing import NamedTuple

from preferences import DEFAULTS


class _Help(NamedTuple):
    purpose: str
    terms: str
    required: list
    optional: list[str]
    defaults: dict
    constraints: str
    related: list[str]


# A nested list in required means at least one of these fields.
_SELECTION = ["id", "ids"]
_PATH = "nodes 为完整的非空 [x,y] 列表，via 为中间折点列表或 {x:数值}/{y:数值}，两者互斥。"
_ALIAS = "as 为本批唯一的非空、非纯数字别名。"
_OPS = {
    "add": _Help(
        "放置部件、舱室、间隙或路径点",
        "create place prefab item structure hull gap waypoint 新增 添加 放置 创建 部件 物品 结构 舱室 间隙 路径点",
        [["identifier", "kind"]], ["x", "y", "rect", "attrs", "as"], {"x": 0, "y": 0, "attrs": {}},
        "物品或结构用已启用的 identifier；如传 kind 须匹配。无 identifier 时 kind 为 Hull、Gap 或 WayPoint。"
        "rect=[左,上,宽,高] 优先于 x,y，坐标为整数，宽高为正整数。默认用预制件尺寸、Hull 128×128、Gap 16×64；"
        "WayPoint 取左上角，默认 spawn=Path。" + _ALIAS,
        ["set", "duplicate", "generate"],
    ),
    "generate": _Help(
        "自动补全舱室、间隙及船员路径点",
        "auto hull hulls rooms gaps paths waypoint waypoints 自动 生成 补全 舱室 间隙 路径点",
        [], ["target", "rect", "excludeHulls", "gaps", "spacing", "exterior", "rebuildPaths"],
        {"target": "both", "rect": None, "excludeHulls": [], "gaps": True, "spacing": 100,
         "exterior": False, "rebuildPaths": False},
        "target 为 hulls、waypoints 或 both。spacing 是 60–200 的整数。rect=[左,上,宽,高]，"
        "excludeHulls 为矩形列表。生成艇外路径时不可限定 rect；rebuildPaths=true 重建普通路径点。",
        ["add", "link"],
    ),
    "move": _Help(
        "平移对象及其附属物",
        "shift translate nudge offset 移动 平移 挪动 位移",
        [_SELECTION], ["dx", "dy"], {"dx": 0, "dy": 0},
        "id 或非空 ids。dx、dy 为 32 位整数增量，向右、向上为正。关联门隙、内容物和接线端点随动。",
        ["transform", "arrange", "duplicate"],
    ),
    "transform": _Help(
        "旋转或缩放整组选区",
        "rotate rotation resize scale 旋转 缩放 变换 放大 缩小",
        [_SELECTION, ["rotation", "scale"]], [], {"rotation": 0, "scale": 1},
        "id 或非空 ids，至少含一个非电线对象。rotation 为顺时针增量角度，scale 为正倍率，至少传一项。"
        "缩放受部件上下限约束。内部电线节点、炮塔射界随选区变换。",
        ["move", "mirror", "set"],
    ),
    "arrange": _Help(
        "对齐、居中或等距分布",
        "align alignment center distribute spacing layout 对齐 居中 排列 分布 等距 排版",
        [_SELECTION, "mode"], ["reference", "axis", "basis", "spacing"],
        {"reference": "selection", "axis": "both", "basis": "gaps", "spacing": None},
        "id 或非空 ids。mode=left/right/top/bottom/centerX/centerY 时 reference 可为 selection、first、last、room 或 ID。"
        "mode=center 默认 reference=room，需参照对象和待移动对象，axis=x/y/both。"
        "distributeX/distributeY 至少选两件，basis=gaps/centers，spacing 为非负整数，省略时至少三件。",
        ["move", "arrange_circuit"],
    ),
    "mirror": _Help(
        "沿指定轴镜像复制选区",
        "reflect flip symmetry 镜像 翻转 对称",
        [_SELECTION, "axis", "position"], ["as"], {},
        "id 或非空 ids。axis=x 表示竖线，y 表示横线。position 为 0.5 的整数倍。排除外接线，"
        "不支持翻转的部件保留朝向。仅复制单个主对象可设 as。",
        ["duplicate", "transform"],
    ),
    "arrange_circuit": _Help(
        "按信号方向整理逻辑元件与走线",
        "layout logic organize tidy circuit 电路整理 整理电路 整理线路 整理接线 整理 逻辑元件",
        [_SELECTION], ["columnGap", "rowGap", "route"], DEFAULTS["circuit"],
        "id 或非空 ids。选同一舱室内至少两个可移动逻辑元件，其余设备固定。行列间距为 0–1024 的整数，"
        "route 为布尔值，控制是否整理内部走线。",
        ["arrange", "route", "circuit"],
    ),
    "circuit": _Help(
        "编辑电路盒内部元件、连线和标签",
        "box circuitbox logic component label 电路盒 盒内 元件 标签",
        ["id", "action"], ["identifier", "position", "as", "component", "from", "to", "wire", "local",
                           "pin", "value", "header", "body", "color", "size"],
        {"wire": "wire", "size": [300, 120], "color": "#ffc200", "header": "", "body": ""},
        "id 为未锁定的盒号。按 action 传参：add 需 identifier、position，可设 as；move 需 component、position；"
        "remove 需 component（元件 ID，move 也可用 input/output）；connect 需 from、to 两个 [实体ID,端口名]，一入一出；"
        "disconnect/remove_label 需盒内编号 local；"
        "rename 需 pin、value（最多 32 字符）；label 新建需 position，修改需 local，可设 header/body（各最多 255 字符）、"
        "color=#RRGGBB、size。position=[x,y] 限制在 ±4096。",
        ["set", "connect", "arrange_circuit"],
    ),
    "set": _Help(
        "修改实体或组件属性",
        "property properties attributes attrs component settings edit 修改属性 设置 属性 组件 参数 射界",
        [_SELECTION, "attrs"], ["component", "index", "group"], {"index": 0},
        "id 或非空 ids。attrs 为属性对象，不可写标识和引用。省略 component 改实体，指定 index 必须同时指定 component。"
        "index 和 group 从 0 开始；group 仅用于 PowerDistributor 分组的 name、ratio（0–1）。",
        ["meta", "transform", "route"],
    ),
    "meta": _Help(
        "修改蓝图名称、描述等元数据",
        "metadata rename name description class type blueprint 元数据 名称 描述 改名 类型 船名",
        ["attrs"], [], {},
        "attrs 为当前蓝图根属性，不能写标识和引用。description 最多 500 个 UTF-16 代码单元；"
        "class 为 Scout、Attack、Transport 或 Undefined；type 为 Player、Outpost、OutpostModule、Wreck、BeaconStation、AIControlled 或 Ruin。",
        ["set"],
    ),
    "connect": _Help(
        "新建电线连接两个端口",
        "wire wires wiring cable power signal new attach connection 接线 连线 连接 新建电线 接电 电线 供电 信号",
        ["from", "to"], ["wire", "nodes", "via", "attrs", "wireAttrs", "as"], {"wire": "redwire", "via": []},
        "from、to 为 [实体ID或批内别名,端口名]，用 inspect 查 pins。端口须不同、有空位且未互连，电力与信号不能混接。"
        "设备须在容器外。默认直连，attrs 改物品，wireAttrs 改 Wire。" + _PATH + _ALIAS + "示例先在同批执行 setup。",
        ["rewire", "route", "circuit"],
    ),
    "rewire": _Help(
        "改接已有电线的一端，保留线号和折点",
        "wire wires wiring cable reconnect rewiring existing endpoint 接线 改接 改线 改接线 换接 换线 换端口 重接 重新接线 重新布线 重新连接 电线 端点",
        ["id", "from", "to"], [], {},
        "id 是已有电线。from、to 为 [实体ID或批内别名,端口名]，分别是当前端口和目标端口，不是电线的两端。"
        "目标须有空位且与另一端兼容，不能混接电力与信号。电线须有节点，设备和电线须在容器外，不能改接对接口线。",
        ["connect", "route", "remove"],
    ),
    "route": _Help(
        "调整电线路径或外观，不改端口",
        "wire wires wiring cable routing reroute path nodes bend bends via 走线 布线 路径 节点 折点 电线 线宽",
        [_SELECTION, ["nodes", "via", "attrs", "wireAttrs"]], [], {},
        "id 或非空 ids，限容器外的非对接口电线。至少传一项路径或属性。" + _PATH +
        "via 需已有端点。attrs 改物品，wireAttrs 改 Wire（Width 为 0.01–10）。",
        ["connect", "rewire", "arrange_circuit"],
    ),
    "link": _Help(
        "建立或解除非电线的实体关联",
        "unlink relation associate waypoint ladder 关联 解除关联 链接 梯子 路径点",
        ["from", "to"], ["remove"], {"remove": False},
        "from、to 为不同实体 ID，不传端口。支持同类 Item、Hull 或 WayPoint 间的关联，"
        "以及物品到结构或间隙、路径点到梯子或间隙。remove=true 解除关联。",
        ["connect", "generate"],
    ),
    "contain": _Help(
        "将已有物品移入或移出容器",
        "inventory container slot store transfer extract 容器 库存 放入 移入 移出 取出 槽位",
        ["id", "container"], ["index", "slot"], {"index": 0},
        "container=null 取出，否则必须传 slot。index 为 ItemContainer 下标，slot 为槽位，两者从 0 开始。"
        "放入前先断线、查 slot_capacity；不能放进自身或子容器。电路盒内部用 circuit。",
        ["stock", "circuit"],
    ),
    "stock": _Help(
        "在容器槽位新建一叠物品",
        "inventory restock fill stack container supply 补货 补给 补充 库存 堆叠 一叠 容器",
        ["identifier", "count", "container", "slot"], ["index"], {"index": 0},
        "identifier 是已启用物品。index 是 ItemContainer 下标，slot 是槽位，两者从 0 开始。"
        "count 为正整数，不超过 slot_capacity 返回的 remaining。电路盒内部用 circuit。",
        ["contain", "add"],
    ),
    "remove": _Help(
        "删除对象及其相连电线",
        "delete erase disconnect 删除 移除 拆除 断线 断开",
        [_SELECTION], ["cascade"], {"cascade": False},
        "id 或非空 ids。相连电线和关联门隙一并删除。容器非空时须先取出、同时选中内容物或显式传 cascade=true。"
        "单独移除盒内元件或电线用 circuit。",
        ["contain", "rewire", "circuit"],
    ),
    "duplicate": _Help(
        "原图内偏移复制对象及内部接线",
        "copy clone offset 复制 克隆 副本",
        [_SELECTION], ["dx", "dy", "as"], {"dx": 16, "dy": -16},
        "id 或非空 ids。dx、dy 为 32 位整数。自动复制内容物和内部接线；显式选中电线时须选两端设备。"
        "仅复制单个主对象可设 as。",
        ["paste", "mirror"],
    ),
    "paste": _Help(
        "从剪贴板或组合库粘贴对象",
        "clipboard module insert copy 粘贴 剪贴板 组合 模块 跨图",
        [], ["clipboard", "module", "token", "x", "y", "as"], {},
        "默认用当前剪贴板；示例用 copy_selection 返回的 clipboard.token 替换占位值。或传 module 名和可选 token。"
        "同一批不能混用剪贴板与组合或多个组合。x、y 同传指定目标中心，否则保留原坐标。仅单个主对象可设 as。",
        ["duplicate", "mirror"],
    ),
    "skin": _Help(
        "更换或恢复单件物品或结构的贴图",
        "texture appearance sprite restore 换肤 贴图 外观 恢复",
        ["id", "key"], [], {},
        "key 用 import_texture 以原部件为 base 返回的替换贴图 key，须匹配部件和类型。"
        "key=null 恢复已更换的原外观。独立装饰用 add。",
        ["add", "set"],
    ),
}


_DESIGN = {"arrange": "align", "mirror": "mirror", "arrange_circuit": "circuit"}


def _example(schema, name):
    if name in _DESIGN:
        return schema["design"][_DESIGN[name]]
    if name == "circuit":
        return next(op for op in schema["circuitBox"]["examples"] if op["action"] == "label")
    if name == "paste":
        return schema["clipboard"]["paste"]
    if name == "skin":
        return schema["appearance"]["apply"]
    if name == "generate":
        return schema["generate"]["operations"][0]
    if name in ("add", "connect"):
        return next(op for op in schema["edit"]["operations"] if op["op"] == name)
    return next(op for op in schema["operationExamples"] if op["op"] == name)


def _summary(name):
    return {"operation": name, "tool": "edit", "purpose": _OPS[name].purpose}


def lookup(schema, query="", operation=None):
    if operation is not None:
        name = operation.strip().casefold()
        if name not in _OPS:
            raise ValueError("未知编辑操作，请用 help(query=...) 查找操作名。")
        info = _OPS[name]
        result = dict(_summary(name), required=info.required, optional=info.optional, defaults=info.defaults,
                      constraints=info.constraints, related=info.related, example=_example(schema, name))
        if name == "connect":
            batch = schema["edit"]["operations"]
            result["setup"] = batch[:batch.index(result["example"])]
        return result

    query = query.strip().casefold()
    names = _OPS
    if query:
        words = set(re.findall(r"[a-z0-9_]+", query))
        canonical = "_".join(query.split())
        scores = {}
        for name, info in _OPS.items():
            # Match whole English words and prefer specific Chinese phrases (重新接线 over 接线).
            score = int(name == canonical or name in words)
            # Overlapping terms (接电 and 电线) should not count the same character twice.
            covered = set()
            for term in info.terms.split():
                if term.isascii():
                    score += term in words
                elif (start := query.find(term)) >= 0:
                    covered.update(range(start, start + len(term)))
            score += len(covered)
            if score:
                scores[name] = (name == canonical, score)
        names = sorted(scores, key=scores.get, reverse=True)
    items = [_summary(name) for name in names]
    return {"total": len(items), "items": items}
