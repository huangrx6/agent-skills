#!/usr/bin/env python3
"""Color roles for both editable backends.

Legacy directions/schemes remain compatible. A project-owned color design may
supply arbitrary swatches and role/node assignments independently of drawing
style. Do not treat the old directions or a previous user's taste as a limit.
"""

from __future__ import annotations

import colorsys
import contextlib
import math
import importlib.util
from pathlib import Path
import sys

# ══════════════════════════════════════════════════════════════════
# Visual Levels —— 四档强调，不限制可用色相
# ══════════════════════════════════════════════════════════════════
#
# 旧方向使用以下四档；项目配色可在同一强调档内按类别使用不同颜色。
#
#   普通  →  轻微区分  →  重点  →  异常 / 关键状态
#
# `tint` 是"退到背景里的那一片"（极轻的分组 / 次级区域），
# 它与画布的差**不大**，但必须**看得出来** —— 见 WASH_MIX 那行的实测记录。
VISUAL_LEVELS = ("neutral", "tint", "accent", "critical")
_LEVEL_ORDER = {name: i for i, name in enumerate(VISUAL_LEVELS)}

# 层级 → 视觉角色（描边角色, 填充角色）。这一层把"我有多重要"翻译成"用哪几个颜色"。
LEVEL_ROLES: dict[str, tuple[str, str]] = {
    "neutral":  ("ink",      "canvas"),         # 完全中性：填充就是画布色
    "tint":     ("ink",      "accent-wash"),    # 背景区域
    "accent":   ("accent",   "accent-soft"),    # 整张图真正的视觉重点
    "critical": ("critical", "critical-soft"),  # 警示编码
}

# 派生配比。放一起，方便一眼看出"深浅关系"是从哪来的。
WASH_MIX = 0.18        # tint 填充：**要能被看见**（见下面那条实测）
SOFT_MIX = 0.44        # accent 填充
CRITICAL_MIX = 0.34    # critical 填充：一层浅洗染，警示主要靠描边 + 线宽
EDGE_MIX = 0.42        # 普通连线：画布与墨色之间
EDGE_MUTED_MIX = 0.24  # 弱连线：更靠近画布

# ══════════════════════════════════════════════════════════════════
# 样式轴 —— Excalidraw 原生的四组档位
# ══════════════════════════════════════════════════════════════════
#
# 颜色之外，图上还有四组"怎么画"的档位。用户点名要能选的就是这四组：
#
#   填充   斜条纹 / 网格 / 实心        （Excalidraw 的 fillStyle）
#   描边   实线 / 虚线 / 小圆点         （strokeStyle）
#   边角   直角 / 圆角                 （roundness）
#   线条   正常直线 / 轻微手绘 / 更明显的手绘（roughness 0 / 1 / 2）
#
# ⚠️ `stroke` **只管节点的框和区域**，不管连线。连线的虚实是**语义**（§7：
# 虚线 = 异步 / 可选）—— 让 `style.stroke` 去改它会把语义一起改掉。
#
# 保留旧默认 hachure 以兼容已有输出；作者可按当前设计选择 solid，
# 不把某次历史偏好当成全局审美限制。
FILL_STYLES = ("hachure", "cross-hatch", "solid")
# `shape` = **听形状自己的**（`shapes.SHAPES` 的 roundness / stroke_style）。
# 做成一个默认档位而不是"默认 None"，是为了让"显式覆盖"和"不改"两件事都说得清楚：
#   note 形状天生虚线框、rect 天生直角 —— 不写就等于保留它们；
#   写了 `stroke: solid` / `corners: round` 就是**明确要覆盖**，包括 capsule 那种
#   靠圆角定义自己的形状（覆盖成直角它就变成一个普通矩形，那是你要的就要）。
STROKE_STYLES = ("shape", "solid", "dashed", "dotted")
CORNER_STYLES = ("shape", "sharp", "round")
LINE_STYLES = ("straight", "sketch", "rough")
ROUGHNESS_OF = {"straight": 0, "sketch": 1, "rough": 2}

ICON_COLOUR_MODES = ("auto", "ink", "native")
# 连线路由与拐角风格：
#   rounded  = 正交走线 + 柔和圆角（默认；现代技术图既整齐又不生硬）
#   curved   = 顺滑曲线（无遮挡时走自然弧线，避障时柔和绕过）
#   sharp    = 经典 90° 硬折角（严格工程蓝图风）
#   straight = 无遮挡时直连，有障碍时最小折点绕开
EDGE_ROUTING_STYLES = ("rounded", "curved", "sharp", "straight")

STYLE_AXES: dict[str, tuple[str, ...]] = {
    "fill": FILL_STYLES,
    "stroke": STROKE_STYLES,
    "corners": CORNER_STYLES,
    "line": LINE_STYLES,
    # 图标颜色：auto = 多色素材保留原色（压到可读）、单色素材用墨色；
    # ink = 一律单色（严格蓝图风）；native = 原样保留（不管对比度）
    "icons": ICON_COLOUR_MODES,
    "edges": EDGE_ROUTING_STYLES,
}
STYLE_DEFAULT = {"fill": "hachure", "stroke": "shape", "corners": "shape",
                 "line": "straight", "icons": "auto", "edges": "rounded"}


def resolve_style(raw: dict | None) -> dict:
    """把 spec 里的 `style` 补全成一份完整样式。

    **未知的轴、未知的取值都判失败，绝不 fallback** —— 和颜色那两条规矩同源：
    fallback 会让"样式必须落在档位内"这条校验自己绕过自己（程序补的默认值当然
    合法，校验通过，但画出来的不是你要的）。
    """
    style = dict(STYLE_DEFAULT)
    for key, value in (raw or {}).items():
        if key not in STYLE_AXES:
            raise ValueError(f"style 里没有 {key!r} 这一项，可用 {sorted(STYLE_AXES)}")
        if value not in STYLE_AXES[key]:
            raise ValueError(f"style.{key} = {value!r} 不在档位里，可用 "
                             f"{list(STYLE_AXES[key])}")
        style[key] = value
    return style


FRAME_MIX = 0.52          # 区域边框：层级描边色往画布方向退这么多


