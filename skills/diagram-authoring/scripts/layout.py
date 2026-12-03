#!/usr/bin/env python3
"""分层布局 —— 分层 → 层内排序 → 坐标分配。纯 Python，零依赖。

## 为什么坐标由这里算，不由模型写

配色、大小、字号、排版、连线长度、遮挡 —— 全部是空间计算。让模型直接吐坐标，
本质是让它做一件它没有可靠能力的事。所以规格里没有坐标字段（见 `validate_spec.py`
的封闭字段集），坐标只从这里出。

## 前作栽在哪，本模块怎么防

前作 `draw-excalidraw` 把布局交给了 Dagre / ELK，只暴露一个 `layout.engine` 开关。
后果是：**布局不好时，唯一的动作是"换个引擎"或"改内容"，永远不是"调间距重跑"** ——
修复闭环从一开始就不存在。

本模块把布局参数收在**自己内部**（不放进规格），并把参数做成可调的，
好让 `check_layout.py` 的自动调参循环能失败 → 调参 → 重跑。

## 三个阶段的难度差别（诚实说明）

- **分层**（最长路径）与**坐标分配**：直白。
- **层内排序**（交叉最小化）：Sugiyama 里唯一不 trivial 的部分。本模块用
  barycenter 启发式 + 多轮来回扫描，**每一轮后数一次交叉数并保留最优排列** ——
  不是跑完就算。所以交叉数是这个模块唯一的客观质量指标。

## 环的处理

`architecture` / `dependency` 近似无环，但 `flow` / `state` 可能真的有环。
按标准做法：DFS 找出回边 → 反转它们得到一个 DAG 用于分层与排序 →
出坐标时再把回边的路径反过来（否则箭头方向就错了）。规格与边语义不变。

## 长边

跨越多层的边（rank 差 > 1）要插虚节点（dummy），否则：
① 交叉数算不准（相邻层之间才有定义）；② 边的路径会穿过中间层。

虚节点段带 `origin` 标记，标明它属于哪条原始边 —— 少了这个，从同一节点出发的
多条长边会互相"串线"，走成对方的分支。

用法（一般经 `check_layout.layout_with_retry` 调用，不直接用）：
    python3 layout.py spec.diagram.json --explain
"""

from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
import dataclasses
import math
import os
import sys
from dataclasses import dataclass, replace
from typing import Any

# **图类型这个枚举只有这一份。** `validate_spec.py` 的类型白名单直接从这里取 ——
# 以前它自己抄了一份，两份已经漂移过：`component` / `sequence` 在这个表里有方向，
# 但白名单不接受它们，所以永远走不到（校验先挡掉）。是死条目，已删。
DIRECTION_FOR_TYPE = {
    "architecture": "LR",
    "dependency": "TB",
    "flow": "TB",
    "state": "LR",
    "sequence": "LR",
    "mindmap": "LR",
    "network": "LR",
}

# ── 布局参数：只在脚本内部，不进规格 ────────────────────────
# 【已实测】rankSeparation 120 沿用前作 Dagre 默认值，实测这些指标对它不敏感；
# **nodeSeparation 从 70 提到 120** —— 70 是继承来的、没验过的值，量出来是这样：
#   同一份五层架构规格（19 节点 / 25 边，含正交路由）：
#     nodeSep 70  → 斜段占 3.9%、2 个标签被挤到压在节点框上、画布高 687
#     nodeSep 90~105 → 仍有 1 个标签压节点，斜段 9~10%（挤到连正交都排不下）
#     nodeSep 115 → 标签清干净，斜段 9.3%
#     nodeSep 120 → **标签 0、斜段 0%**，画布高 912   ← 拐点
#     nodeSep 145 → 同样干净，只是白占地方（高 1024）
# 所以取 120 —— 和 rankSeparation 同值，两个方向的呼吸空间一样大。
# 这一条的来历：先按参数扫描量，再取“再小就开始坏”的那个值，不凭手感定。
# 原则：别人失败经验里的**具体数值**值得复用；他们的**架构决策**不值得复用。
# 但注意——“前作用过、没被推翻”≠“已经验证过”。这两个数我们没量过，所以标待验证。
# 信任状态总表见 references/diagram-spec.md（“数值的信任状态”一节）。
DEFAULT_PARAMS: dict[str, float] = {
    "nodeSeparation": 120.0,
    "rankSeparation": 120.0,
    "barycenterRounds": 4.0,
}
# 自动调参的固定步长与上限（见 check_layout.py 的循环）
PARAM_STEP: dict[str, float] = {
    "nodeSeparation": 20.0,
    "rankSeparation": 30.0,
    "barycenterRounds": 4.0,
}
PARAM_LIMIT: dict[str, float] = {
    "nodeSeparation": 200.0,
    "rankSeparation": 400.0,
    "barycenterRounds": 12.0,
}
DUMMY_PREFIX = "__dummy_"
# ── 图标占位（有 `icon` 字段的节点）────────────────────────
# 图标缩放到 `icons.ICON_HEIGHT` 高，宽度随素材比例变。这两个数是当**尺寸拿不到时**
# 的保守占位（宁可多留白，也不能让图标盖住文字），以及上下留的空隙。
ICON_RESERVE = 30.0
ICON_GAP = 10.0
ICON_VERTICAL_PAD = 6.0

# ── 绕行：连线不许穿过别的节点（P2 / P10）────────────────────
#
# 这几个数都是**待验证**的（没有真实数据校准，见 diagram-spec.md 的信任状态总表）：
# 间隙沿用“元素最小间隙”那一个数，不另起一套。
NODE_CLEARANCE = 12.0
EDGE_MIN = 24.0             # 一条连线上最短的可见段。**唯一定义在这里** ——
                            # check_layout 的判据也从它取：两边各写一个数，迟早会漂。
SMALL_DODGE = 40.0          # 让开这么多像素以内算「小动作」；再多就该换贴车道的画法
# 折点的免费额度：到这一步为止的折点**不算账**。超过的部分会加进排序键的档位里
# （`_path_rank`），也就是“宁可换一条车道，也别折个没完”。
#
# 为什么是 2：把 7 个端到端夹具 + 一份真实的 25 节点竖版流程量了一遍，
# **正常边的折点中位/上界就是 2**（一条跨多层的边典型形状是
# “横→竖→横”或“竖→横→竖”）；3 以上就已经是绕行，10 那种是路由自己的毛病。
# 定 2 等于“两折之内免罚”，既不动绝大多数正常边，又能在“挠 10 次”与“走空车道”
# 之间选后者 —— 实测那条 10 折点的边改走车道后降到 2。
BEND_TOLERANCE = 2
                            # （实测：把单点推到 424px 的 V 形，比贴着障碍走更乱）
# 把挡路的线段推开时，偏移量试探的步长与上限。
# 上限就是“推不出去就算了”的那条线 —— 病态图里无限推比不推更糟。
DETOUR_STEP = 28.0
DETOUR_MAX_OFFSET = 280.0
# 最多几轮。一轮解决一处，多轮是给“推完之后又撞上别的”留的余地。
DETOUR_ROUNDS = 6

# ── 径向布局：思维导图（#94）──────────────────────────────────
#
# 思维导图要的是**同心环**（根在中心、按深度铺在环上），不是把分层布局转 90° ——
# 后者出来是一棵树被压扁，而不是"中心辐射"。
#
# 三件事要算对，缺一个就不像：
#   1. **扇区**：每个子树占一段连续角度，按**叶子数**分配 —— 否则一边挤一边空
#   2. **半径**：逐环外推，且必须让**同环相邻节点**不重叠（角度间距 × 半径 ≥ 两者半宽 + 间隙）
#   3. **端点**：连线是朝外的辐条，走两个节点中心之间的直线并裁到盒子边上 ——
#      分层那套"按四个边贴点"的规则在这里不成立
RING_GAP = 46.0            # 环与环之间的净空
RADIAL_REFINE_STEPS = 60   # 半径外推的迭代上界：正常 2~4 轮收敛；这是护栏不是预算
RADIAL_MIN_PUSH = 2.0      # 每轮至少往外让这么多，保证迭代一定在推进
RING_ORDER_ROUNDS = 4      # 环内重排的交换轮数上界：一轮全试一遍，没改进就停
RADIAL_GAP = 34.0          # 同环相邻节点之间的净空

# ── 折段：主轴太长时把它折成几段并排（P7）─────────────────────
#
# 为什么需要：`02-flow` 是一条 13 节点的链，主轴必然很长、交叉轴必然很空 ——
# 实测 114×380（0.30:1），缩到一屏就是一条竖线。**这不是间距能解决的**：
# 间距调小只会更窄、调大只会更长，因为层数不变。唯一能改的是层的排布方式。
#
# 判据用与可读区间同一组数（0.45~4.5），不另立一套。
WRAP_MIN_ASPECT = 0.45
WRAP_MAX_ASPECT = 4.5
# 段与段之间的空档。与 rankSeparation 同量级（120）但它们是两件事：
# 段内是"层与层的距离"，段间是"两块图之间的空白"，后者要更明显才看得出是折过来的。
WRAP_SEGMENT_GAP = 220.0
# 跨栏车道之间的间距。实测踩过：两条跨栏边（`disposable→finishRefresh` 与
# `disposable→failure`）拿到同一个空档 x，**精确重叠**画成了同一条线 ——
# 看上去是"一根线"，其实是两根。现在按用过的次数依次错开。
WRAP_LANE_STEP = 34.0
# 通用车道分配（`_spread_lanes`）：同一条车道线上重叠的段要错开时用这两个数。
# 步长沿用折段那套（34px）；空档放不下就压密，但不再低于 LANE_STEP_MIN ——
# 再密就分不出是两条线了，宁可夹在空档边上。
# 逐个障碍让道时，一次让不够就再往外让一档（每档这么多像素）。
# 存在的理由：擦着障碍边缘走时，另一条边/另一个节点可能刚好压在那里 ——
# 试三档还不行就放弃这条候选，不硬拗。
SIDESTEP_WIDEN = 18.0
LANE_STEP_MIN = 14.0
LANE_EDGE_MARGIN = 10.0      # 车道离空档边界（节点外缘）至少留这么多
# 两条线共线重合约 1px 就算“画成一根线” —— 车道分配要避开的正是它。
# **唯一定义在这里**：`check_layout` 的「连线重合」检查也从这里取，
# 两边各写一个数迟早会漂（`EDGE_MIN` 那条注释说的就是这件事）。
EDGE_OVERLAP_MIN = 1.0
# 主轴超过这么长才考虑折。**比例分不出"三个节点排一行"和"十三个节点排一行"** ——
# 两者都是 13:1，但前者是一张小图（一屏放得下），后者才是真长条。
# 少了这条，几张测试用的小图都会被折，几何也跟着变得莫名其妙。
#
# 两个方向的阈值不同，这是**判断**不是推导 —— 因为实测证明没有任何纯几何判据
# 能分开这两种情况：`04-state` 的自然主轴（2090）比 `02-flow`（1734）还长，
# 长短和比例都说"更该折"，但折完 `04-state` 反而更难读。
# 真正的差别在阅读方式：
#   TB 的细长条 = 一条竖线，**任何屏幕都放不下**（屏幕是横的）→ 早折
#   LR 的长条 = 本来就是这个方向该有的样子，横着读是自然的 → 长到两屏以上才折
WRAP_MIN_MAIN = {"TB": 1600.0, "LR": 2400.0}


# 每层最多几个节点还算"链式"。链式图折段是有意义的：主轴长是因为**层数多**，
# 交叉轴空是因为**每层没几个节点**。密集图不一样 —— 它宽高比本来就在区间内，
# 折它只会把段间的连线拉长、横穿过去（实测：05-network 穿节点 1 → 4）。
WRAP_MAX_LAYER_SIZE = 2
# 多阶段分组流程在主轴过长、比例出区间时，允许按“阶段边界且跨边界边很少”的瓶颈切点折栏/折行，
# 避免 50 节点全链路被拉成 16000px 长条或被迫人工拆成多个孤立面板。
WRAP_STAGE_MAX_CUT_EDGES = 4
WRAP_STAGE_MAX_SEGMENTS = 3


def segments_needed(main_total: float, cross_total: float,
                    max_layer: int = 1, direction: str = "TB") -> int:
    """要把主轴折成几段。返回 1 表示**不折**。

    两个条件都要满足才折：

    三个条件都要满足才折：

    1. **真的长**（`WRAP_MIN_MAIN`，按方向取值）—— 比例不够，得看绝对长度。
    2. **比例出区间**（`WRAP_MIN/MAX_ASPECT`，和可读区间同一组数）。
    3. **是链式图**（`WRAP_MAX_LAYER_SIZE`）—— 折段的收益是消掉长条，代价是
       段间连线要绕路；密集图本来就不是长条，付这个代价是净亏。
    """
    if cross_total <= 0 or main_total <= 0:
        return 1
    if max_layer > WRAP_MAX_LAYER_SIZE:
        return 1
    if main_total < WRAP_MIN_MAIN.get(direction, 2400.0):
        return 1
    aspect = (cross_total / main_total) if direction == "TB" else (main_total / cross_total)
    if WRAP_MIN_ASPECT <= aspect <= WRAP_MAX_ASPECT:
        return 1
    return max(1, round((main_total / cross_total) ** 0.5))


# ── 枢纽节点：扇出大的节点在**交叉轴**上长一点（P12）──────────
#
# 为什么：边的落点是沿节点边缘均分的，节点太小就摊不开。实测 order 有 7 条边、
# 节点只有 64px 高 → 7 个锚点挤在 46px 里，相邻只差 6.6px，远处看还是一束。
#
# 为什么只长交叉轴：主轴方向长大会把层间距顶开、整张图被拉长；交叉轴长一点
# 只是在那一列/那一行里多占一点，代价小得多。
#
# 代价（实测过）：节点变高 → 那一层变高变宽 → 整图长宽比跟着动。
# 对 04-state（9.7:1 太宽）和 02-flow（0.3:1 太高）这两种极端反倒是**改善**。
HUB_MIN_FANOUT = 3          # 低于这个数不算枢纽，长它没意义
HUB_GROWTH_PER_EDGE = 14.0  # 每多一条边长这么多
HUB_GROWTH_MAX = 60.0       # 最多长这么多（不封顶的话大枢纽会失衡）


def hub_extra(fanout: int) -> float:
    """这个扇出数该让交叉轴多长。"""
    if fanout < HUB_MIN_FANOUT:
        return 0.0
    return min(HUB_GROWTH_MAX, (fanout - HUB_MIN_FANOUT + 1) * HUB_GROWTH_PER_EDGE)


def fanout_of(spec: dict) -> dict:
    """每个节点连了几条边（进出都算）—— 落点是沿边缘摊开的，两边都占地方。"""
    counts: dict[str, int] = {}
    for edge in spec.get("edges") or []:
        for end in ("from", "to"):
            if edge.get(end):
                counts[edge[end]] = counts.get(edge[end], 0) + 1
    return counts


def main_axis(spec: dict) -> str:
    """这张图的主轴方向 —— 决定“交叉轴”是宽还是高。"""
    return spec.get("direction") or DIRECTION_FOR_TYPE.get(spec.get("type", ""), "LR")
# 同一侧挂多条边时，贴点沿这侧铺开的跨度占边长多少。
#
# 为什么留边距：贴点贴到角上，线与节点的邻边会“粘”在一起；
# 而 0.72 是**待验证**值（没有真实数据校准过，见 diagram-spec.md 的信任状态总表）。
# 只有一条边时**不铺开**，贴点就是边中点 —— 与改之前完全一致（零回归）。
ATTACH_SPAN = 0.72
# 贴点离盒面两角的最小距离（对照同类渲染器的 port gutter = 16px）。
# 线从框角进出像是贴着边框溜走，而手绘描边在角上抖得最厉害。
ANCHOR_CORNER_GUTTER = 16.0
# 虚节点在交叉轴上的间距。不复用 nodeSeparation（70）—— 虚节点高度为 0，
# 给它一整个节点间距会把层横向撑得很空；但也不能是 0，否则自同一节点出发的
# 平行长边会完全重叠、看上去是一条线。20 取自 Dagre 的 edgesep 默认值。
DUMMY_SEPARATION = 20.0


@dataclass(frozen=True)
class Box:
    """节点的视觉尺寸。由 `text_metrics.measure` 按文字反推，不由模型给。"""

    width: float
    height: float


@dataclass(frozen=True)
class Placed:
    id: str
    x: float
    y: float
    width: float
    height: float
    rank: int


@dataclass
class LayoutResult:
    direction: str
    params: dict[str, float]
    ranks: dict[str, int]
    order: dict[int, list[str]]
    placed: dict[str, Placed]
    edges: list[dict]
    crossings: int
    crossing_origins: list[list[int]]
    dummy_count: int
    reversed_edges: list[tuple[str, str]]
    pin_conflicts: list[str]

    def real_nodes(self) -> dict[str, Placed]:
        return {k: v for k, v in self.placed.items() if not k.startswith(DUMMY_PREFIX)}

    def as_dict(self) -> dict:
        return {
            "direction": self.direction,
            "params": self.params,
            "ranks": {k: v for k, v in self.ranks.items()
                      if not k.startswith(DUMMY_PREFIX)},
            "order": {str(k): v for k, v in self.order.items()},
            "crossings": self.crossings,
            "crossing_origins": self.crossing_origins,
            "dummy_count": self.dummy_count,
            "reversed_edges": [list(e) for e in self.reversed_edges],
            "pin_conflicts": self.pin_conflicts,
            "nodes": {k: {"x": v.x, "y": v.y, "width": v.width, "height": v.height,
                          "rank": v.rank} for k, v in self.real_nodes().items()},
            "edges": self.edges,
        }


# ── 图基础 ──────────────────────────────────────────────────
def _adjacency(node_ids: list[str], edges: list[dict], forward: bool) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {n: [] for n in node_ids}
    for e in edges:
        if forward:
            a, b = e["from"], e["to"]
        else:
            a, b = e["to"], e["from"]
        if a in out and b in out:
            out[a].append(b)
    return out


def break_cycles(node_ids: list[str], edges: list[dict]
                 ) -> tuple[list[dict], list[tuple[str, str]]]:
    """DFS 找出回边并反转，返回 (无环边表, 被反转的边列表)。

    反转的边在出坐标时要再反回来，否则箭头方向就错了。
    """
    color: dict[str, int] = {n: 0 for n in node_ids}   # 0 白 1 灰 2 黑
    succ = _adjacency(node_ids, edges, forward=True)
    reversed_set: set[tuple[str, str]] = set()

    for root in node_ids:
        if color[root] != 0:
            continue
        stack: list[tuple[str, int]] = [(root, 0)]
        color[root] = 1
        while stack:
            node, i = stack[-1]
            if i < len(succ[node]):
                nxt = succ[node][i]
                stack[-1] = (node, i + 1)
                if color.get(nxt, 2) == 1:          # 指向还在栈上的节点 = 回边
                    reversed_set.add((node, nxt))
                elif color.get(nxt, 2) == 0:
                    color[nxt] = 1
                    stack.append((nxt, 0))
            else:
                color[node] = 2
                stack.pop()

    dag: list[dict] = []
    for e in edges:
        key = (e["from"], e["to"])
        if key in reversed_set:
            dag.append({**e, "from": e["to"], "to": e["from"], "_cycle_reversed": True})
        else:
            dag.append({**e, "_cycle_reversed": False})
    return dag, sorted(reversed_set)


def _topological(node_ids: list[str], edges: list[dict]) -> list[str]:
    indeg = {n: 0 for n in node_ids}
    for e in edges:
        if e["from"] in indeg and e["to"] in indeg:
            indeg[e["to"]] += 1
    queue = [n for n in node_ids if indeg[n] == 0]
    out: list[str] = []
    while queue:
        n = queue.pop(0)
        out.append(n)
        for m in _adjacency([n], edges, forward=True)[n]:
            indeg[m] -= 1
            if indeg[m] == 0:
                queue.append(m)
    # break_cycles 之后理论上不会有剩余环；留个退路而不是静默丢节点
    for n in node_ids:
        if n not in out:
            out.append(n)
    return out


def _rank_conflicts(ranks: dict[str, int], edges: list[dict]) -> list[tuple[str, str, int, int]]:
    return [(e["from"], e["to"], ranks[e["from"]], ranks[e["to"]])
            for e in edges
            if e["from"] in ranks and e["to"] in ranks
            and ranks[e["to"]] <= ranks[e["from"]]]


def _raise_conflicts(bad: list[tuple[str, str, int, int]], why: str) -> None:
    detail = "；".join(f"{a}(rank {ra}) → {b}(rank {rb})" for a, b, ra, rb in bad)
    raise ValueError(f"{why}，无法排出合法的层：{detail}")


# ── 阶段一：分层 ────────────────────────────────────────────
def _tighten_sources(node_ids: list[str], dag: list[dict], ranks: dict[str, int],
                     explicit: dict[str, int] | None,
                     groups_of: dict[str, str] | None) -> None:
    """把悬空在最前面（入度为 0 且远早于消费方）的源节点拉近到其后继之前。

    典型场景：阶段 5 的定时同步表 `sync_22827` 没有前置节点，朴素最长路径会把它扔到 rank 0
    （紧挨着阶段 1 的入口），导致阶段 5 的区域框把阶段 1~4 全部吞进去，并拉出跨 25 层的超长边。
    """
    explicit_set = set(explicit or ())
    preds = _adjacency(node_ids, dag, forward=False)
    succ = _adjacency(node_ids, dag, forward=True)
    order = _topological(node_ids, dag)
    for n in reversed(order):
        if n in explicit_set or preds[n] or not succ[n]:
            continue
        min_succ = min(ranks[c] for c in succ[n] if c in ranks)
        target = min_succ - 1
        if target <= ranks[n]:
            continue
        gid = groups_of.get(n) if groups_of else None
        if gid is not None:
            # 同组内有后继，或跨组跳跃 >= 2 层时收紧，避免把本组包围盒拉长跨过其他阶段
            same_group_succ = any(groups_of.get(c) == gid for c in succ[n])
            if same_group_succ or (min_succ - ranks[n] >= 2):
                ranks[n] = target
        elif min_succ - ranks[n] >= 3:
            # 无分组时仅收紧悬空 ≥3 层的侧向数据源，保持常规 2~3 层架构图左列对齐稳定
            ranks[n] = target


def _separate_group_stages(node_ids: list[str], dag: list[dict], ranks: dict[str, int],
                           explicit: dict[str, int] | None,
                           groups_of: dict[str, str] | None) -> None:
    """对有明确先后流向（单向无环）的阶段分组做层界隔离，防止相邻阶段共享同一 rank 而框体互吞。

    只处理严格单向流向 `(G_a → G_b 且 G_b 不可达 G_a)`：
    - 顺序阶段 ①→②→③→④→⑤→⑥ 自动落到互不相交的 rank 区间，彻底消除区域框重叠与夹杂非成员；
    - 无依赖的并行分组保持同层并排，不被强行串行化；
    - 若推进会与用户显式 `rank` 冲突，则自动跳过该对，绝不破坏硬约束。
    """
    if not groups_of:
        return
    members: dict[str, list[str]] = {}
    for nid in node_ids:
        gid = groups_of.get(nid)
        if gid:
            members.setdefault(gid, []).append(nid)
    if len(members) < 2:
        return

    g_edges: dict[str, set[str]] = {g: set() for g in members}
    for e in dag:
        ga, gb = groups_of.get(e["from"]), groups_of.get(e["to"])
        if ga and gb and ga != gb:
            g_edges[ga].add(gb)

    # 计算组间可达性，识别严格单向阶段对
    g_reach: dict[str, set[str]] = {}
    for g in members:
        seen: set[str] = set()
        stack = list(g_edges[g])
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(g_edges.get(cur, ()))
        g_reach[g] = seen

    strict_pairs = [
        (ga, gb)
        for ga in members
        for gb in sorted(g_edges[ga])
        if ga not in g_reach[gb]
    ]
    if not strict_pairs:
        return

    explicit_set = set(explicit or ())
    topo = _topological(node_ids, dag)
    preds = _adjacency(node_ids, dag, forward=False)

    for _ in range(len(members) + 1):
        changed = False
        for ga, gb in strict_pairs:
            max_a = max(ranks[u] for u in members[ga])
            min_b = min(ranks[v] for v in members[gb])
            if min_b > max_a:
                continue
            delta = max_a + 1 - min_b
            trial = dict(ranks)
            for v in members[gb]:
                trial[v] += delta
            # 沿拓扑序向后推，维持每条边 rank[to] >= rank[from] + 1
            for n in topo:
                if preds[n]:
                    need = max(trial[p] + 1 for p in preds[n] if p in trial)
                    if trial[n] < need:
                        trial[n] = need
            if any(trial[n] != explicit[n] for n in explicit_set if n in trial):
                continue
            if _rank_conflicts(trial, dag):
                continue
            ranks.update(trial)
            changed = True
        if not changed:
            break


def _network_simplex_ranks(node_ids: list[str], dag: list[dict],
                           ranks: dict[str, int],
                           explicit: dict[str, int] | None,
                           groups_of: dict[str, str] | None = None) -> None:
    """用 Gansner Network Simplex（紧生成树 + 负割值换边）最小化全图边跨度总和与虚节点数。

    - 无显式 `rank` 约束时，对每个弱连通分量执行精确的 Network Simplex，显著缩短高扇出分支
      与延迟汇合子图的边跨度；
    - 存在显式 `rank` 或阶段分组约束时，在不破坏任何硬约束与阶段边界的前提下执行有界跨度收紧；
    - 仅当总边跨度严格下降且零拓扑冲突时采纳结果，确保单调不退化。
    """
    if len(node_ids) < 3 or not dag:
        return

    weights: dict[tuple[str, str], int] = {}
    node_set = set(node_ids)
    for e in dag:
        u, v = e["from"], e["to"]
        if u in node_set and v in node_set and u != v:
            weights[(u, v)] = weights.get((u, v), 0) + 1
    if not weights:
        return

    explicit_set = set(explicit or ())

    def _total_span(r: dict[str, int]) -> int:
        return sum((r[v] - r[u]) * w for (u, v), w in weights.items())

    # 若存在显式 rank 约束，走安全有界收紧（绝不动 explicit 节点）
    if explicit_set:
        preds = _adjacency(node_ids, dag, forward=False)
        succs = _adjacency(node_ids, dag, forward=True)
        for _ in range(len(node_ids)):
            changed = False
            for nid in node_ids:
                if nid in explicit_set:
                    continue
                in_w = sum(weights.get((p, nid), 0) for p in set(preds[nid]))
                out_w = sum(weights.get((nid, c), 0) for c in set(succs[nid]))
                lo = max((ranks[p] + 1 for p in preds[nid] if p in ranks), default=None)
                hi = min((ranks[c] - 1 for c in succs[nid] if c in ranks), default=None)
                target = ranks[nid]
                if out_w > in_w and hi is not None and hi > target:
                    target = hi
                elif in_w > out_w and lo is not None and lo < target:
                    target = lo
                if target != ranks[nid]:
                    if groups_of and nid in groups_of:
                        gid = groups_of[nid]
                        g_ranks = [ranks[m] for m in node_ids if groups_of.get(m) == gid]
                        if target < min(g_ranks) or target > max(g_ranks):
                            continue
                    ranks[nid] = target
                    changed = True
            if not changed:
                break
        return

    # 无显式 rank：按弱连通分量跑精确 Network Simplex
    undir: dict[str, list[str]] = {n: [] for n in node_ids}
    out_edges: dict[str, list[str]] = {n: [] for n in node_ids}
    in_edges: dict[str, list[str]] = {n: [] for n in node_ids}
    for (u, v) in weights:
        undir[u].append(v)
        undir[v].append(u)
        out_edges[u].append(v)
        in_edges[v].append(u)

    index_of = {n: i for i, n in enumerate(node_ids)}
    visited_all: set[str] = set()
    trial = dict(ranks)

    for seed in node_ids:
        if seed in visited_all:
            continue
        comp: list[str] = []
        q = [seed]
        visited_all.add(seed)
        while q:
            cur = q.pop()
            comp.append(cur)
            for nb in undir[cur]:
                if nb not in visited_all:
                    visited_all.add(nb)
                    q.append(nb)
        comp.sort(key=index_of.__getitem__)
        if len(comp) < 3:
            continue
        comp_set = set(comp)
        comp_edges = [(u, v) for (u, v) in weights if u in comp_set and v in comp_set]
        if not comp_edges:
            continue

        # 1) 构造可行紧生成树（feasible tight tree）
        r_comp = {n: trial[n] for n in comp}
        tree: dict[str, set[str]] = {comp[0]: set()}

        def _grow_tight() -> None:
            stack = list(tree.keys())
            while stack:
                v = stack.pop()
                for w in out_edges[v]:
                    if w in comp_set and w not in tree and r_comp[w] - r_comp[v] == 1:
                        tree[w] = {v}
                        tree[v].add(w)
                        stack.append(w)
                for u in in_edges[v]:
                    if u in comp_set and u not in tree and r_comp[v] - r_comp[u] == 1:
                        tree[u] = {v}
                        tree[v].add(u)
                        stack.append(u)

        while len(tree) < len(comp):
            _grow_tight()
            if len(tree) >= len(comp):
                break
            best_edge = None
            best_slack = math.inf
            for u, v in comp_edges:
                in_u = u in tree
                in_v = v in tree
                if in_u != in_v:
                    sl = r_comp[v] - r_comp[u] - 1
                    if sl < best_slack:
                        best_slack = sl
                        best_edge = (u, v)
            if best_edge is None:
                break
            u, v = best_edge
            delta = (r_comp[v] - r_comp[u] - 1) if (u in tree) else -(r_comp[v] - r_comp[u] - 1)
            for n in tree:
                r_comp[n] += delta

        if len(tree) != len(comp):
            continue

        root = comp[0]

        def _tree_meta() -> tuple[dict[str, int], dict[str, int], dict[str, str | None], list[str]]:
            low: dict[str, int] = {}
            lim: dict[str, int] = {}
            parent: dict[str, str | None] = {root: None}
            post: list[str] = []
            # 迭代后序 DFS（防止超深图触发递归栈上限）
            stack: list[tuple[str, str | None, bool]] = [(root, None, False)]
            next_lim = 1
            seen_dfs: set[str] = set()
            while stack:
                v, par, done = stack.pop()
                if done:
                    lim[v] = next_lim
                    next_lim += 1
                    post.append(v)
                    continue
                if v in seen_dfs:
                    continue
                seen_dfs.add(v)
                parent[v] = par
                low[v] = next_lim
                stack.append((v, par, True))
                for nb in sorted(tree[v], key=index_of.__getitem__, reverse=True):
                    if nb != par and nb not in seen_dfs:
                        stack.append((nb, v, False))
            return low, lim, parent, post

        def _calc_cut_values(parent: dict[str, str | None], post: list[str]
                             ) -> dict[tuple[str, str], int]:
            cuts: dict[tuple[str, str], int] = {}
            for child in post[:-1]:
                par = parent[child]
                if par is None:
                    continue
                if (child, par) in weights:
                    child_is_tail = True
                    cv = weights[(child, par)]
                else:
                    child_is_tail = False
                    cv = weights[(par, child)]
                for other in in_edges[child]:
                    if other == par or other not in comp_set:
                        continue
                    points_to_head = (not child_is_tail)
                    ow = weights[(other, child)]
                    cv += ow if points_to_head else -ow
                    if other in tree[child]:
                        ocv = cuts.get((other, child), cuts.get((child, other), 0))
                        cv += -ocv if points_to_head else ocv
                for other in out_edges[child]:
                    if other == par or other not in comp_set:
                        continue
                    points_to_head = child_is_tail
                    ow = weights[(child, other)]
                    cv += ow if points_to_head else -ow
                    if other in tree[child]:
                        ocv = cuts.get((other, child), cuts.get((child, other), 0))
                        cv += -ocv if points_to_head else ocv
                cuts[(child, par)] = cv
            return cuts

        # 2) 迭代消去负割值树边
        max_pivots = len(comp) * 4 + 32
        for _ in range(max_pivots):
            low, lim, parent, post = _tree_meta()
            cuts = _calc_cut_values(parent, post)
            leave = None
            for edge_key, cv in cuts.items():
                if cv < 0:
                    leave = edge_key
                    break
            if leave is None:
                break
            v, w = leave
            if (v, w) not in weights:
                v, w = w, v
            flip = lim[v] > lim[w]
            tail_node = w if flip else v
            t_lo, t_hi = low[tail_node], lim[tail_node]

            def _is_desc(node: str) -> bool:
                return t_lo <= lim[node] <= t_hi

            enter = None
            best_sl = math.inf
            for a, b in comp_edges:
                if (flip == _is_desc(a)) and (flip != _is_desc(b)):
                    sl = r_comp[b] - r_comp[a] - 1
                    if sl < best_sl:
                        best_sl = sl
                        enter = (a, b)
            if enter is None:
                break
            tree[leave[0]].discard(leave[1])
            tree[leave[1]].discard(leave[0])
            tree[enter[0]].add(enter[1])
            tree[enter[1]].add(enter[0])
            # 沿新树前序重算 rank
            seen_u = {root}
            q_u = [root]
            while q_u:
                cur = q_u.pop()
                for nb in tree[cur]:
                    if nb in seen_u:
                        continue
                    seen_u.add(nb)
                    if (cur, nb) in weights:
                        r_comp[nb] = r_comp[cur] + 1
                    else:
                        r_comp[nb] = r_comp[cur] - 1
                    q_u.append(nb)

        min_r = min(r_comp.values())
        for n in comp:
            trial[n] = r_comp[n] - min_r

    if not _rank_conflicts(trial, dag) and _total_span(trial) < _total_span(ranks):
        ranks.update(trial)


