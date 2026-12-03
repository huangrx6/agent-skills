#!/usr/bin/env python3
"""规格 → `.drawio`（mxGraph XML，**不压缩**）。

为什么要第二个后端
------------------
同一份 `*.diagram.json`（只有结构、没有坐标）现在有两种落笔：

- `emit_excalidraw.py` → `.excalidraw`：手绘感，在 Obsidian 里就地编辑
- 本文件 → `.drawio`：要发出去的交付件，能在 draw.io / app.diagrams.net 里打开、
  导出 PNG/SVG/PDF，也能用厂商标框图库

**几何全部复用**：`validate_spec` / `layout` / `check_layout` / `text_metrics` /
`shapes` / `palette` 一行没改 —— 这一层只做 mxGraph 的序列化。所以两个后端的排版
是**同一份推导**，不会出现「改了一个后端、另一个还按旧规矩画」。

四件必须记住的事
----------------
1. **不压缩**。draw.io 应用保存时默认把 `<diagram>` 的内容 deflate+base64 压成一串
   （2014 年起），人能读但没法 diff。程序生成必须写纯 XML。
2. **`<root>` 里必须先有 `id="0"` 与 `id="1"` 两个结构 cell** —— 少了打不开。
3. **顺序就是层叠顺序**：区域先进（背景），节点其次，边最后。和 Excalidraw 那边同一条规矩。
4. **不写 `modified` 时间戳**。写进去的话「同一份规格重复生成」每次都是一个不同的文件，
   于是这套东西最有用的一条性质（幂等、可 diff、能被测试钉住）当场没了。
"""

from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import math
import os
import sys
from typing import Any