def frame_stroke(level: str) -> str:
    """**区域边框的颜色** —— 它不是节点的框，所以不该用节点的颜色。

    踩过的坑：区域边框原来是 `LEVELS[level]["stroke"]`（`ink`，近黑），和节点框
    一模一样，再加上样式轴把两者都设成虚线时，区域边框和连线在视觉上就分不开了 ——
    用户看到"三根线只到两个箭头"，其中两根其实是相邻两个区域的边框。

    判据：区域是**背景**，它的框只该表示"到这儿为止"，不该和前景抢。所以往画布
    方向退一半多，让它明确落在"背景层"那一档。
    """
    if _custom_colors:
        return LEVELS[level]["stroke"]
    return _mix(CANVAS["background"], LEVELS[level]["stroke"], _FRAME_RATIO)


def merge_style(base: dict | None, override: dict | None) -> dict:
    """把**已解析**的样式与一份**局部覆盖**合并：覆盖里没写的轴保持原值。

    用途只有一个：区域的局部覆盖（`groups[].style`）。用户要过「只让区域用虚线、
    节点保持实线」—— 全局 `style` 做不到，得有一条"只改这一块"的路径。

    ⚠️ 与 `resolve_style` 的区别：那个是**补默认值**（缺的轴按默认），这个是**盖在上层**
    （缺的轴继承下层）。两件事混在一起会出现"局部覆盖把别的轴悄悄打回默认"的怪事。
    """
    out = dict(base) if base else dict(STYLE_DEFAULT)
    for key, value in (override or {}).items():
        if key not in STYLE_AXES:
            raise ValueError(f"style 里没有 {key!r} 这一项，可用 {sorted(STYLE_AXES)}")
        if value not in STYLE_AXES[key]:
            raise ValueError(f"style.{key} = {value!r} 不在档位里，可用 "
                             f"{list(STYLE_AXES[key])}")
        out[key] = value
    return out


def roundness_of(style: dict, shape_default: dict | None) -> dict | None:
    """圆角给 Excalidraw 的 roundness 对象，直角给 None（不是 type 0）。

    `corners: shape`（默认）原样交回形状自己的值 —— 这样"不改"和"显式改成直角"
    是同一条路径上的两个取值，不存在"没生效"这种中间状态。
    """
    corners = style.get("corners", STYLE_DEFAULT["corners"])
    if corners == "shape":
        return shape_default
    return {"type": 3} if corners == "round" else None


def stroke_style_of(style: dict, shape_default: str) -> str:
    """节点的框线虚实。`stroke: shape` 时保留形状自己的（note 天生虚线）。"""
    value = style.get("stroke", STYLE_DEFAULT["stroke"])
    return shape_default if value == "shape" else value


def roughness_of(style: dict) -> int:
    return ROUGHNESS_OF[style.get("line", STYLE_DEFAULT["line"])]


def edge_style_of(style: dict | None) -> str:
    """解析连线路由/拐角风格（rounded / curved / sharp / straight）。"""
    if not isinstance(style, dict):
        return STYLE_DEFAULT["edges"]
    value = style.get("edges", STYLE_DEFAULT["edges"])
    return value if value in EDGE_ROUTING_STYLES else STYLE_DEFAULT["edges"]


# ══════════════════════════════════════════════════════════════════
# Visual Directions —— 5 个视觉母体，每个 1~2 个 Seed
# ══════════════════════════════════════════════════════════════════
#
# ⚠️ 这些不是"五套主题色"。它们是 5 个**母体**：Character 说"应该什么感觉"，
# Seed 给一个品味基准，实际颜色仍然由下面的派生规则算出来。
#
# ⚠️ Seed 的色值状态：**待验证** —— 是按 Character 的描述人工定的品味锚点，
# 没有经过真实使用校准。按本项目的规矩，量过之前不标"已确认"。
#
# Seeds are curated visual anchors, not fixed output palettes.
#
# A seed establishes the aesthetic baseline for:
# - canvas temperature
# - ink character
# - accent hue
# - critical hue
#
# All secondary colors are derived from these seeds.
#
# The renderer may select among seeds based on context,
# but must preserve the visual direction's character.
VISUAL_DIRECTIONS: dict[str, dict] = {
    "botanical": {
        "zh": "自然 / 植物",
        "character": {
            "temperature": "warm",
            "density": "sparse",
            "contrast": "moderate",
            "accent_character": "botanical",
            "canvas_character": "warm-airy",
            "use_for": "架构、关系图、知识体系",
        },
        "seeds": {
            # 大面积空气感 + 少量自然色渗进去 —— 不是满屏绿色
            "mature-natural": {"canvas": "#FBFAF2", "ink": "#243024",
                               "accent": "#2E9E63", "critical": "#D2663C"},
            "lively-leaf": {"canvas": "#FCFDF4", "ink": "#1E2E22",
                            "accent": "#3FAB73", "critical": "#DE7748"},
        },
    },
    "editorial": {
        "zh": "杂志 / 精炼",
        "character": {
            "temperature": "neutral-warm",
            "density": "sparse",
            "contrast": "high",
            "accent_character": "restrained",
            "canvas_character": "ivory-neutral",
            "use_for": "产品架构、方案、展示型图",
        },
        "seeds": {
            # 高对比、单一主色、极少量强调 —— 像设计作品集
            "warm-editorial": {"canvas": "#FCFBF6", "ink": "#1A1815",
                               "accent": "#8F5A32", "critical": "#B23A24"},
            "neutral-editorial": {"canvas": "#FAFAF8", "ink": "#141414",
                                  "accent": "#3A4A6B", "critical": "#9C3A28"},
        },
    },
    "fresh": {
        "zh": "轻盈 / 春夏",
        "character": {
            "temperature": "bright",
            "density": "sparse",
            "contrast": "moderate",
            "accent_character": "youthful",
            "canvas_character": "bright-airy",
            "use_for": "流程、产品、轻量知识图",
        },
        "seeds": {
            # 高明度、通透、冷暖交替
            "spring": {"canvas": "#FFFFFA", "ink": "#28382C",
                       "accent": "#48B88C", "critical": "#F0803C"},
            "clear": {"canvas": "#FBFDFD", "ink": "#22343C",
                      "accent": "#3FA9C4", "critical": "#EE8B52"},
        },
    },
    "coastal": {
        "zh": "清透 / 海风",
        "character": {
            "temperature": "cool",
            "density": "sparse",
            "contrast": "moderate",
            "accent_character": "airy",
            "canvas_character": "clean-air",
            "use_for": "数据流、网络、流动关系",
        },
        "seeds": {
            # 阳光 / 海 / 空气 —— **不是科技蓝**（那是被否掉的那条路）
            "sea-air": {"canvas": "#FCFDFB", "ink": "#1C2E3A",
                        "accent": "#1E9BB0", "critical": "#E0873F"},
            "sun-washed": {"canvas": "#FDFDF8", "ink": "#272F38",
                           "accent": "#2AA3B8", "critical": "#E07C3A"},
        },
    },
    "night": {
        "zh": "墨夜 / 深色",
        "character": {
            "temperature": "warm-dark",
            "density": "sparse",
            "contrast": "high",
            "accent_character": "characterful",
            "canvas_character": "warm-dark",
            "use_for": "深色场景、技术 / 复杂架构",
        },
        "seeds": {
            # 暖墨底 + 暖白字 + 一个有性格的颜色 —— 不是"程序员深色"
            "warm-night": {"canvas": "#14110F", "ink": "#F2EDE4",
                           "accent": "#E0B32E", "critical": "#E06045"},
            "amber-night": {"canvas": "#161310", "ink": "#F0E9DE",
                            "accent": "#E09540", "critical": "#E06045"},
        },
    },
}