def assign_ranks(node_ids: list[str], dag: list[dict],
                 explicit: dict[str, int] | None = None,
                 groups_of: dict[str, str] | None = None) -> dict[str, int]:
    """最长路径分层 + Network Simplex 紧致化，应用 `rank` 约束与阶段分组层界隔离。

    显式 `rank` 当**硬约束**：设完之后向前推后继（至少 r+1）。若因此违反 rank
    关系，抛错而不是悄悄放宽 —— 那是规格写错了，该让用户知道。
    """
    order = _topological(node_ids, dag)
    preds = _adjacency(node_ids, dag, forward=False)
    ranks = {n: 0 for n in node_ids}
    for n in order:
        if preds[n]:
            ranks[n] = max(ranks[p] + 1 for p in preds[n] if p in ranks)

    overridden: list[tuple[str, int, int]] = []
    for n in order:
        if explicit and n in explicit:
            ranks[n] = explicit[n]
        if preds[n]:
            pushed = max(ranks[n], max(ranks[p] + 1 for p in preds[n]))
            if explicit and n in explicit and pushed != explicit[n]:
                overridden.append((n, explicit[n], pushed))
            ranks[n] = pushed

    if overridden:
        detail = "；".join(f"{n} 写了 rank {want}，但它的前驱要求 ≥{got}"
                          for n, want, got in overridden)
        raise ValueError(
            f"rank 约束与边方向矛盾：{detail}。"
            f"要么改 rank，要么把边的方向反过来。"
        )

    bad = _rank_conflicts(ranks, dag)
    if bad:
        _raise_conflicts(bad, "rank 约束相互冲突")

    _network_simplex_ranks(node_ids, dag, ranks, explicit, groups_of)
    _tighten_sources(node_ids, dag, ranks, explicit, groups_of)
    _separate_group_stages(node_ids, dag, ranks, explicit, groups_of)
    _tighten_sources(node_ids, dag, ranks, explicit, groups_of)
    return ranks


def apply_axis_pins(ranks: dict[str, int], pins: dict[str, str], direction: str,
                    dag: list[dict]) -> tuple[dict[str, int], list[str]]:
    """主轴方向的 pin（LR 的 left/right、TB 的 top/bottom）→ 强制取该轴两端。

    这里**必须复核一次边约束**：把一个有前驱的节点钉到 rank 0，等于要求它和
    前驱同层，那是排不出合法分层的。发现冲突就退回原 rank 并记下来 ——
    悄悄放宽会让 pin 变成一个有时管用有时不管用的东西。
    """
    if not ranks:
        return ranks, []
    low_pin, high_pin = ("left", "right") if direction == "LR" else ("top", "bottom")
    out = dict(ranks)
    conflicts: list[str] = []
    lo, hi = min(ranks.values()), max(ranks.values())
    for node, pin in pins.items():
        if node not in out or pin not in (low_pin, high_pin):
            continue
        original = out[node]
        out[node] = lo if pin == low_pin else hi
        bad = _rank_conflicts(out, dag)
        if bad:
            out[node] = original
            first = bad[0]
            conflicts.append(
                f"{node} 的 pin: {pin} 与图结构冲突"
                f"（{first[0]} → {first[1]} 会变成同层或逆序），已退回 rank {original}"
            )
    return out, conflicts


def insert_dummies(ranks: dict[str, int], dag: list[dict]
                   ) -> tuple[dict[str, int], list[dict], list[dict], list[str]]:
    """给跨多层的边插虚节点。

    返回 (含虚节点的 ranks, 展开后的边段, 原始边表, 虚节点 id 列表)。
    虚节点宽度按 0 处理（只占排序槽位，不占视觉空间）。

    每个边段带 `origin` —— 原始边的**下标**，而不是 (from, to) 对：
    ① 少了这个标记，拆出来的段无法归因；
    ② 用 `from` 匹配也不行，一个节点可以同时是好几条长边的起点，
       那样它们会全部走成同一条链；
    ③ 用 (from, to) 也不够，重复边（同一对节点之间两条边）会被合并成一条。
    下标是唯一且不会撞的。
    """
    all_ranks = dict(ranks)
    segments: list[dict] = []
    origins: list[dict] = []
    dummy_ids: list[str] = []
    counter = 0

    for idx, e in enumerate(dag):
        a, b = e["from"], e["to"]
        origins.append({**e, "origin": idx})
        if ranks[b] - ranks[a] <= 1:
            segments.append({**e, "origin": idx})
            continue
        prev = a
        for r in range(ranks[a] + 1, ranks[b]):
            did = f"{DUMMY_PREFIX}{counter}"
            counter += 1
            all_ranks[did] = r
            dummy_ids.append(did)
            segments.append({**e, "from": prev, "to": did, "origin": idx})
            prev = did
        segments.append({**e, "from": prev, "to": b, "origin": idx})
    return all_ranks, segments, origins, dummy_ids


# ── 阶段二：层内排序 ────────────────────────────────────────
def crossing_pairs(order: dict[int, list[str]], segments: list[dict]
                   ) -> list[tuple[dict, dict]]:
    """逐对找出真正交叉的边段。

    `count_crossings` 就是本函数的长度 —— 计数与定位**共用同一份实现**。
    分成两份写的话，“报了几处”和“报的是哪几处”迟早会对不上，
    而那种不一致比没有指标更糟：人会先怀疑自己的图。

    只算相邻层：跨层边已经被虚节点拆成逐层的段，所以定义是完整的。
    O(E²) —— 本 skill 的规模（6~14 节点）下清晰比快更重要。
    """
    pos: dict[str, int] = {}
    rank_of: dict[str, int] = {}
    for r, layer in order.items():
        for i, n in enumerate(layer):
            pos[n] = i
            rank_of[n] = r

    by_pair: dict[tuple[int, int], list[dict]] = {}
    for s in segments:
        a, b = s["from"], s["to"]
        if a not in pos or b not in pos or rank_of[b] != rank_of[a] + 1:
            continue
        by_pair.setdefault((rank_of[a], rank_of[b]), []).append(s)

    out: list[tuple[dict, dict]] = []
    for group in by_pair.values():
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                u1, v1 = pos[group[i]["from"]], pos[group[i]["to"]]
                u2, v2 = pos[group[j]["from"]], pos[group[j]["to"]]
                if (u1 < u2 and v1 > v2) or (u1 > u2 and v1 < v2):
                    out.append((group[i], group[j]))
    return out


def count_crossings(order: dict[int, list[str]], segments: list[dict]) -> int:
    return len(crossing_pairs(order, segments))


def _barycenter(node: str, neighbors: dict[str, list[str]],
                pos: dict[str, int]) -> float | None:
    vals = [pos[n] for n in neighbors.get(node, []) if n in pos]
    return sum(vals) / len(vals) if vals else None


def _seed_order(ranks: dict[str, int], seed: list[str]) -> dict[int, list[str]]:
    layers: dict[int, list[str]] = {}
    for n in seed:
        if n in ranks:
            layers.setdefault(ranks[n], []).append(n)
    return layers


def _group_splits(order: dict[int, list[str]], groups_of: dict[str, str] | None) -> int:
    """统计同层内同一分组被其他分组或跨层虚节点打断成多段的次数（0 = 每组在层内连续且不被旁路虚节点劈开）。"""
    if not groups_of:
        return 0
    splits = 0
    for layer in order.values():
        seen: set[str] = set()
        prev: str | None = None
        for n in layer:
            g = groups_of.get(n)
            if g is None:
                # 虚节点/未分组节点落在同组两个成员之间也会把区域框从中间切穿
                prev = None
                continue
            if g != prev:
                if g in seen:
                    splits += 1
                seen.add(g)
                prev = g
    return splits


def _transpose_layers(current: dict[int, list[str]], segments: list[dict],
                      groups_of: dict[str, str] | None, max_passes: int = 4) -> None:
    """Sugiyama 经典邻接交换（transpose）：对每层相邻节点尝试互换，严格降低交叉或分组碎片。"""
    ranks_sorted = sorted(current)
    for _ in range(max_passes):
        improved = False
        cur_score = (count_crossings(current, segments), _group_splits(current, groups_of))
        if cur_score == (0, 0):
            break
        for r in ranks_sorted:
            layer = current[r]
            if len(layer) < 2:
                continue
            for i in range(len(layer) - 1):
                layer[i], layer[i + 1] = layer[i + 1], layer[i]
                cand_score = (count_crossings(current, segments), _group_splits(current, groups_of))
                if cand_score < cur_score:
                    cur_score = cand_score
                    improved = True
                else:
                    layer[i], layer[i + 1] = layer[i + 1], layer[i]
        if not improved:
            break


def order_layers(ranks: dict[str, int], segments: list[dict], seed: list[str],
                 rounds: float, groups_of: dict[str, str] | None = None
                 ) -> tuple[dict[int, list[str]], int]:
    """多起点 barycenter 双向扫描 + 邻接交换 transpose，**每轮保留最优排列**。

    保留最优这一点是关键：barycenter 不是单调改进的启发式，跑更多轮不保证更好；
    补上 transpose 邻接交换后，可解开对称分叉同重心导致的局部死结（如双子分支反序），
    并在交叉数相同时优先保证同组节点连续。
    """
    initial = _seed_order(ranks, seed)
    if not initial:
        return {}, 0

    nodes = list(ranks)
    preds = _adjacency(nodes, segments, forward=False)
    succ = _adjacency(nodes, segments, forward=True)
    max_rank = max(initial)

    best = {r: list(v) for r, v in initial.items()}
    best_cross = count_crossings(best, segments)
    best_score = (best_cross, _group_splits(best, groups_of))

    # 尝试原序与反序两个确定性起点；仅在严格更优时替换，不扰动已零交叉的图
    seeds = [seed]
    if best_score > (0, 0) and len(seed) > 1:
        seeds.append(list(reversed(seed)))

    for start_seed in seeds:
        current = _seed_order(ranks, start_seed)
        _transpose_layers(current, segments, groups_of, max_passes=2)
        c = count_crossings(current, segments)
        sc = (c, _group_splits(current, groups_of))
        if sc < best_score:
            best, best_cross, best_score = {r: list(v) for r, v in current.items()}, c, sc
        if best_score == (0, 0):
            break

        sweep = 0
        while sweep < rounds:
            sweep += 1
            for r in range(1, max_rank + 1):
                if not current.get(r):
                    continue
                pos = {n: i for layer in current.values() for i, n in enumerate(layer)}
                keys = {n: _barycenter(n, preds, pos) for n in current[r]}
                current[r] = sorted(current[r], key=lambda n: (keys[n] is None, keys[n] or 0.0))
            _transpose_layers(current, segments, groups_of, max_passes=2)
            c = count_crossings(current, segments)
            sc = (c, _group_splits(current, groups_of))
            if sc < best_score:
                best, best_cross, best_score = {r: list(v) for r, v in current.items()}, c, sc
            if best_score == (0, 0):
                break

            for r in range(max_rank - 1, -1, -1):
                if not current.get(r):
                    continue
                pos = {n: i for layer in current.values() for i, n in enumerate(layer)}
                keys = {n: _barycenter(n, succ, pos) for n in current[r]}
                current[r] = sorted(current[r], key=lambda n: (keys[n] is None, keys[n] or 0.0))
            _transpose_layers(current, segments, groups_of, max_passes=2)
            c = count_crossings(current, segments)
            sc = (c, _group_splits(current, groups_of))
            if sc < best_score:
                best, best_cross, best_score = {r: list(v) for r, v in current.items()}, c, sc
            if best_score == (0, 0):
                break
        if best_score == (0, 0):
            break

    return best, best_cross


def apply_cross_axis_pins(order: dict[int, list[str]], ranks: dict[str, int],
                          pins: dict[str, str], direction: str) -> dict[int, list[str]]:
    """交叉轴方向的 pin（LR 的 top/bottom、TB 的 left/right）→ 该层排最前 / 最后。"""
    cross_low, cross_high = ("top", "bottom") if direction == "LR" else ("left", "right")
    out = {r: list(layer) for r, layer in order.items()}
    for node, pin in pins.items():
        if pin not in (cross_low, cross_high):
            continue
        r = ranks.get(node)
        if r is None or r not in out:
            continue
        layer = [n for n in out[r] if n != node]
        out[r] = ([node] + layer) if pin == cross_low else (layer + [node])
    return out


# ── 阶段三：坐标分配 ────────────────────────────────────────
def aabb_gap(a: Any, b: Any) -> float:
    """两个包围盒之间的最短距离（重叠时为 0）。

    **间隙的唯一实现**：check_layout 的间隙校验和径向布局的自动外推都用它。
    两处各写一份的话就是第二个漂移点 —— 这个项目已经吃过几次这个亏。
    """
    gap_x = max(b.x - (a.x + a.width), a.x - (b.x + b.width), 0.0)
    gap_y = max(b.y - (a.y + a.height), a.y - (b.y + b.height), 0.0)
    return math.hypot(gap_x, gap_y)


def _aabb_deficit(a: Any, b: Any, want: float) -> float:
    """离 want 还差多少；**重叠时连渗入深度一起算**。

    这样外推一次就够，而不是每轮只挪 12px（上界只有 60 轮，慢慢挪会用完）。
    """
    dx = max(b.x - (a.x + a.width), a.x - (b.x + b.width))
    dy = max(b.y - (a.y + a.height), a.y - (b.y + b.height))
    if dx >= 0 and dy >= 0:
        return max(0.0, want - math.hypot(dx, dy))
    if dx < 0 and dy < 0:
        return want + min(-dx, -dy)      # 两轴都相交：最短分离平移
    return want - max(dx, dy, 0.0)


def support_extent(box: Any, ux: float, uy: float) -> float:
    """轴对齐盒子在**方向 (ux, uy)** 上的半宽。

    **唯一实现**：径向的半径外推、力导向的碰撞感知斥力都用它 —— 两处各写一份的话
    就是第二个漂移点（这个项目已经吃过几次这个亏）。
    单位方向不需要归一化也会错得很自然，所以这里显式归一化。
    """
    length = math.hypot(ux, uy) or 1.0
    return ((box.width / 2.0) * abs(ux / length)
            + (box.height / 2.0) * abs(uy / length))


def _radial_extent(box: Any, theta: float) -> float:
    """盒子在**半径方向**（角度 theta）上的半宽 = 支撑值在径向的分量。"""
    return support_extent(box, math.cos(theta), math.sin(theta))


def _tangential_extent(box: Any, theta: float) -> float:
    """盒子在**切向**上的半宽。"""
    return support_extent(box, -math.sin(theta), math.cos(theta))


def _angular_distance(first: float, second: float) -> float:
    delta = abs(first - second) % (2 * math.pi)
    return min(delta, 2 * math.pi - delta)


def _nearest_by_angle(node: str, members: list[str], angle: dict[str, float],
                      count: int = 2) -> list[str]:
    """角度上离 node 最近的若干个（跨环比较用）。

    不取全局最大：内环节点一多，"最宽的那个"会把整圈撑得毫无必要地大。
    取最近的几个（通常是它的父节点）才是有意义的那对。
    """
    return sorted(members, key=lambda m: _angular_distance(
        angle.get(m, 0.0), angle.get(node, 0.0)))[:count]


def _seed_radii(rings: dict[int, list[str]], angle: dict[str, float],
                boxes: dict[str, Any]) -> dict[int, float]:
    """半径初值：按**方向感知**的支撑值，不是 height/2。

    第一版拿 height/2 当"半径方向的半宽"，于是 150×50 的盒子在 -150° 方向上
    真实半宽 77px、公式只算 25px —— 两环的框直接叠上（实测间隙 0px）。
    轴对齐的盒子在半径方向上的半宽是 (w/2)|cosθ| + (h/2)|sinθ|。
    """
    radius: dict[int, float] = {}
    for index in sorted(rings):
        members = rings[index]
        if index == 0:
            radius[0] = 0.0
            continue
        inner_radius = radius.get(index - 1, 0.0)
        inner = rings.get(index - 1, [])
        need = inner_radius + RING_GAP
        for n in members:
            theta = angle.get(n, 0.0)
            extent = _radial_extent(boxes[n], theta)
            for m in _nearest_by_angle(n, inner, angle):
                need = max(need, inner_radius
                           + _radial_extent(boxes[m], angle.get(m, 0.0))
                           + extent + RING_GAP)
        if len(members) == 1:
            need = max(need, _tangential_extent(
                boxes[members[0]], angle.get(members[0], 0.0)) + RADIAL_GAP)
        else:
            # 同环相邻：角度差 × 半径 ≥ 切向半宽和 + 间隙
            for i, n in enumerate(members):
                other = members[(i + 1) % len(members)]
                delta = _angular_distance(angle.get(n, 0.0), angle.get(other, 0.0))
                delta = delta if delta > 1e-9 else 2 * math.pi
                span = (_tangential_extent(boxes[n], angle.get(n, 0.0))
                        + _tangential_extent(boxes[other], angle.get(other, 0.0)))
                need = max(need, (span + RADIAL_GAP) / delta)
        radius[index] = need
    return radius


def _place_rings(rings: dict[int, list[str]], angle: dict[str, float],
                 radius: dict[int, float], boxes: dict[str, Any]) -> dict[str, Any]:
    """把每环的节点摆到自己的圆上（位置是**中心**在 (r cosθ, r sinθ)）。"""
    placed: dict[str, Any] = {}
    for index in sorted(rings):
        r = radius.get(index, 0.0)
        for n in rings[index]:
            theta = angle.get(n, 0.0)
            box = boxes[n]
            placed[n] = Placed(id=n,
                               x=round(r * math.cos(theta) - box.width / 2.0, 2),
                               y=round(r * math.sin(theta) - box.height / 2.0, 2),
                               width=box.width, height=box.height, rank=index)
    return placed


def _ring_deficit(placed: dict[str, Any], ring_of: dict[str, int],
                  want: float) -> tuple[int | None, float, str, str]:
    """所有节点对里最严重的一处"离 want 还差多少"。"""
    worst_ring, worst_missing, worst_pair = None, 0.0, ("", "")
    ids = sorted(placed)
    for position, a_id in enumerate(ids):
        for b_id in ids[position + 1:]:
            missing = _aabb_deficit(placed[a_id], placed[b_id], want)
            if missing > worst_missing:
                worst_missing = missing
                worst_ring = max(ring_of[a_id], ring_of[b_id])
                worst_pair = (a_id, b_id)
    return worst_ring, worst_missing, worst_pair[0], worst_pair[1]


def _refine_radii(rings: dict[int, list[str]], angle: dict[str, float],
                  boxes: dict[str, Any]) -> tuple[dict[str, Any], dict[int, float]]:
    """半径定稿：**摆出来量真实间隙，不够就往外推**。

    初值公式再怎么修都是近似（盒子的占位随角度变、同环两个宽盒子彼此挤压），
    所以最终值由"量"决定，不由公式决定 —— 和折段那次"空档位置从摆好的坐标实测"
    是同一条原则。推的是**这一环连同它外面的所有环**，相对间距保持不变。

    60 轮还没收敛就不收敛了：交出去的图会带着真实的间隙问题，由间隙校验报阻塞项、
    进而拒绝出图 —— 布局层不替校验层兜底，也不假装成功。
    """
    radius = _seed_radii(rings, angle, boxes)
    ring_of = {n: index for index, members in rings.items() for n in members}
    want = NODE_CLEARANCE + 1.0
    placed = _place_rings(rings, angle, radius, boxes)
    for _ in range(RADIAL_REFINE_STEPS):
        hit, missing, first, second = _ring_deficit(placed, ring_of, want)
        if hit is None:
            return placed, radius
        if ring_of[first] == ring_of[second]:
            # 同环：往外推能拉开弧长，但增益是角度差倍数 → 按角度差放大
            delta = max(_angular_distance(angle.get(first, 0.0),
                                          angle.get(second, 0.0)), 0.05)
            push = max(missing / delta, RADIAL_MIN_PUSH)
        else:
            push = max(missing, RADIAL_MIN_PUSH)
        for index in list(radius):
            if index >= hit:
                radius[index] += push
        placed = _place_rings(rings, angle, radius, boxes)
    return placed, radius


def radial_tree(node_ids: list[str], edges: list[dict]) -> tuple[str, dict[str, int], dict[str, list[str]]]:
    """把图取成一棵树：返回 (根, 深度, 孩子表)。

    取根的顺序：**入度为 0 → 扇出最大 → 输入顺序**。都在输入里出现过并列的情况，
    所以三级都要有，结果才是确定的（同一份规格永远出同一张图）。
    有多条入边的节点按 BFS 先到先得，多余的边**仍然会被画出来**（只是不参与定位）——
    思维导图本来就可能有交叉引用。
    """
    children: dict[str, list[str]] = {n: [] for n in node_ids}
    indegree = {n: 0 for n in node_ids}
    outdegree = {n: 0 for n in node_ids}
    for edge in edges:
        a, b = edge["from"], edge["to"]
        if a in children and b in indegree and a != b:
            outdegree[a] += 1
            indegree[b] += 1
    roots = [n for n in node_ids if indegree[n] == 0] or list(node_ids)
    root = max(roots, key=lambda n: (outdegree[n], -node_ids.index(n)))

    depth = {root: 0}
    queue = [root]
    seen = {root}
    while queue:
        current = queue.pop(0)
        for edge in edges:
            if edge["from"] != current:
                continue
            child = edge["to"]
            if child in seen or child not in children:
                continue
            seen.add(child)
            children[current].append(child)
            depth[child] = depth[current] + 1
            queue.append(child)
    # 断开的节点（不在任何边里）挂在根下面，深度 1 —— 丢了它们等于丢内容
    for n in node_ids:
        if n not in depth:
            depth[n] = 1
            children[root].append(n)
    return root, depth, children


def _leaf_count(node: str, children: dict[str, list[str]],
                cache: dict[str, int]) -> int:
    if node not in cache:
        kids = children.get(node, [])
        cache[node] = 1 if not kids else sum(
            _leaf_count(k, children, cache) for k in kids)
    return cache[node]


# ── 力导向：网状图（#94）────────────────────────────────────────
#
# 网状图没有天然层级，分层会把它拉成一条长条（05-network 实测 4.3:1）。
# 力导向不假设层级：边当弹簧、节点当互相排斥的盒子，结构自己显形。
#
# **确定性是硬要求**：同一份规格永远出同一张图（否则"改一个标签，整张图重排"）。
# 所以初始位置用**确定的圆**（按输入顺序），不用随机数、不做多次重启取最优。
FORCE_ITERATIONS = 320        # 迭代轮数
FORCE_COOLING = 0.94          # 每轮温度衰减 = 每步位移的上界
FORCE_INITIAL_SPREAD = 0.62   # 初始圆半径 = 这个系数 × 理想间距 × √n
FORCE_OVERLAP_PUSH = 0.8      # 重叠时额外的分离力度（相对重叠深度）
FORCE_SEPARATION_ROUNDS = 80  # 收尾分离的轮数上界
# 下面两个系数是**扫出来的**（改源文件 + 子进程跑 emit 完整流水线，12 组各量一次；
# 之所以要子进程：emit 的布局是经 check_layout 的调参器调的，而 check_layout 每次被
# `load_sibling` 重新 exec 一份 —— 进程内 monkeypatch 挂不到它用的那份上，量不出差别）。
#
#   系数/份额     画布         比例   穿  软项
#   0.5 / 0.35   907×755      1.2    0    0
#   0.5 / 0.7    922×755      1.2    0    0   ← 选它
#   0.8 / 0.7   1070×949      1.1    0    0
#   1.4 / 0.7   1161×1596     1.4    0    0
#
# 12 组**都没有**穿节点、没有软项，所以差别只有"多紧"。选偏紧的那个不只是因为好看：
# **调参器只会加大间距（单向）** —— 默认偏松就永远不会被收紧，默认偏紧时该松的场合
# 调参器会自己补上。面积因此降到默认松值的 1/2.2。
FORCE_IDEAL_EXTRA = 0.5       # 理想中心距 = rankSeparation + 这个系数 × 节点平均长边
FORCE_CLEARANCE_SHARE = 0.7   # 最小间隙取 nodeSeparation 的多少（下限仍是 NODE_CLEARANCE）


def _force_centres(live: list[str], boxes: dict[str, Any],
                   edges: list[dict], params: dict[str, float]) -> dict[str, list[float]]:
    """力学迭代，返回每个节点的**中心**坐标。

    两个参数**真的连着**（不然调参那几轮对着它空转 —— 前作就是"有旋钮没人拧"）：
    - `rankSeparation` → 理想中心距（把连线拉长，对付"连线过短"）
    - `nodeSeparation` → 盒子之间至少留多少（对付"挨得过近"和"连线穿节点"）
    """
    typical = sum(max(boxes[n].width, boxes[n].height) for n in live) / len(live)
    ideal = (params.get("rankSeparation", DEFAULT_PARAMS["rankSeparation"])
             + FORCE_IDEAL_EXTRA * typical)
    clearance = max(NODE_CLEARANCE, FORCE_CLEARANCE_SHARE * params.get(
        "nodeSeparation", DEFAULT_PARAMS["nodeSeparation"]))

    radius = ideal * math.sqrt(len(live)) * FORCE_INITIAL_SPREAD
    centre: dict[str, list[float]] = {}
    for index, node in enumerate(live):
        theta = 2.0 * math.pi * index / len(live)
        centre[node] = [radius * math.cos(theta), radius * math.sin(theta)]
    temperature = radius * 0.35

    for _ in range(FORCE_ITERATIONS):
        disp = {node: [0.0, 0.0] for node in live}
        for i in range(len(live)):
            for j in range(i + 1, len(live)):
                first, second = live[i], live[j]
                dx = centre[first][0] - centre[second][0]
                dy = centre[first][1] - centre[second][1]
                distance = math.hypot(dx, dy)
                if distance < 1e-6:
                    # 完全重合：给一个**确定的**小偏移（按输入顺序），不能靠随机
                    dx, dy = 0.0, 1e-3 * (i + 1)
                    distance = math.hypot(dx, dy)
                ux, uy = dx / distance, dy / distance
                push = ideal * ideal / distance
                need = max(clearance, support_extent(boxes[first], ux, uy)
                           + support_extent(boxes[second], ux, uy))
                if distance < need:
                    push += (need - distance) * FORCE_OVERLAP_PUSH
                disp[first][0] += ux * push
                disp[first][1] += uy * push
                disp[second][0] -= ux * push
                disp[second][1] -= uy * push
        for edge in edges:
            a, b = edge.get("from"), edge.get("to")
            if a not in centre or b not in centre or a == b:
                continue
            dx = centre[a][0] - centre[b][0]
            dy = centre[a][1] - centre[b][1]
            distance = math.hypot(dx, dy) or 1e-6
            ux, uy = dx / distance, dy / distance
            pull = distance * distance / ideal
            disp[a][0] -= ux * pull
            disp[a][1] -= uy * pull
            disp[b][0] += ux * pull
            disp[b][1] += uy * pull
        for node in live:
            dx, dy = disp[node]
            length = math.hypot(dx, dy)
            if length < 1e-9:
                continue
            step = min(length, temperature)     # 步长上界 = 当前温度
            centre[node][0] += dx / length * step
            centre[node][1] += dy / length * step
        temperature *= FORCE_COOLING
    return centre


def _separate_boxes(placed: dict[str, Any], want: float) -> dict[str, Any]:
    """收尾分离：**摆出来量，不够就推开**（不指望力学一定收敛到不重叠）。

    用的是同一个 `_aabb_deficit`（径向的半径外推也用它）—— 同一件几何一份实现。
    推的方向是两个盒心的连线方向，各让一半。轮数有上界；到顶还没分开就如实交出去，
    由间隙校验报出来（布局层不替校验层兜底，也不假装成功）。
    """
    out = dict(placed)
    ids = sorted(out)
    for _ in range(FORCE_SEPARATION_ROUNDS):
        worst = 0.0
        for position, first in enumerate(ids):
            for second in ids[position + 1:]:
                a, b = out[first], out[second]
                deficit = _aabb_deficit(a, b, want)
                if deficit <= 0:
                    continue
                worst = max(worst, deficit)
                ax, ay = a.x + a.width / 2.0, a.y + a.height / 2.0
                bx, by = b.x + b.width / 2.0, b.y + b.height / 2.0
                dx, dy = ax - bx, ay - by
                length = math.hypot(dx, dy) or 1.0
                shift = deficit / 2.0 + 0.5
                out[first] = _shift(a, dx / length * shift, dy / length * shift)
                out[second] = _shift(b, -dx / length * shift, -dy / length * shift)
        if worst <= 0.0:
            break
    return out


def _shift(box: Any, dx: float, dy: float) -> Any:
    return Placed(id=box.id, x=round(box.x + dx, 2), y=round(box.y + dy, 2),
                  width=box.width, height=box.height, rank=box.rank)


def force_layout(node_ids: list[str], boxes: dict[str, Any], edges: list[dict],
                 params: dict[str, float]) -> tuple[dict[str, Any], dict[str, int],
                                                    dict[int, list[str]], list[dict]]:
    """力导向布局（网状图）。返回 (placed, depth, order, routed)。

    `depth` 与 `order` 对力导向没有意义（没有层）。给的是**统一的 0** ——
    没有任何东西消费它们（校验与落笔都只看坐标），但签名与径向保持一致，
    免得调用方要为两种布局写两套分支。
    """
    live = [n for n in node_ids if n in boxes]
    if not live:
        return {}, {}, {}, []
    centre = _force_centres(live, boxes, edges, params)
    placed = {}
    for node in live:
        box = boxes[node]
        # 力学算的是**中心**；Placed 存左上角
        placed[node] = Placed(id=node,
                              x=round(centre[node][0] - box.width / 2.0, 2),
                              y=round(centre[node][1] - box.height / 2.0, 2),
                              width=box.width, height=box.height, rank=0)
    want = max(NODE_CLEARANCE, FORCE_CLEARANCE_SHARE * params.get(
        "nodeSeparation", DEFAULT_PARAMS["nodeSeparation"]))
    placed = _separate_boxes(placed, want)
    return placed, {n: 0 for n in live}, {0: list(live)}, straight_edges(edges, placed)


def _assign_sectors(root: str, order: dict[str, list[str]],
                    leaves: dict[str, int]) -> dict[str, tuple[float, float]]:
    """扇区：根占整圆，每个父节点的孩子按**叶子数**切分它的扇区。

    切分顺序由 `order` 决定 —— 重排就是换这个顺序（见 _search_sibling_order）。
    """
    sector: dict[str, tuple[float, float]] = {root: (-math.pi, math.pi)}
    for node in _breadth_first(root, order):
        kids = [k for k in order.get(node, []) if k in leaves]
        if not kids:
            continue
        low, high = sector[node]
        total = sum(leaves[k] for k in kids) or 1
        cursor = low
        for kid in kids:
            share = (high - low) * leaves[kid] / total
            sector[kid] = (cursor, cursor + share)
            cursor += share
    return sector


def _rings_of(live: list[str], depth: dict[str, int],
              angle: dict[str, float]) -> dict[int, list[str]]:
    """按深度分环，环内按角度排序（角度是从扇区切出来的，所以这就是环上顺序）。"""
    rings: dict[int, list[str]] = {}
    for node in live:
        rings.setdefault(depth.get(node, 0), []).append(node)
    for members in rings.values():
        members.sort(key=lambda node: angle.get(node, 0.0))
    return rings


def _edge_cost(placed: dict[str, Any], routed: list[dict]) -> tuple[int, int]:
    """真指标：(穿节点数, 交叉数)。

    穿节点用的是 `check_layout` 那条检查**同一个原语**（`nodes_hit_by_polyline`，
    排除自己的两端），所以这里量的和报告里写的、以及 fixture 基线记的是同一个数。

    交叉用的是**几何定义** —— 径向报的就是它。分层报的是组合定义（相邻层顺序倒置），
    两者是不同的量（见 `geometric_crossing_pairs` 的说明），所以这个函数只用来做
    径向的取舍，不拿去和分层的交叉数比。
    """
    through = 0
    for edge in routed:
        through += len(nodes_hit_by_polyline(
            edge["points"], placed, {edge["from"], edge["to"]}))
    return through, len(geometric_crossing_pairs(routed))


def _search_sibling_order(root: str, children: dict[str, list[str]],
                          leaves: dict[str, int], boxes: dict[str, Any],
                          depth: dict[str, int], live: list[str],
                          edges: list[dict]) -> tuple[dict[str, list[str]], tuple[int, int]]:
    """在**扇区槽位**之间重排兄弟节点，降低穿节点/交叉。返回 (顺序, 代理代价)。

    对齐分层的 `order_layers`：那边在层内重排（barycenter + 保留最优），这边在
    扇区槽位之间重排。差别在**粒度** —— 分层的节点彼此独立；径向的槽位属于**子树**，
    排一个兄弟会把它的整棵子树带着走（后代的角度是从父节点的扇区递归切出来的），
    所以重排的单位是子树，不是单个节点。

    目标按**字典序**：(穿节点数, 交叉数)。不混成加权和 —— 穿节点是遮挡（内容被压住
    读不出来），交叉只是多一根线，两者不是一回事，加权和会把取舍藏进系数里。

    用**便宜代理**（初值半径 + 直裁线，实测 0.06ms）而不是完整摆放（35ms，几乎全花在
    `avoid_nodes` 上）—— 几十个候选就是几秒。代理会**高估**穿节点（它没有绕行能力），
    所以它只负责提名；采纳前用真指标复核，见 `radial_layout`。
    """
    order = {node: list(kids) for node, kids in children.items()}

    def cost(candidate: dict[str, list[str]]) -> tuple[int, int]:
        sector = _assign_sectors(root, candidate, leaves)
        angle = {node: sum(bounds) / 2.0 for node, bounds in sector.items()}
        rings = _rings_of(live, depth, angle)
        placed = _place_rings(rings, angle, _seed_radii(rings, angle, boxes), boxes)
        lines: list[dict] = []
        for index, edge in enumerate(edges):
            a, b = edge.get("from"), edge.get("to")
            if a not in placed or b not in placed:
                continue
            lines.append({"from": a, "to": b, "origin": index,
                          "points": list(_clip_to_boxes(placed[a], placed[b]))})
        return _edge_cost(placed, lines)

    best = cost(order)
    for _ in range(RING_ORDER_ROUNDS):
        improved = False
        for node in _breadth_first(root, children):
            siblings = order.get(node, [])
            for i in range(len(siblings)):
                for j in range(i + 1, len(siblings)):
                    trial = {key: list(value) for key, value in order.items()}
                    trial[node][i], trial[node][j] = trial[node][j], trial[node][i]
                    candidate = cost(trial)
                    if candidate < best:
                        best, order, improved = candidate, trial, True
        if not improved:
            break
    return order, best