def _load_sibling(name: str):
    """动态加载同目录脚本（`scripts/` 不是包）。同一个模块只加载一次。"""
    key = f"_drawio_{name}"
    loaded = sys.modules.get(key)
    if loaded is not None:
        return loaded
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
    spec = importlib.util.spec_from_file_location(key, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"加载不了 {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


L = _load_sibling("layout")
palette = _load_sibling("palette")
shapes = _load_sibling("shapes")
tm = _load_sibling("text_metrics")
icons = _load_sibling("icons")
sigils = _load_sibling("sigils")

XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>\n'
PAGE_PAD = 24.0          # 画布四周留白：内容平移到这里开始
PAGE_WIDTH = 1169.0      # 内容比 A4 横版还大时的兜底页宽（drawio 的默认值）
PAGE_HEIGHT = 826.0
EDGE_STROKE_WIDTH = 2
# `<root>` 的三个结构 cell：
#   id="0"  图本身（必须有）
#   id="2"  **区域图层**。声明在默认图层**之前** —— drawio 的图层按声明顺序叠，
#           先声明的在下。区域是背景，必须在节点下面；而把节点写在区域之后
#           已经不够了：一旦分了图层，层序就压过单元顺序。
#   id="1"  默认图层（节点 / 边 / 图标题）
ROOT_CELL = ('        <mxCell id="0" />\n'
             '        <mxCell id="2" value="区域与标题（锁定）" parent="0" />\n'
             '        <mxCell id="1" parent="0" />')
REGION_LAYER = "2"


class SpecError(Exception):
    """规格或流水线不通过 —— 不写文件。"""


# ── 形状 → drawio style ───────────────────────────────────────────
#
# 这是本文件**唯一**需要新定的封闭集合：`shapes.SHAPES` 里的语义形状名
# （矩形 / 圆角 / 胶囊 / 椭圆 / 菱形 / 圆柱 / 便签）映射到 drawio 的 style 片段。
# 没映射到的形状**直接报错**，不 fallback 成矩形 —— 静默换形状比报错难查得多。
SHAPE_STYLE: dict[str, str] = {
    "rect": "",
    "round": "rounded=1",
    "capsule": "rounded=1;arcSize=50",
    "ellipse": "ellipse",
    "diamond": "rhombus",
    "cylinder": "shape=cylinder3;boundedLbl=1;backgroundOutline=1;size=12",
    "note": "shape=note;size=12;align=left;verticalAlign=top;spacingLeft=8;spacingTop=6",
    "icon": "shape=label;strokeColor=none;fillColor=none",
}

# 强调档 → 线宽。drawio 的 strokeWidth 是数值；Excalidraw 那边是 1/1.5/2 的花样，
# 这里取整数档（同一条语义轴，两边的画法各自适配自己的渲染器）。
EMPHASIS_STROKE_WIDTH = {"muted": 1, "normal": 2, "primary": 3, "critical": 2}


def _fmt_num(value: float) -> str:
    """格式化 XML 数值属性：整数去 `.0`，小数保留最多两位。"""
    rounded = round(float(value), 2)
    return str(int(rounded)) if rounded.is_integer() else f"{rounded:g}"


def _edge_stroke_width(edge: dict, by_id: dict[str, dict] | None, knobs: dict) -> float:
    """三档边线宽（与 Excalidraw 后端同语义，适配 draw.io 节点边框 1/2/3 档位）：
    - data / async / optional 或任一端 muted → 细线（基础 1 时为 1，基础 ≥2 时为 0.75x）
    - 普通边 → 中线（基础 1 时为 1.5，基础 ≥2 时为基础值）
    - 两端皆 primary → 主干加粗（基础 1 时为 2，基础 ≥2 时为 +0.5）
    """
    base = float(knobs.get("edge_width") or EDGE_STROKE_WIDTH)
    kind = edge.get("kind") or palette.DEFAULT_EDGE_KIND
    nodes = by_id or {}
    src_emph = (nodes.get(edge.get("from", "")) or {}).get("emphasis", palette.DEFAULT_EMPHASIS)
    dst_emph = (nodes.get(edge.get("to", "")) or {}).get("emphasis", palette.DEFAULT_EMPHASIS)
    if base <= 1.25:
        if kind in ("data", "async", "optional") or src_emph == "muted" or dst_emph == "muted":
            return 1.0
        if src_emph == "primary" and dst_emph == "primary":
            return 2.0
        return 1.5
    if kind in ("data", "async", "optional") or src_emph == "muted" or dst_emph == "muted":
        return max(1.0, round(base * 0.75, 2))
    if src_emph == "primary" and dst_emph == "primary":
        return round(base + 0.5, 2)
    return base


def escape_xml(text: object) -> str:
    """XML 文本属性转义。`&` 必须先换，否则会把后面造出来的实体再转一次。"""
    out = str(text if text is not None else "")
    out = out.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return out.replace('"', "&quot;").replace("'", "&#39;")


def label_value(lines: Any) -> str:
    """把**我们自己算好的折行**变成 drawio 的 value。

    为什么用显式 `<br>` 而不是交给 drawio 的 `whiteSpace=wrap` 再折一次：
    盒子尺寸本来就是按我们这份折行量出来的；交给 drawio 再折一遍，两边断行点不一样时
    字就压出框 —— 而「框与字对不上」正是这个 skill 反复吃过的那类亏。
    同一件几何量两遍必然漂移，所以**只量一遍**。

    ⚠️ 折行符要写成 `&lt;br&gt;`：这个 HTML 是放在 **XML 属性**里的，
    裸 `<` 会让整份文件解析失败（「打不开」而不是「画得不对」）。
    第一版就是裸 `<br>`，被 `check_drawio` 当场拦住 —— 那个自检存在的理由就是这个。
    """
    return "&lt;br&gt;".join(escape_xml(line) for line in lines if line != "")


def as_float(value: object, what: str) -> float:
    """折点坐标必须是数。上游给了坏数据就当场说清，别让它变成 NaN 写进文件。"""
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise SpecError(f"{what} 不是数：{value!r}") from exc


def stable_id(raw: str) -> str:
    """由内容派生的稳定 id：同一份规格重复生成，字节要一致（测试会断言）。"""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _cell(cell_id: str, value: str, style: str, geometry: str,
          *, vertex: bool = True, edge: bool = False,
          source: str | None = None, target: str | None = None,
          parent: str = "1") -> str:
    attrs = [f'id="{escape_xml(cell_id)}"', f'value="{value}"',
             f'style="{escape_xml(style)}"']
    if vertex:
        attrs.append('vertex="1"')
    if edge:
        attrs.append('edge="1"')
    if source:
        attrs.append(f'source="{escape_xml(source)}"')
    if target:
        attrs.append(f'target="{escape_xml(target)}"')
    attrs.append(f'parent="{escape_xml(parent)}"')
    return (f"        <mxCell {' '.join(attrs)}>\n"
            f"          {geometry}\n"
            f"        </mxCell>")


def _rect_geometry(x: float, y: float, width: float, height: float) -> str:
    return (f'<mxGeometry x="{round(x, 2)}" y="{round(y, 2)}" '
            f'width="{round(width, 2)}" height="{round(height, 2)}" as="geometry" />')


class Frame:
    """把画布坐标平移到 (PAGE_PAD, PAGE_PAD) 起，并记下内容的边界。

    为什么要平移：布局给的坐标是「相对自己的原点」的，可能负、也可能离原点很远。
    不平移的话 `<mxfile>` 的页尺寸要么裁掉内容、要么大得离谱 —— 而文件里到处是绝对坐标，
    与其在每处判正负，不如一开始就统一一次。

    `extra` 是标题那类**不属于布局**但要占画布的矩形：不算进来的话，标题会被页边裁掉。
    """

    def __init__(self, result: Any, regions: list[dict],
                 extra: list[tuple[float, float, float, float]] | None = None) -> None:
        rects = [(p.x, p.y, p.width, p.height) for p in result.placed.values()]
        rects += [(r["x"], r["y"], r["width"], r["height"]) for r in regions]
        rects += list(extra or [])
        self.min_x = min((r[0] for r in rects), default=0.0)
        self.min_y = min((r[1] for r in rects), default=0.0)
        self.max_x = max((r[0] + r[2] for r in rects), default=0.0)
        self.max_y = max((r[1] + r[3] for r in rects), default=0.0)
        self.dx = PAGE_PAD - self.min_x
        self.dy = PAGE_PAD - self.min_y
        self.width = self.max_x - self.min_x
        self.height = self.max_y - self.min_y

    def x(self, value: float) -> float:
        return value + self.dx

    def y(self, value: float) -> float:
        return value + self.dy

    def point(self, xy: tuple[float, float]) -> tuple[float, float]:
        return (self.x(xy[0]), self.y(xy[1]))


def load_icons(spec: dict, library_path: str | None = None, *, presentation=None):
    """解析规格里声明的 `.excalidrawlib` / 兼容内置图标，供 draw.io 以内联 SVG 渲染。"""
    wanted = {n["icon"] for n in spec.get("nodes", []) if n.get("icon")}
    if not wanted:
        return {}, {}, {}
    lookup: dict[str, list] = {}
    loaded_libs: dict[str, dict] = {}
    for name in sorted(wanted):
        lib_ref, _item = icons.split_library_ref(name)
        if lib_ref is None and sigils.is_builtin(name):
            lookup[name] = sigils.glyph(name, palette.CANVAS.get("text", "#1f2937"))
            continue
        try:
            elements, _src = icons.resolve_across_libraries(
                name, explicit_library=library_path, loaded=loaded_libs)
        except icons.LibraryError as exc:
            raise SpecError(f"图标解析失败：{exc}") from None
        lookup[name] = icons.glyph_only(elements)

    ctx = L.P.resolve(presentation)
    sizes: dict[str, tuple[float, float]] = {}
    heights: dict[str, float] = {}
    for node in spec.get("nodes", []):
        name = node.get("icon")
        if not name:
            continue
        elements = lookup[name]
        if node.get("shape") == "icon":
            want = round(L.ICON_NODE_HEIGHT * (ctx.node / 16.0), 2)
        else:
            text_box = tm.measure(node.get("label", ""),
                                  node.get("detail", "") if L.shows_node_detail(
                                      node, spec.get("detail", L.DEFAULT_DETAIL)) else "")
            want = icons.height_for(text_box.height)
        heights[node["id"]] = want
        width, height = icons.intrinsic_size(elements)
        scale = icons.fit_scale(elements, want)
        sizes[node["id"]] = (width * scale, height * scale)
    return lookup, sizes, heights


def node_cells(node: dict, placed, box, detail_level: str | None,
               frame: Frame, *, presentation=None, icon_src: list | None = None,
               icon_size: tuple[float, float] | None = None,
               style: dict | None = None) -> list[str]:
    """一个节点 = 主 `<UserObject>` +（非矩形带图标时的）锁定子图标 cell。

    矩形/圆角/胶囊带图标走原生 `shape=label`（左图右文左对齐）；
    椭圆/圆柱/便签/菱形带图标保留真实几何形状，并用 `parent="n-<id>"` 的子图标 cell
    固定在左侧，确保既有真实形状又不被 `shape=label` 覆盖，且拖动节点时图标随行。
    """
    kind = node.get("kind")
    emphasis = node.get("emphasis", palette.DEFAULT_EMPHASIS)
    shape_name = box.shape
    if shape_name not in SHAPE_STYLE:
        raise SpecError(
            f"节点 {node.get('id')!r} 的形状 {shape_name!r} 还没有 drawio 映射；"
            f"已有的：{'、'.join(sorted(SHAPE_STYLE))}")

    knobs = palette.knobs()
    text = box.text
    lines = list(text.lines)
    shown_detail = bool(node.get("detail")) and L.shows_node_detail(node, detail_level)
    if shown_detail:
        lines += list(text.detail_lines)

    label = label_value(lines)
    if shown_detail and L.P.resolve(presentation).preset != "fit":
        size = round(text.detail_font_size * knobs['font_scale'])
        label = (label_value(text.lines) + '&lt;br&gt;'
                 + f'&lt;span style=&quot;font-size:{size}px&quot;&gt;'
                 + label_value(text.detail_lines) + '&lt;/span&gt;')

    stroke_color = palette.stroke_for(kind, emphasis, node["id"])
    resolved_style = palette.resolve_style(style)
    icon_uri = None
    if icon_src:
        target_h = icon_size[1] if icon_size else (
            L.ICON_NODE_HEIGHT if shape_name == "icon" else icons.ICON_HEIGHT)
        icon_uri = icons.to_svg_data_uri(
            icon_src, target_height=target_h, stroke=stroke_color,
            canvas=palette.CANVAS["background"],
            colours=resolved_style.get("icons", "auto"),
        )

    child_cells: list[str] = []
    if shape_name == "icon":
        parts = ["shape=label", "whiteSpace=wrap", "html=1",
                 "strokeColor=none", "fillColor=none", "align=center",
                 f"fontSize={round(text.font_size * knobs['font_scale'])}",
                 f"fontFamily={knobs['font_family']}"]
        if icon_uri:
            iw = round(icon_size[0] if icon_size else L.ICON_NODE_HEIGHT)
            ih = round(icon_size[1] if icon_size else L.ICON_NODE_HEIGHT)
            parts += [f"image={icon_uri}", "imageAlign=center", "imageVerticalAlign=top",
                      "verticalAlign=bottom", f"imageWidth={iw}", f"imageHeight={ih}",
                      f"spacingTop={round(L.ICON_NODE_PAD_Y)}",
                      f"spacingBottom={round(L.ICON_NODE_PAD_Y)}"]
        parts += _font_colors(palette.CANVAS["text"])
    else:
        base_shape = _shape_style(shape_name, knobs, resolved_style)
        use_label_shape = bool(icon_uri and shape_name in ("rect", "round", "capsule"))
        use_child_icon = bool(icon_uri and not use_label_shape)
        if use_label_shape:
            iw = round(icon_size[0] if icon_size else icons.ICON_HEIGHT)
            ih = round(icon_size[1] if icon_size else icons.ICON_HEIGHT)
            pad_x = 10
            shape_part = (f"shape=label;{base_shape}" if base_shape else "shape=label")
            parts = [shape_part, "whiteSpace=wrap", "html=1",
                     "align=left", "verticalAlign=middle",
                     f"image={icon_uri}", "imageAlign=left", "imageVerticalAlign=middle",
                     f"imageWidth={iw}", f"imageHeight={ih}",
                     f"spacing={pad_x}",
                     f"spacingLeft={round(iw + L.ICON_GAP + pad_x)}",
                     f"spacingRight={pad_x}",
                     f"fillColor={palette.fill_for(kind, emphasis, node['id'])}",
                     f"strokeColor={stroke_color}",
                     f"strokeWidth={EMPHASIS_STROKE_WIDTH.get(emphasis, 2)}",
                     f"fontSize={round(text.font_size * knobs['font_scale'])}",
                     f"fontFamily={knobs['font_family']}"]
        else:
            parts = [base_shape, "whiteSpace=wrap", "html=1",
                     f"fillColor={palette.fill_for(kind, emphasis, node['id'])}",
                     f"strokeColor={stroke_color}",
                     f"strokeWidth={EMPHASIS_STROKE_WIDTH.get(emphasis, 2)}",
                     f"fontSize={round(text.font_size * knobs['font_scale'])}",
                     f"fontFamily={knobs['font_family']}"]
            if use_child_icon:
                iw = round(icon_size[0] if icon_size else icons.ICON_HEIGHT, 2)
                ih = round(icon_size[1] if icon_size else icons.ICON_HEIGHT, 2)
                if shape_name == "ellipse":
                    inset_x = max(18.0, round(placed.width * 0.11, 2))
                    inset_r = inset_x
                    top_off = 0.0
                elif shape_name == "cylinder":
                    inset_x = 12.0
                    inset_r = 10.0
                    top_off = 12.0
                elif shape_name == "diamond":
                    inset_x = max(20.0, round(placed.width * 0.20, 2))
                    inset_r = inset_x
                    top_off = 0.0
                else:  # note
                    inset_x = 10.0
                    inset_r = 14.0
                    top_off = 0.0
                parts += ["align=left", "verticalAlign=middle",
                          f"spacingLeft={round(inset_x + iw + L.ICON_GAP)}",
                          f"spacingRight={round(inset_r)}"]
                usable_h = max(ih, placed.height - top_off)
                iy = round(top_off + (usable_h - ih) / 2.0, 2)
                icon_style = ";".join([
                    "shape=image", f"image={icon_uri}", "imageAspect=1",
                    "strokeColor=none", "fillColor=none",
                    "movable=0", "resizable=0", "editable=0",
                    "selectable=0", "connectable=0",
                ])
                child_cells.append(_cell(
                    f"icon-{node['id']}", "", icon_style,
                    _rect_geometry(inset_x, iy, iw, ih),
                    parent=f"n-{node['id']}",
                ))
        parts += _font_colors(palette.text_for(kind, emphasis, node["id"]))
        stroke_kind = palette.stroke_style_of(resolved_style, shapes.stroke_style_for(shape_name))
        if stroke_kind == "dashed":
            parts.append("dashed=1")
        elif stroke_kind == "dotted":
            parts += ["dashed=1", "dashPattern=2 3"]
        line_mode = resolved_style.get("line", "straight")
        if line_mode == "sketch":
            parts += ["sketch=1", "curveFitting=1", "jiggle=2"]
        elif line_mode == "rough":
            parts += ["sketch=1", "curveFitting=1", "jiggle=3"]
    cell_style = ";".join(part for part in parts if part)

    geometry = _rect_geometry(frame.x(placed.x), frame.y(placed.y),
                              placed.width, placed.height)
    main_cell = _user_object(
        f"n-{node['id']}", label,
        # tooltip 拿 `detail`，但**档位说了不画就不放** —— `detail: executive`
        # 是用户对信息量的明示，不能从悬停里把它漏出去（声明了就得算数）。
        # 没 detail 时**不写 tooltip 属性**：那样 drawio 悬停会显示自定义属性
        # （“编辑数据”那几项），正好是“这个框是谁”这个问题的答案。
        tooltip=str(node.get("detail") or "") if shown_detail else "",
        props={"node_id": node["id"], "kind": str(kind),
               "group": str(node.get("group") or ""),
               "emphasis": str(emphasis),
               "level": palette.level_for(kind, emphasis)},
        style=cell_style, geometry=geometry)
    return [main_cell] + child_cells


def node_cell(node: dict, placed, box, detail_level: str | None,
              frame: Frame, *, presentation=None, icon_src: list | None = None,
              icon_size: tuple[float, float] | None = None,
              style: dict | None = None) -> str:
    """兼容旧单字符串返回接口（返回主节点 cell，必要时拼入子图标 cell）。"""
    return "\n".join(node_cells(
        node, placed, box, detail_level, frame,
        presentation=presentation, icon_src=icon_src,
        icon_size=icon_size, style=style,
    ))


def _shape_style(shape_name: str, knobs: dict, resolved_style: dict | None = None) -> str:
    """形状 → drawio style，并接入方案圆角与显式 `style.corners` 覆盖。

    `round` 的圆角幅度是方案的一部分（经典企业扁平 4%、工程文档风 8%、黑白/蓝图 0%）——
    若规格显式写了 `style.corners`（`sharp` / `round`），则在矩形/圆角矩形上覆盖方案默认值。
    胶囊的 `arcSize=50`（两端半圆）是形状身份，不跟着覆盖。
    """
    base = SHAPE_STYLE[shape_name]
    corners = (resolved_style or {}).get("corners", "shape")
    if shape_name in ("rect", "round") and corners != "shape":
        if corners == "sharp":
            return "rounded=0"
        if corners == "round":
            arc = max(knobs.get("arc") or 0, 8)
            return f"rounded=1;arcSize={arc}"
    if not base.startswith("rounded=1"):
        return base
    arc = knobs.get("arc") or 0          # `knobs()` 保证这里是 int（方案自己的数）
    if arc <= 0:
        return base.replace("rounded=1", "rounded=0") if "arcSize" not in base else base
    if shape_name == "capsule":
        return base                      # 胶囊的两端半圆不跟方案走
    return f"rounded=1;arcSize={arc}"


def _user_object(cell_id: str, label: str, *, tooltip: str, props: dict[str, str],
                 style: str, geometry: str) -> str:
    """drawio 的 `<UserObject>`：自带 id / label / tooltip 与自定义属性。

    ⚠️ 被它包住的 `<mxCell>` **不能再带 id** —— 身份在 UserObject 上。
    （官方格式如此；两个都带 id 会让 drawio 把图看成两个东西。）
    """
    attrs = [f'id="{escape_xml(cell_id)}"', f'label="{label}"']
    if tooltip:
        attrs.append(f'tooltip="{escape_xml(tooltip)}"')
    attrs += [f'{key}="{escape_xml(value)}"' for key, value in props.items() if value]
    return (f"        <UserObject {' '.join(attrs)}>\n"
            f'          <mxCell style="{escape_xml(style)}" vertex="1" parent="1">\n'
            f"          {geometry}\n"
            f"          </mxCell>\n"
            f"        </UserObject>")


def region_cells(region: dict, style: dict | None, frame: Frame,
                 parent: str = "1", *, polylines=None, presentation=None) -> list[str]:
    """一个区域 = 背景矩形 + 一个居中的标题 cell。

    标题用 `layout` 算好的那几样（折行 / 尺寸 / 位置），**不在这里重新量一遂** ——
    标题带的高度本来就是按那几个数算出来的，重量一次就可能对不上。

    区域是**背景装饰**，所以放在独立图层上并锁住（`parent` 指向那个图层）——
    手工编辑时最容易被拖歪的就是它们，而拖歪了整张图就散了。
    """
    level = region.get("level", "tint")
    if level not in palette.LEVELS:
        raise SpecError(f"区域 {region['id']!r} 的 level 不认识：{level!r}"
                        f"（可用 {sorted(palette.LEVELS)}；未知值判失败，不 fallback）")
    knobs = palette.knobs()
    resolved = palette.merge_style(palette.resolve_style(style), region.get("style"))
    colors = palette.group_colors(region["id"], level)
    # 圆角/虚实都走 palette 那两个解析器，判据与 Excalidraw 后端**逐字一致**：
    # 区域在那边默认是圆的（`corners: shape` → 形状默认 `{"type": 3}`），
    # 只有显式 `corners: sharp` 才是直角。第一版我硬写了 `rounded=0`，等于把默认值改掉。
    rounded = palette.roundness_of(resolved, {"type": 3}) is not None
    dashed = palette.stroke_style_of(resolved, "solid") == "dashed"
    arc = knobs.get("arc") or 0          # `knobs()` 保证这里是 int（方案自己的数）
    corner = f"rounded=1;arcSize={max(arc, 2)}" if (rounded and arc > 0) else "rounded=0"
    rect_style = ";".join([
        corner,
        "whiteSpace=wrap", "html=1",
        # 锁定：区域框是背景，拖歪了整张图就散了。`locked` 是 mxGraph 的样式键。
        "locked=1", "movable=0", "resizable=0", "editable=0",
        f"fillColor={colors['fill']}",
        f"strokeColor={colors['stroke']}",
        "strokeWidth=1",
        f"dashed={'1' if dashed else '0'}",
    ])
    cells = [_cell(f"region-{region['id']}", "", rect_style,
                   _rect_geometry(frame.x(region["x"]), frame.y(region["y"]),
                                  region["width"], region["height"]),
                   parent=parent)]
    if region.get("label"):
        label_style = ";".join([
            "text", "html=1", "align=center", "verticalAlign=middle",
            "rounded=1", "spacingLeft=6", "spacingRight=6",
            "strokeColor=none", f"fillColor={colors['fill']}",
            "locked=1", "movable=0", "resizable=0", "editable=0",
            # 标题的颜色走**层级描边色**（和 Excalidraw 后端同一个取值），
            # 不加粗 —— 那边的视觉重量来自字号（20，比节点大一步）与颜色，不是粗体。
            f"fontColor={colors['text']}",
            f"fontSize={round(region.get('label_size', L.REGION_LABEL_SIZE) * knobs['font_scale'])}",
            f"fontFamily={knobs['font_family']}",
        ])
        width = region["label_width"]
        label_x, label_y = region["label_x"] - width / 2.0, region["label_y"]
        if polylines:
            label_x, label_y, _ = _load_sibling("readable_routing").place_region_title(region, polylines)
        cells.append(_cell(
            f"region-label-{region['id']}", label_value(list(region["label_lines"])),
            label_style,
            _rect_geometry(frame.x(label_x),
                           frame.y(label_y), width,
                           region["label_height"]),
            parent=parent))
    return cells


def endpoint_fraction(point: tuple[float, float], placed) -> tuple[float, float]:
    """端点落在盒子的哪个比例位置（drawio 的 exitX/exitY 就是这么算的）。"""
    fx = (point[0] - placed.x) / placed.width if placed.width else 0.5
    fy = (point[1] - placed.y) / placed.height if placed.height else 0.5
    return (min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0))