# 默认方向。**auto 不是"随便挑一个"** —— 它按图类型 + 内容 + 用户意图选，
# 见 `suggest_direction()`。默认走 auto 是刻意的：不让某一个方向成为"永远的结果"。
DEFAULT_DIRECTION = "auto"
AUTO_DIRECTION = "auto"

# 图类型 → 倾向的方向。**只列倾向，不是强制映射**。
# 用户说了风格意图时，用户意图优先（见 `resolve_direction`）。
DIRECTION_FOR_TYPE: dict[str, list[str]] = {
    "architecture": ["botanical", "editorial"],
    "dependency":   ["botanical", "editorial"],
    "flow":         ["fresh", "coastal"],
    "state":        ["editorial", "fresh"],
    "mindmap":      ["botanical", "fresh"],
    "network":      ["coastal", "editorial"],
}

# 用户嘴里的话 → 方向。**用户意图优先于图类型**。
# 例如"做一个很有春天气息的架构图"：不能因为 type=architecture 就强行 editorial。
DIRECTION_FOR_MOOD: dict[str, str] = {
    "春天": "fresh", "spring": "fresh", "夏": "fresh", "轻": "fresh", "明亮": "fresh",
    "自然": "botanical", "植物": "botanical", "绿": "botanical", "生命": "botanical",
    "海": "coastal", "夏威夷": "coastal", "水": "coastal", "清透": "coastal", "流动": "coastal",
    "杂志": "editorial", "高级": "editorial", "克制": "editorial", "设计感": "editorial",
    "深色": "night", "夜": "night", "dark": "night", "墨": "night",
}

# ══════════════════════════════════════════════════════════════════
# 语义角色 → 默认层级
# ══════════════════════════════════════════════════════════════════
#
# ⚠️ **没有角色默认拿到 accent。** 这是刻意的，也是这一版最重要的解耦：
# `service` 不等于"重要" —— 一张图里有五个 service 是常事。谁是重点由**每张图**
# 决定（`emphasis: primary`），不是由角色的名字决定。
#
# 上一版 `service → accent`，结果 01-architecture 里 4 个服务全是强调色。
DEFAULT_KIND_LEVELS: dict[str, str] = {
    "client":   "neutral",
    "service":  "neutral",
    "data":     "neutral",
    "async":    "neutral",
    "security": "neutral",
    "external": "neutral",
    # 通用角色：流水线步骤 / 状态机状态 / 普通模块 / 思维导图叶子。
    # 没有它的时候这些节点只能硬套 service。
    "plain":    "neutral",
}

# 边型 → 视觉角色。**边默认全部退出颜色竞争**（§10）：
# "大量蓝色关系线"是上一版最明显的问题之一 —— 节点控制得再好，线也能把整张图染色。
# 语义靠**线型**表达，颜色留给节点。
EDGE_ROLES: dict[str, str] = {
    "sync":     "edge",
    "data":     "edge",        # 不是"数据流 = 蓝" —— 重要与否由 emphasis 决定
    "async":    "edge-muted",
    "optional": "edge-muted",
}

EDGE_STYLES: dict[str, tuple[str, str]] = {
    "sync":     ("同步调用", "solid"),
    "data":     ("数据读写", "solid"),
    "async":    ("异步 / 事件", "dashed"),
    "optional": ("可选 / 条件分支", "dashed"),
}

# **默认的边 kind**：不写 `kind` 就是它。有两个地方要用这个数 —— 画线型
# （`emit.arrow_element`）与“诊断档要不要自动补标签”（`emit.edge_kind_label`）。
# 各写一个字面量的话，以后改默认值会出现“线型按新的画、标签按旧的补”这种静默分裂。
DEFAULT_EDGE_KIND = "sync"

# ══════════════════════════════════════════════════════════════════
# 强调：层级 + 尺寸 + 线宽（颜色不再是唯一手段）
# ══════════════════════════════════════════════════════════════════
#
# 优先级（视觉层级从强到弱）：构图 / 位置 > 留白 / 间距 > 尺寸 > 线宽 > 字体 > 颜色。
#
# `scale` 只是**建议值**，由布局层在盒子上应用 —— **不要**把它硬编码进
# 每个元素的 width/height，那样会把文字从容器里挤出去（盒子是从文字反推的）。
#
# 幅度刻意小：0.92 / 1.00 / 1.06 / 1.03。我们要的是"有层次"，不是海报式跳跃。
# 实测（#114）1.08 的放大在整图尺度上几乎看不见 —— 所以尺寸是**辅助**，
# 第一眼看到哪里仍然由颜色和位置决定。
#
# `font_step` 是**字号档位的步数**（§14）。它和 `scale` 是两条不同的手段：
#   `scale`     乘在形状盒子上 → 同样的字，留白多一点
#   `font_step` 加在字号上     → **字本身变大**，盒子顺着尺寸链跟着变大
#
# 重点档用的是**字号**而不是盒子倍数 —— 一是"重点节点的字要跟上"（§14），
# 二是两条一起上会叠成 1.0625 × 1.06 ≈ 1.13，超出 §13 说的 1.05~1.10。
# 所以 `primary` 的 scale 是 1.00，放大全交给字号。
EMPHASIS: dict[str, dict] = {
    "muted":    {"zh": "次要", "level": "neutral",  "scale": 0.94, "font_step": 0,
                 "stroke_width": 1.0},
    "normal":   {"zh": "常规", "level": None,       "scale": 1.00, "font_step": 0,
                 "stroke_width": 1.5},
    "primary":  {"zh": "重点", "level": "accent",   "scale": 1.00, "font_step": 1,
                 "stroke_width": 2.5},
    "critical": {"zh": "警示", "level": "critical", "scale": 1.03, "font_step": 0,
                 "stroke_width": 2.5},
}