def _radial_pipeline(order: dict[str, list[str]], root: str,
                     leaves: dict[str, int], boxes: dict[str, Any],
                     depth: dict[str, int], live: list[str],
                     edges: list[dict]) -> tuple[dict[str, Any], dict[int, list[str]], list[dict]]:
    """一套完整摆放：扇区 → 环 → 半径外推 → 连线绕行。返回 (placed, rings, routed)。"""
    sector = _assign_sectors(root, order, leaves)
    angle = {node: sum(bounds) / 2.0 for node, bounds in sector.items()}
    rings = _rings_of(live, depth, angle)
    placed, _radius = _refine_radii(rings, angle, boxes)
    return placed, rings, straight_edges(edges, placed)


def radial_layout(node_ids: list[str], boxes: dict[str, Any],
                  edges: list[dict]) -> tuple[dict[str, Any], dict[str, int],
                                             dict[int, list[str]], list[dict]]:
    """同心环布局。返回 (placed, depth, 环上的顺序, 已绕行的连线)。

    连线一起返回，是因为**绕行（`avoid_nodes`）占了整个函数 99% 的时间**（35ms 里
    几乎全是它），而它对外面没有意义 —— 让调用方再绕一遍就是白花一倍。
    """
    root, depth, children = radial_tree(node_ids, edges)
    live = [n for n in node_ids if n in boxes]
    if not live:
        return {}, {}, {}, []

    leaves: dict[str, int] = {}
    for n in live:
        _leaf_count(n, children, leaves)

    # ── 环上顺序：默认**用作者写的顺序**；只有真的被遮挡了才去搜别的排法 ──
    #
    # 环上的顺序同时也是**阅读顺序**（人按什么次序写节点，图上就按什么次序读）。
    # 所以重排是有代价的，代价换来的必须是"遮挡变少" —— 只少一根交叉不值得把作者的
    # 顺序打乱。这条还带来一个好处：**没遮挡的图根本不跑搜索**，快路径的成本和
    # 没有环内排序时完全一样。
    placed, rings, routed = _radial_pipeline(children, root, leaves, boxes,
                                             depth, live, edges)
    occlusions = _edge_cost(placed, routed)
    if occlusions[0]:
        searched, _proxy = _search_sibling_order(root, children, leaves, boxes,
                                                 depth, live, edges)
        if searched != children:
            trial = _radial_pipeline(searched, root, leaves, boxes,
                                     depth, live, edges)
            # 代理只负责**提名**；采纳与否看真指标，而且只看主键（穿节点数）
            if _edge_cost(trial[0], trial[2])[0] < occlusions[0]:
                placed, rings, routed = trial

    order = {index: list(members) for index, members in rings.items()}
    return placed, depth, order, routed


def _breadth_first(root: str, children: dict[str, list[str]]) -> list[str]:
    """自根向下逐层访问（父一定排在子前面）。"""
    out: list[str] = []
    queue = [root]
    seen = {root}
    while queue:
        node = queue.pop(0)
        out.append(node)
        for child in children.get(node, []):
            if child not in seen:
                seen.add(child)
                queue.append(child)
    return out


def straight_edges(edges: list[dict], placed: dict[str, Any]) -> list[dict]:
    """连线 = 两个盒心之间的直线，裁到各自的盒子边上。

    **不分层的图共用这一份**（径向的辐条、力导向的弹簧线）。分层那套"按 LR/TB 的
    四个边贴点"在这里不成立 —— 这类图的线的方向取决于两个节点的相对位置，
    不是固定的上下左右。

    **试过又退掉的方案**：交叉引用（非树边）绕外圈走弧。当时理由是长弦会穿过圆心
    附近的节点；实测确实如此（3 条边各穿 2 个节点），但那是**软项、不阻塞出图** ——
    而绕外圈付出的代价更大：所有交叉引用被推到最外环之外，几条弧合并成一圈看起来
    像"容器边界"的多边形，读者会以为画里有个框；从同一节点收进来的几条还会长距离
    收敛成一个尖。**穿节点是软项，围栏是结构误读** —— 后者更糟。退回直线，穿节点
    如实报在软项里，由人决定要不要改内容。
    """
    out: list[dict] = []
    for index, edge in enumerate(edges):
        a, b = edge.get("from"), edge.get("to")
        if a not in placed or b not in placed:
            continue
        start, end = _clip_to_boxes(placed[a], placed[b])
        points = avoid_nodes([start, end], placed, {a, b})
        out.append({"from": a, "to": b, "points": points, "reversed": False,
                    "label": edge.get("label"), "kind": edge.get("kind"),
                    "origin": index})
    return out


def _clip_to_boxes(a: Any, b: Any) -> tuple[list[float], list[float]]:
    """把中心连线裁到两个盒子的边界上（各取中心出发、朝对方那一侧的交点）。"""
    ax, ay = a.x + a.width / 2.0, a.y + a.height / 2.0
    bx, by = b.x + b.width / 2.0, b.y + b.height / 2.0
    return (_edge_point(a, ax, ay, bx, by), _edge_point(b, bx, by, ax, ay))


def _edge_point(box: Any, cx: float, cy: float, tx: float, ty: float) -> list[float]:
    """从盒心朝 (tx, ty) 射线，与盒子边界的交点。"""
    dx, dy = tx - cx, ty - cy
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return [round(cx, 2), round(cy, 2)]
    scale = math.inf
    if abs(dx) > 1e-9:
        scale = min(scale, (box.width / 2.0) / abs(dx))
    if abs(dy) > 1e-9:
        scale = min(scale, (box.height / 2.0) / abs(dy))
    return [round(cx + dx * scale, 2), round(cy + dy * scale, 2)]


def geometric_crossing_pairs(edges: list[dict]) -> list[list[int]]:
    """**几何**交叉：哪些边对真的穿过了彼此（返回规格里的边序号）。

    分层布局用的是组合定义（相邻层之间顺序倒置），那个定义要求"有层"；
    径向没有层，所以这里换几何定义 —— 两者是两个不同的量，各自在各自的路径上
    是有意义的那个。报的是同一栏数字，但定义写在各自的 docstring 里，不混用。

    第一版按**线段对**计数，一条弧被折成 18 段就把它自己那一对边算成十几次，
    于是"7 处交叉"变成"31 处"：同一对边最多记 1 次才对得上分层那个定义的口径。

    与 `crossing_pairs` / `count_crossings` 保持同构：**定位与计数共用一份实现**，
    这样报告里那句"必须给出交叉的是哪几条边"在径向的图上同样成立。
    """
    polylines: list[list] = []
    origins: list[int] = []
    for index, edge in enumerate(edges):
        origin = edge.get("origin", index)
        if not isinstance(origin, int):
            origin = index
        polylines.append(edge.get("points") or [])
        origins.append(origin)   # 与 polylines 同步追加，下标才对得上
    pairs: list[list[int]] = []
    for i in range(len(polylines)):
        for j in range(i + 1, len(polylines)):
            if _polylines_cross(polylines[i], polylines[j]):
                pairs.append([origins[i], origins[j]])
    return pairs



def _polylines_cross(first: list, second: list) -> bool:
    """Whole-path shared terminals are allowed; interior vertices aren't.

    A crossing at a bend or a redundant collinear waypoint is still a crossing.
    Testing only strict segment intersections silently missed those cases.
    Collinear spans remain the separate overlap check's responsibility.
    """
    for a, b in zip(first, first[1:]):
        for c, d in zip(second, second[1:]):
            if _segments_intersect(a, b, c, d):
                return True
            ux, uy = b[0]-a[0], b[1]-a[1]
            vx, vy = d[0]-c[0], d[1]-c[1]
            determinant = ux*vy-uy*vx
            if abs(determinant) < 1e-8:
                continue
            dx, dy = c[0]-a[0], c[1]-a[1]
            t, u = (dx*vy-dy*vx)/determinant, (dx*uy-dy*ux)/determinant
            if -.0001 <= t <= 1.0001 and -.0001 <= u <= 1.0001:
                point = [a[0]+t*ux, a[1]+t*uy]
                shared_terminal = (any(math.dist(point, p) < .01 for p in (first[0], first[-1]))
                                   and any(math.dist(point, p) < .01 for p in (second[0], second[-1])))
                if not shared_terminal:
                    return True
    return False


def _segments_intersect(p1, p2, p3, p4) -> bool:
    """严格相交：四条叉积**同号反转**才算。

    用"严格"，是为了让**端点相碰不算交叉** —— 从同一个节点出发的两条弧会共享
    同一个外侧出发点（坐标完全一样），宽松判据会把它们记成交叉。
    """
    def cross(o, a, b) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    d1, d2 = cross(p3, p4, p1), cross(p3, p4, p2)
    d3, d4 = cross(p1, p2, p3), cross(p1, p2, p4)
    return d1 * d2 < 0 and d3 * d4 < 0


@dataclass(frozen=True)
class Coords:
    """坐标 + **折段的划分**。

    段信息必须跟着坐标一起出来：跨段的那条连线要走两栏之间的空档绕过去，
    它得知道"段在哪、空档在哪"。在别处再算一遍就是两份实现，两份必然漂移。
    """

    placed: dict[str, Placed]
    segments: dict[int, int]          # 层号 → 段号（不折时全是 0）
    bands: tuple[float, ...]          # 段间空档的中心（交叉轴坐标）