def edge_path(edge: dict, placed: dict) -> tuple[str, str, tuple, tuple, list]:
    """把一条边的折线拆成 drawio 要的形状：源、目标、出口比例、入口比例、中间折点。

    **端点归属靠测量，不靠 `reversed` 标记**：折线是从哪个盒子上出来的，量一下就知道。
    信一个可能被上游改动的布尔量，出问题时很难查。
    """
    raw = edge.get("points") or []
    pts = [(as_float(x, f"边 {edge.get('from')}→{edge.get('to')} 的折点 x"),
            as_float(y, f"边 {edge.get('from')}→{edge.get('to')} 的折点 y"))
           for x, y in raw]
    if len(pts) < 2:
        raise SpecError(f"边 {edge.get('from')}→{edge.get('to')} 的折线少于两个点")
    src, dst = edge["from"], edge["to"]

    def dist(point: tuple[float, float], node: str) -> float:
        p = placed[node]
        cx, cy = p.x + p.width / 2.0, p.y + p.height / 2.0
        return (point[0] - cx) ** 2 + (point[1] - cy) ** 2

    if dist(pts[0], src) > dist(pts[0], dst):        # 折线是反着走的
        pts = list(reversed(pts))
    return (src, dst,
            endpoint_fraction(pts[0], placed[src]),
            endpoint_fraction(pts[-1], placed[dst]),
            pts[1:-1])