def emphasis_font_step(emphasis: str) -> int:
    """这档强调的字号步数（0 = 用节点默认字号）。未知值抛错，不 fallback。"""
    try:
        return int(EMPHASIS[emphasis]["font_step"])
    except KeyError:
        raise KeyError(
            f"未知 emphasis: {emphasis!r}；允许的取值：{sorted(EMPHASIS)}"
        ) from None
DEFAULT_EMPHASIS = "normal"

# ══════════════════════════════════════════════════════════════════
# 当前生效状态（模块级）
# ══════════════════════════════════════════════════════════════════
#
# 为什么用模块级状态而不是把方向一路传参：`stroke_for` / `fill_for` / `CANVAS`
# 被几十处调用，全改成带参数会把"颜色"这件事的调用面铺得很大，
# 而**一次出图里只有一个方向**。入口处定一次，其余照旧读。
#
# ⚠️ **测试里必须用 `direction_context()`** —— 否则用例之间会互相污染。
_active_direction = "botanical"     # 内部值；入口是 use_direction()
_active_seed: str | None = None
_active_mood: str | None = None

ROLES: dict[str, str] = {}
LEVELS: dict[str, dict[str, str]] = {}
KINDS: dict[str, str] = {}
EDGE_KINDS: dict[str, dict[str, str]] = {}
CANVAS: dict = {}
_custom_colors: dict | None = None


# ══════════════════════════════════════════════════════════════════
# 颜色数学：**唯一实现**在这里
# ══════════════════════════════════════════════════════════════════
#
# 以前这套公式只写在 tests/test_palette.py 里，于是"检查颜色"的地方（图标撞色、
# 报告里的可读性）只能自己再写一份 —— 两份必然漂移。测试仍然会用已知值把这几把
# 尺子钉住（白对黑 = 21 之类），尺子本身照样是验过的。

def hex_to_rgb(colour: str) -> tuple[int, int, int]:
    return _parse_hex(colour)


def _parse_hex(value: str) -> tuple[int, int, int]:
    text = value.lstrip("#")
    if len(text) != 6:
        raise ValueError(f"只接受 #RRGGBB 形式，收到 {value!r}")
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except ValueError as error:
        raise ValueError(f"不是合法的十六进制颜色：{value!r}") from error