def assign_coordinates(order: dict[int, list[str]], boxes: dict[str, Box],
                       direction: str, node_sep: float, rank_sep: float,
                       groups_of: dict[str, str] | None = None,
                       edges: list[dict] | None = None) -> Coords:
    """`groups_of` 是**节点 → 区域**的映射（可选），用于决定折点位置并避免劈开区域；
    `edges`（可选）用于多阶段折栏时校验切点处的跨栏边数，只在低割边瓶颈处折栏。"""
    live = {r: [n for n in layer if n in boxes] for r, layer in order.items()}
    live = {r: layer for r, layer in live.items() if layer}
    if not live:
        return Coords(placed={}, segments={}, bands=())

    def main_size(n: str) -> float:
        b = boxes[n]
        return b.width if direction == "LR" else b.height

    def cross_size(n: str) -> float:
        b = boxes[n]
        return b.height if direction == "LR" else b.width

    def gap_for(node: str, node_sep_value: float) -> float:
        return DUMMY_SEPARATION if node.startswith(DUMMY_PREFIX) else node_sep_value

    main_extent = {r: max(main_size(n) for n in layer) for r, layer in live.items()}
    cross_total = {
        r: sum(cross_size(n) for n in layer)
        + sum(gap_for(layer[i], node_sep) for i in range(len(layer) - 1))
        for r, layer in live.items()
    }
    cross_max = max(cross_total.values())

    main_start: dict[int, float] = {}
    cursor = 0.0
    for r in sorted(live):                 # 空层不占主轴空间，只跳过
        main_start[r] = cursor
        cursor += main_extent[r] + rank_sep

    placed: dict[str, Placed] = {}
    for r, layer in live.items():
        offset = (cross_max - cross_total[r]) / 2.0
        for n in layer:
            b = boxes[n]
            # 主轴方向在层内居中，让跨层长边更直
            main_pos = main_start[r] + (main_extent[r] - main_size(n)) / 2.0
            if direction == "LR":
                x, y = main_pos, offset
            else:
                x, y = offset, main_pos
            placed[n] = Placed(id=n, x=round(x, 2), y=round(y, 2), width=b.width,
                               height=b.height, rank=r)
            offset += cross_size(n) + gap_for(n, node_sep)

    # ── 折段（P7 + 多阶段低割边折栏/折行）─────────────────────
    # 1) 链式图走原 `segments_needed`；
    # 2) 多阶段分组长流程（≥2 个分组、主轴超长、长宽比出区间）若存在“不劈开分组且
    #    跨栏边数 ≤ WRAP_STAGE_MAX_CUT_EDGES”的瓶颈切点，也折成 2~3 栏并真实连线。
    main_total = cursor - rank_sep if len(live) > 1 else cursor
    max_layer_real = max(
        (sum(1 for n in layer if not n.startswith(DUMMY_PREFIX)) for layer in live.values()),
        default=1,
    )
    count = segments_needed(main_total, cross_max,
                            max(len(layer) for layer in live.values()), direction)
    stage_folding = False
    if (count == 1 and groups_of and len(set(groups_of.values())) >= 2
            and main_total >= WRAP_MIN_MAIN.get(direction, 2400.0)):
        aspect = (cross_max / main_total) if direction == "TB" else (main_total / cross_max)
        if aspect < WRAP_MIN_ASPECT or aspect > WRAP_MAX_ASPECT:
            # 目标栏数按主轴/交叉轴比值开方并受上限约束，避免窄列碎成太多栏
            desired = max(2, min(WRAP_STAGE_MAX_SEGMENTS, round((main_total / max(cross_max, 1.0)) ** 0.5)))
            if desired > 1 and max_layer_real <= 6:
                count = desired
                stage_folding = True

    segments: dict[int, int] = {}
    if count > 1:
        ranks = sorted(live)
        rank_groups: dict[int, set[str]] = {}
        if groups_of:
            for r, layer in live.items():
                rank_groups[r] = {groups_of[n] for n in layer if n in groups_of}
        # 切点只能落在**区域边界**上（相邻两层不共享 group）；没有区域时处处可切。
        allowed = [j for j in range(1, len(ranks))
                   if not (rank_groups.get(ranks[j], set())
                           & rank_groups.get(ranks[j - 1], set()))]
        cut_edge_count: dict[int, int] = {}
        # 多阶段折栏额外过滤：只保留跨切点边数很少（低割边瓶颈）的切点，
        # 防止把高耦合密集图硬切开造出十几条跨栏长线。
        if stage_folding and edges:
            rank_of_node = {nid: p.rank for nid, p in placed.items() if not nid.startswith(DUMMY_PREFIX)}
            bottleneck: list[int] = []
            for j in allowed:
                cut_rank = ranks[j]
                cross_edges = sum(
                    1 for e in edges
                    if e["from"] in rank_of_node and e["to"] in rank_of_node
                    and ((rank_of_node[e["from"]] < cut_rank <= rank_of_node[e["to"]])
                         or (rank_of_node[e["to"]] < cut_rank <= rank_of_node[e["from"]]))
                )
                cut_edge_count[j] = cross_edges
                if cross_edges <= WRAP_STAGE_MAX_CUT_EDGES:
                    bottleneck.append(j)
            allowed = bottleneck

        def partition(limit: int) -> list[int] | None:
            cuts: list[int] = []
            start = 0
            while len(ranks) - start > limit:
                candidates = [c for c in allowed if start < c <= start + limit]
                if not candidates:
                    return None
                cut = max(candidates)
                cuts.append(cut)
                start = cut
                if len(cuts) >= count:
                    return None
            return cuts

        best_cuts: list[int] | None = None
        if stage_folding and allowed and len(allowed) <= 18:
            # 多阶段折栏：在目标栏数对应的合法低割边切点组合中，
            # 以真实像素栏高均衡与可读长宽比为主、跨栏割边数为次进行联合最优选择。
            rank_heights = [main_extent[r] + rank_sep for r in ranks]
            prefix_h = [0.0]
            for rh in rank_heights:
                prefix_h.append(prefix_h[-1] + rh)
            total_h = max(1.0, prefix_h[-1] - rank_sep)
            target_k = min(count - 1, len(allowed))
            best_score = math.inf
            for comb in itertools.combinations(allowed, target_k):
                pts_c = (0,) + comb + (len(ranks),)
                seg_hs = [
                    max(1.0, prefix_h[b] - prefix_h[a] - rank_sep)
                    for a, b in zip(pts_c, pts_c[1:])
                ]
                max_h = max(seg_hs)
                min_h = min(seg_hs)
                est_cross = (target_k + 1) * cross_max + target_k * WRAP_SEGMENT_GAP
                est_aspect = (est_cross / max_h) if direction == "TB" else (max_h / est_cross)
                if est_aspect < WRAP_MIN_ASPECT:
                    aspect_pen = (WRAP_MIN_ASPECT - est_aspect) / WRAP_MIN_ASPECT
                elif est_aspect > WRAP_MAX_ASPECT:
                    aspect_pen = (est_aspect - WRAP_MAX_ASPECT) / WRAP_MAX_ASPECT
                else:
                    aspect_pen = 0.0
                imbalance = (max_h - min_h) / max_h
                cut_edges = sum(cut_edge_count.get(c, 0) for c in comb)
                sc = (max_h / total_h) + 0.30 * imbalance + 0.25 * aspect_pen + 0.03 * cut_edges
                if sc < best_score - 1e-6:
                    best_score = sc
                    best_cuts = list(comb)
        elif allowed:
            low_limit, high_limit = -(-len(ranks) // count), len(ranks)
            while low_limit <= high_limit:
                middle = (low_limit + high_limit) // 2
                got = partition(middle)
                if got is None:
                    low_limit = middle + 1
                else:
                    best_cuts = got
                    high_limit = middle - 1
        cuts = sorted(best_cuts or [])
        if cuts:
            segments = {}
            current = 0
            for index, r in enumerate(ranks):
                if current < len(cuts) and index >= cuts[current]:
                    current += 1
                segments[r] = current
            segment_first: dict[int, int] = {}
            for r in ranks:
                segment_first.setdefault(segments[r], r)
            # 按每段自身实际交叉轴宽/高（含区域内边距与标题带）紧凑排布，
            # 既不浪费窄栏留白，又保证相邻栏的区域框之间净空充足。
            seg_ids = sorted(set(segments.values()))
            seg_pad_lo: dict[int, float] = {}
            seg_pad_hi: dict[int, float] = {}
            seg_bounds: dict[int, list[float]] = {}
            for r in ranks:
                seg = segments[r]
                has_group = bool(rank_groups.get(r))
                if has_group:
                    seg_pad_lo[seg] = max(seg_pad_lo.get(seg, 0.0),
                                          REGION_PAD if direction == "TB" else (REGION_PAD + REGION_HEAD + 24.0))
                    seg_pad_hi[seg] = max(seg_pad_hi.get(seg, 0.0), REGION_PAD)
                for n in live[r]:
                    if n.startswith(DUMMY_PREFIX):
                        continue
                    p = placed[n]
                    lo, hi = ((p.x, p.x + p.width) if direction == "TB" else (p.y, p.y + p.height))
                    slot = seg_bounds.setdefault(seg, [lo, hi])
                    slot[0], slot[1] = min(slot[0], lo), max(slot[1], hi)
            seg_cross_shift: dict[int, float] = {seg_ids[0]: 0.0}
            prev_visual_hi = seg_bounds[seg_ids[0]][1] + seg_pad_hi.get(seg_ids[0], 0.0)
            for seg in seg_ids[1:]:
                desired_lo = prev_visual_hi + WRAP_SEGMENT_GAP + seg_pad_lo.get(seg, 0.0)
                shift = desired_lo - seg_bounds[seg][0]
                seg_cross_shift[seg] = shift
                prev_visual_hi = seg_bounds[seg][1] + shift + seg_pad_hi.get(seg, 0.0)

            for r in ranks:
                segment = segments[r]
                cross_shift = seg_cross_shift[segment]
                main_shift = main_start[segment_first[segment]] if segment else 0.0
                if not cross_shift and not main_shift:
                    continue
                for n in live[r]:
                    p = placed[n]
                    if direction == "TB":
                        placed[n] = Placed(id=p.id, x=round(p.x + cross_shift, 2),
                                           y=round(p.y - main_shift, 2), width=p.width,
                                           height=p.height, rank=p.rank)
                    else:
                        placed[n] = Placed(id=p.id, x=round(p.x - main_shift, 2),
                                           y=round(p.y + cross_shift, 2), width=p.width,
                                           height=p.height, rank=p.rank)
    if not segments:
        segments = {r: 0 for r in live}
    # 空档位置**从摆好的坐标实测**（含分组外框余量，避免跨栏通道切进区域边框）
    extent: dict[int, list[float]] = {}
    for nid, p in placed.items():
        if nid.startswith(DUMMY_PREFIX):
            continue
        seg = segments[p.rank]
        in_grp = bool(groups_of and nid in groups_of)
        pad_lo = (REGION_PAD if direction == "TB" else (REGION_PAD + REGION_HEAD + 12.0)) if in_grp else 0.0
        pad_hi = REGION_PAD if in_grp else 0.0
        lo, hi = ((p.x - pad_lo, p.x + p.width + pad_hi) if direction == "TB"
                  else (p.y - pad_lo, p.y + p.height + pad_hi))
        slot = extent.setdefault(seg, [lo, hi])
        slot[0], slot[1] = min(slot[0], lo), max(slot[1], hi)
    bands = []
    for k in range(1, max(segments.values()) + 1):
        if (k - 1) in extent and k in extent:
            bands.append(round((extent[k - 1][1] + extent[k][0]) / 2.0, 2))
    return Coords(placed=placed, segments=segments, bands=tuple(bands))


def _l_shape_candidates(src: Placed, dst: Placed, src_id: str, dst_id: str,
                        direction: str, out_deg: dict[str, int],
                        in_deg: dict[str, int],
                        side_out: dict[tuple[str, str], int],
                        side_in: dict[tuple[str, str], int],
                        end_off: float = 0.0,
                        is_diamond_src: bool = False) -> list[list[list[float]]]:
    """为错位的相邻/前向边生成干净的 1 折 L 型正交候选，避免无谓的 Z 字双拐弯。

    仅在侧向出口/入口没有其他同侧边争抢时才提名，防止多条边在节点侧边重合。
    菱形决策节点允许从左右顶点（TB）或上下顶点（LR）直接引出侧分支，即使目标节点有多个入度，
    此时目标端按 `_anchor_slots` 分配的 `end_off` 落入独立槽位，避免在目标顶边碰撞。
    是否采用仍由 `straighten` 按不穿节点、不穿自己、最小折点统一裁决。
    """
    out: list[list[list[float]]] = []
    min_offset = NODE_CLEARANCE + EDGE_MIN
    if direction == "LR":
        if src.x + src.width + EDGE_MIN > dst.x:
            return out
        src_cy = src.y + src.height / 2.0
        dst_cy = dst.y + dst.height / 2.0
        if abs(dst_cy - src_cy) < min_offset:
            return out
        above = dst_cy < src_cy
        # L1: 从 src 右边出 → 竖直进 dst 顶/底边（同面不能同时有出边争抢）
        dst_face = "bottom" if above else "top"
        if (out_deg.get(src_id, 0) == 1
                and side_in.get((dst_id, dst_face), 0) == 1
                and side_out.get((dst_id, dst_face), 0) == 0):
            start = [src.x + src.width, src_cy]
            end = [dst.x + dst.width / 2.0,
                   (dst.y + dst.height) if above else dst.y]
            if (end[0] - start[0] >= EDGE_MIN
                    and abs(end[1] - start[1]) >= EDGE_MIN):
                out.append([start, [end[0], start[1]], end])
        # L2: 从 src 顶/底边出 → 水平进 dst 左边（同面不能同时有入边争抢）
        src_face = "top" if above else "bottom"
        if (side_out.get((src_id, src_face), 0) == 1
                and side_in.get((src_id, src_face), 0) == 0
                and (in_deg.get(dst_id, 0) == 1 or is_diamond_src)):
            start = [src.x + src.width / 2.0,
                     src.y if above else (src.y + src.height)]
            if in_deg.get(dst_id, 0) > 1 and dst.height > 2 * PORT_SNAP_MARGIN:
                ey = round(min(max(dst_cy + end_off, dst.y + PORT_SNAP_MARGIN),
                               dst.y + dst.height - PORT_SNAP_MARGIN), 2)
            else:
                ey = dst_cy
            end = [dst.x, ey]
            if (end[0] - start[0] >= EDGE_MIN
                    and abs(end[1] - start[1]) >= EDGE_MIN):
                out.append([start, [start[0], end[1]], end])
    else:
        if src.y + src.height + EDGE_MIN > dst.y:
            return out
        src_cx = src.x + src.width / 2.0
        dst_cx = dst.x + dst.width / 2.0
        if abs(dst_cx - src_cx) < min_offset:
            return out
        left_side = dst_cx < src_cx
        # L1: 从 src 底边出 → 水平进 dst 左/右边（同面不能同时有出边争抢）
        dst_face = "right" if left_side else "left"
        if (out_deg.get(src_id, 0) == 1
                and side_in.get((dst_id, dst_face), 0) == 1
                and side_out.get((dst_id, dst_face), 0) == 0):
            start = [src_cx, src.y + src.height]
            end = [(dst.x + dst.width) if left_side else dst.x,
                   dst.y + dst.height / 2.0]
            if (end[1] - start[1] >= EDGE_MIN
                    and abs(end[0] - start[0]) >= EDGE_MIN):
                out.append([start, [start[0], end[1]], end])
        # L2: 从 src 左/右边出 → 竖直进 dst 顶边（同面不能同时有入边争抢）
        src_face = "left" if left_side else "right"
        if (side_out.get((src_id, src_face), 0) == 1
                and side_in.get((src_id, src_face), 0) == 0
                and (in_deg.get(dst_id, 0) == 1 or is_diamond_src)):
            start = [src.x if left_side else (src.x + src.width),
                     src.y + src.height / 2.0]
            if in_deg.get(dst_id, 0) > 1 and dst.width > 2 * PORT_SNAP_MARGIN:
                ex = round(min(max(dst_cx + end_off, dst.x + PORT_SNAP_MARGIN),
                               dst.x + dst.width - PORT_SNAP_MARGIN), 2)
            else:
                ex = dst_cx
            end = [ex, dst.y]
            if (end[1] - start[1] >= EDGE_MIN
                    and abs(end[0] - start[0]) >= EDGE_MIN):
                out.append([start, [end[0], start[1]], end])
    return out


# ── 边路径 ──────────────────────────────────────────────────
def route_edges(origins: list[dict], segments: list[dict],
                placed: dict[str, Placed], direction: str,
                reversed_set: set[tuple[str, str]], align: bool = True,
                groups_of: dict[str, str] | None = None,
                candidate_out: list[list[list[list[float]]]] | None = None,
                shapes_of: dict[str, str] | None = None) -> list[dict]:
    """把（可能经过虚节点的）原始边连成折线。

    遍历的是**原始边**而不是边段 —— 拆出来的首段也带虚节点，按段遍历会把
    跨层边整条漏掉（首段被当成虚节点段跳过）。
    被反转过的边在绘制时要再反回来 —— 否则箭头方向就错了。
    """
    out: list[dict] = []
    # 先把所有链解出来 —— 贴点要**跨边**协调（同一个节点上的几条边得均分），
    # 逐条遍历时看不到别人。注意链的方向是 DAG 方向，可能与原始边的 from/to 相反。
    resolved = []
    for idx, e in enumerate(origins):
        chain = _follow(idx, e, segments, placed)
        if len(chain) >= 2:
            resolved.append((idx, chain))
    # 主轴链拉直（只动交叉轴，且先量间隙与分组包围盒）。放在锚点分配**之前** ——
    # 贴点要按最终位置算，先分锚点再挪节点等于白算。
    if align:
        _align_spine(placed, origins, direction, groups_of=groups_of)
    gaps = _rank_gaps(placed, direction)
    starts, ends = _anchor_slots(resolved, placed, direction)

    # 统计每个节点的出/入度以及侧向出/入边数，用于安全提名 1 折 L 型候选
    out_deg: dict[str, int] = {}
    in_deg: dict[str, int] = {}
    side_out: dict[tuple[str, str], int] = {}
    side_in: dict[tuple[str, str], int] = {}
    for _idx, chain in resolved:
        s_id, d_id = chain[0], chain[-1]
        out_deg[s_id] = out_deg.get(s_id, 0) + 1
        in_deg[d_id] = in_deg.get(d_id, 0) + 1
        sb, db = placed[s_id], placed[d_id]
        if direction == "LR":
            scy, dcy = sb.y + sb.height / 2.0, db.y + db.height / 2.0
            if abs(dcy - scy) >= NODE_CLEARANCE + EDGE_MIN:
                s_face = "top" if dcy < scy else "bottom"
                d_face = "bottom" if dcy < scy else "top"
                side_out[(s_id, s_face)] = side_out.get((s_id, s_face), 0) + 1
                side_in[(d_id, d_face)] = side_in.get((d_id, d_face), 0) + 1
        else:
            scx, dcx = sb.x + sb.width / 2.0, db.x + db.width / 2.0
            if abs(dcx - scx) >= NODE_CLEARANCE + EDGE_MIN:
                s_face = "left" if dcx < scx else "right"
                d_face = "right" if dcx < scx else "left"
                side_out[(s_id, s_face)] = side_out.get((s_id, s_face), 0) + 1
                side_in[(d_id, d_face)] = side_in.get((d_id, d_face), 0) + 1

    # 菱形三顶点路由：若某菱形决策节点的侧分支从左/右顶点（TB）或上/下顶点（LR）的 1 折 L 型路径完全通畅，
    # 则把该边从主出口面（底边/右边）的 `_anchor_slots` 中排除，使剩余直下主分支独占中心顶点（offset=0）无折直出。
    if shapes_of:
        diamond_side_idx: set[int] = set()
        for idx, chain in resolved:
            s_id, d_id = chain[0], chain[-1]
            if shapes_of.get(s_id) != "diamond" or not (2 <= out_deg.get(s_id, 0) <= 3):
                continue
            l_cands = _l_shape_candidates(
                placed[s_id], placed[d_id], s_id, d_id,
                direction, out_deg, in_deg, side_out, side_in,
                end_off=ends.get(idx, 0.0), is_diamond_src=True)
            for cand in l_cands:
                if (not nodes_hit_by_polyline(cand, placed, {s_id, d_id})
                        and not _crosses_own_nodes(cand, placed, s_id, d_id)):
                    diamond_side_idx.add(idx)
                    break
        if diamond_side_idx:
            starts_filtered = [
                (idx, chain) for idx, chain in resolved
                if idx not in diamond_side_idx
            ]
            starts_only, _ = _anchor_slots(starts_filtered, placed, direction)
            for idx, off in starts_only.items():
                starts[idx] = off

    candidate_pool: list[list[list[list[float]]]] = []
    for idx, chain in resolved:
        e = origins[idx]
        pts = _points(chain, placed, direction, starts[idx], ends[idx])
        pts = avoid_nodes(pts, placed, {chain[0], chain[-1]})
        waypoints = [[placed[n].x + placed[n].width / 2,
                      placed[n].y + placed[n].height / 2] for n in chain[1:-1]]
        start_rank, end_rank = placed[chain[0]].rank, placed[chain[-1]].rank
        cross = 1 if direction == "LR" else 0
        low, high = sorted((pts[0][cross], pts[-1][cross]))
        backwards = pts[0][cross] > pts[-1][cross]
        ordered = sorted(waypoints, key=lambda w: w[cross], reverse=backwards)
        inside = [w for w in ordered if low - 1 <= w[cross] <= high + 1]
        clamped = []
        for w in ordered:
            pulled = list(w)
            pulled[cross] = min(max(w[cross], low), high)
            if not clamped or pulled != clamped[-1]:
                clamped.append(pulled)
        variants = [_orthogonal_path(pts[0], pts[-1], waypoints, direction, gaps,
                                     start_rank, end_rank)]
        for alternative in (inside, clamped):
            if alternative and alternative != waypoints:
                variants.append(_orthogonal_path(pts[0], pts[-1], alternative, direction,
                                                 gaps, start_rank, end_rank))
        variants.extend(_l_shape_candidates(
            placed[chain[0]], placed[chain[-1]], chain[0], chain[-1],
            direction, out_deg, in_deg, side_out, side_in,
            end_off=ends.get(idx, 0.0),
            is_diamond_src=bool(shapes_of and shapes_of.get(chain[0]) == "diamond")))
        viable = _straighten_viable(
            pts, placed, {chain[0], chain[-1]}, orthogonals=variants,
            endpoints=(chain[0], chain[-1]), direction=direction)
        pts = viable[0][1] if viable else [[round(x, 2), round(y, 2)] for x, y in pts]
        a, b = e["from"], e["to"]
        was_reversed = e.get("_cycle_reversed", (b, a) in reversed_set)
        pool_paths = [list(reversed(p)) if was_reversed else p for _t, p in viable[:12]]
        if was_reversed:
            a, b = b, a
            pts = list(reversed(pts))
        rec = {"from": a, "to": b, "points": pts, "reversed": was_reversed,
               "origin": e.get("origin", idx),
               "label": e.get("label"), "kind": e.get("kind")}
        if e.get("id") is not None:
            rec["id"] = e["id"]
        out.append(rec)
        if candidate_out is not None:
            candidate_out.append(pool_paths)
    return out


def _uncross_same_face_ports(routed: list[dict], placed: dict[str, Placed]) -> int:
    """若两条几何相交的边共享同一源节点或同一目标节点的同一盒面，尝试互换它们的端口槽位。

    典型场景：跨层边在 `_anchor_slots` 按虚节点位置分到了左侧底口，但后续正交避障实际改走右侧通道，
    与同源另一条往左走的短边在节点门口打结。互换同面端口并平移首/末垂直引出段即可零代价解结。
    """
    pairs = geometric_crossing_pairs(routed)
    if not pairs:
        return 0
    swapped = 0
    for ei, ej in pairs:
        e1, e2 = routed[ei], routed[ej]
        if not _polylines_cross(e1["points"], e2["points"]):
            continue
        for end_key, is_start in (("from", True), ("to", False)):
            if e1[end_key] != e2[end_key]:
                continue
            nid = e1[end_key]
            box = placed.get(nid)
            if box is None:
                continue
            p1, p2 = e1["points"], e2["points"]
            if len(p1) < 3 or len(p2) < 3:
                continue
            idx_a, idx_b = (0, 1) if is_start else (-1, -2)
            n1 = _outward_normal(p1[idx_a], box)
            n2 = _outward_normal(p2[idx_a], box)
            if n1 is None or n1 != n2:
                continue
            t_ax = 0 if n1[1] != 0 else 1
            if (abs(p1[idx_a][t_ax] - p1[idx_b][t_ax]) > 0.5
                    or abs(p2[idx_a][t_ax] - p2[idx_b][t_ax]) > 0.5):
                continue
            v1, v2 = p1[idx_a][t_ax], p2[idx_a][t_ax]
            if abs(v1 - v2) < 0.5:
                continue
            def _port_variants(path: list, new_val: float) -> list[list[list[float]]]:
                cands: list[list[list[float]]] = []
                # 方案 1：仅平移首/末垂直引出段到新端口坐标
                t = [list(pt) for pt in path]
                t[idx_a][t_ax] = new_val
                t[idx_b][t_ax] = new_val
                cands.append(_drop_collinear(t))
                # 方案 2：若换口后新坐标本身已通畅，直接省去多余的横移回折（4 折 → 2 折，零往返）
                if len(path) >= 5:
                    t2 = [list(pt) for pt in path]
                    if is_start:
                        t2[0][t_ax] = new_val
                        t2[2][t_ax] = new_val
                        t2[3][t_ax] = new_val
                        cands.append(_drop_collinear([t2[0], t2[3]] + t2[4:]))
                    else:
                        t2[-1][t_ax] = new_val
                        t2[-3][t_ax] = new_val
                        t2[-4][t_ax] = new_val
                        cands.append(_drop_collinear(t2[:-4] + [t2[-4], t2[-1]]))
                return cands

            def _pair_cross(pa: list, pb: list) -> int:
                c = 1 if _polylines_cross(pa, pb) else 0
                for ok, oe in enumerate(routed):
                    if ok in (ei, ej):
                        continue
                    if _polylines_cross(pa, oe["points"]):
                        c += 1
                    if _polylines_cross(pb, oe["points"]):
                        c += 1
                return c

            base_c = _pair_cross(p1, p2)
            best_pair = None
            best_c = base_c
            for c1 in _port_variants(p1, v2):
                if not _path_is_sane(c1, p1, placed, e1["from"], e1["to"]):
                    continue
                for c2 in _port_variants(p2, v1):
                    if not _path_is_sane(c2, p2, placed, e2["from"], e2["to"]):
                        continue
                    cc = _pair_cross(c1, c2)
                    if cc < best_c:
                        best_c = cc
                        best_pair = (c1, c2)
            if best_pair is not None:
                e1["points"], e2["points"] = best_pair
                swapped += 1
                break
    return swapped


def _resolve_remaining_crossings(routed: list[dict],
                                 candidate_pool: list[list[list[list[float]]]],
                                 placed: dict[str, Placed],
                                 direction: str) -> int:
    """在 `_spread_lanes` 排好同通道轨道之后，仅对仍然几何相交的边解开同面端口打结并从无撞节点正交候选中切换。"""
    if len(routed) < 2 or len(candidate_pool) != len(routed):
        return 0
    switched = _uncross_same_face_ports(routed, placed)
    for _pass in range(2):
        pairs = geometric_crossing_pairs(routed)
        if not pairs:
            break
        involved = sorted({idx_e for pair in pairs for idx_e in pair})
        changed = False
        for ei in involved:
            alts = candidate_pool[ei]
            if len(alts) <= 1:
                continue
            cur = routed[ei]["points"]
            # 若该边已被 wrap_route 改写（起止点不在原候选里），不覆盖跨栏路由
            if not any(cand[0] == cur[0] and cand[-1] == cur[-1] for cand in alts):
                continue

            def _edge_crosses(path: list[list[float]]) -> int:
                return sum(
                    1 for oj, other in enumerate(routed)
                    if oj != ei and _polylines_cross(path, other["points"])
                )

            cur_cross = _edge_crosses(cur)
            if cur_cross == 0:
                continue
            cur_score = (cur_cross, max(0, len(cur) - 2), _is_slanted(cur))
            best_path = cur
            best_score = cur_score
            for cand in alts:
                if _is_slanted(cand) and not _is_slanted(cur):
                    continue
                sc = (_edge_crosses(cand), max(0, len(cand) - 2), _is_slanted(cand))
                if sc < best_score:
                    best_score = sc
                    best_path = cand
            if best_path is not cur:
                routed[ei]["points"] = best_path
                changed = True
                switched += 1
        if not changed:
            break
    if geometric_crossing_pairs(routed):
        switched += _uncross_same_face_ports(routed, placed)
    if switched:
        _spread_lanes(routed, placed, direction, corridor_tol=23.5)
    return switched


def _follow(origin_idx: int, origin_edge: dict, segments: list[dict],
            placed: dict[str, Placed]) -> list[str]:
    """沿**同一条 origin** 的虚节点链走到下一个真实节点。

    起点必须是该 origin 的**首个边段**，不能直接用原始边：拆过的边其 `to` 已经是
    终点，直接跟会立刻退出循环，整条虚节点链被跳过（跨层边于是画成一条直连的线）。
    """
    first = next((s for s in segments if s.get("origin") == origin_idx), None)
    if first is None:
        return [c for c in (origin_edge["from"], origin_edge["to"]) if c in placed]

    chain = [first["from"]]
    cur = first
    for _ in range(1000):
        if not cur["to"].startswith(DUMMY_PREFIX):
            break
        chain.append(cur["to"])
        nxt = [s for s in segments
               if s["from"] == cur["to"] and s.get("origin") == origin_idx]
        if not nxt:
            break
        cur = nxt[0]
    chain.append(cur["to"])
    return [c for c in chain if c in placed]


def _corridors(placed: dict[str, Placed], direction: str) -> dict[int, tuple[float, float]]:
    """相邻两层之间的空档区间 `{下层 rank: (低, 高)}`（LR 是 x，TB 是 y）。

    与 `_rank_gaps` 同一件事的**区间版**：那个只给中线（车道默认坐标），
    这里还要给出这条带子的**边界** —— 车道在带子里左右挪才不会挪进节点。
    """
    by_rank: dict[int, list] = {}
    for nid, node in placed.items():
        if nid.startswith(DUMMY_PREFIX):
            continue
        by_rank.setdefault(node.rank, []).append(node)
    out: dict[int, tuple[float, float]] = {}
    ranks = sorted(by_rank)
    for lower, upper in zip(ranks, ranks[1:]):
        if direction == "LR":
            low = max(n.x + n.width for n in by_rank[lower])
            high = min(n.x for n in by_rank[upper])
        else:
            low = max(n.y + n.height for n in by_rank[lower])
            high = min(n.y for n in by_rank[upper])
        if low < high:
            out[lower] = (low, high)
    return out


def _shift_limits(pts: list, si: int, axis: int) -> tuple[float, float]:
    """这一段沿 `axis` 平移 δ 时，δ 被什么夹住 —— 由**相邻两段**的长度下限决定。

    为什么不能只靠事后复核：把车道往源节点那一侧挪时，第一段（贴点引出线）
    会被压短 —— 实测 01-architecture 里 10px，`_path_is_sane` 于是把整条边退掉，
    重叠又回来了。**事先算清楚能挪多少**，比“挪完发现不行再退回来”稳得多。

    相邻段与这一段的**方向相反**（横平竖直的折线是交替的），所以平移 δ 会让
    前一段长 δ、后一段短 δ；两边都要求 ≥ EDGE_MIN，而且**不许反向**
    （反向就是在图上多了个回勾）。返回 `(-inf, inf)` 表示没有约束。
    """
    low, high = -math.inf, math.inf
    a, b = pts[si], pts[si + 1]
    if si > 0:
        span = a[axis] - pts[si - 1][axis]
        if abs(span) > 0.5:
            if span > 0:
                low = max(low, EDGE_MIN - span)
            else:
                high = min(high, -EDGE_MIN - span)
    if si + 2 < len(pts):
        span = pts[si + 2][axis] - b[axis]
        if abs(span) > 0.5:
            if span > 0:
                high = min(high, span - EDGE_MIN)
            else:
                low = max(low, span + EDGE_MIN)
    return low, high


def _lane_window(item: list, placed: dict[str, Placed],
                 direction: str, corridors: dict) -> tuple[float, float] | None:
    """这一条段可以挪到哪个坐标区间 —— `None` = 没有位置约束。

    两种来源，取交集：
    - **端口段**：挪的是贴点，它必须留在**那一面**上（离角留 `PORT_SNAP_MARGIN`）。
    - **空档里的段**：只能在同一空档内挪。注意空档的坐标轴是主轴
      （LR 是 x、TB 是 y），所以只有固定轴正好等于主轴的那些段才用得上它 ——
      横穿某一层的那种段（LR 的横段、TB 的竖段）不靠空档定位，没这个约束。
    再叠上 `_shift_limits`：相邻两段不许被压到可见下限以下、也不许反向。
    """
    fixed_axis, coord, port = item[2], item[3], item[7]
    low, high = coord + item[8], coord + item[9]
    bounds = None
    if port is not None:
        box = placed.get(port)
        if box is None:
            return None
        if fixed_axis == 0:
            bounds = (box.x + PORT_SNAP_MARGIN, box.x + box.width - PORT_SNAP_MARGIN)
        else:
            bounds = (box.y + PORT_SNAP_MARGIN, box.y + box.height - PORT_SNAP_MARGIN)
    elif fixed_axis == (0 if direction == "LR" else 1):
        for span_low, span_high in corridors.values():
            if span_low - 1.0 <= coord <= span_high + 1.0:
                bounds = (span_low + LANE_EDGE_MARGIN, span_high - LANE_EDGE_MARGIN)
                break
    if bounds is not None:
        low, high = max(low, bounds[0]), min(high, bounds[1])
    if low > high:
        return None                              # 无处可挪
    return (low, high)


def _pick_lane(center: float, lane_no: int, step: float,
               window: tuple[float, float] | None, ok) -> float:
    """给一条车道选个落脚点。

    候选顺序沿用折段那套“对称往两边散”，但每一步都要过 `ok` —— 那个判据里既有
    窗口（不能挪到节点里去），也有**全局占用**（不能挪到另一条线头上）。
    实测踩过：只比同组内的坐标，`a2→b1` 被挪到了 `a1→b1` 所在的那一行 ——
    重合换了一对而已。

    实在找不到合适的就退到“夹在窗口里、离已占用的点最远”的候选：空档确实放不下时
    如实把重合留给 `check_layout` 去报，而不是直接把这条段丢掉不管。
    """
    def clamp(value: float) -> float:
        if window is None:
            return value
        return min(max(value, window[0]), window[1])

    side = -1.0 if lane_no % 2 else 1.0
    magnitude = ((lane_no + 1) // 2) * step
    fallback = None
    fallback_gap = -1.0
    for k in range(1, 6):
        span = magnitude + (k - 1) * step
        for candidate in (center + side * span, center - side * span):
            target = clamp(candidate)
            accepted, gap = ok(target)
            if accepted:
                return target
            if gap > fallback_gap:
                fallback, fallback_gap = target, gap
    return fallback if fallback is not None else center


def _order_channel_lanes(lane_items: list[list[list]], routed: list[dict]) -> list[int]:
    """求同一通道内各车道的最佳轨道顺序（从小坐标到大坐标），最小化支腿与主横段的几何交叉。

    对每一条共线段，记录其两端垂直支腿的方向（-1 = 朝小坐标，+1 = 朝大坐标）：
    若轨道 A 在 B 之前（t_A < t_B），则：
      - A 朝大坐标(+1)的支腿若落在 B 的跨度内，就会穿过 B；
      - B 朝小坐标(-1)的支腿若落在 A 的跨度内，就会穿过 A。
    车道数 ≤ 6 时枚举全排列求全局最优；> 6 时用净得分排序 + 两两交换爬山。
    """
    k = len(lane_items)
    if k <= 1:
        return list(range(k))

    legs_of: dict[tuple[int, int], list[tuple[float, int]]] = {}
    for bucket in lane_items:
        for item in bucket:
            ei, si, fixed_axis, coord = item[0], item[1], item[2], item[3]
            cross = 1 - fixed_axis
            pts = routed[ei]["points"]
            legs: list[tuple[float, int]] = []
            if si > 0:
                delta = pts[si - 1][fixed_axis] - coord
                if abs(delta) > 0.5:
                    legs.append((pts[si][cross], -1 if delta < 0 else 1))
            if si + 2 < len(pts):
                delta = pts[si + 2][fixed_axis] - coord
                if abs(delta) > 0.5:
                    legs.append((pts[si + 1][cross], -1 if delta < 0 else 1))
            legs_of[(ei, si)] = legs

    cost = [[0] * k for _ in range(k)]
    for la in range(k):
        for lb in range(k):
            if la == lb:
                continue
            hits = 0
            for ia in lane_items[la]:
                a_legs = legs_of[(ia[0], ia[1])]
                a_lo, a_hi = ia[4], ia[5]
                for ib in lane_items[lb]:
                    b_lo, b_hi = ib[4], ib[5]
                    for c, d in a_legs:
                        if d > 0 and b_lo + 0.5 < c < b_hi - 0.5:
                            hits += 1
                    for c, d in legs_of[(ib[0], ib[1])]:
                        if d < 0 and a_lo + 0.5 < c < a_hi - 0.5:
                            hits += 1
            cost[la][lb] = hits

    def total_cost(seq: tuple[int, ...] | list[int]) -> int:
        s = 0
        for i in range(len(seq)):
            a = seq[i]
            for j in range(i + 1, len(seq)):
                s += cost[a][seq[j]]
        return s

    if k <= 6:
        best_perm = min(itertools.permutations(range(k)), key=total_cost)
        return list(best_perm)

    order = sorted(range(k), key=lambda a: sum(cost[a][b] - cost[b][a] for b in range(k)))
    cur = total_cost(order)
    for _ in range(k * 2):
        improved = False
        for i in range(k - 1):
            order[i], order[i + 1] = order[i + 1], order[i]
            cand = total_cost(order)
            if cand < cur:
                cur = cand
                improved = True
            else:
                order[i], order[i + 1] = order[i + 1], order[i]
        if not improved:
            break
    return order


def _spread_lanes(routed: list[dict], placed: dict[str, Placed],
                  direction: str, corridor_tol: float = 1.0) -> int:
    """把**共线且区间重叠**的段错开，并按通道嵌套顺序排布轨道 —— 同时治「线与线重合」和「同通道自相交」。

    做法，**先量再排再挪**：
      1. 收集**所有**正交段（含垂直于盒面的端口引出线），按「固定轴 + 坐标」分组。
      2. 组内按交叉轴区间做区间着色（first-fit），得到互相重叠的 K 条车道。
      3. 调用 `_order_channel_lanes` 求 K 条车道的无交叉轨道顺序（从小坐标到大坐标），
         让同源扇出与同汇扇入自动嵌套（不再出现两条分支在通道里互相切穿）。
      4. 在空档窗口内围绕中线对称生成 K 条有序轨道并分配（避开全图其它边占位）。
      5. 挪完逐边复核：不穿节点 / 不穿自己 / 不留过短段 / 不新增主轴来回；不满足则单边回退。
    """
    items: list[list] = []   # [ei, si, 固定轴, 坐标, 区间低, 区间高, 车道号, 端口节点, δ下限, δ上限]
    for ei, edge in enumerate(routed):
        pts = edge["points"]
        for si in range(len(pts) - 1):
            a, b = pts[si], pts[si + 1]
            if math.dist(a, b) < 0.5:
                continue
            if abs(a[0] - b[0]) <= 0.5:
                fixed_axis, cross = 0, 1
            elif abs(a[1] - b[1]) <= 0.5:
                fixed_axis, cross = 1, 0
            else:
                continue                        # 斜段不与任何段共线
            port = None
            normal = None
            if si == 0 or si == len(pts) - 2:
                if si == 0:
                    port, anchor = edge["from"], a
                else:
                    port, anchor = edge["to"], b
                box = placed.get(port)
                if box is not None:
                    normal = _outward_normal(anchor, box)
            if port is not None:
                if normal is None:
                    continue
                if (fixed_axis == 0 and normal[0] != 0) or \
                        (fixed_axis == 1 and normal[1] != 0):
                    continue
            items.append([ei, si, fixed_axis, a[fixed_axis],
                          min(a[cross], b[cross]), max(a[cross], b[cross]),
                          None, port, *_shift_limits(pts, si, fixed_axis)])
    if not items:
        return 0

    groups: list[list] = []
    main_axis_idx = 0 if direction == "LR" else 1
    for item in sorted(items, key=lambda it: (it[2], it[3])):
        placed_in = None
        for grp in reversed(groups):
            if grp[0][2] != item[2]:
                break
            diff = abs(grp[0][3] - item[3])
            if diff <= 1.0:
                placed_in = grp
                break
            if diff > corridor_tol:
                break
            if (corridor_tol > 1.0
                    and item[2] == main_axis_idx
                    and item[7] is None
                    and all(g[7] is None for g in grp)
                    and any(min(item[5], g[5]) - max(item[4], g[4]) > EDGE_OVERLAP_MIN
                            for g in grp)):
                placed_in = grp
                break
        if placed_in is not None:
            placed_in.append(item)
        else:
            groups.append([item])

    # 将同轴共线段组按交叉轴区间连通分量拆分子组：互不重叠的左右/上下分支各自独立占满通道宽度，
    # 避免对称 4 路扇出（左 2 支 + 右 2 支）被强行挤成 4 条窄轨道。
    split_groups: list[list] = []
    for grp in groups:
        if len(grp) < 2:
            continue
        ordered_g = sorted(grp, key=lambda it: (it[4], it[5], it[0]))
        cur_cluster = [ordered_g[0]]
        cur_hi = ordered_g[0][5]
        for item in ordered_g[1:]:
            if item[4] < cur_hi - 0.5:
                cur_cluster.append(item)
                if item[5] > cur_hi:
                    cur_hi = item[5]
            else:
                if len(cur_cluster) >= 2:
                    split_groups.append(cur_cluster)
                cur_cluster = [item]
                cur_hi = item[5]
        if len(cur_cluster) >= 2:
            split_groups.append(cur_cluster)

    corridors = _corridors(placed, direction)
    occupancy: dict[tuple[int, int], tuple[int, float, float, float]] = {
        (item[0], item[1]): (item[2], item[3], item[4], item[5]) for item in items}
    shifts: dict[tuple[int, int], tuple[int, float]] = {}
    for group in split_groups:
        lanes: list[list[tuple[float, float]]] = []
        # 当通道内共线段总数不多且空档放得下时，给每条段独立轨道再由 `_order_channel_lanes`
        # 求全局零交叉排布，避免区间着色把虽不重叠却带有相反嵌套约束的两条边合并到同一轨道。
        windows = [_lane_window(it, placed, direction, corridors) for it in group]
        valid_windows = [w for w in windows if w is not None]
        if valid_windows:
            shared_lo = max(w[0] for w in valid_windows)
            shared_hi = min(w[1] for w in valid_windows)
            shared_win = (shared_lo, shared_hi) if shared_lo <= shared_hi else valid_windows[0]
        else:
            shared_win = None
        can_individual = (
            2 <= len(group) <= 6
            and (shared_win is None
                 or shared_win[1] - shared_win[0] >= LANE_STEP_MIN * (len(group) - 1))
        )
        # 检查是否确实存在至少一对重叠（无任何重叠则整组不需要错开）
        has_any_overlap = False
        ordered_group = sorted(group, key=lambda it: (it[4], it[5], it[0]))
        for idx_a in range(len(ordered_group)):
            for idx_b in range(idx_a + 1, len(ordered_group)):
                if ordered_group[idx_b][4] < ordered_group[idx_a][5] - 0.5:
                    has_any_overlap = True
                    break
            if has_any_overlap:
                break
        if not has_any_overlap:
            continue

        if can_individual:
            for lane_no, item in enumerate(ordered_group):
                item[6] = lane_no
                lanes.append([(item[4], item[5])])
        else:
            for item in ordered_group:
                for lane_no, taken in enumerate(lanes):
                    if all(item[5] <= low + 0.5 or item[4] >= high - 0.5
                           for low, high in taken):
                        taken.append((item[4], item[5]))
                        item[6] = lane_no
                        break
                else:
                    item[6] = len(lanes)
                    lanes.append([(item[4], item[5])])
        if len(lanes) < 2:
            continue

        k = len(lanes)
        lane_items: list[list[list]] = [[] for _ in range(k)]
        for item in group:
            lane_items[item[6]].append(item)

        center = (min(it[3] for it in group) + max(it[3] for it in group)) / 2.0

        step = WRAP_LANE_STEP
        if shared_win is not None:
            room = shared_win[1] - shared_win[0]
            if room != math.inf:
                # 空间允许时优先保持 ≥24px 平行线可读间距，再逐级压缩至 LANE_STEP_MIN
                ideal = room / max(k - 1, 1) if k > 1 else room
                step = max(LANE_STEP_MIN, min(step, ideal))

        # 无交叉最优轨道序：order[slot_idx] = lane_no（slot 0 坐标最小，slot k-1 坐标最大）
        lane_order = _order_channel_lanes(lane_items, routed)

        # 生成 K 条围绕中线对称、严格递增的目标轨道坐标
        raw_tracks = [center + (slot - (k - 1) / 2.0) * step for slot in range(k)]
        if shared_win is not None:
            lo_w, hi_w = shared_win
            if raw_tracks[0] < lo_w:
                shift_w = lo_w - raw_tracks[0]
                raw_tracks = [t + shift_w for t in raw_tracks]
            if raw_tracks[-1] > hi_w:
                shift_w = raw_tracks[-1] - hi_w
                raw_tracks = [t - shift_w for t in raw_tracks]
            raw_tracks = [min(max(t, lo_w), hi_w) for t in raw_tracks]
            # 若被压在一起且窗口放得下，均分整个可用窗口
            if k > 1 and hi_w - lo_w >= LANE_STEP_MIN * (k - 1) and (raw_tracks[-1] - raw_tracks[0]) < LANE_STEP_MIN * (k - 1) - 0.1:
                span_step = (hi_w - lo_w) / (k - 1)
                raw_tracks = [lo_w + slot * span_step for slot in range(k)]

        # 先从 occupancy 中移除本组条目，避免本组初始重合位置误挡对称新轨道
        for item in group:
            occupancy.pop((item[0], item[1]), None)

        placed_here: list[float] = []
        for slot, lane_no in enumerate(lane_order):
            desired = round(raw_tracks[slot], 2)
            for item in lane_items[lane_no]:
                own = _lane_window(item, placed, direction, corridors)
                if own is None:
                    occupancy[(item[0], item[1])] = (item[2], item[3], item[4], item[5])
                    continue
                room = own[1] - own[0]
                step_here = step if room == math.inf else max(
                    LANE_STEP_MIN, min(step, room / max(k, 1)))

                def ok(target, _item=item, _placed=placed_here):
                    gap = min((abs(target - other) for other in _placed), default=math.inf)
                    if gap < LANE_STEP_MIN - 0.1:
                        return False, gap
                    axis, low, high = _item[2], _item[4], _item[5]
                    for (other_ei, _si), spot in occupancy.items():
                        if other_ei == _item[0] or spot[0] != axis:
                            continue
                        if abs(spot[1] - target) > 0.75:
                            continue
                        if min(high, spot[3]) - max(low, spot[2]) > EDGE_OVERLAP_MIN:
                            return False, gap
                    return True, gap

                clamped_desired = min(max(desired, own[0]), own[1])
                accepted, _gap = ok(clamped_desired)
                if accepted:
                    target = clamped_desired
                else:
                    target = _pick_lane(clamped_desired, slot + 1, step_here, own, ok)
                occupancy[(item[0], item[1])] = (item[2], target, item[4], item[5])
                delta = round(target - item[3], 2)
                if abs(delta) > 0.05:
                    shifts[(item[0], item[1])] = (item[2], delta)
            if lane_items[lane_no]:
                last_item = lane_items[lane_no][0]
                placed_here.append(occupancy[(last_item[0], last_item[1])][1])

    if not shifts:
        return 0

    touched: dict[int, dict[int, dict[int, float]]] = {}
    for (ei, si), (axis, delta) in sorted(shifts.items()):
        edge_points = touched.setdefault(ei, {})
        conflict = False
        for known, per_axis in edge_points.items():
            if axis in per_axis and (known in (si, si + 1) or known + 1 in (si, si + 1)):
                conflict = True
                break
        if conflict:
            continue
        edge_points.setdefault(si, {})[axis] = delta

    moved = 0
    for ei, deltas in touched.items():
        edge = routed[ei]
        before = [list(p) for p in edge["points"]]
        trial = [list(p) for p in before]
        for si, per_axis in deltas.items():
            for point in (trial[si], trial[si + 1]):
                for axis, delta in per_axis.items():
                    point[axis] = round(point[axis] + delta, 2)
        if _path_is_sane(trial, before, placed, edge["from"], edge["to"]):
            edge["points"] = trial
            moved += len(deltas)
    return moved


def _path_is_sane(trial: list, before: list, placed: dict[str, Placed],
                  head_id: str, tail_id: str) -> bool:
    """挪过车道的路径还成不成立 —— 车道分配后唯一的复核口。

    四件事：不能穿节点、不能穿自己两端节点的盒子、不能留下过短的段、
    不能新增主轴来回（挪过头时相邻段会反向，看上去是个回勾）。
    斜段不可能被造出来（挪的是轴对齐坐标），但检查很便宜，还是查一下。
    """
    if nodes_hit_by_polyline(trial, placed, {head_id, tail_id}):
        return False
    if _crosses_own_nodes(trial, placed, head_id, tail_id):
        return False
    if _is_slanted(trial):
        return False
    if any(math.dist(a, b) < EDGE_MIN for a, b in zip(trial, trial[1:])):
        return False
    return _reversals(trial) <= _reversals(before)


def _anchor_slots(resolved: list, placed: dict[str, Placed],
                  direction: str) -> tuple[dict, dict]:
    """给每个节点两侧的贴点分配位置 —— **治 P1（喷泉）**。

    以前所有边都连到节点的同一个边中点：实测一个节点同时喷出 6 条线，
    三种图型（架构 / 思维导图 / 状态机）上都是目视最刺眼的一处。

    两件事：
      1. **排序**：按另一端的横向坐标排 —— 往上的目标配上面的贴点。
         这不只是为了好看，它会直接减少交叉（可以从交叉数上量出来）。
      2. **均分**：k 条边就把跨度均分 k 份，每条取每份的中夹（单条 = 中点）。

    返回 `(起点偏移, 终点偏移)`，两个都是 `{origin_idx: 偏移像素}`。
    偏移参照节点在交叉轴上的中心，沿贴点所在边量。
    """
    starts: dict[str, list] = {}
    ends: dict[str, list] = {}
    for idx, chain in resolved:
        # 按紧邻的下一站/上一站（含虚节点）排序，与层内零反序排布保持一致
        starts.setdefault(chain[0], []).append((idx, chain[1]))
        ends.setdefault(chain[-1], []).append((idx, chain[-2]))
    return (_slots(starts, placed, direction), _slots(ends, placed, direction))


def _slots(groups: dict[str, list], placed: dict[str, Placed],
           direction: str) -> dict:
    """一张贴点表：同一节点上的多条边沿这一侧均分。

    贴点**不许离盒面的两个角太近**（2026-09-16，对照同类渲染器的 port gutter）：
    线从框角进出看起来像贴着边框溜走，而且手绘描边在角上抖得最厉害。
    均分窗口先按 `ATTACH_SPAN` 取，再夹进「两端各留 `ANCHOR_CORNER_GUTTER`」
    的范围内；面太小放不下完整避让时，避让量按比例收缩（不收缩的话小节点上
    多条边会被挤成一个点，退回喷泉）。
    """
    out: dict[int, float] = {}
    for nid, items in groups.items():
        p = placed[nid]
        if direction == "LR":
            extent = p.height
        else:
            extent = p.width
        span = extent * ATTACH_SPAN
        # 角落避让：窗口不许越过「两端各留 gutter」的线。gutter 按面长自适应：
        # 16px 是正常节点的取值；面比 64px 还短时按 1/4 面长收缩，保证窗口非负。
        gutter = min(ANCHOR_CORNER_GUTTER, extent / 4.0)
        limit = max(0.0, extent / 2.0 - gutter)

        def other_axis(item, _p=p):
            """另一端在交叉轴上的坐标（LR 的交叉轴是 y，TB 是 x）。"""
            q = placed[item[1]]
            return (q.y + q.height / 2) if direction == "LR" else (q.x + q.width / 2)

        # idx 参与排序键：位置相同时仍然稳定，不会因遍历顺序不同而抖动
        ordered = sorted(items, key=lambda it: (other_axis(it), it[0]))
        count = len(ordered)
        for j, (idx, _other) in enumerate(ordered):
            if count == 1:
                out[idx] = 0.0
            else:
                raw = ((j + 0.5) / count - 0.5) * span
                out[idx] = max(-limit, min(limit, raw))
    return out


def _port_faces(here: Placed, neighbour: Placed, direction: str) -> tuple[float, float]:
    """这个节点的端口该开在哪一面 —— **朝着下一站**，而不是照着布局方向的假设。

    踩过的坑：TB 图一向「从底边出去」（假设 rank 往下长），可 02-flow 的 rank 轴
    是反的（rank 6 的画布 y 反而更小）—— 于是 `scan→stage` 从 scan 的**底边**出去，
    接着却要往上走，整条线从自己的盒子里穿了过去（图上看就是线从框里冒出来），
    而 `nodes_hit_by_polyline` 一向排除两端节点，这种路一直没人拦。

    判据只看**下一站的中心在哪边**，跟布局方向、跟 rank 大小都无关：
    - LR：下一站在左边就开左边，否则右边
    - TB：下一站在上边就开上边，否则下边
    回边（往左上走的）因此自动拿到"对着目标"的那一面，不需要额外的分支。
    """
    hx, hy = here.x + here.width / 2, here.y + here.height / 2
    nx, ny = neighbour.x + neighbour.width / 2, neighbour.y + neighbour.height / 2
    if direction == "LR":
        return (here.x, hy) if nx < hx else (here.x + here.width, hy)
    return (hx, here.y) if ny < hy else (hx, here.y + here.height)


def _points(chain: list[str], placed: dict[str, Placed], direction: str,
            start_off: float = 0.0, end_off: float = 0.0) -> list[list[float]]:
    """链上的折点（链是 **DAG 方向**；反向边由调用方把点表反过来）。

    两端的端口**朝着链上的相邻站**开（见 `_port_faces`）。试过一次"给反向边换端口"
    就撤掉，结论是"几何本来就落在该落的那一侧" —— **那个结论错了**：当时量的是
    斜段和拐点，而真正的症状是**穿自己两端节点的盒子**，度量里根本没有这一项。
    改回按相邻站定方向之后，02-flow 的穿自己从 1 条降到 0。
    """
    pts: list[list[float]] = []
    last = len(chain) - 1
    for i, nid in enumerate(chain):
        p = placed[nid]
        cx, cy = p.x + p.width / 2, p.y + p.height / 2
        if i == 0:
            px, py = _port_faces(p, placed[chain[1]], direction) if last else (cx, cy)
            # 偏移量沿**所在的那条边**铺开（LR 的端口在左右面上 → 沿 y），
            # 不跟着面走的话，同一侧的边会全叠在中心线上。
            pts.append([px, py + start_off] if direction == "LR" else [px + start_off, py])
        elif i == last:
            px, py = _port_faces(p, placed[chain[-2]], direction) if last else (cx, cy)
            pts.append([px, py + end_off] if direction == "LR" else [px + end_off, py])
        else:
            pts.append([cx, cy])                    # 中间站（虚节点）取自身中心
    pts = [[round(x, 2), round(y, 2)] for x, y in pts]
    return _snap_ports(pts, chain, placed, direction)


PORT_SNAP_MARGIN = 8.0       # 端口对齐之后，落点离节点角至少留这么多（别贴到圆角上）


def _snap_ports(pts: list, chain: list[str], placed: dict[str, Placed],
                direction: str) -> list[list[float]]:
    """两端端口只差一点点时，把它们**并到同一列/行**上 —— 治「明明该直着下来却是歪的」。

    病根在 `_slots`：贴点偏移是**各自按自己节点的跨度**摊开的
    （LR 用 `height × ATTACH_SPAN`，TB 用 `width × ATTACH_SPAN`）。两端节点尺寸不同时，
    同一条边的离开点与到达点天然错开 —— 实测一份 TB 图里错开 23px。

    错开本身不是病（那是正常的一小折），要命的是它**刚好短于 EDGE_MIN**：
    正交候选里于是多出一段「毛刺」，而排序键当年把毛刺排在斜段**前面**，
    整条正交路径就这样输给一条两点斜线（实测 1475px，横穿整张图）。
    用户的原话：「不能像我一样，直接直直的下来吗」。

    所以这里只做一件事：`|错开| < EDGE_MIN` 时把到达点并到离开点那一列/行上，
    并保证它仍落在目标那一面内、离角至少 `PORT_SNAP_MARGIN`。并上之后
    正交路径里那段毛刺自然消失 —— 直的就真的直。

    **错开得多的（正常折线）一律不动**：那是画法，不是缺陷。
    """
    if len(pts) < 2:
        return pts
    axis = 1 if direction == "LR" else 0        # 交叉轴：LR 是 y，TB 是 x
    start, end = pts[0], pts[-1]
    if abs(end[axis] - start[axis]) >= EDGE_MIN:
        return pts                              # 本来就差得远或本来就齐：不动
    target = placed.get(chain[-1])
    if target is None:
        return pts
    if direction == "LR":
        low = target.y + PORT_SNAP_MARGIN
        high = target.y + target.height - PORT_SNAP_MARGIN
    else:
        low = target.x + PORT_SNAP_MARGIN
        high = target.x + target.width - PORT_SNAP_MARGIN
    if low > high:                              # 那一面比两个边距还窄：不硬对齐
        return pts
    aligned = round(min(max(start[axis], low), high), 2)
    if abs(aligned - start[axis]) >= EDGE_MIN:
        return pts                              # 对齐要求把落点挪出去太远：不做
    out = [list(p) for p in pts]
    out[-1][axis] = aligned
    return out



def _sample_points(a: list[float], b: list[float], step: float = 2.0):
    """线段上的采样点。间距取 2px —— 远小于最小间隙（12px），不会漏掉擦边的相交。"""
    span = math.dist(a, b)
    count = math.ceil(span / step) + 1
    return [(a[0] + (b[0] - a[0]) * i / count, a[1] + (b[1] - a[1]) * i / count)
            for i in range(count + 1)]


def _segment_slab_interval(a: list[float], b: list[float], p: Placed,
                           pad: float = 0.0) -> tuple[float, float] | None:
    """精确 slab 法求出线段落在扩张矩形内的参数区间 `[low, high]`，不相交返回 None。"""
    left, top = p.x - pad, p.y - pad
    right, bottom = p.x + p.width + pad, p.y + p.height + pad
    low, high = 0.0, 1.0
    for delta, start, lo_bound, hi_bound in (
            (b[0] - a[0], a[0], left, right),
            (b[1] - a[1], a[1], top, bottom)):
        if abs(delta) < 1e-12:
            if start < lo_bound or start > hi_bound:
                return None        # 与这条板平行，且落在板外
            continue
        enter = (lo_bound - start) / delta
        leave = (hi_bound - start) / delta
        if enter > leave:
            enter, leave = leave, enter
        low = max(low, enter)
        high = min(high, leave)
        if low > high:
            return None
    return (low, high)


def _segment_hits_box(a: list[float], b: list[float], p: Placed,
                      pad: float = 0.0) -> bool:
    interval = _segment_slab_interval(a, b, p, pad)
    if interval is None:
        return False            # 精确否定：不分配采样点
    # 只检查落在 slab 命中区间 `[low, high]` 内的采样下标，与全量 `_sample_points`
    # 数学上完全等价，但在 3000px 长线段上从 O(L) 降到 O(1)，且零列表分配。
    low, high = interval
    span = math.dist(a, b)
    count = math.ceil(span / 2.0) + 1
    i_lo = max(0, math.floor(low * count) - 1)
    i_hi = min(count, math.ceil(high * count) + 1)
    left, top = p.x - pad, p.y - pad
    right, bottom = p.x + p.width + pad, p.y + p.height + pad
    dx, dy = b[0] - a[0], b[1] - a[1]
    for i in range(i_lo, i_hi + 1):
        t = i / count
        x = a[0] + dx * t
        y = a[1] + dy * t
        if left <= x <= right and top <= y <= bottom:
            return True
    return False


def _segment_may_hit_box(a: list[float], b: list[float], p: Placed,
                         pad: float = 0.0) -> bool:
    """纯加速用的**精确**排除测试（slab 法），不是第二个判据。"""
    return _segment_slab_interval(a, b, p, pad) is not None


def _visible_nodes(placed: dict, exclude: set[str]):
    """图上真正看得见的节点。排除自己的两端与虚节点（虚节点只是路径上的拐点）。"""
    for nid, p in placed.items():
        if nid in exclude or nid.startswith(DUMMY_PREFIX):
            continue
        if p.width <= 0 or p.height <= 0:
            continue
        yield nid, p


def _blocking_nodes(pts: list, placed: dict, exclude: set[str],
                    pad: float = 0.0) -> list[tuple[int, str]]:
    """折线里“第几段穿过了哪个节点”，按段序返回。"""
    out: list[tuple[int, str]] = []
    for i, (a, b) in enumerate(zip(pts, pts[1:])):
        for nid, p in _visible_nodes(placed, exclude):
            if _segment_hits_box(a, b, p, pad):
                out.append((i, nid))
    return out


def nodes_hit_by_polyline(pts: list, placed: dict, exclude: set[str]) -> list[str]:
    """这条折线穿过了哪些**别的**节点（去重，按首次出现排序）。

    这是“连线是否穿过节点”的**唯一实现** —— 绕行逻辑、校验、测试都调它。
    同一件几何算两遍必然漂移，而漂移的那一份会让两边给出不同结论（这个坑踩过）。
    """
    seen: list[str] = []
    for _i, nid in _blocking_nodes(pts, placed, exclude):
        if nid not in seen:
            seen.append(nid)
    return seen


def _corner_routes(a: list[float], b: list[float], n: Placed,
                   clearance: float):
    """绕过节点 n 的候选路径，每次产出一对拐点。

    第一版写的是“把线段中点沿法线推开”，**不够**：推开的那条线会撞上邻居
    （实测 root→m5 的第一处试探就被 m1 挡住）。原因很直白 —— 单点偏移只是
    把线挪了一点，并没有让它“绕过这个盒子”。

    所以改成绕着盒子走：横向为主的线从盒子的上面或下面过，纵向为主的从左边或右边过。
    每侧给出两个拐点（进盒子前、出盒子后），四个候选按顺序试。
    """
    horizontal = abs(b[0] - a[0]) >= abs(b[1] - a[1])
    if horizontal:
        lanes = (n.y - clearance, n.y + n.height + clearance)
        for lane in lanes:
            first = [n.x - clearance, lane]
            second = [n.x + n.width + clearance, lane]
            yield (first, second) if a[0] <= b[0] else (second, first)
    else:
        lanes = (n.x - clearance, n.x + n.width + clearance)
        for lane in lanes:
            first = [lane, n.y - clearance]
            second = [lane, n.y + n.height + clearance]
            yield (first, second) if a[1] <= b[1] else (second, first)


def _try_detour(pts: list, i: int, blocked: str, placed: dict,
                exclude: set[str]) -> list[list[float]] | None:
    """让第 i 段绕过 `blocked`。四个候选都不行就返回 None（不硬拗）。

    判据用**带间隙**的版本（`NODE_CLEARANCE`）而不是“刚好不碰”：
    擦着节点 1px 过去虽然不算“穿过”，看起来一样难看。
    """
    a, b = pts[i], pts[i + 1]

    # 候选顺序是有实测依据的：先试“小幅推开”，再试“绕着盒子走”。
    # 反过来试过：大绕行会占掉别的边本来能用的空间，整体反而更差
    # （实测穿节点数 3/1 → 4/2）。所以**小动作优先**。
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length, dx / length
    mid = [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0]
    offset = DETOUR_STEP
    while offset <= DETOUR_MAX_OFFSET:
        for sign in (1.0, -1.0):
            trial = pts[:i] + [a, [mid[0] + nx * offset * sign,
                                   mid[1] + ny * offset * sign], b] + pts[i + 2:]
            if not _blocking_nodes(trial, placed, exclude, NODE_CLEARANCE):
                return trial
        offset += DETOUR_STEP

    for first, second in _corner_routes(a, b, placed[blocked], NODE_CLEARANCE):
        trial = pts[:i] + [a, first, second, b] + pts[i + 2:]
        if not _blocking_nodes(trial, placed, exclude, NODE_CLEARANCE):
            return trial
    return None


def _collinear(a: list, b: list, c: list, tolerance: float = 0.5) -> bool:
    """b 是不是落在 a→c 这条直线上（垂距 ≤ tolerance）。"""
    base = math.dist(a, c)
    if base < 1e-9:
        return True
    cross = abs((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0]))
    return cross / base <= tolerance


def _close_short_legs(pts: list, min_segment: float) -> list:
    """把过短的段**就地并掉** —— 不是删拐点（删拐点会把正交路径拉成斜线）。

    一段短的竖段（横段同理）连接的是两条**高度差几像素的水平走线**
    （实测：两个虚节点保留的行只差 3px）。把这两条走线并到同一条高度上，
    短段长度归零、两条走线共线并被合并 —— 路径全程仍然横平竖直。

    端点保护：只有在走线**确实包含端口**时才让端口参与位移，而且
    哪一侧包含端口就把新高度取成**另一侧的值**（端口因此一动不动）；
    两侧都是端口时取中点（位移 < EDGE_MIN/2，且 `_snap_ports` 已先处理过一遍）。

    为什么必须在这里做：排序键现在把斜段排在毛刺前面（斜段不可修复），
    于是带毛刺的正交路径会被选中 —— 毛刺就必须真的被消掉，不能靠「别选它」躲。
    消不掉（形状不是横平竖直）时**原样返回**：宁可让 `check_layout` 报一条
    「连线过短」，也不要为了一根 3px 的毛刺把整条线画成斜线。

    收敛：每轮要么删掉一个重点、要么把一段的长度归零（下一轮删掉它），
    所以点数单调下降；预算用完就放弃，不会死循环。
    """
    work = [list(p) for p in pts]
    budget = len(work) + 4
    while budget > 0:
        budget -= 1
        found = None
        for i, (a, b) in enumerate(zip(work, work[1:])):
            if math.dist(a, b) < min_segment:
                found = i
                break
        if found is None:
            return work
        a, b = work[found], work[found + 1]
        if math.dist(a, b) < 0.5:               # 已经完全重合：并点
            work.pop(found + 1)
            continue
        if abs(a[0] - b[0]) < 0.5:
            axis = 1                            # 竖段：动 y
        elif abs(a[1] - b[1]) < 0.5:
            axis = 0                            # 横段：动 x
        else:
            return [list(p) for p in pts]       # 斜的短段：不在这里处理
        # 两侧的走线：共享同一个坐标的连续点（含端点本身）
        left = found
        while left > 0 and abs(work[left - 1][axis] - a[axis]) < 0.5:
            left -= 1
        right = found + 1
        while right < len(work) - 1 and abs(work[right + 1][axis] - b[axis]) < 0.5:
            right += 1
        left_has_port = left == 0                # 走线里带着起点
        right_has_port = right == len(work) - 1  # 走线里带着终点
        if left_has_port and not right_has_port:
            target = a[axis]                     # 起点不动：另一侧并过来
        elif right_has_port and not left_has_port:
            target = b[axis]                     # 终点不动
        else:
            target = (a[axis] + b[axis]) / 2.0   # 两侧都是端口：各让一半
        for k in range(left, right + 1):
            work[k][axis] = target
    return [list(p) for p in pts]


def _simplify_path(pts: list, min_segment: float = EDGE_MIN) -> list:
    """去掉共线的中间点和过短的段。

    为什么必须有：车道候选会生出「横移 11px」这种几乎为零的拐角 —— 画出来是个
    小毛刺，而 `check_layout` 有可见长度下限（24px），一条这样的段会把整张图判红。
    短线不是几何错误，是视觉噪声：与其让检查去报它，不如生成时就不要它。

    两步，顺序不能反：
    1. `_close_short_legs` 先**并掉**短的段 —— 并是平移走线，路径仍然横平竖直。
    2. 再按下面的循环去共线点 / 去掉还剩的短拐点。

    只做第 2 步是不行的：它靠**删拐点**消短段，而删掉一个拐点就把正交路径
    拉成了斜线，于是函数末尾那条「不许引入斜段」的守卫又会把原本带毛刺的
    路径退回 —— 毛刺就这样留了下来，再被排序键罚成一条斜线（当时的排序键）。
    """
    if len(pts) <= 2:
        return [list(p) for p in pts]
    pts = _close_short_legs([list(p) for p in pts], min_segment)
    kept = [list(pts[0])]
    for point in pts[1:-1]:
        if math.dist(kept[-1], point) < min_segment:
            continue                        # 这一段太短：连这个拐点一起跳过
        if len(kept) >= 2 and _collinear(kept[-2], kept[-1], point):
            kept.pop()                      # 只是多了一个「结」，去掉它
        kept.append(list(point))
    tail = list(pts[-1])
    while len(kept) >= 2 and math.dist(kept[-1], tail) < min_segment:
        kept.pop()                          # 末段太短：把最后一个内点也去掉
    kept.append(tail)
    # **简化不许引入斜段**：正交路径的拐点被合并掉之后会变回一条斜线，
    # 而它仍然带着正交的档位标签 —— 实测这就是斜段占 20% 的来源
    # （两点路径的“偏离”恒为 0，度量也看不出来）。宁可不简化。
    if _is_slanted(kept) and not _is_slanted(pts):
        return [list(p) for p in pts]
    return kept


def _max_deviation(pts: list) -> float:
    """折点离「首尾直线」最远有多少像素。0 = 就是直线。"""
    a, b = pts[0], pts[-1]
    dx, dy = b[0] - a[0], b[1] - a[1]
    span = math.hypot(dx, dy) or 1e-9
    return max((abs((q[0] - a[0]) * dy - (q[1] - a[1]) * dx) / span
                for q in pts[1:-1]), default=0.0)


ATTACH_STUB = 28.0        # 贴点先往外走这么长，再转向（必须 > EDGE_MIN，它是一段真线）


def _outward_normal(anchor: list, box) -> tuple[float, float] | None:
    """锚点贴在盒子的哪条边上 → 朝外的单位法线。认不出来就返回 None。"""
    if abs(anchor[0] - (box.x + box.width)) <= 1.5:
        return (1.0, 0.0)
    if abs(anchor[0] - box.x) <= 1.5:
        return (-1.0, 0.0)
    if abs(anchor[1] - (box.y + box.height)) <= 1.5:
        return (0.0, 1.0)
    if abs(anchor[1] - box.y) <= 1.5:
        return (0.0, -1.0)
    return None


def _crosses_own_nodes(pts: list, placed: dict, head_id: str, tail_id: str) -> bool:
    """路径是不是穿过了**它自己两端节点**的内部。

    `nodes_hit_by_polyline` 一向把两端节点排除掉（端点在边界上，贴着边不算撞），
    结果「从底边出来却往上走、整个人从盒子里穿过去」这种路一直是合法的。
    实测 scan→stage 就是这样：出口锚点在 scan 的**底边**，接着却往上走 74px
    穿回盒子里 —— 图上就是一条线从框里冒出来。

    判据：把两端盒子**往里收** 1px（免得把贴在边上的端点算成"在里面"），
    再看路径上的取样点有没有落在里面。
    """
    for node_id in (head_id, tail_id):
        box = placed.get(node_id)
        if box is None:
            continue
        x0, y0 = box.x + 1.0, box.y + 1.0
        x1, y1 = box.x + box.width - 1.0, box.y + box.height - 1.0
        for a, b in zip(pts, pts[1:]):
            for step in range(1, 9):
                t = step / 8.0
                x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                if x0 < x < x1 and y0 < y < y1:
                    return True
    return False


def _with_port_stubs(pts: list, placed: dict, head_id: str, tail_id: str) -> list:
    """**先往外走一点，再转向** —— 让连线不要顺着节点边框滑出去。

    用户的原话：「连线不要直接顺着节点的边框出去，先往外走一点，在向着原来的方向
    出去，不然会和边框融合，看着也难受」。

    做法：看第一段是不是**平行于锚点所在的那条边**（从底边出来却横着走 = 顺着边框）。
    是的话，沿法线插一段短出头（垂直于那条边），并把原第二点也推到同一条线上，
    保证插完每一段仍然是横或竖。入口端对称处理。

    两端各自用**自己那个节点**的盒子判（`head_id` / `tail_id` 由调用方给，
    不去从集合里猜 —— 集合没有顺序）。

    插完要**复核不穿节点**：出头是朝外的，正常会进空档，但密集图里可能擦到旁边的
    兄弟节点 —— 那种情况就不插（宁可贴着边框，也不能穿节点）。
    """
    out = [list(p) for p in pts]
    if len(out) < 2:
        return out
    for head, node_id in ((True, head_id), (False, tail_id)):
        box = placed.get(node_id)
        if box is None:
            continue
        anchor = out[0] if head else out[-1]
        neighbour = out[1] if head else out[-2]
        normal = _outward_normal(anchor, box)
        if normal is None:
            continue
        dx, dy = neighbour[0] - anchor[0], neighbour[1] - anchor[1]
        parallel = (abs(dx) < 0.5) if normal[0] != 0 else (abs(dy) < 0.5)
        if not parallel:
            continue
        stub = [anchor[0] + normal[0] * ATTACH_STUB, anchor[1] + normal[1] * ATTACH_STUB]
        moved = [neighbour[0], stub[1]] if normal[1] != 0 else [stub[0], neighbour[1]]
        trial = list(out)
        if head:
            trial[1] = moved
            trial.insert(1, stub)
        else:
            trial[-2] = moved
            trial.insert(len(trial) - 1, stub)
        if not nodes_hit_by_polyline(trial, placed, {head_id, tail_id}) \
                and not _crosses_own_nodes(trial, placed, head_id, tail_id):
            out = trial
    return _simplify_path(out)


def _is_slanted(pts: list) -> bool:
    """这条路径里有没有**斜段**（既不水平也不竖直）。"""
    for first, second in zip(pts, pts[1:]):
        if abs(second[0] - first[0]) > 0.5 and abs(second[1] - first[1]) > 0.5:
            return True
    return False


def _reversals(pts: list) -> int:
    """路径在两条轴上各“改了几次方向”。

    一条干净的路线（直线 / Z / 贴着车道绕）在两个轴上都**单调** —— 0 次。
    出去又回来的路（在图上就是绕着节点画了一个矩形框）会有 1~2 次。
    实测踩过：新路由在往回走的边上走出大矩形回路，看着像“容器边界” ——
    结构误读，比斜线糟糕得多；而当时的度量只数了 y 方向的往返，没抓到它。
    """
    total = 0
    for axis in (0, 1):
        values = [p[axis] for p in pts]
        signs = [1 if b > a + 1e-6 else (-1 if b < a - 1e-6 else 0)
                 for a, b in zip(values, values[1:])]
        signs = [s for s in signs if s]
        total += sum(1 for a, b in zip(signs, signs[1:]) if a != b)
    return total


def _path_rank(pts: list, tier: int) -> tuple:
    """候选路径的排序键。

    顺序：**斜段 → 主轴来回 → 毛刺段 → 档位（含折点罚分）→ 折点数 → 偏离 → 绕路比**。

    ⚠️ 档位里的**折点罚分**（`BEND_TOLERANCE`，本轮加的）解决了这样一个真事：
    一份 25 节点的竖版流程里，一条边被折了 **10 次**（在 x≈1330 与 x≈2200 之间
    来回横跳三次），而当时的九项校验一项都不管折点数，报告全绿。根因不在排序，
    而在比较：排序键里 `tier` 排在 `corners` **前面**，于是“折 10 次但拐点都落在
    预留行/列上”（档 1）压倒了“只折 2 次但走了一条空车道”（档 3）。
    用户的原则是「**不要为了折而折，我们是为了避免交叉重合等**」—— 折点本身要付账。
    所以档位加上“超出容差的折点数”：一条路要么折得少，要么就别想靠档位占便宜。

    - 斜段是**用户明确不要的东西**（原话：“就是那种 90 度拐弯的线不行吗”）。
      它必须排在这里，而不是靠档位 —— 因为「简化」会把正交折线的拐点合并掉，
      让它变回一条两点斜线，而它仍然带着正交的档位标签。实测踩过：斜段因此
      占了全部连线长度的 20%，而两点路径的“偏离”恒为 0，用度量根本看不出来。
    - 主轴来回（走出去再走回来）也排在前面：它同样属于「结构上不该出现」，
      而且比多几个拐点难看得多 —— 看上去像给一组节点画了个框。
    - 毛刺段（短于可见下限）排第三。

    **为什么斜段必须排在毛刺前面**（这一条曾经写反，代价很大）：
    斜段**不可修复** —— 一条 1475px 的对角线只能重画；毛刺**可以就地修掉** ——
    十几像素的错位，`_close_short_legs` 一并就没了（端口错位那一路则由
    `_snap_ports` 提前消掉）。写反的后果是：正交路径里只要出现一段 3px
    （虚节点保留的两行只差 3px、或两端贴点差 23px），整条正交路径就被
    一条横穿全图的斜线压掉 —— 实测一份五层架构里有 7 条边这样变成斜线、
    合计 5886px，而且**校验全绿**（斜段当时不在检查项里）。
    用户的话：「为什么这么直着过去，这不对吧」。

    这三项都是「结构上不该出现」，所以排在审美档位前面；档位只在同类型之间分高下。
    """
    a, b = pts[0], pts[-1]
    span = math.hypot(b[0] - a[0], b[1] - a[1]) or 1e-9
    length = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
    stub = 0 if all(math.dist(first, second) >= EDGE_MIN
                    for first, second in zip(pts, pts[1:])) else 1
    slanted = 1 if _is_slanted(pts) else 0
    # 主轴来回（走出去再走回来）也排在最前 —— 它同样属于「结构上不该出现」，
    # 而且比多几个拐点难看得多：看上去像给一组节点画了个框。
    zigzag = _reversals(pts)
    corners = max(0, len(pts) - 2)
    deviation = max((abs((q[0] - a[0]) * (b[1] - a[1]) - (q[1] - a[1]) * (b[0] - a[0])) / span
                     for q in pts[1:-1]), default=0.0)
    return (slanted, zigzag, stub, tier + max(0, corners - BEND_TOLERANCE),
            corners, round(deviation, 2), round(length / span, 3))


def _align_spine(placed: dict, edges: list, direction: str,
                 groups_of: dict[str, str] | None = None) -> int:
    """把主轴上的链**拉直** —— 治「竖着那半段中心点对不上」。

    实测（一份竖版流程，13 节点）：主轴中心从 `build` 的 422 漂到 `profile` 的 362，
    之后的 `forbid / probe / req / degraded` 全继承了这 60px 偏移。原因很直白：
    `profile` 有**两个**父节点（mem / prod 分叉），它的位置取的是两者的平均 ——
    而不是**分叉点自己的正下方**。

    两条规则，都是从结构上看得出来的：

    1. **菱形汇合点对齐分叉点**：一个节点的全部父节点如果只有同一个父节点（那就是分叉），
       它就站到分叉点的中心线下 —— 主流程直着往下，分支挂在两侧。
    2. **单入单出的节点对齐邻居**：链上的节点站到上下游中心的中点。

    只动**交叉轴**（TB 动 x、LR 动 y），而且**先量再挪**：挪完若与同层邻居的间隙
    小于 NODE_CLEARANCE 就放弃这次对齐（宁可歪，不要叠）。返回实际挪动的节点数。
    """
    parents: dict[str, list[str]] = {}
    children: dict[str, list[str]] = {}
    for e in edges:
        parents.setdefault(e["to"], []).append(e["from"])
        children.setdefault(e["from"], []).append(e["to"])

    def centre(nid: str) -> float:
        q = placed[nid]
        return (q.x + q.width / 2) if direction == "TB" else (q.y + q.height / 2)

    def cross_size(nid: str) -> float:
        q = placed[nid]
        return q.width if direction == "TB" else q.height

    def sibling_gap(nid: str, target: float) -> float:
        """把这个节点挪到 target 之后，它和同层邻居的最小间隙。"""
        me = placed[nid]
        half = cross_size(nid) / 2
        best = math.inf
        for other, q in placed.items():
            if other == nid or q.rank != me.rank or other.startswith(DUMMY_PREFIX):
                continue
            other_centre = (q.x + q.width / 2) if direction == "TB" else (q.y + q.height / 2)
            best = min(best, abs(target - other_centre) - half - cross_size(other) / 2)
        return best

    # 走到每个节点可达的节点数 —— 分叉时用它认「主线」是哪一支：
    # 父节点有多个孩子时，只把子树最大的那支拉直，其余当分支挂在侧面
    # （这正是人画流程图的习惯：主流程直着往下，错误分支甩到一边）。
    def subtree_size(start: str) -> int:
        seen: set[str] = set()
        stack = [start]
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(children.get(cur, []))
        return len(seen)

    main_child: dict[str, str] = {}
    for parent, kids in children.items():
        if len(kids) == 1:
            main_child[parent] = kids[0]
        else:
            ranked = sorted(kids, key=lambda k: (-subtree_size(k), kids.index(k)))
            # 只有明显存在“主干 vs 侧分支”（最大子树严格大于次大子树）时才强行拉直主干；
            # 完全对称的等重分叉（如 是/否、左/右 两支）保持居中对称，不人为偏向第一支。
            if subtree_size(ranked[0]) > subtree_size(ranked[1]):
                main_child[parent] = ranked[0]

    def rank_gaps_ok(rank: int) -> bool:
        """这一层里任意两个真节点的间隙都不小于 NODE_CLEARANCE。"""
        items = [p for n, p in placed.items()
                 if p.rank == rank and not n.startswith(DUMMY_PREFIX)]
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                gap = (abs((a.x + a.width / 2) - (b.x + b.width / 2)) - a.width / 2 - b.width / 2
                       if direction == "TB" else
                       abs((a.y + a.height / 2) - (b.y + b.height / 2)) - a.height / 2 - b.height / 2)
                if gap < NODE_CLEARANCE - 0.01:
                    return False
        return True

    def push_aside(nid: str, target: float, touched: dict) -> bool:
        """把挡住 nid 归位的同层邻居沿交叉轴往外推，腾出 NODE_CLEARANCE 的间隙。

        推的是**位置**，不改任何结构；推完立刻用同一个 `sibling_gap` 复核被推的那个
        节点 —— 它自己要是因此挤到第三个节点，这次推就作废（返回 False）。
        """
        me = placed[nid]
        half = cross_size(nid) / 2
        for other, q in placed.items():
            if other == nid or q.rank != me.rank or other.startswith(DUMMY_PREFIX):
                continue
            other_centre = (q.x + q.width / 2) if direction == "TB" else (q.y + q.height / 2)
            gap = abs(target - other_centre) - half - cross_size(other) / 2
            if gap >= NODE_CLEARANCE:
                continue
            away = 1.0 if other_centre >= target else -1.0
            new_centre = other_centre + away * (NODE_CLEARANCE - gap + 1.0)
            if sibling_gap(other, new_centre) < NODE_CLEARANCE:
                return False                    # 推它会挤到第三个 —— 那就不推
            touched.setdefault(other, q)
            if direction == "TB":
                placed[other] = replace(q, x=new_centre - q.width / 2)
            else:
                placed[other] = replace(q, y=new_centre - q.height / 2)
        return True

    moved = 0
    for _round in range(6):                     # 让对齐沿着链往下传
        changed = 0
        for nid in list(placed):
            if nid.startswith(DUMMY_PREFIX):
                continue
            ins, outs = parents.get(nid, []), children.get(nid, [])
            target = None
            if len(ins) >= 2:
                # 菱形汇合：全部父节点共用一个祖父 → 站到分叉点的中心线下
                grandparents = {g for parent in ins for g in parents.get(parent, [])}
                if len(grandparents) == 1:
                    target = centre(next(iter(grandparents)))
            elif len(ins) == 1 and main_child.get(ins[0]) == nid:
                # 主线的一环：站到**父节点**的正下方（不是和邻居取平均 ——
                # 要的是「继承主线」，不是「把弯抹平」）。
                target = centre(ins[0])
            if target is None or abs(target - centre(nid)) < 1.0:
                continue
            # 记下这次要动的对象（含可能被推开的分支）—— 动完复核整层，不行就整体回滚。
            # 只查"被推的那个"的旧位置不够：推完再把 nid 挪过去仍会叠上
            # （实测四对节点间隙 0px）—— 所以动完要整层复核、不行就回滚。
            touched: dict[str, "Placed"] = {}
            if sibling_gap(nid, target) < NODE_CLEARANCE:
                # 会挤到邻居。但这个邻居**本来就是分支** —— 主线归位时把它往外推一次
                # （只推一次、不级联）。实测：竖版流程里 `opt` 是 412px 宽的菱形，
                # 它要归位就被右边的 `stop` 挡住，而 `stop` 正是那条“是 → 拒绝启动”
                # 的分支，本来就该往外站。
                if not push_aside(nid, target, touched):
                    continue                    # 推不动 —— 宁可歪着
            node = placed[nid]
            touched[nid] = node
            # `Placed` 是 frozen 的 —— 换一个对象写回字典（字典本身是共享的可变对象，
            # 所以 route_edges 之外的布局结果也能看到新位置）。
            placed[nid] = (replace(node, x=target - node.width / 2) if direction == "TB"
                           else replace(node, y=target - node.height / 2))
            if not rank_gaps_ok(placed[nid].rank) or (
                    groups_of and not _group_envelopes_clean(placed, groups_of)):
                for key, old_value in touched.items():
                    placed[key] = old_value     # 回滚：宁可歪着，不要叠或破坏分组
                continue
            changed += 1
            moved += 1
        if not changed:
            break
    return moved


def _group_envelopes_clean(placed: dict[str, Placed], groups_of: dict[str, str]) -> bool:
    """检查各分组包围盒是否保持干净（无非成员节点落入、无两不相交组重叠）。"""
    if not groups_of:
        return True
    members_by_group: dict[str, list[str]] = {}
    for nid, gid in groups_of.items():
        if nid in placed and not nid.startswith(DUMMY_PREFIX):
            members_by_group.setdefault(gid, []).append(nid)
    boxes: list[tuple[str, set[str], float, float, float, float]] = []
    for gid, mids in members_by_group.items():
        pts = [placed[m] for m in mids]
        x0 = min(p.x for p in pts) - REGION_PAD
        y0 = min(p.y for p in pts) - REGION_PAD - REGION_HEAD
        x1 = max(p.x + p.width for p in pts) + REGION_PAD
        y1 = max(p.y + p.height for p in pts) + REGION_PAD
        boxes.append((gid, set(mids), x0, y0, x1, y1))
    for _gid, mset, x0, y0, x1, y1 in boxes:
        for nid, p in placed.items():
            if nid in mset or nid.startswith(DUMMY_PREFIX):
                continue
            if not (p.x + p.width <= x0 or p.x >= x1 or p.y + p.height <= y0 or p.y >= y1):
                return False
    for i, (_g1, _m1, ax0, ay0, ax1, ay1) in enumerate(boxes):
        for _g2, _m2, bx0, by0, bx1, by1 in boxes[i + 1:]:
            if not (ax1 + REGION_MIN_GAP <= bx0 or bx1 + REGION_MIN_GAP <= ax0
                    or ay1 + REGION_MIN_GAP <= by0 or by1 + REGION_MIN_GAP <= ay0):
                return False
    return True


def _brandes_kopf_align(placed: dict[str, Placed], order: dict[int, list[str]],
                        segments_edges: list[dict], direction: str,
                        node_sep: float, pinned_ids: set[str],
                        groups_of: dict[str, str] | None = None,
                        rank_segments: dict[int, int] | None = None,
                        core_nodes: set[str] | None = None
                        ) -> dict[str, Placed] | None:
    """Brandes-Köpf 四向坐标对齐（UL / UR / DL / DR 中位数均衡），按折段独立紧凑对齐。

    相比逐层独立居中的朴素坐标分配：
    - 把同一条纵向/横向链（含长边虚节点与主干核心路径）拉成笔直的“块”（block）；
    - 用 Type-1 内段冲突检测避免非内段把长边拉歪；
    - 四向各做一次块图两遍紧致化，再向最窄对齐版靠拢取中位数，兼顾对称与紧凑；
    - 存在 `pin` 节点或破坏分组包围盒时安全放弃（返回 None）。
    """
    if pinned_ids or not placed:
        return None

    def cross_size(nid: str) -> float:
        p = placed[nid]
        return p.height if direction == "LR" else p.width

    def is_dummy(nid: str) -> bool:
        return nid.startswith(DUMMY_PREFIX)

    def sep_between(u: str, v: str) -> float:
        gap = (DUMMY_SEPARATION if (is_dummy(u) or is_dummy(v))
               else node_sep)
        return cross_size(u) / 2.0 + gap + cross_size(v) / 2.0

    # 按折段分桶处理，确保多阶段折栏时各栏独立对齐而不互相牵扯
    seg_of_rank = rank_segments or {r: 0 for r in order}
    ranks_by_seg: dict[int, list[int]] = {}
    for r in sorted(order):
        layer = [n for n in order[r] if n in placed]
        if layer:
            ranks_by_seg.setdefault(seg_of_rank.get(r, 0), []).append(r)

    if not ranks_by_seg:
        return None

    new_placed = dict(placed)
    seg_ids = sorted(ranks_by_seg)

    for seg in seg_ids:
        seg_ranks = ranks_by_seg[seg]
        if len(seg_ranks) < 2:
            continue
        layering = [[n for n in order[r] if n in placed] for r in seg_ranks]
        seg_nodes = {n for layer in layering for n in layer}
        pos_in_layer: dict[str, int] = {}
        rank_idx: dict[str, int] = {}
        for li, layer in enumerate(layering):
            for pi, n in enumerate(layer):
                pos_in_layer[n] = pi
                rank_idx[n] = li

        # 仅取段内相邻层边（Brandes-Köpf 前提）
        preds: dict[str, list[str]] = {n: [] for n in seg_nodes}
        succs: dict[str, list[str]] = {n: [] for n in seg_nodes}
        for e in segments_edges:
            u, v = e["from"], e["to"]
            if u in seg_nodes and v in seg_nodes and rank_idx[v] == rank_idx[u] + 1:
                if u not in preds[v]:
                    preds[v].append(u)
                if v not in succs[u]:
                    succs[u].append(v)

        # 1) Type-1 冲突检测（非内段与 dummy-dummy 内段相交）
        conflicts: set[tuple[str, str]] = set()

        def _add_conflict(a: str, b: str) -> None:
            conflicts.add((a, b) if a <= b else (b, a))

        def _has_conflict(a: str, b: str) -> bool:
            return ((a, b) if a <= b else (b, a)) in conflicts

        for li in range(1, len(layering)):
            prev_layer = layering[li - 1]
            cur_layer = layering[li]
            k0 = 0
            scan_pos = 0
            prev_len = len(prev_layer)
            last_idx = len(cur_layer) - 1
            for i, v in enumerate(cur_layer):
                w = None
                if is_dummy(v):
                    for u in preds[v]:
                        if is_dummy(u):
                            w = u
                            break
                k1 = pos_in_layer[w] if w is not None else prev_len
                if w is not None or i == last_idx:
                    for scan_node in cur_layer[scan_pos:i + 1]:
                        for u in preds[scan_node]:
                            u_pos = pos_in_layer[u]
                            if (u_pos < k0 or k1 < u_pos) and not (is_dummy(u) and is_dummy(scan_node)):
                                _add_conflict(u, scan_node)
                    scan_pos = i + 1
                    k0 = k1

        # 2) 四向对齐 + 块图两遍紧致化
        xss: dict[str, dict[str, float]] = {}
        for vert in ("u", "d"):
            base_layers = layering if vert == "u" else list(reversed(layering))
            nbr_map = preds if vert == "u" else succs
            for horiz in ("l", "r"):
                adj_layers = (base_layers if horiz == "l"
                              else [list(reversed(l)) for l in base_layers])
                # Vertical alignment
                root: dict[str, str] = {}
                align: dict[str, str] = {}
                pos: dict[str, int] = {}
                for layer in adj_layers:
                    for pi, v in enumerate(layer):
                        root[v] = v
                        align[v] = v
                        pos[v] = pi

                for layer in adj_layers:
                    prev_idx = -1
                    already_aligned = -1
                    has_shifted = False
                    mod_layer = layer
                    if core_nodes:
                        c_idx = next((idx for idx, n in enumerate(layer) if n in core_nodes), -1)
                        if c_idx > 0:
                            mod_layer = [layer[c_idx]] + layer[:c_idx] + layer[c_idx + 1:]
                            has_shifted = True
                    for v in mod_layer:
                        ws_raw = nbr_map.get(v) or []
                        if not ws_raw:
                            continue
                        if core_nodes and v in core_nodes:
                            core_ws = [w for w in ws_raw if w in core_nodes]
                            if core_ws:
                                ws_raw = core_ws
                        ws = sorted(ws_raw, key=lambda w: pos[w])
                        m = len(ws)
                        lo_i = (m - 1) // 2
                        hi_i = m // 2
                        for idx_w in range(lo_i, hi_i + 1):
                            w = ws[idx_w]
                            pw = pos[w]
                            if (align[v] == v and prev_idx < pw
                                    and pw != already_aligned
                                    and not _has_conflict(v, w)):
                                align[w] = v
                                root[v] = root[w]
                                align[v] = root[v]
                                prev_idx = pw
                                if has_shifted:
                                    prev_idx = -1
                                    already_aligned = pw
                                    has_shifted = False

                # Horizontal compaction via block DAG (2 passes)
                block_nodes: set[str] = set()
                block_out: dict[str, dict[str, float]] = {}
                block_in: dict[str, dict[str, float]] = {}
                for layer in adj_layers:
                    prev_u: str | None = None
                    for v in layer:
                        vr = root[v]
                        block_nodes.add(vr)
                        block_out.setdefault(vr, {})
                        block_in.setdefault(vr, {})
                        if prev_u is not None:
                            ur = root[prev_u]
                            if ur != vr:
                                w_sep = sep_between(prev_u, v)
                                prev_w = block_out[ur].get(vr, 0.0)
                                if w_sep > prev_w:
                                    block_out[ur][vr] = w_sep
                                    block_in[vr][ur] = w_sep
                        prev_u = v

                # Pass 1: smallest feasible coordinates (topological from predecessors)
                xs: dict[str, float] = {}
                visited_p1: set[str] = set()
                in_stack: set[str] = set()
                stack_p1: list[tuple[str, bool]] = [(bn, False) for bn in sorted(block_nodes)]
                while stack_p1:
                    elem, done = stack_p1.pop()
                    if done:
                        in_stack.discard(elem)
                        best_x = 0.0
                        for pr, w_sep in block_in[elem].items():
                            if pr in xs:
                                best_x = max(best_x, xs[pr] + w_sep)
                        xs[elem] = best_x
                        continue
                    if elem in visited_p1:
                        continue
                    visited_p1.add(elem)
                    in_stack.add(elem)
                    stack_p1.append((elem, True))
                    for pr in block_in[elem]:
                        if pr not in visited_p1 and pr not in in_stack:
                            stack_p1.append((pr, False))

                # Pass 2: pull blocks toward successors without violating separation
                visited_p2: set[str] = set()
                in_stack2: set[str] = set()
                stack_p2: list[tuple[str, bool]] = [(bn, False) for bn in sorted(block_nodes)]
                while stack_p2:
                    elem, done = stack_p2.pop()
                    if done:
                        in_stack2.discard(elem)
                        if block_out[elem]:
                            hi_x = math.inf
                            for sc, w_sep in block_out[elem].items():
                                if sc in xs:
                                    hi_x = min(hi_x, xs[sc] - w_sep)
                            if hi_x != math.inf:
                                xs[elem] = max(xs.get(elem, 0.0), hi_x)
                        continue
                    if elem in visited_p2:
                        continue
                    visited_p2.add(elem)
                    in_stack2.add(elem)
                    stack_p2.append((elem, True))
                    for sc in block_out[elem]:
                        if sc not in visited_p2 and sc not in in_stack2:
                            stack_p2.append((sc, False))

                node_xs = {v: (-xs[root[v]] if horiz == "r" else xs[root[v]])
                           for v in seg_nodes}
                xss[vert + horiz] = node_xs

        # 3) 对齐到最窄布局并取四向中位数
        def _span_of(pos_map: dict[str, float]) -> float:
            lo = min(pos_map[v] - cross_size(v) / 2.0 for v in seg_nodes)
            hi = max(pos_map[v] + cross_size(v) / 2.0 for v in seg_nodes)
            return hi - lo

        smallest = min(xss.values(), key=_span_of)
        s_min = min(smallest.values())
        s_max = max(smallest.values())
        for key, pos_map in list(xss.items()):
            if pos_map is smallest:
                continue
            delta = (s_min - min(pos_map.values()) if key.endswith("l")
                     else s_max - max(pos_map.values()))
            if abs(delta) > 1e-6:
                xss[key] = {v: x + delta for v, x in pos_map.items()}

        balanced: dict[str, float] = {}
        for v in seg_nodes:
            vals = sorted(xss[k][v] for k in ("ul", "ur", "dl", "dr"))
            balanced[v] = (vals[1] + vals[2]) / 2.0

        # 校验每层内相邻节点严格保持原相对序与最小间隙，且不把该栏拉宽超过 18%
        valid_seg = True
        for layer in layering:
            reals = [n for n in layer if not is_dummy(n)]
            for a, b in zip(reals, reals[1:]):
                gap = (balanced[b] - cross_size(b) / 2.0) - (balanced[a] + cross_size(a) / 2.0)
                if gap < min(NODE_CLEARANCE, node_sep * 0.75) - 0.5:
                    valid_seg = False
                    break
            if not valid_seg:
                break
        if not valid_seg:
            return None

        # 保持该段原有的左/上边缘起点，避免整图无谓漂移；若 BK 使该栏宽膨胀 > 18% 则保留原紧致坐标
        orig_reals = [n for n in seg_nodes if not is_dummy(n)]
        if not orig_reals:
            continue
        orig_min = min((placed[n].x if direction == "TB" else placed[n].y) for n in orig_reals)
        orig_max = max(((placed[n].x + placed[n].width) if direction == "TB"
                        else (placed[n].y + placed[n].height)) for n in orig_reals)
        bk_min = min(balanced[n] - cross_size(n) / 2.0 for n in orig_reals)
        bk_max = max(balanced[n] + cross_size(n) / 2.0 for n in orig_reals)
        orig_span = max(1.0, orig_max - orig_min)
        if (bk_max - bk_min) > orig_span * 1.18 + 40.0:
            continue
        shift = orig_min - bk_min
        for n in seg_nodes:
            p = placed[n]
            c = balanced[n] + shift
            if direction == "TB":
                new_placed[n] = replace(p, x=round(c - p.width / 2.0, 2))
            else:
                new_placed[n] = replace(p, y=round(c - p.height / 2.0, 2))

    # 多折栏时按新宽度重排各栏横向间距，确保栏间空档与区域框不重叠
    if len(seg_ids) > 1:
        seg_bounds: dict[int, list[float]] = {}
        seg_pad_lo: dict[int, float] = {}
        seg_pad_hi: dict[int, float] = {}
        for seg in seg_ids:
            for r in ranks_by_seg[seg]:
                for n in order[r]:
                    if n not in new_placed or is_dummy(n):
                        continue
                    p = new_placed[n]
                    if groups_of and n in groups_of:
                        seg_pad_lo[seg] = max(
                            seg_pad_lo.get(seg, 0.0),
                            REGION_PAD if direction == "TB" else (REGION_PAD + REGION_HEAD + 24.0))
                        seg_pad_hi[seg] = max(seg_pad_hi.get(seg, 0.0), REGION_PAD)
                    lo, hi = ((p.x, p.x + p.width) if direction == "TB"
                              else (p.y, p.y + p.height))
                    slot = seg_bounds.setdefault(seg, [lo, hi])
                    slot[0], slot[1] = min(slot[0], lo), max(slot[1], hi)
        if all(seg in seg_bounds for seg in seg_ids):
            prev_hi = seg_bounds[seg_ids[0]][1] + seg_pad_hi.get(seg_ids[0], 0.0)
            for seg in seg_ids[1:]:
                want_lo = prev_hi + WRAP_SEGMENT_GAP + seg_pad_lo.get(seg, 0.0)
                dx = want_lo - seg_bounds[seg][0]
                if abs(dx) > 0.1:
                    for r in ranks_by_seg[seg]:
                        for n in order[r]:
                            if n in new_placed:
                                p = new_placed[n]
                                new_placed[n] = (
                                    replace(p, x=round(p.x + dx, 2)) if direction == "TB"
                                    else replace(p, y=round(p.y + dx, 2))
                                )
                prev_hi = seg_bounds[seg][1] + dx + seg_pad_hi.get(seg, 0.0)

    if groups_of and not _group_envelopes_clean(new_placed, groups_of):
        return None
    return new_placed


def _balance_barycenters(placed: dict[str, Placed], edges: list,
                         direction: str, pinned_ids: set[str],
                         groups_of: dict[str, str],
                         node_sep: float) -> int:
    """有界重心均衡：让扇出父节点居中于子节点、扇入汇合点居中于父节点、分支向邻居靠拢。

    严格保持：
    - 同层相对顺序不变；
    - 同层相邻节点最小间隙 >= max(NODE_CLEARANCE, node_sep * 0.75)；
    - pin 节点不动；
    - 不破坏任何分组包围盒（越界即单步回滚）。
    """
    parents: dict[str, list[str]] = {}
    children: dict[str, list[str]] = {}
    for e in edges:
        if e["from"] in placed and e["to"] in placed:
            parents.setdefault(e["to"], []).append(e["from"])
            children.setdefault(e["from"], []).append(e["to"])

    by_rank: dict[int, list[str]] = {}
    for nid, p in placed.items():
        if not nid.startswith(DUMMY_PREFIX):
            by_rank.setdefault(p.rank, []).append(nid)
    if len(by_rank) < 2:
        return 0

    def centre(nid: str) -> float:
        q = placed[nid]
        return (q.x + q.width / 2.0) if direction == "TB" else (q.y + q.height / 2.0)

    def span(nid: str) -> float:
        q = placed[nid]
        return q.width if direction == "TB" else q.height

    min_gap = max(NODE_CLEARANCE, node_sep * 0.75)
    ranks = sorted(by_rank)
    moved = 0
    for sweep in range(4):
        order_ranks = ranks if sweep % 2 == 0 else list(reversed(ranks))
        changed = 0
        for r in order_ranks:
            row = sorted(by_rank[r], key=centre)
            for idx, nid in enumerate(row):
                if nid in pinned_ids:
                    continue
                ins = [p for p in parents.get(nid, []) if placed[p].rank != r]
                outs = [c for c in children.get(nid, []) if placed[c].rank != r]
                if not ins and not outs:
                    continue
                if len(outs) >= 2 and len(ins) <= 1:
                    cs = [centre(c) for c in outs]
                    desired = (min(cs) + max(cs)) / 2.0
                elif len(ins) >= 2 and len(outs) <= 1:
                    ps = [centre(p) for p in ins]
                    desired = (min(ps) + max(ps)) / 2.0
                else:
                    nbrs = sorted(centre(n) for n in (ins + outs))
                    mid = len(nbrs) // 2
                    desired = (nbrs[mid] if len(nbrs) % 2 == 1
                               else (nbrs[mid - 1] + nbrs[mid]) / 2.0)
                cur = centre(nid)
                half = span(nid) / 2.0
                lo = -math.inf
                hi = math.inf
                if idx > 0:
                    prev_id = row[idx - 1]
                    lo = centre(prev_id) + span(prev_id) / 2.0 + min_gap + half
                if idx + 1 < len(row):
                    next_id = row[idx + 1]
                    hi = centre(next_id) - span(next_id) / 2.0 - min_gap - half
                if lo > hi:
                    continue
                target = min(max(desired, lo), hi)
                if abs(target - cur) < 1.0:
                    continue
                old = placed[nid]
                placed[nid] = (
                    replace(old, x=round(target - old.width / 2.0, 2))
                    if direction == "TB" else
                    replace(old, y=round(target - old.height / 2.0, 2))
                )
                if groups_of and not _group_envelopes_clean(placed, groups_of):
                    placed[nid] = old
                    continue
                changed += 1
                moved += 1
        if not changed:
            break
    return moved


def _sample_quad_bezier(p0: list[float], p1: list[float], p2: list[float],
                        steps: int = 16) -> list[list[float]]:
    """沿二次 Bézier 曲线等距采样，用于严格检查曲线是否擦碰其他节点。"""
    pts: list[list[float]] = []
    for k in range(steps + 1):
        t = k / steps
        mt = 1.0 - t
        x = mt * mt * p0[0] + 2.0 * mt * t * p1[0] + t * t * p2[0]
        y = mt * mt * p0[1] + 2.0 * mt * t * p1[1] + t * t * p2[1]
        pts.append([x, y])
    return pts


def _smooth_curved_edges(routed: list[dict], placed: dict[str, Placed],
                         direction: str, edge_style: str) -> None:
    """在 `curved` / `straight` 模式下，将无遮挡的机械折线转为柔和弧线或直连。

    每条候选曲线同时校验：
    1. 真实采样 Bézier 曲线与所有非端点节点保持净空（不会擦边/穿框）；
    2. 不穿过源/目标自身盒子；
    3. 控制折线同样不穿过任何非端点节点且每段 >= EDGE_MIN。
    被节点挡住的边自动保留已验证的避障路径，保证“好看但不穿框”。
    """
    if edge_style not in ("curved", "straight"):
        return
    for e in routed:
        pts = e.get("points") or []
        if len(pts) < 2:
            continue
        src_id, dst_id = e["from"], e["to"]
        if src_id not in placed or dst_id not in placed:
            continue
        start, end = list(pts[0]), list(pts[-1])
        exclude = {src_id, dst_id}
        chord = [start, end]
        if edge_style == "straight":
            if (math.dist(start, end) >= EDGE_MIN
                    and not nodes_hit_by_polyline(chord, placed, exclude)
                    and not _crosses_own_nodes(chord, placed, src_id, dst_id)):
                e["points"] = [[round(start[0], 2), round(start[1], 2)],
                               [round(end[0], 2), round(end[1], 2)]]
            else:
                pushed = avoid_nodes(chord, placed, exclude)
                if (len(pushed) < len(pts)
                        and all(math.dist(a, b) >= EDGE_MIN for a, b in zip(pushed, pushed[1:]))
                        and not nodes_hit_by_polyline(pushed, placed, exclude)
                        and not _crosses_own_nodes(pushed, placed, src_id, dst_id)):
                    e["points"] = [[round(p[0], 2), round(p[1], 2)] for p in pushed]
            continue

        # curved 模式：轴对齐且无遮挡时保持 2 点直线；错位前向边优先生成柔和 3 点弧线
        dx, dy = end[0] - start[0], end[1] - start[1]
        if abs(dx) < 2.0 or abs(dy) < 2.0:
            if (math.dist(start, end) >= EDGE_MIN
                    and not nodes_hit_by_polyline(chord, placed, exclude)
                    and not _crosses_own_nodes(chord, placed, src_id, dst_id)):
                e["points"] = [[round(start[0], 2), round(start[1], 2)],
                               [round(end[0], 2), round(end[1], 2)]]
            continue

        controls: list[list[float]] = []
        if direction == "LR" and dx > EDGE_MIN:
            controls = [
                [start[0] + dx * 0.5, start[1] + dy * 0.18],
                [start[0] + dx * 0.5, start[1] + dy * 0.82],
                [start[0] + dx * 0.65, start[1] + dy * 0.25],
            ]
        elif direction == "TB" and dy > EDGE_MIN:
            controls = [
                [start[0] + dx * 0.18, start[1] + dy * 0.5],
                [start[0] + dx * 0.82, start[1] + dy * 0.5],
                [start[0] + dx * 0.25, start[1] + dy * 0.65],
            ]
        for ctrl in controls:
            if math.dist(start, ctrl) < EDGE_MIN or math.dist(ctrl, end) < EDGE_MIN:
                continue
            poly = [start, ctrl, end]
            if nodes_hit_by_polyline(poly, placed, exclude):
                continue
            sampled = _sample_quad_bezier(start, ctrl, end, 16)
            if (_blocking_nodes(sampled, placed, exclude, NODE_CLEARANCE * 0.75)
                    or _crosses_own_nodes(sampled, placed, src_id, dst_id)):
                continue
            e["points"] = [[round(p[0], 2), round(p[1], 2)] for p in poly]
            break


PARALLEL_EDGE_STEP = 14.0


def _clamp_point_to_box(pt: list[float], box: Placed) -> list[float]:
    """把偏移后的端点夹回节点对应边框上，避免端点脱框或跑到角上。"""
    mx = min(PORT_SNAP_MARGIN, box.width / 4.0)
    my = min(PORT_SNAP_MARGIN, box.height / 4.0)
    normal = _outward_normal(pt, box)
    if normal in ((1.0, 0.0), (-1.0, 0.0)):
        x = (box.x + box.width) if normal[0] > 0 else box.x
        y = min(max(pt[1], box.y + my), box.y + box.height - my)
        return [round(x, 2), round(y, 2)]
    if normal in ((0.0, 1.0), (0.0, -1.0)):
        y = (box.y + box.height) if normal[1] > 0 else box.y
        x = min(max(pt[0], box.x + mx), box.x + box.width - mx)
        return [round(x, 2), round(y, 2)]
    return [round(min(max(pt[0], box.x), box.x + box.width), 2),
            round(min(max(pt[1], box.y), box.y + box.height), 2)]


def _separate_parallel_edges(routed: list[dict], placed: dict[str, Placed],
                             direction: str, edge_style: str) -> None:
    """将同一对节点之间的多条平行边 / 双向边整齐并排错开，避免重叠成一根线。"""
    groups: dict[frozenset[str], list[dict]] = {}
    for e in routed:
        if e["from"] in placed and e["to"] in placed and e["from"] != e["to"]:
            groups.setdefault(frozenset((e["from"], e["to"])), []).append(e)

    for pair, items in groups.items():
        if len(items) < 2:
            continue
        u, v = sorted(pair)
        bu, bv = placed[u], placed[v]
        ux, uy = bu.x + bu.width / 2.0, bu.y + bu.height / 2.0
        vx, vy = bv.x + bv.width / 2.0, bv.y + bv.height / 2.0
        dx, dy = vx - ux, vy - uy
        dist = math.hypot(dx, dy) or 1.0
        # 统一规范法线（始终由 min(u,v) → max(u,v) 定向），确保双向边往相反两侧散开
        nx, ny = -dy / dist, dx / dist
        if abs(dx) >= abs(dy):
            avail = min(bu.height, bv.height)
        else:
            avail = min(bu.width, bv.width)
        m = len(items)
        step = min(PARALLEL_EDGE_STEP, max(8.0, avail * 0.65 / max(1, m - 1)))

        ordered = sorted(items, key=lambda e: (e["from"], e["to"], e.get("origin", 0)))
        # 检查这组平行边是否已经足够分开（避免破坏正交模式下已经完美分开的锚点）
        mids = []
        for e in ordered:
            pts = e.get("points") or []
            if len(pts) >= 2:
                mid = pts[len(pts) // 2] if len(pts) > 2 else [
                    (pts[0][0] + pts[-1][0]) / 2.0, (pts[0][1] + pts[-1][1]) / 2.0]
                mids.append(mid)
        min_mid_gap = min(
            (math.dist(mids[i], mids[j]) for i in range(len(mids)) for j in range(i + 1, len(mids))),
            default=math.inf,
        )
        if edge_style not in ("curved", "straight") and min_mid_gap >= 8.0:
            continue

        for k, e in enumerate(ordered):
            pts = e.get("points") or []
            if len(pts) < 2:
                continue
            slot = k - (m - 1) / 2.0
            delta = slot * step
            if abs(delta) < 0.5:
                continue
            src_box, dst_box = placed[e["from"]], placed[e["to"]]
            trial = [list(p) for p in pts]
            # 端点沿法线偏移并夹回各自边框，中间控制点多偏一点让多条弧线清晰并排
            start_shifted = [trial[0][0] + nx * delta, trial[0][1] + ny * delta]
            end_shifted = [trial[-1][0] + nx * delta, trial[-1][1] + ny * delta]
            # 保持与原锚点同一条边
            n_src = _outward_normal(trial[0], src_box)
            n_dst = _outward_normal(trial[-1], dst_box)
            if n_src in ((1.0, 0.0), (-1.0, 0.0)):
                start_shifted[0] = trial[0][0]
            elif n_src in ((0.0, 1.0), (0.0, -1.0)):
                start_shifted[1] = trial[0][1]
            if n_dst in ((1.0, 0.0), (-1.0, 0.0)):
                end_shifted[0] = trial[-1][0]
            elif n_dst in ((0.0, 1.0), (0.0, -1.0)):
                end_shifted[1] = trial[-1][1]
            trial[0] = _clamp_point_to_box(start_shifted, src_box)
            trial[-1] = _clamp_point_to_box(end_shifted, dst_box)
            for idx in range(1, len(trial) - 1):
                mult = 1.4 if len(trial) == 3 else 1.0
                trial[idx] = [round(trial[idx][0] + nx * delta * mult, 2),
                              round(trial[idx][1] + ny * delta * mult, 2)]
            if (all(math.dist(a, b) >= EDGE_MIN for a, b in zip(trial, trial[1:]))
                    and not nodes_hit_by_polyline(trial, placed, {e["from"], e["to"]})
                    and not _crosses_own_nodes(trial, placed, e["from"], e["to"])):
                e["points"] = trial


def _rank_gaps(placed: dict, direction: str) -> dict[int, float]:
    """相邻两层之间的**空档**坐标（LR 是 x，TB 是 y）。

    为什么必须有它：虚节点坐的是**层内的列**，不是层与层之间的空档 —— 沿虚节点的 x
    走竖段，就会穿过它所在的那一列。实测（04-state）：`paid→refunding` 的所有正交候选
    都被挡住，退回一条 1128px 的斜线，一条边就占了整张图斜段的一半。

    空档的性质正好相反：两列之间那 120px（rankSeparation）里，**整条高度**都是空的。
    所以规矩是：**竖段走空档，横段走虚节点保留的行**。
    键是空档**下面/左侧**那一层的 rank；两层之间没有更高的层时不出现在表里。
    """
    by_rank: dict[int, list] = {}
    for nid, node in placed.items():
        if nid.startswith(DUMMY_PREFIX):
            continue
        by_rank.setdefault(node.rank, []).append(node)
    gaps: dict[int, float] = {}
    ranks = sorted(by_rank)
    for lower, upper in zip(ranks, ranks[1:]):
        if direction == "LR":
            right = max(node.x + node.width for node in by_rank[lower])
            left = min(node.x for node in by_rank[upper])
            gaps[lower] = (right + left) / 2
        else:
            bottom = max(node.y + node.height for node in by_rank[lower])
            top = min(node.y for node in by_rank[upper])
            gaps[lower] = (bottom + top) / 2
    return gaps


def _orthogonal_path(a: list, b: list, waypoints: list, direction: str,
                     gaps: dict[int, float], start_rank: int, end_rank: int) -> list[list[float]]:
    """走出只含**横段与竖段**的路径。

    规矩（都是从实测的“钩子”和“斜段”里总结的）：

    1. **竖段走层间空档**（LR）/ **横段走层间空档**（TB）—— 空档里整条高度都是空的，
       走在里面不可能撞到节点。**不要走虚节点那一列**：虚节点坐的是层内的列，
       沿它走等于横穿那一层（实测就是这么退回斜线的）。
    2. **另一条腿走虚节点保留的行** —— 虚节点是分层布局为长边留的空位，
       它所在的行在它穿过的列里是空的。
    3. **先沿主轴走**：LR 先横、TB 先竖 —— 反过来等于一出来就横穿自己那一层。

    背景：斜段曾占全部连线长度的 49.5%；用户的原话是「就是那种 90 度拐弯的线不行吗」。
    """
    lanes = [gaps[r] for r in sorted(gaps) if start_rank <= r < end_rank]
    pts: list[list[float]] = [list(a)]
    if direction == "LR":
        row = a[1]
        for index, (x, y) in enumerate(waypoints):
            lane = lanes[min(index, len(lanes) - 1)] if lanes else (a[0] + b[0]) / 2
            pts.append([lane, row])            # 横段：走到这一站前面的空档
            pts.append([lane, y])              # 竖段：在空档里换到它的行
            pts.append([x, y])                 # 横段：沿它保留的行穿过那一层
            row = y
        lane = lanes[-1] if lanes else (a[0] + b[0]) / 2
        pts.append([lane, row])                # 横段：回到空档
        pts.append([lane, b[1]])               # 竖段：在空档里换到目标的行
        pts.append(list(b))                    # 横段：从空档进目标
    else:
        column = a[0]
        for index, (x, y) in enumerate(waypoints):
            lane = lanes[min(index, len(lanes) - 1)] if lanes else (a[1] + b[1]) / 2
            pts.append([column, lane])         # 竖段：走到这一站前面的空档
            pts.append([x, lane])              # 横段：在空档里换到它的列
            pts.append([x, y])                 # 竖段：沿它保留的列穿过那一层
            column = x
        lane = lanes[-1] if lanes else (a[1] + b[1]) / 2
        pts.append([column, lane])             # 竖段：回到空档
        pts.append([b[0], lane])               # 横段：在空档里换到目标的列
        pts.append(list(b))                    # 竖段：从空档进目标
    # **去掉连续重复点**：拐点正好落在空档上时会出现零长度的段（实测 order→db 就有
    # `(1304,296) → (1304,296)`）。它不只是难看 —— 排序键的第一项"毛刺数"会把这种
    # 段算进去，于是一条**来回 0** 的候选被一条来回 1 的压住，修好的路永远选不上。
    # `wrap_route` 早就因为同一件事手工去过重复点，这里也得做。
    deduped = [pts[0]]
    for point in pts[1:]:
        if point != deduped[-1]:
            deduped.append(point)
    return _simplify_path(deduped)



def _drop_collinear(path: list[list[float]]) -> list[list[float]]:
    """去掉重复点与共线的中间点。

    折点数是 `len(pts) - 2` —— 共线的中间点会**白白算一个折点**，
    而排序键里有折点数。这些点在图上完全看不出来，却会影响选中哪条候选。
    """
    out = [list(path[0])]
    for point in path[1:]:
        if abs(point[0] - out[-1][0]) < 1e-6 and abs(point[1] - out[-1][1]) < 1e-6:
            continue
        while len(out) >= 2 and (
                (abs(out[-1][0] - out[-2][0]) < 1e-6 and abs(point[0] - out[-1][0]) < 1e-6)
                or (abs(out[-1][1] - out[-2][1]) < 1e-6
                    and abs(point[1] - out[-1][1]) < 1e-6)):
            out.pop()
        out.append(list(point))
    return out


def _sidestep_candidates(a: list[float], b: list[float], placed: dict,
                         exclude: set[str], sides: tuple[int, ...] = (0, -1, 1),
                         max_moves: int = 4) -> list[list[list[float]]]:
    """**逐个障碍让开**的候选路径：遇到一个就让一点，而不是绕整体包围盒。

    为什么必须有这个原语（一次真实的诊断）：一份 25 节点的竖版流程里，
    `registry → validate` 被折了 **10 次**（在 x≈1330 与 x≈2200 之间来回横跳三次）。
    把那一刻的候选表打出来才看清：**它不是被排序选坏的，是根本没得选** ——

    | 候选 | 档 | 折点 | 穿节点 |
    | --- | --- | --- | --- |
    | 正交变体 0 | 1 | 10 | 0 | ← 只有它没穿节点，于是中选
    | 正交变体 1 | 1 | **2** | 2 | ← 直的那条被两个节点挡住
    | 车道 0 | 3 | 2 | 4 |
    | 车道 1 | 3 | **2** | **1** | ← 只差一个节点

    `_lane_candidates` 只给“障碍**整体**包围盒外侧”两个位置（left / right），
    而这条边的障碍**分散在不同层**：整体包围盒跨了两千多像素高，贴着它走反而
    撞上另一层里别的节点。人画这种线的方式是“遇到一个就让一点”——
    用户的原话是「为什么这里的高度不能大一些呢，非要拐个弯」。

    所以：沿**两点之间较长的那一根轴**（不写死看 direction）向前走，碰到挡路的
    节点就从它左/右外缘擦过去，越过它的远边再继续。变体数 = `sides`
    （默认贪心选最近的一侧，另加“一律左 / 一律右”两种备选）。

    ⚠️ **横移段与随后的直行段都要查一遍**——第一版只查了“剩下的那条直线”，
    于是让开第一个障碍之后沿车道直下，而那条车道上正好还站着两个节点；
    表现是候选表里它自己带着 2 处穿节点，永远进不了 viable。

    **它只负责提名，选不选由 `_path_rank` 决定** —— 和这里所有其它候选一样：
    任何一种候选都不该自己宣布自己更好。
    """
    vertical = abs(b[1] - a[1]) >= abs(b[0] - a[0])
    main, cross = (1, 0) if vertical else (0, 1)
    main_attr, main_size = ("y", "height") if vertical else ("x", "width")
    cross_attr, cross_size = ("x", "width") if vertical else ("y", "height")
    sign = 1.0 if b[main] >= a[main] else -1.0
    others = list(_visible_nodes(placed, exclude))

    def blocked(p1: list[float], p2: list[float]) -> list[tuple[str, Any]]:
        return [item for item in others
                if _segment_hits_box(p1, p2, item[1], NODE_CLEARANCE)]

    def point(cross_value: float, main_value: float) -> list[float]:
        return [cross_value, main_value] if vertical else [main_value, cross_value]

    out: list[list[list[float]]] = []
    seen: set[tuple] = set()          # 三种 prefer 常常让出同一条路，去重
    for prefer in sides:
        pts: list[list[float]] = [list(a)]
        cur = list(a)
        moved = False                 # 到底让过道没有 —— 看它是 len(pts) 会误判（尾部两段也算）
        for _ in range(max_moves):
            # **按整条路径查**（含最后回到 b 的那两段），不是只查"剩下的那条直线"。
            # 只查后者的话，让开中间那几个之后，尾部仍会撞上目标附近的节点 ——
            # 实测那条 9 折点的边就是这样：候选自己带着 1 处穿节点，永远进不了 viable。
            trial = pts + [point(b[cross], cur[main]), list(b)]
            hits = nodes_hit_by_polyline(trial, placed, exclude)
            if not hits:
                pts = trial[:-1]                 # 尾部两段由最后统一补，避免重复
                break
            # 路径上第一个被撞的节点 = 下一个要绕的目标
            nid = hits[0]
            box = next((p for pid, p in others if pid == nid), None)
            if box is None:
                break
            exit_main = ((getattr(box, main_attr) + getattr(box, main_size) + NODE_CLEARANCE)
                         if sign > 0 else (getattr(box, main_attr) - NODE_CLEARANCE))
            # 候选车道 = 这个障碍的两侧 + **走廊里每个可见节点的两侧**，按离当前最近排序。
            # 只看当前障碍的两侧（第一版）不够：实测让开它之后，车道正好停在**另一个**
            # 节点的框里 —— 左右都扫一眼、挑条空的走，跟人画这条线时是一回事。
            pool = {getattr(box, cross_attr) - NODE_CLEARANCE,
                    getattr(box, cross_attr) + getattr(box, cross_size) + NODE_CLEARANCE}
            for _other_id, other in others:
                pool.add(getattr(other, cross_attr) - NODE_CLEARANCE)
                pool.add(getattr(other, cross_attr) + getattr(other, cross_size)
                         + NODE_CLEARANCE)
            order = sorted(pool, key=lambda v: abs(v - cur[cross]))
            if prefer:
                narrowed = [v for v in order if (v < cur[cross]) == (prefer < 0)]
                order = narrowed or order
            chosen = None
            for widen_step in (0, 1, 2):
                for side in order:
                    # **往外**扩：比当前点更左的往左、更右的往右。写反过一次 ——
                    # 往障碍里钻，于是每一档都被自己挡掉，候选恒为空。
                    outward = -1.0 if side < cur[cross] else 1.0
                    lane = side + SIDESTEP_WIDEN * widen_step * outward
                    move = point(lane, cur[main])
                    run = point(lane, exit_main)
                    if not blocked(cur, move) and not blocked(move, run):
                        chosen = (move, run)
                        break
                if chosen:
                    break
            if chosen is None:
                break                             # 这个障碍让不开就不硬拗
            pts += [chosen[0], chosen[1]]
            cur = chosen[1]
            moved = True
        else:
            continue                              # 让满 max_moves 次仍不干净：丢掉这条
        if not moved:
            # 一个障碍都没让过：**不出候选**。直连那条由 `straighten` 的档 0/1 覆盖，
            # 这里再给一份只是"为了绕而绕"（而且三个 prefer 会产出三份一模一样的）。
            continue
        candidate = _drop_collinear(pts + [list(b)])
        # 去重键必须是**元组的元组**（列表不可哈布；按两位小数归一，免浮点抖动）
        key = tuple((round(point[0], 2), round(point[1], 2)) for point in candidate)
        if key not in seen and not nodes_hit_by_polyline(candidate, placed, exclude):
            seen.add(key)
            out.append(candidate)
    return [path for path in out if len(path) >= 2]


def _lane_candidates(a: list[float], b: list[float], placed: dict,
                     exclude: set[str]) -> list[list[list[float]]]:
    """绕过**一整列节点**的候选：让开、贴着走、再回来。

    单个中间点推不开一整列节点（实测：跨 7 层的边被 6 个节点排成一列挡住，
    偏移梯度扫到上限也过不去），绕盒子那四个候选也只管一个盒子。人画这种线的方式
    就是“先横着让开一条车道，直着走到位置，最后再横回来”。

    给两种画法，都贴在障碍整体包围盒的外侧（贴着障碍走，不是跑到画布边缘）：

    - **4 点**：横移段就走在 a/b 的高度上。最省，但那条横移线常常穿过别的节点
      （实测过：一列节点打横排开时它一定过不去）。
    - **6 点**：横移段挪到障碍上下两侧的走廊（包围盒外），中间那段沿车道直走。
      多一点折点，但连接段不会横穿障碍 —— 这是真绕得过去的那种。

    两种都交给调用方按档位比，不在这里替它选。
    """
    blockers = [p for nid, p in _visible_nodes(placed, exclude)
                if _segment_hits_box(a, b, p, NODE_CLEARANCE)]
    if not blockers:
        return []
    left = min(p.x for p in blockers) - NODE_CLEARANCE
    right = max(p.x + p.width for p in blockers) + NODE_CLEARANCE
    top = min(p.y for p in blockers) - NODE_CLEARANCE
    bottom = max(p.y + p.height for p in blockers) + NODE_CLEARANCE
    out: list[list[list[float]]] = []
    if abs(b[1] - a[1]) >= abs(b[0] - a[0]):        # 竖向为主：左右让车道
        for lane in (left, right):
            out.append([list(a), [lane, a[1]], [lane, b[1]], list(b)])
        for lane in (left, right):
            out.append([list(a), [a[0], top], [lane, top],
                        [lane, bottom], [b[0], bottom], list(b)])
    else:                                            # 横向为主：上下让车道
        for lane in (top, bottom):
            out.append([list(a), [a[0], lane], [b[0], lane], list(b)])
        for lane in (top, bottom):
            out.append([list(a), [left, a[1]], [left, lane],
                        [right, lane], [right, b[1]], list(b)])
    return out


def _straighten_viable(pts: list, placed: dict, exclude: set[str],
                       orthogonals: list | None = None,
                       endpoints: tuple[str, str] = ("", ""),
                       direction: str | None = None) -> list[tuple[int, list[list[float]]]]:
    """收集一条边全部通过无撞节点、无穿自己校验的候选路径（供 `straighten` 与相交感知重选共用）。"""
    if len(pts) < 2:
        return [(0, [[round(x, 2), round(y, 2)] for x, y in pts])]
    straight = [list(pts[0]), list(pts[-1])]
    pushed = avoid_nodes(straight, placed, exclude)
    candidates: list[tuple[int, list]] = []
    # 档 0：**轴向**直线（同一行的两点）—— 既直又正交，最好
    if abs(straight[0][1] - straight[1][1]) < 0.5 or abs(straight[0][0] - straight[1][0]) < 0.5:
        candidates.append((0, straight))
    # 档 1：正交路径（只走横竖段，拐点落在虚节点预留的行/列上）
    for orthogonal in (orthogonals or []):
        candidates.append((1, orthogonal))
    # 档 2：小动作推开 / 贴着障碍走车道 / 逐个障碍让开
    candidates.append((2 if _max_deviation(pushed) <= SMALL_DODGE else 4, pushed))
    candidates += [(3, lane) for lane in _lane_candidates(straight[0], straight[1],
                                                          placed, exclude)]
    candidates += [(2, path) for path in _sidestep_candidates(
        straight[0], straight[1], placed, exclude)]
    # 跨多层边追加「绕开中间所有层整体左右/上下外缘」的干净旁路候选，避免被迫从中间阶段腹地穿行
    s_box = placed.get(endpoints[0])
    d_box = placed.get(endpoints[1])
    if s_box is not None and d_box is not None and abs(d_box.rank - s_box.rank) >= 2:
        r_lo, r_hi = min(s_box.rank, d_box.rank), max(s_box.rank, d_box.rank)
        between = [p for nid, p in _visible_nodes(placed, exclude)
                   if r_lo < p.rank < r_hi]
        if between:
            a, b = straight[0], straight[1]
            # 取整条跨度外侧 28px 的左右（TB）或上下（LR）纯旁路通道
            if direction == "TB" or (direction is None and abs(b[1] - a[1]) >= abs(b[0] - a[0])):
                outer_l = min(p.x for p in between) - NODE_CLEARANCE - 16.0
                outer_r = max(p.x + p.width for p in between) + NODE_CLEARANCE + 16.0
                y_out = a[1] + (EDGE_MIN + 4.0 if b[1] >= a[1] else -(EDGE_MIN + 4.0))
                y_in = b[1] - (EDGE_MIN + 4.0 if b[1] >= a[1] else -(EDGE_MIN + 4.0))
                for side_x in (outer_l, outer_r):
                    candidates.append((3, [list(a), [a[0], y_out], [side_x, y_out],
                                           [side_x, y_in], [b[0], y_in], list(b)]))
            else:
                outer_t = min(p.y for p in between) - NODE_CLEARANCE - 16.0
                outer_b = max(p.y + p.height for p in between) + NODE_CLEARANCE + 16.0
                x_out = a[0] + (EDGE_MIN + 4.0 if b[0] >= a[0] else -(EDGE_MIN + 4.0))
                x_in = b[0] - (EDGE_MIN + 4.0 if b[0] >= a[0] else -(EDGE_MIN + 4.0))
                for side_y in (outer_t, outer_b):
                    candidates.append((3, [list(a), [x_out, a[1]], [x_out, side_y],
                                           [x_in, side_y], [x_in, b[1]], list(b)]))
    # 档 4：斜的直线弦，档 5：原来的虚节点车道 —— 只在正交都不可行时才用
    candidates.append((4, straight))
    candidates.append((5, pts))

    viable: list[tuple[int, list[list[float]]]] = []
    seen: set[tuple] = set()
    for tier, path in candidates:
        if nodes_hit_by_polyline(path, placed, exclude):
            continue
        simple = _simplify_path(path)
        candidate = simple if not nodes_hit_by_polyline(simple, placed, exclude) else path
        if _crosses_own_nodes(candidate, placed, *endpoints):
            continue
        final = _with_port_stubs(candidate, placed, *endpoints)
        if nodes_hit_by_polyline(final, placed, exclude):
            continue
        if _crosses_own_nodes(final, placed, *endpoints):
            continue
        rounded = [[round(x, 2), round(y, 2)] for x, y in final]
        key = tuple((p[0], p[1]) for p in rounded)
        if key not in seen:
            seen.add(key)
            viable.append((tier, rounded))
    viable.sort(key=lambda item: _path_rank(item[1], item[0]))
    return viable


def straighten(pts: list, placed: dict, exclude: set[str],
               orthogonals: list | None = None,
               endpoints: tuple[str, str] = ("", "")) -> list[list[float]]:
    """把一条边**能直就直、要弯就最小弯**。"""
    if len(pts) < 2:
        return [[round(x, 2), round(y, 2)] for x, y in pts]
    viable = _straighten_viable(pts, placed, exclude, orthogonals=orthogonals, endpoints=endpoints)
    if not viable:
        return [[round(x, 2), round(y, 2)] for x, y in pts]
    return viable[0][1]


def avoid_nodes(pts: list, placed: dict, exclude: set[str]) -> list[list[float]]:
    """把挡路的线段推开 —— 连线不该穿过别的节点（P2 / P10）。

    做法跟标签定位同一套思路：**不靠一个魔法偏移量，而是试探一个偏移阶梯，
    取第一个真的把障碍绕开的**。区别是这里改的是线本身。

    为什么必须由脚本做：这是纯几何判断（线段与矩形是否相交），而模型看不到坐标 ——
    让它“注意别穿过节点”只能靠猜，正是这个 skill 一开始要避免的事。

    推不出去（试完阶梯还是撞）就**原样返回**，不硬拗：病态图里无限推比不推更糟。
    剩下的那几处由 `check_layout` 报出来，报告给内容级的建议（拆节点 / 换方向）。

    只在**段中点**插一个拐点。这不是通用寻路（不会绕三个节点），但对
    “一条边恰好压过中间某个节点”这种实际形态够用 —— 也正因为够用，
    它不需要引入一个真正的路由引擎。
    """
    pts = [list(p) for p in pts]
    for _round in range(DETOUR_ROUNDS):
        blocked = _blocking_nodes(pts, placed, exclude)
        if not blocked:
            break
        seg_index, blocked_node = blocked[0]
        moved = _try_detour(pts, seg_index, blocked_node, placed, exclude)
        if moved is None:
            break
        pts = moved
    return [[round(x, 2), round(y, 2)] for x, y in pts]


# ── 主入口 ──────────────────────────────────────────────────
def wrap_route(a: Placed, b: Placed, band: float, lane: float,
               direction: str, end_offset: float = 0.0,
               start_offset: float = 0.0) -> list[list[float]]:
    """跨段连线的走法：出源节点 → **先沿主轴绕到本层外缘之外** → 沿交叉轴进空档 →
    沿主轴走到目标那一层 → 进目标（支持源/目标多边错开出入口偏移）。
    """
    if direction == "TB":
        sx = min(max(a.x + a.width / 2.0 + start_offset, a.x + PORT_SNAP_MARGIN),
                 a.x + a.width - PORT_SNAP_MARGIN) if a.width > 2 * PORT_SNAP_MARGIN else (a.x + a.width / 2.0)
        start = ([round(sx, 2), a.y] if lane < a.y
                 else [round(sx, 2), a.y + a.height])
        ey = min(max(b.y + b.height / 2.0 + end_offset, b.y + PORT_SNAP_MARGIN),
                 b.y + b.height - PORT_SNAP_MARGIN) if b.height > 2 * PORT_SNAP_MARGIN else (b.y + b.height / 2.0)
        end = ([b.x, round(ey, 2)] if band < b.x + b.width / 2.0
               else [b.x + b.width, round(ey, 2)])
        pts = [start, [start[0], lane], [band, lane], [band, end[1]], end]
    else:
        sy = min(max(a.y + a.height / 2.0 + start_offset, a.y + PORT_SNAP_MARGIN),
                 a.y + a.height - PORT_SNAP_MARGIN) if a.height > 2 * PORT_SNAP_MARGIN else (a.y + a.height / 2.0)
        start = ([a.x, round(sy, 2)] if lane < a.x
                 else [a.x + a.width, round(sy, 2)])
        ex = min(max(b.x + b.width / 2.0 + end_offset, b.x + PORT_SNAP_MARGIN),
                 b.x + b.width - PORT_SNAP_MARGIN) if b.width > 2 * PORT_SNAP_MARGIN else (b.x + b.width / 2.0)
        end = ([round(ex, 2), b.y] if band < b.y + b.height / 2.0
               else [round(ex, 2), b.y + b.height])
        pts = [start, [lane, start[1]], [lane, band], [end[0], band], end]
    # 各段宽度相同时，中间两个拐点会落在同一个位置 —— 那一段长度是 0，
    # 会被"最短连线"校验判成 0px。去掉重复点（保留首尾）。
    out = [pts[0]]
    for point in pts[1:]:
        if point != out[-1]:
            out.append(point)
    return out



WAY_MAX_EDGES = 1         # 最多服务几条边（只处理折点超标的，且只动一条）
WAY_MAX_MOVES = 3         # 每条边最多试挪开几个挡弦节点
WAY_BEND_MIN = 4          # 折点超过这个数才值得动布局（与 check_layout.BEND_MAX 同值：
                          # 那边是"报不报"的门槛，这边是"值不值得挪节点"的门槛）
NODE_GAP_STEP = 70.0      # 一次挪开的身位（默认 nodeSeparation 的量级）


def _open_channels(placed: dict[str, Placed], node_ids: list[str],
                   dummy_ids: list[str], direction: str,
                   finish, groups_of: dict[str, str] | None = None
                   ) -> tuple[dict[str, Placed], list[dict]]:
    """让路：把挡在**直线弦**上的节点在层内挪开一个身位，好让那条边能直着走。

    ## 为什么必须动布局，而不是继续加强路由

    实测一条跨 5 层的边折了 9 次。实测它**一个节点都没穿** ——
    路由的产物是干净的，问题是"没得选"：直线弦上堵着同层的若干节点，任何"折点少"的走法都要压到某个节点上。
    用户最初的直觉就是对的：「为什么这里的高度不能大一些呢，非要拐个弯」。
    把其中挡弦的那个节点在层内挪开一个身位：那条边 **9 折 → 2 折**、整图 45 → 35 折。

    ## 判据必须接在**最终管线**（`finish`）上

    最终折点还要过"选版 → 跨栏绕行 → 车道错开"三步，拿中间状态做判据会收下
    "中间量变好、最终却变差"的挪动（实测：2 折边 198→185、多冒出一条 6 折边）。

    ## 每一步都要真的变好

    折点总数**严格下降**、穿节点**一处不许多**（硬条件，不参与比较 ——
    写成字典序会导致"折点少一个、多穿一个节点"被收下，三个既有用例当场抓到过）。
    挪完还必须与同层其他节点保持 `NODE_CLEARANCE`（与 `check_layout.GAP_MIN` 同值），
    否则修好折点、撞出阻塞项，整体是倒退。有界、确定性，挪不动就原样返回。

    ## 步长取的是**层内那根轴上的尺寸** —— 别写反

    层内轴：`TB` 图是 x（层是横排），`LR` 图是 y（层是竖列）。
    所以 `TB` 挪 x、步长该用 `width`；`LR` 挪 y、步长该用 `height`。
    我第一版两处都取反了：LR 图用了 `width`（304 而非 109）→ 挪得太远、
    直接压到同层邻居上、被间隙检查拒掉 → **一个候选都没通过、整条通路悄无声息地失效**。
    """
    def crowded(table: dict[str, Placed], nid: str) -> bool:
        # **虚节点不是障碍**（踩过的坑）：折点用的辅助点尺寸为 0、图上不可见，
        # 校验器（`check_layout`）也不把它们算进间隙 —— 我第一版却当邻居，
        # 于是那个合法挪动被一个虚节点（净空 10.5 < 12）拦下，
        # 整条通路一个候选都过不了、悄无声息。判据要和校验器**看同一批东西**。
        moved = table[nid]
        for other_id, other in table.items():
            if other_id == nid or other_id in dummy_ids or other.rank != moved.rank:
                continue
            if not (moved.x + moved.width + NODE_CLEARANCE <= other.x
                    or other.x + other.width + NODE_CLEARANCE <= moved.x
                    or moved.y + moved.height + NODE_CLEARANCE <= other.y
                    or other.y + other.height + NODE_CLEARANCE <= moved.y):
                return True
        return False

    # **先用 `finish` 拿到成品**，再据它真正站的几何找挡弦者 ——
    # 不能拿路由之前的 `placed` 算：`route_edges(align=True)` 会把主轴拉直、挪动节点，
    # 画箭头时的几何与那之前不是一套。第一版就是这么错的：照旧几何去挪一个节点，
    # 而真正挡弦的那个根本没进候选表，通路于是悄无声息地空转。
    # **两手各拿一张表**（踩过的坑）：
    # - 找挡弦者要用 `finish` 之后的几何（`route_edges(align=True)` 会拉直主轴、
    #   挪动节点，画箭头时的几何和那之前不是一套；照旧几何找，真正挡道的那一个
    #   根本不进候选表 → 通路空转）。
    # - 但**挪动必须落在对齐之前的那张表上**：`finish` 里的对齐会把挪过去的节点
    #   拉回主轴，在后对齐的表上挪等于白挪（实测折点数一个不变）。
    best_pre = dict(placed)
    best_table, base_routed = finish(best_pre)
    base_bends = sum(max(0, len(e["points"]) - 2) for e in base_routed)
    base_hits = sum(len(nodes_hit_by_polyline(e["points"], best_table, {e["from"], e["to"]}))
                    for e in base_routed)
    work = [e for e in base_routed
            if max(0, len(e["points"]) - 2) > WAY_BEND_MIN
            and e["from"] in best_table and e["to"] in best_table]
    if not work:
        return best_table, base_routed     # 没有超标边：一次多余的路由都不做

    best_bends, best_hits = base_bends, base_hits
    axis = "x" if direction == "TB" else "y"
    work.sort(key=lambda e: (-max(0, len(e["points"]) - 2), e["from"], e["to"]))
    for edge in work[:WAY_MAX_EDGES]:
        a, b = best_table[edge["from"]], best_table[edge["to"]]
        tail = [a.x + a.width / 2, a.y + a.height / 2]
        head = [b.x + b.width / 2, b.y + b.height / 2]
        blockers = [nid for nid in node_ids
                    if nid not in (edge["from"], edge["to"]) and nid in best_table
                    and nid not in dummy_ids          # 虚节点挪了也没意义
                    and _segment_hits_box(tail, head, best_table[nid], NODE_CLEARANCE)]
        for nid in blockers[:WAY_MAX_MOVES]:
            box = best_pre[nid]
            step = (box.width if axis == "x" else box.height) + NODE_GAP_STEP
            for sign in (-1, 1):
                cand_pre = dict(best_pre)
                cand_pre[nid] = dataclasses.replace(box, **{axis: getattr(box, axis) + sign * step})
                if crowded(cand_pre, nid):
                    continue
                if groups_of and not _group_envelopes_clean(cand_pre, groups_of):
                    continue
                cand_table, cand_routed = finish(cand_pre)
                bends = sum(max(0, len(e["points"]) - 2) for e in cand_routed)
                hits = sum(len(nodes_hit_by_polyline(e["points"], cand_table, {e["from"], e["to"]}))
                           for e in cand_routed)
                # 穿节点是**硬条件**，不参与比较（写成字典序会收下"折点少一个、
                # 多穿一个节点"的挪动）；折点总数必须**严格下降**。
                if hits <= best_hits and bends < best_bends:
                    best_pre, best_table = cand_pre, cand_table
                    best_bends, best_hits = bends, hits
                    break
    # 收下过挪动就按最终那张表重算一次，保证**坐标与路径是同一套**。
    final_table, final_routed = finish(best_pre)
    return final_table, final_routed


def _reserve_stage_corridors(spec: dict, placed: dict[str, Placed],
                             boxes: dict[str, Box], direction: str,
                             segments: dict[int, int], presentation=None) -> dict[str, Placed]:
    """在每个折栏/折行内部，为相邻阶段分组之间预留足够的可视边框净空（支持 TB 与 LR、全部 preset）。

    为什么不能只在 `preset != "fit"` 且未折段的 TB 里做：
    默认模式下两个紧邻阶段仅隔着 `rankSeparation`（120px），扣掉上下各 28px 内边距和 36~56px 标题带后，
    框体净空可能跌到 8px 甚至直接重叠；而在 LR 或多阶段折栏图里也同样需要按栏独立展开阶段间隙。
    """
    if len(spec.get("groups") or []) < 2:
        return placed
    ctx = P.resolve(presentation)
    table = dict(placed)
    # 按折段分桶，每段内部只推本段后续层，绝不影响相邻栏的顶部对齐
    by_seg: dict[int, set[int]] = {}
    for nid, p in table.items():
        if not nid.startswith(DUMMY_PREFIX):
            by_seg.setdefault(segments.get(p.rank, 0), set()).add(p.rank)

    if ctx.preset != "fit":
        rr = load_sibling("readable_routing")
        base_gap = rr.region_clearance(ctx)
        lane_step = rr.LINE_CLEARANCE
    else:
        # 与 readable_routing 的 80px 区域安全净空及 24px 平行线距对齐，默认模式也保证呼吸感
        base_gap = 80.0
        lane_step = 24.0

    for seg, seg_ranks in sorted(by_seg.items()):
        sorted_ranks = sorted(seg_ranks)
        if len(sorted_ranks) < 2:
            continue
        for boundary in sorted_ranks[1:]:
            regions = region_boxes(spec, table, boxes, presentation=ctx)
            seg_regions = []
            ranges: dict[str, tuple[int, int]] = {}
            for r in regions:
                m_ranks = [table[n].rank for n in r["members"] if n in table]
                if m_ranks and all(segments.get(rk, 0) == seg for rk in m_ranks):
                    seg_regions.append(r)
                    ranges[r["id"]] = (min(m_ranks), max(m_ranks))
            if len(seg_regions) < 2:
                continue
            lanes = 0
            for edge in spec.get("edges", []):
                a, b = table.get(edge["from"]), table.get(edge["to"])
                if a is None or b is None:
                    continue
                if segments.get(a.rank, 0) != seg or segments.get(b.rank, 0) != seg:
                    continue
                if min(a.rank, b.rank) < boundary <= max(a.rank, b.rank):
                    cross_diff = (abs((a.x + a.width / 2) - (b.x + b.width / 2))
                                  if direction == "TB"
                                  else abs((a.y + a.height / 2) - (b.y + b.height / 2)))
                    if cross_diff > lane_step:
                        lanes += 1
            target = base_gap + min(max(lanes - 1, 0), 3) * lane_step
            shift = 0.0
            for upper in seg_regions:
                if ranges[upper["id"]][1] >= boundary:
                    continue
                for lower in seg_regions:
                    if ranges[lower["id"]][0] != boundary:
                        continue
                    if direction == "TB":
                        if min(upper["x"] + upper["width"], lower["x"] + lower["width"]) <= max(upper["x"], lower["x"]):
                            continue
                        gap = lower["y"] - (upper["y"] + upper["height"])
                    else:
                        if min(upper["y"] + upper["height"], lower["y"] + lower["height"]) <= max(upper["y"], lower["y"]):
                            continue
                        gap = lower["x"] - (upper["x"] + upper["width"])
                    shift = max(shift, target - gap)
            if shift > 0.1:
                if direction == "TB":
                    table = {
                        n: (replace(p, y=round(p.y + shift, 2))
                            if segments.get(p.rank, 0) == seg and p.rank >= boundary else p)
                        for n, p in table.items()
                    }
                else:
                    table = {
                        n: (replace(p, x=round(p.x + shift, 2))
                            if segments.get(p.rank, 0) == seg and p.rank >= boundary else p)
                        for n, p in table.items()
                    }
    return table


# ── 时序图专用时间线布局（参与者横向展开 + 生命线竖直向下 + 消息按时间序逐行排列）──
SEQ_HEADER_GAP = 54.0     # 参与者顶框底边到第一条消息箭头的距离
SEQ_ROW_GAP = 64.0        # 相邻两条消息的行距（留足消息标签放在箭头上方）
SEQ_SELF_LOOP_W = 58.0    # 自调用回路向右伸出的宽度（≥ EDGE_MIN）
SEQ_SELF_LOOP_H = 34.0    # 自调用回路的竖直高度（≥ EDGE_MIN）
SEQ_TAIL_GAP = 48.0       # 最后一条消息下方预留的生命线尾段长度


def sequence_lifeline_bottom(placed: dict[str, Placed], edges: list[dict]) -> float:
    """计算时序图所有生命线的统一底端 y 坐标（单一真相源，供各后端共用）。"""
    actor_bottom = max((p.y + p.height for p in placed.values()), default=0.0)
    msg_bottom = max(
        (pt[1] for e in edges for pt in (e.get("points") or [])),
        default=actor_bottom + SEQ_HEADER_GAP,
    )
    return round(max(actor_bottom + SEQ_HEADER_GAP + SEQ_TAIL_GAP, msg_bottom + SEQ_TAIL_GAP), 2)


def sequence_layout(node_ids: list[str], boxes: dict[str, Any],
                    edges: list[dict], params: dict[str, float] | None = None
                    ) -> tuple[dict[str, Placed], dict[str, int],
                               dict[int, list[str]], list[dict]]:
    """原生时序图时间线布局。

    1. 所有参与者（`nodes`）按声明顺序横向排布在顶部，相邻间距同时满足 `nodeSeparation`
       与对应消息标签宽度，保证标签不挤压、不撞相邻生命线；
    2. 每条消息（`edges`）按时间顺序独占一行水平箭头（自调用 `from == to` 画右侧 3 段正交回路），
       天然零交叉、零穿框、零斜段。
    """
    live = [n for n in node_ids if n in boxes]
    if not live:
        return {}, {}, {}, []

    p = dict(DEFAULT_PARAMS)
    p.update(params or {})
    base_gap = max(float(p.get("nodeSeparation", 120.0)), 80.0)
    idx_of = {nid: i for i, nid in enumerate(live)}

    # 相邻参与者中心距：先满足盒子宽 + base_gap，再根据跨这两列的实际消息标签宽度扩充
    center_gaps = [
        boxes[live[i - 1]].width / 2.0 + base_gap + boxes[live[i]].width / 2.0
        for i in range(1, len(live))
    ]
    for e in edges:
        u, v = e.get("from"), e.get("to")
        if u not in idx_of or v not in idx_of:
            continue
        lbl = str(e.get("label") or "")
        lbl_w = _tm.weighted_units(lbl) * _tm.FONT_DETAIL if lbl else 0.0
        iu, iv = idx_of[u], idx_of[v]
        if iu == iv:
            if iu + 1 < len(live):
                need = max(boxes[live[iu]].width / 2.0, SEQ_SELF_LOOP_W + lbl_w + 36.0) + boxes[live[iu + 1]].width / 2.0 + 36.0
                if need > center_gaps[iu]:
                    center_gaps[iu] = need
            continue
        lo, hi = (iu, iv) if iu < iv else (iv, iu)
        span_now = sum(center_gaps[lo:hi])
        need = lbl_w + 64.0
        if need > span_now:
            extra = (need - span_now) / (hi - lo)
            for k in range(lo, hi):
                center_gaps[k] += extra

    max_h = max(boxes[n].height for n in live)
    centers: dict[str, float] = {}
    placed: dict[str, Placed] = {}
    cx = boxes[live[0]].width / 2.0
    for i, nid in enumerate(live):
        if i > 0:
            cx += center_gaps[i - 1]
        b = boxes[nid]
        centers[nid] = cx
        y = (max_h - b.height) / 2.0
        placed[nid] = Placed(
            id=nid, x=round(cx - b.width / 2.0, 2), y=round(y, 2),
            width=b.width, height=b.height, rank=0,
        )

    routed: list[dict] = []
    cur_y = max_h + SEQ_HEADER_GAP
    for index, e in enumerate(edges):
        a, b = e.get("from"), e.get("to")
        if a not in centers or b not in centers:
            continue
        if a == b:
            x = round(centers[a], 2)
            y0 = round(cur_y, 2)
            y1 = round(cur_y + SEQ_SELF_LOOP_H, 2)
            x_out = round(x + SEQ_SELF_LOOP_W, 2)
            pts = [[x, y0], [x_out, y0], [x_out, y1], [x, y1]]
            cur_y += SEQ_SELF_LOOP_H + SEQ_ROW_GAP
        else:
            y0 = round(cur_y, 2)
            pts = [[round(centers[a], 2), y0], [round(centers[b], 2), y0]]
            cur_y += SEQ_ROW_GAP
        rec = {
            "from": a, "to": b, "points": pts, "reversed": False,
            "origin": index, "label": e.get("label"), "kind": e.get("kind"),
        }
        if e.get("id") is not None:
            rec["id"] = e["id"]
        routed.append(rec)

    ranks = {nid: 0 for nid in live}
    order = {0: list(live)}
    return placed, ranks, order, routed


def layout(spec: dict, boxes: dict[str, Box],
           params: dict[str, float] | None = None, *, presentation=None) -> LayoutResult:
    p = dict(DEFAULT_PARAMS)
    p.update(params or {})
    # spec 是外部 JSON，字段可能缺、可能是 null；先收成 str 再当 dict 的键。
    declared = spec.get("direction")
    spec_type = spec.get("type")
    direction = (str(declared) if declared
                 else DIRECTION_FOR_TYPE.get(str(spec_type or ""), "LR"))

    nodes = spec.get("nodes", [])
    node_ids = [n["id"] for n in nodes]
    edges = [{**({"id": e["id"]} if e.get("id") is not None else {}),
              "from": e["from"], "to": e["to"], "label": e.get("label"),
              "kind": e.get("kind")} for e in (spec.get("edges") or [])]
    pins = {n["id"]: n["pin"] for n in nodes if n.get("pin")}
    explicit = {n["id"]: n["rank"] for n in nodes if n.get("rank") is not None}
    groups_of = {node["id"]: node["group"] for node in nodes
                 if isinstance(node, dict) and node.get("group")}

    # 时序图走专用时间线布局（顶部参与者 + 竖直生命线 + 按时间序逐行排列水平消息）
    if str(spec_type or "") == "sequence" and len(node_ids) >= 1:
        placed, seq_ranks, seq_order, routed = sequence_layout(node_ids, boxes, edges, p)
        if placed:
            return LayoutResult(
                direction="SEQUENCE", params=p, ranks=seq_ranks, order=seq_order,
                placed=placed, edges=routed,
                crossings=0, crossing_origins=[],
                dummy_count=0, reversed_edges=[], pin_conflicts=[])

    # ── 策略分发：思维导图走**径向**（中心辐射），其余走分层 ──
    # 放在这里、在任何分层计算之前：径向不需要 rank / dummy / 层内排序那一整套，
    # 但**共用**边路径的绕行与所有几何校验（它们只看坐标，与布局方式无关）。
    if str(spec_type or "") == "mindmap" and len(node_ids) >= 2:
        placed, depth, order, routed = radial_layout(node_ids, boxes, edges)
        if placed:
            crossings = geometric_crossing_pairs(routed)
            return LayoutResult(
                direction="RADIAL", params=p, ranks=depth, order=order,
                placed=placed, edges=routed,
                crossings=len(crossings), crossing_origins=crossings,
                dummy_count=0, reversed_edges=[], pin_conflicts=[])

    # 网状图走**力导向**（没有天然层级，分层会把它拉成一条长条）
    if str(spec_type or "") == "network" and len(node_ids) >= 2:
        placed, depth, order, routed = force_layout(node_ids, boxes, edges, p)
        if placed:
            crossings = geometric_crossing_pairs(routed)
            return LayoutResult(
                direction="FORCE", params=p, ranks=depth, order=order,
                placed=placed, edges=routed,
                crossings=len(crossings), crossing_origins=crossings,
                dummy_count=0, reversed_edges=[], pin_conflicts=[])

    dag, reversed_edges = break_cycles(node_ids, edges)
    ranks = assign_ranks(node_ids, dag, explicit, groups_of=groups_of)
    ranks, pin_conflicts = apply_axis_pins(ranks, pins, direction, dag)
    ranks, segments, origins, dummy_ids = insert_dummies(ranks, dag)

    order, _ = order_layers(ranks, segments, node_ids + dummy_ids,
                            p["barycenterRounds"], groups_of=groups_of)
    order = apply_cross_axis_pins(order, ranks, pins, direction)
    # pin 会改动层内顺序，所以交叉数必须**在 pin 之后**重算 ——
    # 报一个 pin 之前的数，等于报告里的指标和实际的图对不上。
    pairs = crossing_pairs(order, segments)
    crossings = len(pairs)

    all_boxes = dict(boxes)
    for n in dummy_ids:
        all_boxes.setdefault(n, Box(0.0, 0.0))

    coords = assign_coordinates(order, all_boxes, direction,
                                p["nodeSeparation"], p["rankSeparation"],
                                groups_of=groups_of, edges=dag)
    placed = coords.placed
    if groups_of and len(spec.get("groups") or []) >= 2:
        placed = _reserve_stage_corridors(
            spec, placed, boxes, direction, coords.segments, presentation=presentation)
    raw_style = spec.get("style") if isinstance(spec, dict) else None
    edge_style = (raw_style.get("edges") if isinstance(raw_style, dict) else None) or "rounded"
    if edge_style not in ("rounded", "curved", "sharp", "straight"):
        edge_style = "rounded"
    pinned_ids = set(pins)

    # 主轴拉直是一把双刃剑：它让主流程直着走，但也可能把某条边推到别的节点上。
    # **多种都算，挑更干净的** —— 判据是「穿节点 → 穿自己 → 贴边滑 → 斜段 → 实际几何交叉 → 折点数」。
    def quality(routed_edges: list, table: dict) -> tuple:
        hit = sum(len(nodes_hit_by_polyline(e["points"], table, {e["from"], e["to"]}))
                  for e in routed_edges)
        own = sum(1 for e in routed_edges
                  if _crosses_own_nodes(e["points"], table, e["from"], e["to"]))
        slide = 0
        for e in routed_edges:
            pts = e["points"]
            if len(pts) < 2:
                continue
            for anchor, neighbour, nid in ((pts[0], pts[1], e["from"]),
                                           (pts[-1], pts[-2], e["to"])):
                box = table.get(nid)
                normal = _outward_normal(anchor, box) if box is not None else None
                if normal is None:
                    continue
                dx, dy = neighbour[0] - anchor[0], neighbour[1] - anchor[1]
                if (abs(dx) < 0.5) if normal[0] != 0 else (abs(dy) < 0.5):
                    slide += 1
        diagonal = total = 0.0
        for e in routed_edges:
            for a, b in zip(e["points"], e["points"][1:]):
                dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
                length = math.hypot(dx, dy)
                total += length
                if dx > 0.5 and dy > 0.5:
                    diagonal += length
        diag_ratio = (0.0 if edge_style in ("curved", "straight")
                      else (round(diagonal / total, 3) if total else 0.0))
        gcross = len(geometric_crossing_pairs(routed_edges))
        bends = sum(max(0, len(e["points"]) - 2) for e in routed_edges)
        return (hit, own, slide, diag_ratio, gcross, bends)

    # 识别主干核心路径节点（用于 Brandes-Köpf 优先拉直主线）
    primary_nodes = {n["id"] for n in nodes if n.get("emphasis") == "primary"}

    def _bands_for(table: dict[str, Placed]) -> tuple[float, ...]:
        if not coords.bands:
            return ()
        extent: dict[int, list[float]] = {}
        for nid, q in table.items():
            if nid.startswith(DUMMY_PREFIX):
                continue
            seg = coords.segments.get(q.rank, 0)
            in_grp = bool(groups_of and nid in groups_of)
            pad_lo = (REGION_PAD if direction == "TB" else (REGION_PAD + REGION_HEAD + 12.0)) if in_grp else 0.0
            pad_hi = REGION_PAD if in_grp else 0.0
            lo, hi = ((q.x - pad_lo, q.x + q.width + pad_hi) if direction == "TB"
                      else (q.y - pad_lo, q.y + q.height + pad_hi))
            slot = extent.setdefault(seg, [lo, hi])
            slot[0], slot[1] = min(slot[0], lo), max(slot[1], hi)
        out_b = []
        for k in range(1, max(coords.segments.values(), default=0) + 1):
            if (k - 1) in extent and k in extent:
                out_b.append(round((extent[k - 1][1] + extent[k][0]) / 2.0, 2))
        return tuple(out_b)

    shapes_of = {nid: getattr(b, "shape", None) for nid, b in boxes.items()
                 if getattr(b, "shape", None)}

    def _finalize_candidate(use_table: dict[str, Placed], routed: list[dict],
                            use_cands: list[list[list[list[float]]]]
                            ) -> tuple[dict[str, Placed], list[dict]]:
        """对单套候选坐标完成跨栏绕行、车道错开、相交重选与平行边分离，用于终态公平比选。"""
        local_bands = _bands_for(use_table)
        if local_bands:
            gaps_now = _rank_gaps(use_table, direction)
            seg_max_rank: dict[int, int] = {}
            for rk, sg in coords.segments.items():
                seg_max_rank[sg] = max(seg_max_rank.get(sg, rk), rk)
            cross_edges = []
            for e in routed:
                sa = coords.segments.get(use_table[e["from"]].rank) if e["from"] in use_table else None
                sb = coords.segments.get(use_table[e["to"]].rank) if e["to"] in use_table else None
                if sa is not None and sb is not None and sa != sb:
                    cross_edges.append((sa, sb, e))
            by_band: dict[int, list[tuple[int, int, dict]]] = {}
            by_target: dict[str, list[tuple[int, int, dict]]] = {}
            for item in cross_edges:
                sa, sb, e = item
                by_band.setdefault(min(sa, sb), []).append(item)
                by_target.setdefault(e["to"], []).append(item)

            def _wrap_sort_key(it: tuple[int, int, dict]) -> tuple[int, float, int]:
                src_box = use_table[it[2]["from"]]
                cross_pos = (src_box.x + src_box.width / 2.0) if direction == "TB" else (src_box.y + src_box.height / 2.0)
                return (src_box.rank, -cross_pos, it[2].get("origin", 0))

            end_offsets: dict[int, float] = {}
            for tid, items_t in by_target.items():
                if len(items_t) <= 1:
                    continue
                tb_box = use_table[tid]
                face_len = tb_box.height if direction == "TB" else tb_box.width
                avail = max(0.0, face_len - 2.0 * PORT_SNAP_MARGIN)
                ordered_t = sorted(items_t, key=_wrap_sort_key)
                for idx_t, (_sa, _sb, ed) in enumerate(ordered_t):
                    frac = (idx_t + 0.5) / len(ordered_t) - 0.5
                    end_offsets[id(ed)] = round(frac * min(avail, len(ordered_t) * 26.0), 2)

            for band_idx, items_b in by_band.items():
                band = local_bands[band_idx]
                ordered_b = sorted(items_b, key=_wrap_sort_key)
                count_b = len(ordered_b)
                rank_peer_seen: dict[int, int] = {}
                for idx_b, (sa, sb, e) in enumerate(ordered_b):
                    pa = use_table[e["from"]]
                    pb = use_table[e["to"]]
                    peers = [q for q in use_table.values()
                             if q.rank == pa.rank and not q.id.startswith(DUMMY_PREFIX)]
                    peer_idx = rank_peer_seen.get(pa.rank, 0)
                    rank_peer_seen[pa.rank] = peer_idx + 1
                    extra_clear = (REGION_PAD + 18.0) if (groups_of and e["from"] in groups_of) else 30.0
                    stagger = peer_idx * 22.0
                    if sa < sb and pa.rank < seg_max_rank.get(sa, pa.rank) and pa.rank in gaps_now:
                        lane = gaps_now[pa.rank]
                    elif direction == "TB":
                        far = max(q.y + q.height for q in peers) + extra_clear + stagger
                        near = min(q.y for q in peers) - extra_clear - stagger
                        lane = far if sa < sb else near
                    else:
                        far = max(q.x + q.width for q in peers) + extra_clear + stagger
                        near = min(q.x for q in peers) - extra_clear - stagger
                        lane = far if sa < sb else near
                    offset = round((idx_b - (count_b - 1) / 2.0) * WRAP_LANE_STEP, 2)
                    has_sibling_out = any(
                        oe is not e and oe["from"] == e["from"]
                        for oe in routed
                    )
                    s_off = 0.0
                    if has_sibling_out:
                        a_mid = (pa.x + pa.width / 2.0) if direction == "TB" else (pa.y + pa.height / 2.0)
                        face_span = pa.width if direction == "TB" else pa.height
                        s_off = round((0.25 if band >= a_mid else -0.25) * face_span, 2)
                    e["points"] = wrap_route(
                        pa, pb, round(band + offset, 2), round(lane, 2),
                        direction, end_offset=end_offsets.get(id(e), 0.0),
                        start_offset=s_off)

        if edge_style in ("curved", "straight"):
            _smooth_curved_edges(routed, use_table, direction, edge_style)
        else:
            _spread_lanes(routed, use_table, direction)
            _resolve_remaining_crossings(routed, use_cands, use_table, direction)
        _separate_parallel_edges(routed, use_table, direction, edge_style)
        return use_table, routed

    def finish(table: dict[str, Placed]) -> tuple[dict[str, Placed], list[dict]]:
        """从 `placed` 一路做到**成品**：在终态几何上对主轴拉直、重心均衡与 Brandes-Köpf 做公平择优。"""
        plain_table = dict(table)
        plain_cands: list[list[list[list[float]]]] = []
        plain_routed = route_edges(origins, segments, plain_table, direction,
                                   set(reversed_edges), align=False, groups_of=groups_of,
                                   candidate_out=plain_cands, shapes_of=shapes_of)
        aligned_table = dict(table)
        aligned_cands: list[list[list[list[float]]]] = []
        aligned_routed = route_edges(origins, segments, aligned_table, direction,
                                     set(reversed_edges), align=True, groups_of=groups_of,
                                     candidate_out=aligned_cands, shapes_of=shapes_of)
        raw_candidates = [
            (aligned_table, aligned_routed, aligned_cands),
            (plain_table, plain_routed, plain_cands),
        ]
        if not coords.bands:
            balanced_table = dict(aligned_table)
            if _balance_barycenters(balanced_table, origins, direction,
                                    pinned_ids, groups_of, p["nodeSeparation"]) > 0:
                balanced_cands: list[list[list[list[float]]]] = []
                balanced_routed = route_edges(origins, segments, balanced_table, direction,
                                              set(reversed_edges), align=False, groups_of=groups_of,
                                              candidate_out=balanced_cands, shapes_of=shapes_of)
                raw_candidates.insert(0, (balanced_table, balanced_routed, balanced_cands))
        # Brandes-Köpf 四向对齐候选（严格优于既有候选时胜出，平局保持稳定）
        bk_table = _brandes_kopf_align(
            table, order, segments, direction, p["nodeSeparation"],
            pinned_ids, groups_of=groups_of, rank_segments=coords.segments,
            core_nodes=primary_nodes or None)
        if bk_table is not None:
            bk_cands: list[list[list[list[float]]]] = []
            bk_routed = route_edges(origins, segments, bk_table, direction,
                                    set(reversed_edges), align=False, groups_of=groups_of,
                                    candidate_out=bk_cands, shapes_of=shapes_of)
            raw_candidates.append((bk_table, bk_routed, bk_cands))

        finalized = [_finalize_candidate(t, r, c) for t, r, c in raw_candidates]
        use_table, routed = min(
            finalized,
            key=lambda item: quality(item[1], item[0]),
        )
        return use_table, routed

    # 「让路」：折点超标的边多半不是路由选错，而是**直线弦上堵着节点** ——
    # 路由不是选错了，是没得选。必须在 `finish` 之前动 `placed`。
    # 多阶段折栏/折行时，若某栏的跨栏出口节点恰在背离通道的一侧而切穿本栏主链，
    # 尝试对该栏（不含交叉轴 pin 节点时）沿交叉轴整体镜像翻转，严格减少实际相交则采纳。
    if coords.bands:
        cross_pin_vals = ("left", "right") if direction == "TB" else ("top", "bottom")
        cross_pinned = {nid for nid, pv in pins.items() if pv in cross_pin_vals}
        base_table, base_routed = finish(placed)
        if geometric_crossing_pairs(base_routed):
            best_pre = dict(placed)
            best_q = quality(base_routed, base_table)
            max_seg = max(coords.segments.values(), default=0)
            for seg in range(max_seg):
                seg_nodes = [nid for nid, q in best_pre.items()
                             if coords.segments.get(q.rank, 0) == seg]
                if any(nid in cross_pinned for nid in seg_nodes):
                    continue
                real_seg = [best_pre[nid] for nid in seg_nodes if not nid.startswith(DUMMY_PREFIX)]
                if not real_seg:
                    continue
                if direction == "TB":
                    lo = min(q.x for q in real_seg)
                    hi = max(q.x + q.width for q in real_seg)
                    trial_pre = {
                        nid: (replace(q, x=round(lo + hi - (q.x + q.width), 2))
                              if coords.segments.get(q.rank, 0) == seg else q)
                        for nid, q in best_pre.items()
                    }
                else:
                    lo = min(q.y for q in real_seg)
                    hi = max(q.y + q.height for q in real_seg)
                    trial_pre = {
                        nid: (replace(q, y=round(lo + hi - (q.y + q.height), 2))
                              if coords.segments.get(q.rank, 0) == seg else q)
                        for nid, q in best_pre.items()
                    }
                cand_table, cand_routed = finish(trial_pre)
                cand_q = quality(cand_routed, cand_table)
                if cand_q < best_q:
                    best_pre, best_q = trial_pre, cand_q
            placed = best_pre

    placed, routed = _open_channels(placed, node_ids, dummy_ids, direction, finish,
                                    groups_of=groups_of)

    return LayoutResult(direction=direction, params=p, ranks=ranks, order=order,
                        placed=placed, edges=routed, crossings=crossings,
                        crossing_origins=[[x["origin"], y["origin"]] for x, y in pairs],
                        dummy_count=len(dummy_ids), reversed_edges=reversed_edges,
                        pin_conflicts=pin_conflicts)


@dataclass(frozen=True)
class NodeBox:
    """一个节点的**形状包围盒** + 里面的文字信息。

    为什么要两个：
    - 布局与间隙只看**包围盒**（菱形比它的文字大得多，间隙得按菱形算）
    - 落笔要看**文字**（断行结果与字号）

    为什么不在 TextBox 上直接改宽高：那只会在一个对象上混两套含义，
    而且 TextBox 是 frozen 的、它声称的就是文字尺寸。
    """

    id: str
    shape: str
    width: float
    height: float
    text: Any          # text_metrics.TextBox




# 图标题底边到内容顶边的距离。数值来源：与最小元素间隙（12px）同量级再放大一档，
# 让标题与图之间看得出「这不是图的一部分」。**未经真实数据校准**，属于待验证。
#
# ⚠️ 标题**不参与布局**（它画在内容上方，y 可以是负的）。放这里是因为两个后端都要用它
# —— 同一件几何量只能有一处定义（这个仓库已经吃过两次「两处各留一份、然后漂掉」的亏）。
TITLE_GAP = 36.0

# ── 结论卡片（cards）的几何常量 ─────────────────────────────
#
# 卡片是图下方的锗点：支撑性细节放卡片，不堆进图里。
# 与标题同一条规矩：**不参与布局**，内容算完之后才落位；两个后端共用这几个数，
# 同一件几何量只留这一处。断行用的 `wrap` 在 text_metrics，两个后端各自调。
CARD_GAP_BELOW = 64.0        # 内容底边到第一行卡片顶边
CARD_GAP_BETWEEN = 40.0       # 同行卡片之间的空隙
CARD_PAD_X = 24.0             # 卡片内边距（左右）
CARD_PAD_Y = 18.0             # 卡片内边距（上下；标题与条目之间也用它）
# 条目列表的行距档位。列表比正文需要更松的行距才不显挤（2026-09-16 用户反馈
# “挤得满满的”第二轮：卡内文字块行距 1.4 仍是主要密集感来源）。写进元素
# lineHeight 的值与 `card_rows` 算高度用的是同一个数 —— 两边同源。
CARD_ITEM_LINE_HEIGHT = 1.6
CARD_WRAP_UNITS = 24.0        # 条目**自然**断行宽度（单位数，与 L 档一致）
# 卡片在行内**平分内容宽**（栅格化）时单张的宽度上限。
# 为什么要有上限：只有一张卡时它会撑满整幅图的宽，成了"横幅"而不是"卡"。
CARD_MAX_W = 480.0


def card_wrap_units(card: dict) -> float:
    """Long notes need reading width, not a taller version of a short caption."""
    lines = sum(len(_tm.wrap(str(item), CARD_WRAP_UNITS)[0])
                for item in card.get("items", []))
    return 40.0 if lines > 8 else CARD_WRAP_UNITS

REGION_PAD = 34.0        # 区域边框到成员节点的距离
# 区域标题的字号：比节点标题（16）大一步 —— 参考图里它就是整块区域的名字。
REGION_LABEL_SIZE = 20.0
REGION_LABEL_TOP = 10.0      # 标题离区域顶边的距离
REGION_LABEL_GAP = 5.0       # 标题块与成员节点之间至少留的空
# 标题离左右边框至少留这么多 —— 与 `emit._region_label_x` 里挑位用的 8px 是同一个数
REGION_LABEL_MARGIN = 8.0
# 单行标题时占的高度。**它就是下面那个和**（10 + 20×1.25 + 5 = 40），
# 由 `test_region_head_matches_the_single_line_band` 钉住 —— 两处各写一个数迟早会漂。
# 多行时的高度**逐区域由断行结果算**（见 `region_boxes`），不是这个常数。
REGION_HEAD = 43.0
# 标题最多断成几行。**这是判断，不是推导**：标题带是为了让区域有个名字，
# 不是拿来放一段话的。超过就报告建议缩短 —— 与节点那边
# 「标签超过最大断行档位就判失败」是同一类内容级问题。
REGION_TITLE_MAX_LINES = 2
REGION_MIN_GAP = 18.0    # 两个区域贴在一起时至少留这么多


def card_rows(spec: dict, content_left: float, content_right: float,
              content_bottom: float, *, presentation=None) -> list[dict]:
    """把 `cards` 排成内容下方的若干行，返回每张卡的折行与几何（绝对坐标）。

    两个后端共用这一份推导（同一件几何量只留一处）：
      - 短说明用 `CARD_WRAP_UNITS`；超过八行的长说明扩到 40 单位，标题按字号比折算；
      - 然后**行内平分内容宽**（短卡上限 `CARD_MAX_W`，长卡随字号扩宽）：撑成栅格、行数更少，
        也不会出现"窄条里挤五行"的样子（用户反馈"换了那么多行，就不能框宽一点吗"）；
      - 宽度不够平分时退回内容宽（卡片内容是硬要求，不能被排版挤掉）；
      - 行内居中于内容宽，新行的 y 在上一行最高那张卡之下。

    卡片**不参与布局**（与标题同一条规矩）：它在内容算完之后才落位，
    不会反过来把任何节点推开。
    """
    ctx = P.resolve(presentation)
    cards = spec.get("cards") or []
    if not cards:
        return []
    usable = max(240.0, content_right - content_left)

    # 第一遍：按**自然**断行宽度算每张卡的最小尺寸（打包按这个来）
    entries = [_card_entry(i, card, card_wrap_units(card),
                           card_wrap_units(card) * ctx.detail / ctx.node, presentation=ctx)
               for i, card in enumerate(cards)]

    rows: list[list[dict]] = []
    current: list[dict] = []
    current_w = 0.0
    for entry in entries:
        if current and current_w + CARD_GAP_BETWEEN + entry["width"] > usable:
            rows.append(current)
            current, current_w = [], 0.0
        current.append(entry)
        current_w = (current_w + CARD_GAP_BETWEEN + entry["width"]
                     if len(current) > 1 else entry["width"])
    if current:
        rows.append(current)

    # 第二遍：行内**平分**内容宽 —— 卡片撑成栅格，行数随之变少（用户要的"大气"），
    # 多行文本也不再挤在窄条里。宽度不够平分时退回各自的内容宽。
    y = content_bottom + ctx.card_gap
    placed: list[dict] = []
    for row in rows:
        gaps = CARD_GAP_BETWEEN * max(0, len(row) - 1)
        share = (usable - gaps) / len(row)
        needed = max(c["width"] for c in row)
        if needed <= share:
            cap = max(CARD_MAX_W, max(card_wrap_units(cards[c["index"]])
                                     * ctx.detail + 2 * CARD_PAD_X for c in row))
            uniform = max(min(share, cap), needed)
            row = [_card_entry(c["index"], cards[c["index"]],
                               max(1.0, (uniform - 2 * CARD_PAD_X) / ctx.detail),
                               max(1.0, (uniform - 2 * CARD_PAD_X) / ctx.node), presentation=ctx)
                   for c in row]
            for card in row:
                card["width"] = uniform      # 宽度由栅格定，内容不再回改它
        total = sum(c["width"] for c in row) + gaps
        x = (usable - total) / 2.0 if total < usable else 0.0
        row_height = max(c["height"] for c in row)
        for card in row:
            card["x"] = round(content_left + x, 2)
            card["y"] = round(y, 2)
            placed.append(card)
            x += card["width"] + CARD_GAP_BETWEEN
        y += row_height + CARD_GAP_BETWEEN
    return placed


def _card_entry(index: int, card: dict, item_units: float,
                title_units: float, *, presentation=None) -> dict:
    """一张卡在给定断行宽度下的折行与自然尺寸（不含位置）。"""
    ctx = P.resolve(presentation)
    title_lines, _ = _tm.wrap_balanced(str(card.get("title", "")), title_units)
    item_lines: list[str] = []
    for item in card.get("items", []):
        if item_lines:
            item_lines.append("")  # Paragraph space is measured and serialized alike.
        got, _ = _tm.wrap_balanced(f"• {item}", item_units)
        item_lines.extend(got)
    title_w = max([_tm.weighted_units(l) for l in title_lines] or [0.0]) * ctx.node
    items_w = max([_tm.weighted_units(l) for l in item_lines] or [0.0]) * ctx.detail
    title_h = len(title_lines) * ctx.node * _tm.LINE_HEIGHT
    items_h = len(item_lines) * ctx.detail * CARD_ITEM_LINE_HEIGHT
    return {"index": index, "title_lines": title_lines, "item_lines": item_lines,
            "width": round(max(title_w, items_w) + 2 * CARD_PAD_X, 2),
            "height": round(title_h + (CARD_PAD_Y if item_lines else 0.0)
                            + items_h + 2 * CARD_PAD_Y, 2)}


def region_label_lines(label: str, width: float, *, presentation=None) -> tuple[list[str], float]:
    """把区域标题**断到区域的宽度里**。返回 `(行, 最宽一行的像素宽)`。

    尺寸链和节点是同一套，只是两端互换：
      区域宽度（由成员节点定）→ 断行 → 行数 → **标题带高度**

    反过来（先给标题带一个固定高度，再让文字去挤那个宽度）就是用户报的那个 bug：
    实测一个 368px 的标题画在 324px 的可用宽度里，两头各冒出去 22px，
    而当时的九项校验里**没有一项在量区域标题** —— 标题宽度压根没进过任何尺寸链。
    """
    ctx = P.resolve(presentation)
    if not label:
        return [], 0.0
    # 下限 1 个单位：区域比一个字还窄时也不让断行退化成死循环
    max_units = max(1.0, (width - 2 * REGION_LABEL_MARGIN) / ctx.region)
    lines, _forced = _tm.wrap(label, max_units)
    # 行数定下来之后，在**同一行数**里挑最均衡的一版。
    # 贪心断行会把最后一行剩下一两个字（实测 "…× 执行 × 物 / 化对齐"），
    # 而把断行宽度收窄一档就能断在空格上（"三真源：完成 = 期望 / × 执行 × 物化对齐"）。
    # 必须卡死**行数不变** —— 否则"最窄"这个目标会把它断成四行。
    count = len(lines)
    widest = max(_tm.weighted_units(line) for line in lines)
    for factor in (0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6, 0.55, 0.5):
        candidate, _ = _tm.wrap(label, max_units * factor)
        if len(candidate) != count:
            continue
        candidate_widest = max(_tm.weighted_units(line) for line in candidate)
        if candidate_widest < widest - 1e-6:
            lines, widest = candidate, candidate_widest
    return lines, widest * ctx.region


def region_boxes(spec: dict, placed: dict, boxes: dict, *, presentation=None) -> list[dict]:
    """把 `groups` 变成**看得见的区域**：成员节点的并集 + 留白 + 标题带。

    区域是图上**唯一的整片颜色**：节点受颜色预算限制（单点关注），
    "哪里是一块"由区域表达 —— 一整片浅色交叉网格 + 顶部标题，压在节点下面。

    用**成员节点自己的包围盒**算（不是虚线节点那种内部东西），所以区域一定
    框得住它画的每一个节点。标题带留在顶边以上，区域标题因此不会压到任何节点。

    **标题按区域的宽度断行，标题带的高度由断行结果算** —— 于是"标题比区域宽"
    在构造上不可能发生（见 `region_label_lines`）。断行结果与测好的尺寸一起
    放进返回值，落笔那边（`emit.region_elements`）直接用，**不重新量一遂**：
    同一件文字量两遂必然漂移，而漂移的那一遂会让框和字对不上。

    返回 `[{id, label, label_lines, label_size, label_width, label_height,
    level, style, members, x, y, width, height, label_x, label_y}, ...]`，
    顺序沿用 `groups` 的声明顺序（先声明的画在更下面）。

    `style` 必须原样带出去：校验器允许 `groups[].style`（`GROUP_FIELDS`）、
    落笔那边也会读 `region.get("style")`，而这里漏传过一次 —— 表现是
    「规格里写了、校验通过、出图却静默无效」。实测：夹具 `07-regions.json` 的
    `boot` 组写 `{stroke: dashed, fill: cross-hatch}`，出图仍是 solid + hachure。
    """
    ctx = P.resolve(presentation)
    members: dict[str, list[str]] = {}
    for node in spec.get("nodes", []):
        gid = node.get("group")
        if gid:
            members.setdefault(gid, []).append(node["id"])

    out: list[dict] = []
    for group in spec.get("groups", []):
        ids = [nid for nid in members.get(group["id"], []) if nid in placed]
        if not ids:
            continue                      # 校验器已经拦了"没有成员的 group"
        left = min(placed[nid].x for nid in ids)
        top = min(placed[nid].y for nid in ids)
        right = max(placed[nid].x + boxes[nid].width for nid in ids)
        bottom = max(placed[nid].y + boxes[nid].height for nid in ids)
        width = (right - left) + REGION_PAD * 2
        label = group.get("label") or ""
        lines, label_width = region_label_lines(label, width, presentation=ctx)
        label_height = len(lines) * ctx.region * _tm.LINE_HEIGHT
        # 标题带的高度 = 上边距 + 标题块 + 与成员之间的空；没有标题时用单行那个数
        label_top = REGION_LABEL_TOP if ctx.preset == "fit" else max(18., ctx.region * .8)
        label_gap = REGION_LABEL_GAP if ctx.preset == "fit" else max(12., ctx.detail)
        head = ((label_top + label_height + label_gap)
                if lines else REGION_HEAD)
        x = left - REGION_PAD
        y = top - REGION_PAD - head
        height = (bottom - top) + REGION_PAD * 2 + head
        out.append({
            "id": group["id"],
            "label": label,
            "level": group.get("level", "tint"),
            # 原样带出去，不要漏：漏了就是「写了但静默无效」（见 docstring）
            "style": group.get("style"),
            # 标签断行结果与实际占的尺寸 —— 落笔那边直接用这几个数
            "label_lines": list(lines),
            "label_size": ctx.region,
            "label_width": round(label_width, 2),
            "label_height": round(label_height, 2),
            # 成员列表一起带出去：校验器要判"框里有没有夹着非成员"
            "members": list(ids),
            "x": round(x, 2), "y": round(y, 2),
            "width": round(width, 2), "height": round(height, 2),
            # 标题在标题带里**水平居中**（参考图就是这个样子）
            "label_x": round(x + width / 2.0, 2),
            "label_y": round(y + label_top, 2),
        })
    return out


DEFAULT_DETAIL = "standard"


def shows_node_detail(node: dict, level: str | None) -> bool:
    """这一档要不要画这个节点的次要说明（`detail`）。

    ⚠️ `detail` 以前是**空壳**：校验器认它，`layout` / `check_layout` / `emit`
    一处都不读 —— 而 SKILL.md 的硬规则表里写着「信息量用 `detail` 控制」。
    同一类静默失败（旧的 `groups` 也是，声明了没人读）。评审把它抓出来之后，
    这里按那句话字面的意思实现：**它就是信息量档位**。

        executive   只留重点（`primary` / `critical`）节点的说明 —— 摘要只留结论
        standard    全部（默认，= 实现之前的行为，所以不影响任何既有规格）
        diagnostic  全部

    放在 layout 而不是 emit：**布局尺寸也依赖它**（少了那行字，盒子就该变小），
    两边必须用同一个判据 —— 各写一份必然漂移。
    """
    if level == "executive":
        return node.get("emphasis") in ("primary", "critical")
    return True


def shows_edge_label(edge: dict, level: str | None) -> bool:
    """这一档要不要画**用户写的**边标签。`executive` 丢掉（摘要不堆细节）。"""
    return level != "executive"


ICON_NODE_HEIGHT = 48.0   # shape="icon" 无框图标节点的主图标高度（图内单位，按字号等比缩放）
ICON_NODE_GAP = 8.0       # 无框图标节点里，图标底边到下方标签顶边的间距
ICON_NODE_PAD_X = 8.0     # 无框图标节点左右最小留白
ICON_NODE_PAD_Y = 4.0     # 无框图标节点上下最小留白


def boxes_from_spec(spec: dict, icon_sizes: dict | None = None, *, presentation=None) -> dict[str, Any]:
    """由文字 + 形状反推每个节点的尺寸。**尺寸不由模型给。**

    尺寸链：文字 → `text_metrics.measure` → `shapes.box_for` →
    **× 强调的尺寸倍数** → （枢纽时）交叉轴加长 → （有图标时）为图标加宽。
    
    顺序有讲究：倍数乘在**形状盒子**上（同形状等比放大，图形仍然成立），
    而后两项是**固定像素**的追加量，不该跟着倍数走。

    `icon_sizes` 是 `{node_id: (宽, 高)}`，由调用方从**素材库**里量好传进来
    （图标是缩放到固定高度的，所以这里只需要尺寸，不需要库本身 —— 布局不该知道
    “素材库”这个概念）。

    ⚠ 这是**第一个外部尺寸来源**：前面的每一步都是我们自己算的，而图标的宽高
    来自那个 `.excalidrawlib` 文件。所以 `references/validation.md` 第六节里
    “尺寸只有一个来源”那条前提从这一版起不再成立 —— 已按约定先改文档，
    再改 `TestSizeSourcePremise`（它先失败，那就是流程在起作用）。
    """
    ctx = P.resolve(presentation)
    detail_level = spec.get("detail", DEFAULT_DETAIL)
    tm = load_sibling("text_metrics")
    sh = load_sibling("shapes")
    sizes = icon_sizes or {}
    fans = fanout_of(spec)
    cross_axis_is_width = main_axis(spec) == "TB"
    out: dict[str, NodeBox] = {}
    for n in spec.get("nodes", []):
        # 字号层级（§14）：重点节点的**字号**往上一步。
        # 必须在这里传进去，不是落笔时改 fontSize —— 那样盒子的尺寸链就对不上了。
        step = _palette.emphasis_font_step(str(n.get("emphasis", "normal")))
        node_detail = n.get("detail", "") if shows_node_detail(n, detail_level) else ""
        shape = sh.resolve(n)
        label_str = n.get("label", "")
        diamond_max_u: float | None = None
        if shape == "diamond" and not node_detail:
            # 菱形内接矩形宽高都要 ×2，超过 5.5 单位的问句按常规 10~16 单位单行会拉成 408~650px 扁平大饼。
            # 对 >5.5 单位（6+ 汉字或中英混排问句，如「已有会话 ID？」）按均衡 2 行收紧断行宽度（不劈开英文词），
            # 比例回到 ~1.5:1~1.8:1；极短标签（≤5.5 单位，如「条件？」「判断一下？」）保持自然 S 档不变。
            label_u = tm.weighted_units(label_str)
            if label_u > 5.5:
                longest_tok = max(
                    (tm.weighted_units(tok.strip())
                     for raw in label_str.split("\n")
                     for tok in tm._tokens(raw) if tok.strip()),
                    default=0.0,
                )
                diamond_max_u = max(6.0, longest_tok, min(9.5, math.ceil(label_u / 2.0) + 0.5))
        text = tm.measure(label_str, node_detail,
                          font_size=ctx.node + step, detail_font_size=ctx.detail,
                          padding_x=ctx.padding_x, padding_y=ctx.padding_y,
                          max_units=diamond_max_u)
        width, height = sh.box_for(shape, text.width, text.height)
        # 强调的**尺寸层级**：重点节点略大一点。颜色退出主次之后，这是"层次感"的
        # 手段之一（见 §11 的优先级排序）。幅度刻意小（0.94 ~ 1.06）—— 要的是层次，
        # 不是海报式跳跃。实测（#114）：这个幅度在整图尺度上几乎看不见，所以它
        # **不承担焦点**，焦点仍由颜色和位置决定；倍数只让层次细腻一点。
        scale = _palette.emphasis_scale(str(n.get("emphasis", "normal")))
        width, height = width * scale, height * scale
        # 枢纽节点：扇出越大，交叉轴上越长 —— 落点才摊得开（P12）
        extra = hub_extra(fans.get(n["id"], 0))
        if cross_axis_is_width:
            width += extra
        else:
            height += extra
        if shape == "icon":
            # 无框图标节点：图标居中放大置顶，文字居中排在下方（不画外框）
            default_h = round(ICON_NODE_HEIGHT * (ctx.node / 16.0), 2)
            visible = max(
                max([tm.weighted_units(line) for line in text.lines] or [0.0]) * text.font_size,
                max([tm.weighted_units(line) for line in text.detail_lines] or [0.0]) * ctx.detail,
            )
            text_block_h = (len(text.lines) * text.font_size * tm.LINE_HEIGHT
                            + len(text.detail_lines) * ctx.detail * tm.LINE_HEIGHT)
            if n.get("icon"):
                icon_w, icon_h = sizes.get(n["id"], (default_h, default_h))
                icon_w = icon_w or default_h
                icon_h = icon_h or default_h
                width = max(text.width, max(icon_w, visible) + 2 * ICON_NODE_PAD_X) * scale
                height = max(text.height, icon_h + ICON_NODE_GAP + text_block_h + 2 * ICON_NODE_PAD_Y) * scale
            else:
                width = max(text.width, visible + 2 * ICON_NODE_PAD_X) * scale
                height = max(text.height, text_block_h + 2 * ICON_NODE_PAD_Y) * scale
            if cross_axis_is_width:
                width += extra
            else:
                height += extra
        elif n.get("icon"):
            # 带框节点内的图标：放左边，文字排在它右边（见 emit 的 node_elements）。
            # 拿不到尺寸就用一个保守的占位 —— 宁可多留白，也不能让图标盖住文字。
            icon_w, icon_h = sizes.get(n["id"], (0.0, 0.0))
            width += (icon_w or ICON_RESERVE) + ICON_GAP
            height = max(height, icon_h + 2 * ICON_VERTICAL_PAD)
            visible = max(
                max([tm.weighted_units(line) for line in text.lines] or [0.0]) * text.font_size,
                max([tm.weighted_units(line) for line in text.detail_lines] or [0.0]) * ctx.detail,
            )
            width = max(width, visible + (icon_w or ICON_RESERVE) + ICON_GAP + 2 * ctx.padding_x)
        out[n["id"]] = NodeBox(id=n["id"], shape=shape, width=width,
                                height=height, text=text)
    return out


def load_sibling(name: str):
    """按显式文件路径加载同目录模块。

    必须先注册进 sys.modules 再 exec —— `@dataclass` 解析注解时会查
    `sys.modules.get(cls.__module__)`，没注册就拿到 None，然后
    `AttributeError: 'NoneType' object has no attribute '__dict__'`。
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
    mod_spec = importlib.util.spec_from_file_location(f"_diagram_{name}", path)
    if mod_spec is None or mod_spec.loader is None:
        raise RuntimeError(f"加载不了同目录模块：{path}")
    module = importlib.util.module_from_spec(mod_spec)
    sys.modules[mod_spec.name] = module
    mod_spec.loader.exec_module(module)
    return module



# `emphasis_scale` 的值住在 palette 的 EMPHASIS 里。
# 必须放在 load_sibling 定义**之后** —— 模块级代码自顶向下跑（这个坑踩过两次）。
_palette = load_sibling("palette")
# 量区域标题用的那一份。**模块级只加载一次**：`region_boxes` 每次出图会被调两次
# （校验一次、落笔一次），`load_sibling` 每调一次就重新 exec 一遂模块。
P = load_sibling("presentation")
_tm = load_sibling("text_metrics")

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="分层布局（干跑，看坐标与交叉数）")
    ap.add_argument("spec", help="*.diagram.json")
    ap.add_argument("--explain", action="store_true", help="打印分层与排序结果")
    args = ap.parse_args(argv)

    try:
        with open(args.spec, encoding="utf-8") as fh:
            spec = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"读不到规格：{exc}", file=sys.stderr)
        return 2

    try:
        result = layout(spec, boxes_from_spec(spec))
    except ValueError as exc:
        print(f"布局失败：{exc}", file=sys.stderr)
        return 1

    if args.explain:
        print(f"方向 {result.direction}  交叉数 {result.crossings}  "
              f"虚节点 {result.dummy_count}  被反转的边 {result.reversed_edges}")
        for r in sorted(result.order):
            print(f"  rank {r}: {result.order[r]}")
        for nid, pl in sorted(result.real_nodes().items(),
                              key=lambda kv: (kv[1].rank, kv[1].y, kv[1].x)):
            print(f"  {nid:<16} x={pl.x:>7} y={pl.y:>7}  {pl.width:.0f}×{pl.height:.0f}")
        for c in result.pin_conflicts:
            print(f"  ⚠ {c}")
    else:
        print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