def edge_label(edge: dict, detail_level: str | None) -> str | None:
    """边上的字。判据与 Excalidraw 后端**逐条一致**：

    - `executive` 档丢掉用户写的标签（摘要不堆细节）
    - `diagnostic` 档给非默认 kind 的边补上中文说明（虚线看不出是异步还是可选）
    - 默认 kind（同步调用）不补 —— 实线加箭头方向已经说明了，再写一遍是零信息量
    """
    if not L.shows_edge_label(edge, detail_level):
        return None
    if edge.get("label"):
        return str(edge["label"])
    return edge_kind_label(edge, detail_level)


def edge_kind_label(edge: dict, level: str | None) -> str | None:
    """与 `emit_excalidraw.edge_kind_label` 同一条规则（这里单独实现，避免后端互相 import）。"""
    if level != "diagnostic":
        return None
    kind = edge.get("kind") or palette.DEFAULT_EDGE_KIND
    if kind == palette.DEFAULT_EDGE_KIND:
        return None
    return palette.EDGE_KINDS.get(kind, {}).get("zh")


def _drawio_edge_routing_parts(edge_routing: str, inner: list) -> list[str]:
    """把 style.edges 映射为 draw.io 的连线路由与倒角样式。"""
    if edge_routing == "curved":
        if len(inner) <= 1:
            return ["edgeStyle=none", "curved=1", "rounded=1"]
        return ["edgeStyle=orthogonalEdgeStyle", "curved=1", "rounded=1", "jettySize=auto", "orthogonalLoop=1"]
    if edge_routing == "straight":
        return ["edgeStyle=none", "rounded=0"]
    if edge_routing == "sharp":
        return ["edgeStyle=orthogonalEdgeStyle", "rounded=0", "jettySize=auto", "orthogonalLoop=1"]
    # 默认 rounded：正交路线 + 12px 柔和圆角 + 自动端点防锯齿短腿
    return ["edgeStyle=orthogonalEdgeStyle", "rounded=1", "arcSize=12", "jettySize=auto", "orthogonalLoop=1"]


def _orient_polyline(edge: dict, placed: dict) -> list[tuple[float, float]]:
    """把边的折线按 `from -> to` 顺序排正，使参数坐标 -1 恒对应起点、+1 恒对应终点。"""
    pts = [(float(x), float(y)) for x, y in (edge.get("points") or [])]
    if len(pts) < 2:
        return pts
    src, dst = edge["from"], edge["to"]
    ps, pd = placed.get(src), placed.get(dst)
    if ps is None or pd is None:
        return pts
    cs = (ps.x + ps.width / 2.0, ps.y + ps.height / 2.0)
    cd = (pd.x + pd.width / 2.0, pd.y + pd.height / 2.0)
    if (pts[0][0] - cs[0]) ** 2 + (pts[0][1] - cs[1]) ** 2 > (pts[0][0] - cd[0]) ** 2 + (pts[0][1] - cd[1]) ** 2:
        pts.reverse()
    return pts