def relative_luminance(colour: str) -> float:
    """WCAG 相对亮度。"""
    channels = []
    for value in _parse_hex(colour):
        srgb = value / 255.0
        channels.append(srgb / 12.92 if srgb <= 0.03928
                        else ((srgb + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(a: str, b: str) -> float:
    """WCAG 对比度（1 ~ 21）。"""
    la, lb = relative_luminance(a), relative_luminance(b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


def readable_on(colour: str, ink: str, background: str,
                minimum: float = 3.0) -> str:
    """把 `colour` 压到在 `background` 上可读 —— **保留色相**，按 10% 一档往墨色混。

    给谁用：多色素材（品牌 logo）保留配色时，有些颜色在画布上读不出来
    （实测 AWS 橙 `#FF9900` 在浅画布上对比度只有 2.04）。混到够对比度就停，
    都试完还不够就用墨色 —— 宁可丢掉颜色，也不留一个看不清的图形。
    """
    for step in range(0, 11):
        candidate = colour if step == 0 else _mix(colour, ink, step / 10.0)
        try:
            if contrast(candidate, background) >= minimum:
                return candidate
        except ValueError:
            return ink
    return ink


def saturation(colour: str) -> float:
    """HSV 饱和度 = (max - min) / max。

    ⚠️ **不要"顺手改成 HSL"** —— HSL 的分母不同，中间值会变，而"填充要去饱和"
    那几个用例是按 HSV 定的阈值。搬家的那一次真发生过，三个用例变红才挡住。
    """
    red, green, blue = (value / 255.0 for value in _parse_hex(colour))
    high, low = max(red, green, blue), min(red, green, blue)
    return 0.0 if high == 0 else (high - low) / high


def hue(colour: str) -> float:
    """HSV 色相（度）。

    ⚠️ 只对**有饱和度**的颜色有意义：`#FDFCFA` 这种近无彩色的色相是噪声，
    拿它去比"色相跨度"会得出荒谬的结论（这个坑踩过）。
    """
    red, green, blue = (value / 255.0 for value in _parse_hex(colour))
    return colorsys.rgb_to_hsv(red, green, blue)[0] * 360.0


def to_lab(colour: str) -> tuple[float, float, float]:
    red, green, blue = (value / 255.0 for value in _parse_hex(colour))
    to_linear = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    red, green, blue = to_linear(red), to_linear(green), to_linear(blue)
    x = (red * 0.4124 + green * 0.3576 + blue * 0.1805) / 0.95047
    y = (red * 0.2126 + green * 0.7152 + blue * 0.0722) / 1.00000
    z = (red * 0.0193 + green * 0.1192 + blue * 0.9505) / 1.08883
    f = lambda t: t ** (1 / 3) if t > 0.008856 else (7.787 * t + 16 / 116)
    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def delta_e(a: str, b: str) -> float:
    """CIE76 色差。可区分性用它，**不要用对比度** ——
    本系统的相邻色特点正是"亮度相近、色相不同"，对比度量不出来。"""
    la, lb = to_lab(a), to_lab(b)
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(la, lb)))


def _mix(a: str, b: str, ratio: float) -> str:
    """在 a 与 b 之间线性插值。ratio=0 得到 a，ratio=1 得到 b。

    派生色共用此插值；项目配色可以分别从多个源色派生。
    """
    ar, ag, ab = _parse_hex(a)
    br, bg, bb = _parse_hex(b)
    mixed = (
        round(ar + (br - ar) * ratio),
        round(ag + (bg - ag) * ratio),
        round(ab + (bb - ab) * ratio),
    )
    return "#{:02X}{:02X}{:02X}".format(*mixed)


# ══════════════════════════════════════════════════════════════════
# 派生：Seed → ROLES → LEVELS / EDGE_KINDS / CANVAS
# ══════════════════════════════════════════════════════════════════

def _rebind() -> None:
    """按**当前后端**重建派生表。语义档位两边一样，画法是各自一套。"""
    global _custom_colors
    _custom_colors = None
    if _active_backend == "drawio":
        _rebind_drawio()
    else:
        _rebind_excalidraw()


def _rebind_excalidraw() -> None:
    global ROLES, LEVELS, KINDS, EDGE_KINDS, CANVAS, _FRAME_RATIO
    _FRAME_RATIO = 1.0 - FRAME_MIX
    spec = VISUAL_DIRECTIONS[_active_direction]
    seeds = spec["seeds"]
    name = _active_seed if _active_seed in seeds else next(iter(seeds))
    seed = seeds[name]

    canvas, ink = seed["canvas"], seed["ink"]
    accent, critical = seed["accent"], seed["critical"]
    ROLES = {
        "canvas":        canvas,
        "ink":           ink,
        "accent":        accent,
        "accent-wash":   _mix(canvas, accent, WASH_MIX),
        "accent-soft":   _mix(canvas, accent, SOFT_MIX),
        "critical":      critical,
        "critical-soft": _mix(canvas, critical, CRITICAL_MIX),
        "edge":          _mix(canvas, ink, EDGE_MIX),
        "edge-muted":    _mix(canvas, ink, EDGE_MUTED_MIX),
    }
    # 层级 → 描边 / 填充，全部走**角色**，没有一处直接写十六进制
    LEVELS = {level: {"stroke": ROLES[LEVEL_ROLES[level][0]],
                      "fill": ROLES[LEVEL_ROLES[level][1]]}
              for level in VISUAL_LEVELS}
    KINDS = dict(DEFAULT_KIND_LEVELS)
    EDGE_KINDS = {kind: {"zh": zh, "style": style, "stroke": ROLES[EDGE_ROLES[kind]]}
                  for kind, (zh, style) in EDGE_STYLES.items()}
    CANVAS = {"background": canvas, "grid": _mix(canvas, ink, 0.06), "text": ink,
              "stroke_style": "hand-drawn",
              "font_family": 2}      # native Excalidraw scene 里 CJK-safe 的那一档


# ══════════════════════════════════════════════════════════════════
# drawio 后端：配色方案（照 Excalidraw 那套 —— **固定推导 + 只换 4 个种子色**）
# ══════════════════════════════════════════════════════════════════
#
# Excalidraw 那边的做法（照抄的就是这个结构）：每套方向只有 4 个种子色
# （canvas / ink / accent / critical），其余全部由**固定的混合比例**推导 ——
# 所以"基准风格固定、配色可换"是靠"推导规则固定 + 只换种子"实现的，
# 而不是给每套配色各写一整套色值。
#
# drawio 这边复用**同一套语义档位**（neutral / tint / accent / critical），
# 但换一份配比：交付件的色块是"提示"不是"装饰"，所以填充更淡；区域框更浅
# （它是背景，只表示"到这儿为止"）。
DRAWIO_MIX = {"wash": 0.10, "soft": 0.14, "critical": 0.12,
              "edge": 0.45, "edge_muted": 0.30,
              "frame": 0.25, "grid": 0.06}

DRAWIO_SCHEMES: dict[str, dict] = {
    "classic": {
        "zh": "经典企业扁平",
        "use_for": "方案、汇报、给非技术同事看的交付件",
        "seeds": {"canvas": "#FFFFFF", "ink": "#374151",
                  "accent": "#2563EB", "critical": "#DC2626"},
        "font_family": "Helvetica", "font_scale": 1.0,
        "arc": 4, "edge_width": 1, "arrow": "classic",
    },
    "engineering": {
        "zh": "工程文档风（等宽标签）",
        "use_for": "节点名是代码标识符的技术图；放仓库 / 文档里",
        "seeds": {"canvas": "#FFFFFF", "ink": "#1F2328",
                  "accent": "#0969DA", "critical": "#CF222E"},
        # 等宽字体的字比比例字体宽 —— 而盒子是按我们那份字宽表量的，
        # 所以**必须**配一个缩小比例，否则等宽标签会顶出框。
        "font_family": "Courier New", "font_scale": 0.88,
        "arc": 8, "edge_width": 1, "arrow": "block",
    },
    "print": {
        "zh": "黑白制图",
        "use_for": "要打印、或要嵌进黑白文档；重点靠线宽不靠颜色",
        "seeds": {"canvas": "#FFFFFF", "ink": "#111827",
                  "accent": "#6B7280", "critical": "#B91C1C"},
        "font_family": "Helvetica", "font_scale": 1.0,
        "arc": 0, "edge_width": 1, "arrow": "classic",
    },
    "night": {
        "zh": "深色技术",
        "use_for": "深色文档 / 深色主题的截图",
        "seeds": {"canvas": "#0D1117", "ink": "#E6EDF3",
                  "accent": "#58A6FF", "critical": "#F85149"},
        "font_family": "Helvetica", "font_scale": 1.0,
        "arc": 6, "edge_width": 1, "arrow": "block",
    },
    "blueprint": {
        "zh": "蓝图",
        "use_for": "讲解 / 示意图；深蓝底浅色线",
        "seeds": {"canvas": "#0B2545", "ink": "#DCE9F5",
                  "accent": "#7FB3E8", "critical": "#F2A65A"},
        "font_family": "Helvetica", "font_scale": 1.0,
        "arc": 0, "edge_width": 1, "arrow": "classic",
    },
}
# 默认：工程文档风。理由是"节点名基本是代码标识符"这一件事在这个仓库里成立 ——
# 而它也是最不像"手绘 Excalidraw"的那一套。
DEFAULT_SCHEME = "engineering"

# 用户说的词 → 方案。和 `DIRECTION_FOR_MOOD` 同一套路：规格里那句原话就能选，
# 不需要用户记住方案名。
SCHEME_FOR_MOOD: dict[str, str] = {
    "专业": "classic", "商务": "classic", "企业": "classic", "正式": "classic",
    "汇报": "classic", "交付": "classic",
    "工程": "engineering", "代码": "engineering", "文档": "engineering",
    "等宽": "engineering", "仓库": "engineering", "技术": "engineering",
    "黑白": "print", "打印": "print", "印刷": "print", "单色": "print",
    "深色": "night", "夜": "night", "dark": "night",
    "蓝图": "blueprint", "蓝底": "blueprint",
}
# Excalidraw 的视觉方向里，有明确专业对应物的照搬过来；其余用默认
SCHEME_FOR_DIRECTION = {"night": "night"}

_active_backend = "excalidraw"
_active_scheme: str | None = None
_active_seeds: dict[str, str] = {}      # 在方案之上覆盖的种子色（用户指定的那些）
SEED_KEYS = ("canvas", "ink", "accent", "critical")


def available_schemes() -> list[str]:
    return sorted(DRAWIO_SCHEMES)


def resolve_scheme(scheme: str | None = None, mood: str | None = None,
                   visual: str | None = None) -> str:
    """定方案：显式 → 用户原话 → 视觉方向 → 默认。**未知方案名判失败，不 fallback。**"""
    if scheme:
        if scheme not in DRAWIO_SCHEMES:
            raise KeyError(f"没有配色方案 {scheme!r}；可用的：{available_schemes()}")
        return scheme
    if mood:
        for word, name in SCHEME_FOR_MOOD.items():
            if word in str(mood):
                return name
    if visual and str(visual) in SCHEME_FOR_DIRECTION:
        return SCHEME_FOR_DIRECTION[str(visual)]
    return DEFAULT_SCHEME


def use_backend(backend: str, scheme: str | None = None, mood: str | None = None,
                visual: str | None = None,
                seeds: dict[str, str] | None = None) -> str:
    """选后端 = **选画法**。excalidraw 走原来的方向系统，drawio 走配色方案。

    `seeds` 是"在选定方案的基础上改种子色"那一条路（用户说"用 classic，但主色换成我们
    的品牌蓝 #0B5FFF"）。**它由调用方（agent）传，不是让用户去记参数名** ——
    颜色是用户的决定，而"决定在哪儿落地"是这套东西的事。键与取值都判失败，不 fallback。
    """
    global _active_backend, _active_scheme, _active_seeds
    if backend not in ("excalidraw", "drawio"):
        raise KeyError(f"未知后端 {backend!r}（只有 excalidraw / drawio）")
    _active_backend = backend
    _active_scheme = None
    _active_seeds = dict(seeds or {})
    for key, value in _active_seeds.items():
        if key not in SEED_KEYS:
            raise KeyError(f"没有这个种子色 {key!r}；可用的：{sorted(SEED_KEYS)}")
        if not (isinstance(value, str) and len(value) == 7 and value.startswith("#")
                and all(c in "0123456789abcdefABCDEF" for c in value[1:])):
            raise KeyError(f"种子色 {key}={value!r} 不是 #RRGGBB 形式")
    if backend == "drawio":
        _active_scheme = resolve_scheme(scheme, mood, visual)
    _rebind()
    return _active_scheme or _active_direction


def active_backend() -> str:
    return _active_backend


def active_scheme() -> str | None:
    return _active_scheme


def knobs() -> dict:
    """当前后端的**画法旋钮**：字体族 / 字号比例 / 圆角 / 线宽 / 箭头 / 是否手绘。

    单独一个入口的理由：这些不是颜色，但同样属于"画法"；**只有 emit 一处读它们** ——
    摊得到处读方案字典，等于把"方案"和"落笔"重新耦合起来。
    """
    if _active_backend == "drawio":
        scheme = DRAWIO_SCHEMES[_active_scheme or DEFAULT_SCHEME]
        return {"font_family": scheme["font_family"], "font_scale": scheme["font_scale"],
                "arc": scheme["arc"], "edge_width": scheme["edge_width"],
                "arrow": scheme["arrow"], "sketch": 0}
    # Excalidraw：字号与字体族由它自己的 CANVAS 决定，这里只报"没这些旋钮"
    return {"font_family": None, "font_scale": 1.0, "arc": None,
            "edge_width": 0, "arrow": "classic", "sketch": 1}


def _rebind_drawio() -> None:
    """drawio 的派生：语义档位与原画一样，配比换成交付件那一套。"""
    global ROLES, LEVELS, KINDS, EDGE_KINDS, CANVAS, _FRAME_RATIO
    scheme = DRAWIO_SCHEMES[_active_scheme or DEFAULT_SCHEME]
    seeds = dict(scheme["seeds"])
    # 用户点名要的颜色盖在方案之上 —— 只动他说的那一个，其余照方案
    seeds.update(_active_seeds)
    canvas, ink = seeds["canvas"], seeds["ink"]
    accent, critical = seeds["accent"], seeds["critical"]
    mix = DRAWIO_MIX
    ROLES = {
        "canvas":        canvas,
        "ink":           ink,
        "accent":        accent,
        "accent-wash":   _mix(canvas, accent, mix["wash"]),
        "accent-soft":   _mix(canvas, accent, mix["soft"]),
        "critical":      critical,
        "critical-soft": _mix(canvas, critical, mix["critical"]),
        "edge":          _mix(canvas, ink, mix["edge"]),
        "edge-muted":    _mix(canvas, ink, mix["edge_muted"]),
    }
    LEVELS = {level: {"stroke": ROLES[LEVEL_ROLES[level][0]],
                      "fill": ROLES[LEVEL_ROLES[level][1]]}
              for level in VISUAL_LEVELS}
    KINDS = dict(DEFAULT_KIND_LEVELS)
    EDGE_KINDS = {kind: {"zh": zh, "style": style, "stroke": ROLES[EDGE_ROLES[kind]]}
                  for kind, (zh, style) in EDGE_STYLES.items()}
    CANVAS = {"background": canvas, "grid": _mix(canvas, ink, mix["grid"]),
              "text": ink,
              # 交付件是"画出来的"，不是"手画的"：不带 Excalidraw 那套手绘抖动。
              # 规格里显式写 `line: sketch` 时才让 drawio 用它的原生 sketch。
              "stroke_style": "clean",
              "font_family": scheme["font_family"]}
    _FRAME_RATIO = mix["frame"]


# ── 选择方向：AUTO 与用户意图 ────────────────────────────────────

def available_directions() -> list[str]:
    return sorted(VISUAL_DIRECTIONS)


def available_seeds(direction: str | None = None) -> list[str]:
    spec = VISUAL_DIRECTIONS[direction or _active_direction]
    return sorted(spec["seeds"])


def is_known_direction(name: str) -> bool:
    return name in VISUAL_DIRECTIONS or name == AUTO_DIRECTION


def suggest_direction(diagram_type: str | None,
                      mood: str | None = None) -> str:
    """按**用户意图 → 图类型**的优先级选一个方向。

    用户意图优先：说了"春天气息"就不该因为 type=architecture 强行走 editorial。
    两样都没有时回落到 `botanical`（默认推荐方向）。
    """
    if mood:
        for word, direction in DIRECTION_FOR_MOOD.items():
            if word in mood:
                return direction
    for direction in DIRECTION_FOR_TYPE.get(diagram_type or "", []):
        return direction
    return "botanical"


def resolve_direction(name: str | None, diagram_type: str | None = None,
                      mood: str | None = None) -> str:
    """把外部给的方向名解成真实方向。`auto` / 空 → 按内容选。"""
    if not name or name == AUTO_DIRECTION:
        return suggest_direction(diagram_type, mood)
    if name not in VISUAL_DIRECTIONS:
        raise KeyError(
            f"未知视觉方向 {name!r}；可用的：{available_directions()} 或 {AUTO_DIRECTION!r}。"
            f"（旧主题名 soft-light / morandi 之类已经废弃 —— 它们代表的正是被否掉的"
            f"灰蓝企业风，静默映射过来只会让人以为改动没生效。）"
        )
    return name


def use_direction(name: str | None = None, seed: str | None = None,
                  diagram_type: str | None = None,
                  mood: str | None = None) -> str:
    """切换视觉方向。**未知方向判失败，不 fallback** —— 同 kind 一条规矩。"""
    global _active_direction, _active_seed
    resolved = resolve_direction(name, diagram_type, mood)
    if seed and seed not in VISUAL_DIRECTIONS[resolved]["seeds"]:
        raise KeyError(
            f"方向 {resolved!r} 下没有 seed {seed!r}；可用的："
            f"{available_seeds(resolved)}"
        )
    _active_direction = resolved
    _active_seed = seed
    _rebind()
    return resolved


def set_context(mood: str | None = None) -> None:
    """给 `auto` 用：记下用户的风格意图（原话即可）。"""
    global _active_mood
    _active_mood = mood


def active_direction() -> str:
    return _active_direction


def active_seed() -> str:
    return _active_seed or next(iter(VISUAL_DIRECTIONS[_active_direction]["seeds"]))


@contextlib.contextmanager
def direction_context(name: str | None = None, seed: str | None = None):
    """测试用：进出一个方向，出来时恢复原状。"""
    global _active_direction, _active_seed
    before = (_active_direction, _active_seed)
    colors_before = _custom_colors["raw"] if _custom_colors else None
    use_direction(name, seed)
    try:
        yield _active_direction
    finally:
        _active_direction, _active_seed = before
        _rebind()
        if colors_before is not None:
            use_colors(colors_before)


# ── 层级与颜色 ───────────────────────────────────────────────────

def level_for(kind: str, emphasis: str = DEFAULT_EMPHASIS) -> str:
    """这个角色在这档强调下落在哪个视觉层级。**颜色的唯一入口。**

    未知 kind / emphasis 都抛错，不 fallback。
    """
    if emphasis not in EMPHASIS:
        raise KeyError(f"未知 emphasis: {emphasis!r}；允许的取值：{sorted(EMPHASIS)}")
    if kind not in KINDS:
        raise KeyError(f"未知 kind: {kind!r}；允许的取值：{sorted(KINDS)}")
    override = EMPHASIS[emphasis]["level"]
    return override if override else KINDS[kind]


def use_colors(value, *, spec: dict | None = None) -> dict:
    """Apply project data after choosing the backend/style; return audit evidence.

    Existing serial emit calls rebuild the palette first. This is not a
    thread-safe rendering context; concurrent rendering should use processes.
    """
    global _custom_colors, LEVELS, CANVAS, EDGE_KINDS, ROLES
    path = Path(__file__).with_name("color_design.py")
    module_spec = importlib.util.spec_from_file_location("_diagram_color_design", path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    resolved = module.resolve(value, sys.modules[__name__])
    if spec is not None:
        unknown = set(resolved["by_node"]) - {n["id"] for n in spec.get("nodes", [])}
        if unknown:
            raise ValueError(f"配色 by_node 引用了不存在的节点：{sorted(unknown)}")
        unknown_groups = set(resolved["groups"]) - {g["id"] for g in spec.get("groups", [])}
        if unknown_groups:
            raise ValueError(f"配色 by_group 引用了不存在的分组：{sorted(unknown_groups)}")
        edge_keys = set()
        for e in spec.get("edges", []):
            if e.get("id"):
                edge_keys.add(str(e["id"]))
            edge_keys.add(f"{e['from']}->{e['to']}")
        unknown_edges = set(resolved.get("edge_by_id", {})) - edge_keys
        if unknown_edges:
            raise ValueError(f"配色 by_edge 引用了不存在的边：{sorted(unknown_edges)}")
    _rebind()
    _custom_colors = resolved
    LEVELS = {name: dict(pair) for name, pair in resolved["levels"].items()}
    CANVAS.update(background=resolved["canvas"], text=resolved["ink"],
                  grid=_mix(resolved["canvas"], resolved["ink"], .06))
    ROLES.update(canvas=resolved["canvas"], ink=resolved["ink"],
                 accent=resolved["raw"]["accent"], critical=resolved["raw"]["critical"],
                 **{"accent-wash": LEVELS["tint"]["fill"],
                    "accent-soft": LEVELS["accent"]["fill"],
                    "critical-soft": LEVELS["critical"]["fill"],
                    "edge": resolved["edge"], "edge-muted": resolved["edge"]})
    edge_by_kind = resolved.get("edge_by_kind", {})
    EDGE_KINDS = {kind: {**entry, "stroke": edge_by_kind.get(kind, resolved["edge"])}
                  for kind, entry in EDGE_KINDS.items()}
    return resolved["report"]


def has_custom_colors() -> bool:
    return _custom_colors is not None


def group_colors(group_id, level="tint") -> dict:
    """Explicit region fills distinguish areas without recoloring their nodes."""
    if _custom_colors and level != "critical" and group_id in _custom_colors["groups"]:
        return _custom_colors["groups"][group_id]
    return {"fill": LEVELS[level]["fill"], "stroke": frame_stroke(level),
            "text": CANVAS["text"] if _custom_colors else text_for_level(level)}


def _node_colors(kind, emphasis, node_id=None):
    level = level_for(kind, emphasis)  # validate even when an assignment exists
    if _custom_colors and emphasis not in ("critical", "muted"):
        name = _custom_colors["by_node"].get(node_id, _custom_colors["by_kind"].get(kind))
        if name:
            return _custom_colors["primary" if emphasis == "primary" else "colors"][name]
    return LEVELS[level]


def stroke_for(kind: str, emphasis: str = DEFAULT_EMPHASIS, node_id=None) -> str:
    return _node_colors(kind, emphasis, node_id)["stroke"]


def fill_for(kind: str, emphasis: str = DEFAULT_EMPHASIS, node_id=None) -> str:
    return _node_colors(kind, emphasis, node_id)["fill"]


def text_for(kind: str, emphasis: str = DEFAULT_EMPHASIS, node_id=None) -> str:
    return _node_colors(kind, emphasis, node_id).get("text", CANVAS["text"])


def text_for_level(level: str) -> str:
    return LEVELS[level].get("text", LEVELS[level]["stroke"])


def check_pattern_text(spec: dict) -> None:
    """Pattern gaps expose the underlying canvas/group, unlike solid fills."""
    if not _custom_colors:
        return
    style = resolve_style(spec.get("style"))
    groups = {g["id"]: g for g in spec.get("groups", [])}
    for group in groups.values():
        colors = group_colors(group["id"], group.get("level", "tint"))
        group_style = merge_style(style, group.get("style"))
        if group_style["fill"] != "solid" and contrast(colors["text"], CANVAS["background"]) < 4.5:
            raise ValueError(f"分组 {group['id']} 的文字无法在纹理空隙上读清；改用分组 style.fill=solid")
    if style["fill"] == "solid":
        return
    for node in spec.get("nodes", []):
        group = groups.get(node.get("group"), {})
        backgrounds = [CANVAS["background"]]
        if group:
            backgrounds.append(group_colors(group["id"], group.get("level", "tint"))["fill"])
        color = text_for(node.get("kind"), node.get("emphasis", DEFAULT_EMPHASIS), node["id"])
        if any(contrast(color, background) < 4.5 for background in backgrounds):
            raise ValueError(f"节点 {node['id']} 的文字无法在纹理空隙上读清；改用 style.fill=solid 或调整填充/文字明暗")


def emphasis_scale(emphasis: str) -> float:
    """这档强调建议的尺寸倍数。**由布局层应用在盒子上**，不要写进元素宽高。"""
    try:
        return float(EMPHASIS[emphasis]["scale"])
    except KeyError:
        raise KeyError(
            f"未知 emphasis: {emphasis!r}；允许的取值：{sorted(EMPHASIS)}"
        ) from None


def emphasis_stroke_width(emphasis: str) -> float:
    """未知 emphasis 直接抛错 —— 与 kind / shape 同一条规矩。"""
    try:
        return float(EMPHASIS[emphasis]["stroke_width"])
    except KeyError:
        raise KeyError(
            f"未知 emphasis: {emphasis!r}；允许的取值：{sorted(EMPHASIS)}"
        ) from None


def edge_style_for(kind: str) -> str:
    try:
        return EDGE_KINDS[kind]["style"]
    except KeyError:
        raise KeyError(
            f"未知边 kind: {kind!r}；允许的取值：{sorted(EDGE_KINDS)}"
        ) from None


def edge_stroke_for(edge: dict) -> str:
    """单条边的描边色：优先 `colors.json` 的 `by_edge`（id 或 from->to），其次 `by_edge_kind` / 默认边色。"""
    if _custom_colors:
        by_id = _custom_colors.get("edge_by_id") or {}
        eid = edge.get("id")
        if eid and str(eid) in by_id:
            return by_id[str(eid)]
        pair = f"{edge.get('from', '')}->{edge.get('to', '')}"
        if pair in by_id:
            return by_id[pair]
    kind = edge.get("kind") or DEFAULT_EDGE_KIND
    return EDGE_KINDS.get(kind, EDGE_KINDS[DEFAULT_EDGE_KIND])["stroke"]


_rebind()


if __name__ == "__main__":
    print("视觉方向（5 个母体，各有 1~2 个 seed）")
    for name in available_directions():
        spec = VISUAL_DIRECTIONS[name]
        char = spec["character"]
        print(f"  {name:<11} {spec['zh']:<12} {char['temperature']:<12} "
              f"{char['canvas_character']:<14} 用于：{char['use_for']}")
        for seed_name, seed in spec["seeds"].items():
            print(f"      {seed_name:<18} 画布 {seed['canvas']}  墨 {seed['ink']}  "
                  f"主色 {seed['accent']}  警示 {seed['critical']}")
    print(f"\n视觉层级（{len(VISUAL_LEVELS)} 档）—— 当前方向 {active_direction()} / "
          f"seed {active_seed()}")
    for level in VISUAL_LEVELS:
        entry = LEVELS[level]
        print(f"    {level:<10} 描边 {entry['stroke']}  填充 {entry['fill']}")
    print("\n语义角色 → 默认层级（**没有角色默认拿到 accent**）")
    for kind, level in KINDS.items():
        print(f"    {kind:<10} → {level}")
    print("\n边型 —— 默认全部退出颜色竞争，语义靠线型")
    for kind, entry in EDGE_KINDS.items():
        print(f"    {kind:<10} {entry['zh']:<12} {entry['style']:<7} {entry['stroke']}")
    print("\n强调（层级 + 尺寸 + 线宽）")
    for name, entry in EMPHASIS.items():
        print(f"    {name:<10} 层级 {entry['level'] or '(随 kind)':<10} "
              f"尺寸 ×{entry['scale']}  线宽 {entry['stroke_width']}")