def _project_label_to_edge(pts: list[tuple[float, float]], lx: float, ly: float
                           ) -> tuple[float, float, float, float]:
    """将标签中心 (lx, ly) 投影到折线上，返回 (rel_x, perp_y, dx, dy)：
    - `rel_x` ∈ [-0.85, 0.85] 为 draw.io `<mxGeometry x=... relative="1">` 沿边参数位置
    - `perp_y` 为有符号法向像素偏移（用于 fit 档免 `<mxPoint as="offset"/>` 定位）
    - `(dx, dy)` 为相对投影点的像素偏移（用于显式预设的 `<mxPoint as="offset"/>`）
    """
    seg_lens = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    total = sum(seg_lens)
    if total <= 1e-6:
        return (0.0, 0.0, 0.0, 0.0)
    best_dist2 = float("inf")
    best_s = total / 2.0
    best_proj = pts[0]
    best_perp = 0.0
    acc = 0.0
    for (ax, ay), (bx, by), slen in zip(pts, pts[1:], seg_lens):
        if slen <= 1e-6:
            continue
        vx, vy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((lx - ax) * vx + (ly - ay) * vy) / (slen * slen)))
        px, py = ax + t * vx, ay + t * vy
        d2 = (lx - px) ** 2 + (ly - py) ** 2
        if d2 < best_dist2:
            best_dist2 = d2
            best_s = acc + t * slen
            best_proj = (px, py)
            # 法向符号：左手侧为负、右手侧为正，符合 mxGraph 边标签 y 偏移习惯
            cross = (vx * (ly - py) - vy * (lx - px)) / slen
            best_perp = max(-18.0, min(18.0, cross))
        acc += slen
    rel_x = max(-0.85, min(0.85, (2.0 * best_s / total) - 1.0))
    return (round(rel_x, 3), round(best_perp, 2),
            round(lx - best_proj[0], 2), round(ly - best_proj[1], 2))


def edge_cell(edge: dict, index: int, placed: dict,
              detail_level: str | None, frame: Frame, *, presentation=None,
              label_offset=None, label_pos: tuple[float, float] | None = None,
              style: dict | None = None, by_id: dict[str, dict] | None = None) -> str:
    src, dst, (ex, ey), (nx, ny), inner = edge_path(edge, placed)
    kind = edge.get("kind") or palette.DEFAULT_EDGE_KIND
    spec = palette.EDGE_KINDS.get(kind, palette.EDGE_KINDS[palette.DEFAULT_EDGE_KIND])
    label = edge_label(edge, detail_level)
    edge_routing = palette.edge_style_of(style)

    knobs = palette.knobs()
    stroke_w = _edge_stroke_width(edge, by_id, knobs)
    style_parts = [
        *_drawio_edge_routing_parts(edge_routing, inner),
        "html=1",
        f"endArrow={knobs.get('arrow') or 'classic'}", "endFill=1",
        f"strokeColor={palette.edge_stroke_for(edge)}",
        f"strokeWidth={_fmt_num(stroke_w)}",
        f"dashed={'1' if spec['style'] == 'dashed' else '0'}",
    ]
    style_parts += _font_colors(palette.CANVAS["text"])
    if label:
        style_parts += [f"fontSize={round(L.P.resolve(presentation).detail * (knobs.get('font_scale') or 1.0))}",
                        f"fontFamily={knobs['font_family']}",
                        f"labelBackgroundColor={palette.CANVAS['background']}"]
    else:
        style_parts.append("noLabel=1")
    style_parts += [
        # Layout ports use bounding boxes. Project them to the actual shape's
        # outline so diamond/ellipse connections do not float in empty space.
        f"exitX={round(ex, 4)}", f"exitY={round(ey, 4)}", "exitPerimeter=1",
        f"entryX={round(nx, 4)}", f"entryY={round(ny, 4)}", "entryPerimeter=1",
    ]
    geom_attrs = []
    if label and label_pos is not None:
        rx, ry = label_pos
        if abs(rx) >= 0.01:
            geom_attrs.append(f'x="{round(rx, 3)}"')
        if abs(ry) >= 0.5:
            geom_attrs.append(f'y="{round(ry, 2)}"')
    geom_attrs.append('relative="1" as="geometry"')
    geom_open = f"<mxGeometry {' '.join(geom_attrs)}>"
    children: list[str] = []
    if inner:
        moved = [frame.point(point) for point in inner]
        points = "".join(f'<mxPoint x="{round(x, 2)}" y="{round(y, 2)}" />'
                         for x, y in moved)
        children.append(f'<Array as="points">{points}</Array>')
    if label and label_offset is not None:
        children.append(
            f'<mxPoint x="{round(label_offset[0], 2)}" y="{round(label_offset[1], 2)}" as="offset" />'
        )
    if children:
        geometry = geom_open + "".join(children) + "</mxGeometry>"
    else:
        geometry = geom_open[:-1] + " />"

    return _cell(f"e-{index}", label_value([label]) if label else "", ";".join(style_parts),
                 geometry, vertex=False, edge=True,
                 source=f"n-{src}", target=f"n-{dst}")


def sequence_lifeline_cell(node_id: str, placed: Any, bottom_y: float, frame: Frame) -> str:
    """draw.io 时序图参与者竖直虚线生命线。"""
    cx = frame.x(placed.x + placed.width / 2.0)
    y0 = frame.y(placed.y + placed.height)
    y1 = frame.y(bottom_y)
    style = ";".join([
        "endArrow=none", "dashed=1", "dashPattern=6 4", "html=1",
        f"strokeColor={palette.frame_stroke('tint')}", "strokeWidth=1.5",
    ])
    geometry = (
        '<mxGeometry relative="1" as="geometry">'
        f'<mxPoint x="{round(cx, 2)}" y="{round(y0, 2)}" as="sourcePoint" />'
        f'<mxPoint x="{round(cx, 2)}" y="{round(y1, 2)}" as="targetPoint" />'
        '</mxGeometry>'
    )
    return _cell(f"lifeline-{node_id}", "", style, geometry, vertex=False, edge=True)


def sequence_edge_cell(edge: dict, index: int, detail_level: str, frame: Frame,
                       *, presentation=None, lifeline_xs: list[float] | None = None,
                       by_id: dict[str, dict] | None = None) -> str:
    """draw.io 时序图水平消息箭头（绝对起止坐标 + 跨生命线净空标签避让 + 自调用右置标签）。"""
    pts = edge["points"]
    kind = edge.get("kind") or palette.DEFAULT_EDGE_KIND
    spec = palette.EDGE_KINDS.get(kind, palette.EDGE_KINDS[palette.DEFAULT_EDGE_KIND])
    label = edge_label(edge, detail_level)
    knobs = palette.knobs()
    ctx = L.P.resolve(presentation)
    is_self = (edge.get("from") == edge.get("to") and len(pts) >= 4)
    stroke_w = _edge_stroke_width(edge, by_id, knobs)
    style_parts = [
        "edgeStyle=none" if len(pts) == 2 else "edgeStyle=orthogonalEdgeStyle;rounded=0",
        "html=1",
        f"endArrow={knobs.get('arrow') or 'classic'}", "endFill=1",
        f"strokeColor={palette.edge_stroke_for(edge)}",
        f"strokeWidth={_fmt_num(stroke_w)}",
        f"dashed={'1' if spec['style'] == 'dashed' else '0'}",
    ]
    style_parts += _font_colors(palette.CANVAS["text"])
    if label:
        style_parts += [
            f"fontSize={round(ctx.detail * (knobs.get('font_scale') or 1.0))}",
            f"fontFamily={knobs['font_family']}",
            f"labelBackgroundColor={palette.CANVAS['background']}",
        ]
        if is_self:
            style_parts += ["align=left", "verticalAlign=middle", "spacingLeft=4"]
        else:
            style_parts.append("verticalAlign=bottom")
    else:
        style_parts.append("noLabel=1")

    sx, sy = frame.point(pts[0])
    tx, ty = frame.point(pts[-1])
    inner_xml = ""
    if len(pts) > 2:
        inner_pts = "".join(
            f'<mxPoint x="{round(frame.x(p[0]), 2)}" y="{round(frame.y(p[1]), 2)}" />'
            for p in pts[1:-1]
        )
        inner_xml = f'<Array as="points">{inner_pts}</Array>'

    # 跨多条生命线的水平消息：若居中会压到中间生命线，把参数位置 x 移到最宽净空子跨度中点
    rel_x_attr = ""
    if label and not is_self and len(pts) == 2 and lifeline_xs:
        x0, x1 = float(pts[0][0]), float(pts[-1][0])
        lo_x, hi_x = sorted((x0, x1))
        span = x1 - x0
        if abs(span) > 1e-6:
            width = tm.weighted_units(label) * ctx.detail
            cx = (lo_x + hi_x) / 2.0
            inner_lx = sorted(lx for lx in lifeline_xs if lo_x + 1.0 < lx < hi_x - 1.0)
            if inner_lx and any(cx - width / 2.0 - 6.0 <= lx <= cx + width / 2.0 + 6.0 for lx in inner_lx):
                cuts = [lo_x] + inner_lx + [hi_x]
                spans = sorted(zip(cuts, cuts[1:]), key=lambda ab: -(ab[1] - ab[0]))
                for sa, sb in spans:
                    cand_cx = (sa + sb) / 2.0
                    if cand_cx - width / 2.0 >= sa + 6.0 and cand_cx + width / 2.0 <= sb - 6.0:
                        rel_x = max(-0.85, min(0.85, 2.0 * (cand_cx - x0) / span - 1.0))
                        if abs(rel_x) >= 0.01:
                            rel_x_attr = f'x="{round(rel_x, 3)}" '
                        break

    if label and is_self:
        offset_xml = '<mxPoint x="10" y="0" as="offset" />'
    elif label and len(pts) == 2:
        offset_xml = '<mxPoint x="0" y="-6" as="offset" />'
    else:
        offset_xml = ""
    geometry = (
        f'<mxGeometry {rel_x_attr}relative="1" as="geometry">'
        f'<mxPoint x="{round(sx, 2)}" y="{round(sy, 2)}" as="sourcePoint" />'
        f'<mxPoint x="{round(tx, 2)}" y="{round(ty, 2)}" as="targetPoint" />'
        f'{inner_xml}{offset_xml}</mxGeometry>'
    )
    return _cell(f"e-{index}", label_value([label]) if label else "", ";".join(style_parts),
                 geometry, vertex=False, edge=True)


def content_bounds(result: Any, regions: list[dict]) -> tuple[float, float, float, float]:
    """内容的包围盒（只算布局的东西，不算标题）。标题要靠它居中、要靠它往上让。"""
    rects = [(p.x, p.y, p.width, p.height) for p in result.placed.values()]
    rects += [(r["x"], r["y"], r["width"], r["height"]) for r in regions]
    if not rects:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[0] + r[2] for r in rects), max(r[1] + r[3] for r in rects))


def _title_lines(title: str, bounds: tuple[float, float, float, float] | None, ctx: Any) -> list[str]:
    """画布感知的标题折行（与 `emit_excalidraw.title_element` 同源公式，保证两后端折行一致）。"""
    canvas_w = max(0.0, bounds[2] - bounds[0]) if bounds else 0.0
    if canvas_w > 0:
        max_w = max(tm.LARGEST_CLASS[1] * ctx.title, canvas_w * 0.80)
        max_units = max(tm.LARGEST_CLASS[1], max_w / max(ctx.title, 1.0))
        lines, _forced = tm.wrap_balanced(title, max_units)
        return list(lines)
    return list(tm.measure(title, "", font_size=ctx.title).lines)


def title_rect(title: str | None, bounds: tuple[float, float, float, float], *, presentation=None
               ) -> tuple[float, float, float, float] | None:
    """图标题的矩形：居中于内容上方，离内容顶边 `ctx.title_gap`。

    **与 Excalidraw 后端同一条算法、同一个常数、同一份字号**（见 `layout.TITLE_GAP`）。
    标题不参与布局，y 可以是负的。
    """
    ctx = L.P.resolve(presentation)
    if not title:
        return None
    lines = _title_lines(title, bounds, ctx)
    width = max([tm.weighted_units(line) for line in lines] or [0.0]) * ctx.title
    height = len(lines) * ctx.title * tm.LINE_HEIGHT
    left, top, right = bounds[0], bounds[1], bounds[2]
    return (left + (right - left) / 2.0 - width / 2.0,
            top - ctx.title_gap - height, width, height)


def title_cell(title: str, rect: tuple[float, float, float, float],
               frame: Frame, *, presentation=None,
               bounds: tuple[float, float, float, float] | None = None) -> str:
    """标题是一个**自由文字** cell（不属于任何形状）。

    ⚠️ 必须画在画布上，不能只写进 `<diagram name=...>` —— 那只是页签的名字，
    导出的 PNG/PDF 上根本没有它。跨后端一致性测试就是这么发现本文件漏了标题的：
    Excalidraw 侧 6/6 张图都有标题，drawio 侧一张都没有。
    """
    ctx = L.P.resolve(presentation)
    lines = _title_lines(title, bounds, ctx)
    knobs = palette.knobs()
    style = ";".join([
        "text", "html=1", "align=center", "verticalAlign=middle",
        "strokeColor=none", "fillColor=none",
        # 锁住：标题是 chrome，被拖歪了很难发现（但保持可编辑 —— 改字是正当需求）
        "locked=1", "movable=0", "resizable=0",
        f"fontColor={palette.CANVAS['text']}",
        f"fontSize={round(ctx.title * (knobs.get('font_scale') or 1.0))}",
        f"fontFamily={knobs['font_family']}",
    ])
    return _cell("diagram-title", label_value(lines), style,
                 _rect_geometry(frame.x(rect[0]), frame.y(rect[1]),
                                rect[2], rect[3]))


def card_cells(laid: list[dict], knobs: dict, frame: Frame | None = None, *, presentation=None) -> list[str]:
    """结论卡片 → drawio 单元格（圆角虚线框，标题加粗 + 条目列表）。

    几何（行/列/尺寸）来自 `layout.card_rows` —— 与 Excalidraw 后端**同一份推导**，
    这边只做序列化。标题用 `&lt;b&gt;` 加粗：`html=1` 下与 `&lt;br&gt;` 同一套机制。
    """
    ctx = L.P.resolve(presentation)
    cells: list[str] = []
    for card in laid:
        # Two encoding layers: plain text inside HTML, then HTML inside XML.
        title = '<br>'.join(html.escape(l) for l in card['title_lines'])
        items = '<br>'.join(html.escape(l) for l in card['item_lines'])
        size = round(ctx.node * (knobs.get('font_scale') or 1.0))
        content = (f'<div style="text-align:left;white-space:nowrap;">'
                   f'<div style="font-size:{size}px;line-height:{tm.LINE_HEIGHT};'
                   f'margin-bottom:{L.CARD_PAD_Y}px;"><b>{title}</b></div>'
                   f'<div style="line-height:{L.CARD_ITEM_LINE_HEIGHT};">{items}</div></div>')
        style = ";".join([
            "rounded=1", "arcSize=8", "dashed=1", "html=1",
            "align=left", "verticalAlign=top",
            f"spacingLeft={round(L.CARD_PAD_X)}", f"spacingRight={round(L.CARD_PAD_X)}",
            f"spacingTop={round(L.CARD_PAD_Y)}", f"spacingBottom={round(L.CARD_PAD_Y)}",
            f"fillColor={palette.LEVELS['tint']['fill']}",
            f"strokeColor={palette.frame_stroke('tint')}",
            "strokeWidth=1",
            f"fontSize={round(ctx.detail * (knobs.get('font_scale') or 1.0))}",
            f"fontFamily={knobs['font_family']}",
            *_font_colors(palette.text_for_level("tint")),
        ])
        cells.append(_cell(f"card-{card['index']}", escape_xml(content), style,
                           _rect_geometry(frame.x(card["x"]) if frame else card["x"],
                                          frame.y(card["y"]) if frame else card["y"],
                                          card["width"], card["height"])))
    return cells


def build_page(spec: dict, result: Any, boxes: dict,
               detail_level: str | None = None, *, presentation=None,
               icon_lookup: dict | None = None, icon_sizes: dict | None = None) -> str:
    """一页 = 一个 `<diagram>` 块（含它自己的 mxGraphModel）。

    页尺寸与背景都是**每页各算**的 —— 多页文件里每张图的宽高差很远，
    共用一套页尺寸会让每页都留一大片空白。
    """
    ctx = L.P.resolve(presentation)
    style = palette.resolve_style(spec.get("style"))
    level = detail_level if detail_level is not None else spec.get("detail", L.DEFAULT_DETAIL)
    is_sequence = (spec.get("type") == "sequence")
    lifeline_bottom = (L.sequence_lifeline_bottom(result.real_nodes(), result.edges)
                       if is_sequence else None)
    regions = L.region_boxes(spec, result.placed, boxes, presentation=ctx)
    if is_sequence and lifeline_bottom is not None and regions:
        min_top = min(r["y"] for r in regions)
        regions = [
            {**r, "y": min_top,
             "label_y": round(min_top + (r["label_y"] - r["y"]), 2),
             "height": round(max(r["height"], lifeline_bottom + L.REGION_PAD - min_top), 2)}
            for r in regions
        ]
    title = spec.get("title")
    bounds = content_bounds(result, regions)
    if is_sequence and lifeline_bottom is not None:
        bounds = (bounds[0], bounds[1], bounds[2], max(bounds[3], lifeline_bottom))
    rect = title_rect(title, bounds, presentation=ctx)
    cards = L.card_rows(spec, bounds[0], bounds[2], bounds[3], presentation=ctx)
    card_rects = [(c["x"], c["y"], c["width"], c["height"]) for c in cards]
    extra_rects = [r for r in ([rect] if rect else []) + card_rects if r]
    if is_sequence and lifeline_bottom is not None:
        extra_rects.append((bounds[0], bounds[1], max(1.0, bounds[2] - bounds[0]),
                            max(1.0, lifeline_bottom - bounds[1])))
    frame = Frame(result, regions, extra_rects)

    by_id = {node["id"]: node for node in spec.get("nodes", [])}
    lines = [e["points"] for e in result.edges]
    router = _load_sibling("readable_routing") if not is_sequence else None
    keepouts = [(p.x, p.y, p.width, p.height) for p in result.real_nodes().values()]
    label_lines: list = []
    if router:
        for region in regions:
            if region.get("label"):
                x, y, _ = router.place_region_title(region, lines)
                keepouts.append((x, y, region["label_width"], region["label_height"]))
        label_lines = lines + router.frame_lines(regions)
    body: list[str] = []
    # 区域先进：drawio 里**后面的元素压在前面的上面**，所以背景必须先写。
    for region in regions:
        body += region_cells(region, style, frame, parent=REGION_LAYER,
                             polylines=lines if not is_sequence else None,
                             presentation=ctx)
    lifeline_xs: list[float] = []
    if is_sequence and lifeline_bottom is not None:
        for node_id in by_id:
            placed = result.placed.get(node_id)
            if placed is not None:
                lifeline_xs.append(placed.x + placed.width / 2.0)
                body.append(sequence_lifeline_cell(node_id, placed, lifeline_bottom, frame))
    for node_id, placed in result.placed.items():
        if node_id not in by_id:
            continue          # 虚节点（为折线插入的），drawio 里不需要画出来
        node = by_id[node_id]
        icon_name = node.get("icon")
        icon_src = (icon_lookup or {}).get(icon_name) if icon_name else None
        icon_size = (icon_sizes or {}).get(node_id) if icon_name else None
        body += node_cells(node, placed, boxes[node_id], level, frame,
                           presentation=ctx, icon_src=icon_src,
                           icon_size=icon_size, style=style)
    for index, edge in enumerate(result.edges):
        if is_sequence:
            body.append(sequence_edge_cell(edge, index, level, frame,
                                           presentation=ctx,
                                           lifeline_xs=lifeline_xs, by_id=by_id))
            continue
        offset = None
        label_pos = None
        label = edge_label(edge, level)
        if router and label:
            size = ctx.detail * (palette.knobs().get("font_scale") or 1.0)
            width, height = tm.weighted_units(label) * size, size * tm.LINE_HEIGHT
            pts_e = _orient_polyline(edge, result.placed)
            edge_len = sum(math.dist(a, b) for a, b in zip(pts_e, pts_e[1:]))
            src_box = boxes.get(edge["from"])
            prefer_src = bool((src_box is not None and getattr(src_box, "shape", None) == "diamond")
                              or edge_len > 450.0)
            x, y, _ = router.place_label(pts_e, width, height, label_lines, keepouts,
                                         prefer_source=prefer_src)
            rel_x, perp_y, dx, dy = _project_label_to_edge(pts_e, x + width / 2.0, y + height / 2.0)
            if ctx.preset != "fit":
                label_pos = (rel_x, 0.0)
                offset = (dx, dy)
            else:
                label_pos = (rel_x, perp_y)
            keepouts.append((x, y, width, height))
        body.append(edge_cell(edge, index, result.placed, level, frame,
                              presentation=ctx, label_offset=offset,
                              label_pos=label_pos, style=style, by_id=by_id))
    body += card_cells(cards, palette.knobs(), frame, presentation=ctx)
    if rect and title:
        # 标题最后加：和 Excalidraw 侧一样画在最上层（它是 chrome，不是内容）
        body.append(title_cell(title, rect, frame, presentation=ctx, bounds=bounds))

    page_width = max(PAGE_WIDTH, frame.width + PAGE_PAD * 2)
    page_height = max(PAGE_HEIGHT, frame.height + PAGE_PAD * 2)
    model = (
        '        <mxGraphModel dx="800" dy="600" grid="0" gridSize="10" guides="1" '
        'tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" '
        f'pageWidth="{round(page_width)}" pageHeight="{round(page_height)}" '
        f'background="{palette.CANVAS["background"]}" '
        'math="0" shadow="0">\n'
        "          <root>\n"
        f"{ROOT_CELL}\n"
        + "\n".join(body) + "\n"
        "          </root>\n"
        "        </mxGraphModel>"
    )
    # 页签名：没写 title 就退到图型名（drawio 的页签总得有个名字）。
    page_name = str(title or spec.get("type") or "diagram")
    diagram_id = stable_id(page_name + json.dumps(sorted(by_id), ensure_ascii=False))
    return (f'  <diagram id="{diagram_id}" name="{escape_xml(page_name)}">\n'
            f"{model}\n"
            "  </diagram>")


def build_file(pages: list[str]) -> str:
    """把 N 页拼成一个 `.drawio`。

    **一个文件多页**是 draw.io 的原生能力（底部一排页签，像 Excel 的工作表）：
    十张图一个文件，比十个文件好用得多；导出时还能选整本或只导当前页。
    """
    body = "\n".join(pages)
    return (XML_DECL
            + '<mxfile host="diagram-authoring" agent="diagram-authoring" '
              'version="24.0.0" type="device">\n'
            + f"{body}\n"
            + "</mxfile>\n")


def build_model(spec: dict, result: Any, boxes: dict,
                detail_level: str | None = None) -> str:
    """单页文件的便捷入口（= `build_file([build_page(...)])`）。"""
    return build_file([build_page(spec, result, boxes, detail_level)])


def _font_colors(color: str) -> list[str]:
    # Light legacy diagrams preserve their serialized defaults. Custom designs
    # and legacy dark schemes must explicitly color all text, including edges.
    if palette.has_custom_colors() or palette.relative_luminance(palette.CANVAS["background"]) < .2:
        return [f"fontColor={color}"]
    return []


def emit_page(spec: dict, *, params: dict | None = None, scheme: str | None = None,
              seeds: dict[str, str] | None = None, library: str | None = None,
              quality: str = "standard", preset: str = "fit", colors=None) -> tuple[str, Any, Any, list]:
    """跑完整条流水线并返回 XML。**校验有阻塞项就不出图。**

    顺序与 Excalidraw 后端**逐条一致**（validate → layout → check → 落笔）：
    出图是最后一步，前一步不过就不该走到这里。

    `quality`：showcase 档在调参试尽后把结构类软项升级为阻塞
    （见 `check_layout.Outcome.promote`），与 Excalidraw 后端同一条语义。
    """
    validator = _load_sibling("validate_spec")
    report = validator.validate(spec)
    if getattr(report, "errors", None):
        detail = "\n".join(f"  - {e.line() if hasattr(e, 'line') else e}"
                           for e in report.errors)
        raise SpecError(f"规格不通过，没有出图：\n{detail}")

    # **选后端 = 选画法**：Excalidraw 走方向系统（手绘 + 植物/杂志…那五套），
    # drawio 走自己的配色方案（4 个种子色 + 交付件配比）。两者共用的是**语义档位**。
    if colors is not None and seeds:
        raise ValueError("--colors 与 --seed 不同时使用；请在项目配色文件内修改颜色")
    palette.use_backend("drawio", scheme=scheme, mood=spec.get("mood"),
                        visual=spec.get("visual"), seeds=seeds)
    if colors is not None:
        palette.use_colors(colors, spec=spec)

    ctx = L.P.resolve(preset)
    icon_lookup, icon_sizes, _icon_heights = load_icons(spec, library, presentation=ctx)
    boxes = L.boxes_from_spec(spec, icon_sizes, presentation=ctx)
    result, outcome, attempts = _load_sibling("check_layout").layout_with_retry(
        spec, boxes, ctx.layout_params(params), **({"presentation": ctx} if preset != "fit" else {}))
    # showcase 升级在调参之后（与 Excalidraw 后端同一条语义）。
    outcome = outcome.promote(quality)
    if outcome.blocking:
        return "", result, outcome, attempts
    page = build_page(spec, result, boxes, presentation=ctx,
                      icon_lookup=icon_lookup, icon_sizes=icon_sizes)
    if preset != "fit":
        review = _load_sibling("check_presentation")
        assessment = review.assess(review.drawio(build_file([page])), preset)
        L.P.add_findings(assessment, outcome, _load_sibling("check_layout").Issue)
    return page, result, outcome, attempts


def emit(spec: dict, *, params: dict | None = None, scheme: str | None = None,
         seeds: dict[str, str] | None = None, library: str | None = None,
         quality: str = "standard", preset: str = "fit", colors=None) -> tuple[str, Any, Any, list]:
    """单份规格 → 整个 `.drawio` 文件（一页）。多份请用 `build_file` 拼。"""
    page, result, outcome, attempts = emit_page(spec, params=params, scheme=scheme,
                                                seeds=seeds, library=library,
                                                quality=quality, preset=preset, colors=colors)
    return (build_file([page]) if page else ""), result, outcome, attempts


def _atomic_write(path: str, payload: str) -> None:
    """先写同目录临时文件，再原子换入 —— 目标路径上要么是旧版、要么是完整新版。
    与 Excalidraw 后端同一个办法（同目录临时文件 + 原子换入）。"""
    tmp = os.path.join(os.path.dirname(os.path.abspath(path)),
                       f".{os.path.basename(path)}.tmp-{os.getpid()}")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="规格 → .drawio（不压缩的 mxGraph XML；多份规格 = 多页）")
    ap.add_argument("spec", nargs="+",
                    help="一份或多份 *.diagram.json（多份 = 一个文件多页）")
    ap.add_argument("-o", "--out", help="输出路径（单份 .source/name.diagram.json → 上级 name.drawio；其他输入只换后缀）")
    ap.add_argument("--scheme",
                    help="配色方案（默认 " + palette.DEFAULT_SCHEME + "）；可选："
                         + "、".join(palette.available_schemes()))
    ap.add_argument("--seed", action="append", metavar="键=#RRGGBB",
                    help="在选定方案之上改种子色，可重复：canvas / ink / accent / critical。"
                         "例如 --seed accent=#0B5FFF")
    ap.add_argument("--colors", help="项目配色 JSON；覆盖 scheme 的颜色，保留其字体与线型")
    ap.add_argument("--library", help=".excalidrawlib 素材库路径或本地缓存库名（不传时自动扫描缓存库）")
    ap.add_argument("--preset", choices=L.P.NAMES, default="fit", help="生成字号与间距场景；fit 保持旧默认")
    ap.add_argument("--quality", choices=("standard", "showcase"), default="standard",
                    help="showcase=交付档：结构类软项升级为阻塞，有残留就不出图")
    ap.add_argument("--stdout", action="store_true", help="打到标准输出，不写文件")
    args = ap.parse_args(argv)

    if len(args.spec) > 1 and not args.out:
        print("多份规格要显式指定 -o：页数多了之后，用第一份的名字当输出名会很难预料",
              file=sys.stderr)
        return 2

    seeds: dict[str, str] = {}
    for item in args.seed or []:
        key, _, value = str(item).partition("=")
        if not value:
            print(f"--seed 要写成 键=#RRGGBB 的形式，收到的是 {item!r}", file=sys.stderr)
            return 2
        seeds[key.strip()] = value.strip()

    pages: list[str] = []
    node_total = edge_total = 0
    for path in args.spec:
        try:
            with open(path, encoding="utf-8") as fh:
                spec = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"读不到规格 {path}：{exc}", file=sys.stderr)
            return 2
        try:
            page, _result, outcome, attempts = emit_page(spec, scheme=args.scheme,
                                                         seeds=seeds, library=args.library,
                                                         quality=args.quality, preset=args.preset, colors=args.colors)
        except (SpecError, KeyError, ValueError, OSError) as exc:
            print(f"{path}：{exc}", file=sys.stderr)
            return 1
        if outcome.blocking:
            print(f"✗ {path} 的布局有阻塞项，没有出图（试了 {len(attempts)} 组参数）：",
                  file=sys.stderr)
            for issue in outcome.issues:
                print(f"  - {issue}", file=sys.stderr)
            return 1
        for issue in outcome.issues:
            if issue.check == "presentation":
                print(f"观看检查：{issue}", file=sys.stderr)
        pages.append(page)
        node_total += len(spec.get("nodes", []))
        edge_total += len(spec.get("edges", []))

    xml = build_file(pages)

    checker = _load_sibling("check_drawio")
    problems = checker.check_text(xml)
    if problems:
        print("✗ 生成的 XML 没过结构自检（这是 bug，请报出来）：", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    if args.stdout:
        sys.stdout.write(xml)
        return 0

    out = args.out or _load_sibling("output_paths").default_output(args.spec[0], ".drawio")
    try:
        _atomic_write(out, xml)
    except OSError as exc:
        print(f"写不了 {out}：{exc}", file=sys.stderr)
        return 1
    nodes = node_total
    page_note = f"{len(pages)} 页 / " if len(pages) > 1 else ""
    print(f"✓ 已写出 {out}（{page_note}{nodes} 个节点 / {edge_total} 条边 / "
          f"{len(xml.splitlines())} 行 XML，配色 {args.colors or args.scheme or palette.DEFAULT_SCHEME}，"
          f"档位 {args.quality}）")
    # 三档声明（与 Excalidraw 后端同一条语义）：确定性校验 / 自研预览 / 感知审查。
    import hashlib
    print("── 交付回执 ──")
    print(f"确定性校验: 通过（档位 {args.quality}）")
    print("自研预览渲染: 未验证（需 check_drawio 结构自检已过；目视请在 draw.io 里打开核对）")
    print("感知审查: pending（须人眼看真实渲染）")
    spec_bytes = b""
    try:
        parts = []
        for path in args.spec:
            with open(path, "rb") as handle:
                parts.append(handle.read())
        spec_bytes = b"".join(parts)
    except OSError:
        pass          # 规格文件已被移动/删除：回执里就不给哈希，不影响交付本身
    if spec_bytes:
        print(f"规格 sha256: {hashlib.sha256(spec_bytes).hexdigest()[:16]}…  "
              f"产物 sha256: {hashlib.sha256(xml.encode('utf-8')).hexdigest()[:16]}…")
    return 0


if __name__ == "__main__":
    sys.exit(main())
