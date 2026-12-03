"""Regression tests for multi-stage connected flows, source tightening,
group-stage rank isolation, transpose ordering, zero-crossing channel track
ordering, L-shape face exclusivity, and bottleneck stage folding."""
from __future__ import annotations

import importlib.util
import sys
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "skills/diagram-authoring/scripts"


def _load(name: str):
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_ms_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _load("layout")
CL = _load("check_layout")
EX = _load("emit_excalidraw")
RR = _load("readable_routing")


class TestSourceTighteningAndStageSeparation(unittest.TestCase):
    def test_late_stage_source_node_stays_inside_its_stage(self):
        """A zero-indegree side feed (like a daily sync table) belonging to stage 3
        must be pulled right before its consumer, not flung back to rank 0."""
        spec = {
            "type": "flow",
            "direction": "TB",
            "groups": [
                {"id": "s1", "label": "阶段一"},
                {"id": "s2", "label": "阶段二"},
                {"id": "s3", "label": "阶段三"},
            ],
            "nodes": [
                {"id": "a1", "label": "入口", "kind": "client", "group": "s1"},
                {"id": "a2", "label": "校验？", "kind": "plain", "shape": "diamond", "group": "s1"},
                {"id": "a_fail", "label": "失败返回", "kind": "plain", "group": "s1"},
                {"id": "b1", "label": "处理业务", "kind": "service", "group": "s2"},
                {"id": "b2", "label": "继续校验", "kind": "service", "group": "s2"},
                {"id": "c1", "label": "查归属表", "kind": "data", "group": "s3"},
                {"id": "sync_cron", "label": "每日定时同步表", "kind": "data", "group": "s3"},
                {"id": "c2", "label": "写入结果", "kind": "service", "group": "s3"},
            ],
            "edges": [
                {"from": "a1", "to": "a2"},
                {"from": "a2", "to": "a_fail", "label": "否"},
                {"from": "a2", "to": "b1", "label": "是"},
                {"from": "b1", "to": "b2"},
                {"from": "b2", "to": "c1"},
                {"from": "sync_cron", "to": "c1", "kind": "data", "label": "刷新"},
                {"from": "c1", "to": "c2"},
            ],
        }
        boxes = L.boxes_from_spec(spec)
        res, outcome, _ = CL.layout_with_retry(spec, boxes)
        final = outcome.promote("showcase")
        self.assertFalse(final.blocking, f"Unexpected blocking issues: {final.blocking}")
        # sync_cron must be placed after stage 2 (not at rank 0!)
        self.assertGreater(res.ranks["sync_cron"], res.ranks["b1"])
        # Stage 1's terminal failure node must stay strictly above Stage 2
        self.assertLess(res.ranks["a_fail"], res.ranks["b1"])
        # All 3 regions must be cleanly separated with >= 80px vertical clearance
        regions = L.region_boxes(spec, res.placed, boxes)
        for _u, _l, gap in RR.region_vertical_gaps(regions):
            self.assertGreaterEqual(gap, 79.8)

    def test_parallel_groups_without_directed_edge_stay_side_by_side(self):
        """Groups with no directed dependency between them should remain parallel,
        not be forced into sequential ranks."""
        spec = {
            "type": "architecture",
            "direction": "TB",
            "groups": [
                {"id": "g_left", "label": "左侧服务组"},
                {"id": "g_right", "label": "右侧服务组"},
            ],
            "nodes": [
                {"id": "gw", "label": "API 网关", "kind": "security"},
                {"id": "l1", "label": "订单服务", "kind": "service", "group": "g_left"},
                {"id": "l2", "label": "订单库", "kind": "data", "group": "g_left"},
                {"id": "r1", "label": "库存服务", "kind": "service", "group": "g_right"},
                {"id": "r2", "label": "库存库", "kind": "data", "group": "g_right"},
            ],
            "edges": [
                {"from": "gw", "to": "l1"},
                {"from": "l1", "to": "l2"},
                {"from": "gw", "to": "r1"},
                {"from": "r1", "to": "r2"},
            ],
        }
        boxes = L.boxes_from_spec(spec)
        res = L.layout(spec, boxes)
        self.assertEqual(res.ranks["l1"], res.ranks["r1"])
        self.assertEqual(res.ranks["l2"], res.ranks["r2"])


class TestChannelTrackOrderingAndRouting(unittest.TestCase):
    def test_four_way_fanout_and_two_way_fanin_zero_geometric_crossings(self):
        """Sibling fan-out and fan-in sharing an orthogonal corridor must nest
        cleanly with 0 geometric crossings and >= 24px parallel clearance."""
        spec = {
            "type": "flow",
            "direction": "TB",
            "nodes": [
                {"id": "src", "label": "规划并分发", "kind": "service", "emphasis": "primary"},
                {"id": "b1", "label": "知识库命中？", "kind": "plain", "shape": "diamond"},
                {"id": "b2", "label": "空闲超时提示", "kind": "plain"},
                {"id": "b3", "label": "流中断提示", "kind": "plain"},
                {"id": "b4", "label": "用户主动停止", "kind": "async"},
                {"id": "m1", "label": "分支 A", "kind": "plain"},
                {"id": "m2", "label": "分支 B", "kind": "plain"},
                {"id": "sink", "label": "保存问答记录", "kind": "data"},
            ],
            "edges": [
                {"from": "src", "to": "b1"},
                {"from": "src", "to": "b2", "label": "超时"},
                {"from": "src", "to": "b3", "label": "异常"},
                {"from": "src", "to": "b4", "label": "停止", "kind": "async"},
                {"from": "b1", "to": "m1", "label": "是"},
                {"from": "b1", "to": "m2", "label": "否"},
                {"from": "m1", "to": "sink", "kind": "data"},
                {"from": "m2", "to": "sink", "kind": "data"},
            ],
        }
        for direction in ("TB", "LR"):
            s = dict(spec, direction=direction)
            boxes = L.boxes_from_spec(s)
            res, outcome, _ = CL.layout_with_retry(s, boxes)
            final = outcome.promote("showcase")
            self.assertEqual(L.geometric_crossing_pairs(res.edges), [], f"direction={direction}")
            self.assertFalse(final.blocking, f"direction={direction}: {final.blocking}")

    def test_transpose_eliminates_symmetric_branch_crossing(self):
        """When two siblings share a single parent (equal barycenter), transpose
        adjacent-swap must untangle crossings with their children."""
        spec = {
            "type": "flow",
            "direction": "TB",
            "nodes": [
                {"id": "root", "label": "初始化", "kind": "service"},
                {"id": "left_dec", "label": "返回成功？", "kind": "plain", "shape": "diamond"},
                {"id": "right_dec", "label": "命中统计？", "kind": "plain", "shape": "diamond"},
                {"id": "stat_ok", "label": "计入统计", "kind": "plain"},
                {"id": "stat_no", "label": "不计入统计", "kind": "plain"},
                {"id": "fail_init", "label": "初始化失败", "kind": "plain"},
                {"id": "next_step", "label": "进入问答", "kind": "service"},
            ],
            "edges": [
                {"from": "root", "to": "left_dec"},
                {"from": "root", "to": "right_dec"},
                {"from": "right_dec", "to": "stat_ok", "label": "是"},
                {"from": "right_dec", "to": "stat_no", "label": "否"},
                {"from": "left_dec", "to": "fail_init", "label": "否"},
                {"from": "left_dec", "to": "next_step", "label": "是"},
            ],
        }
        boxes = L.boxes_from_spec(spec)
        res = L.layout(spec, boxes)
        self.assertEqual(res.crossings, 0)
        self.assertEqual(L.geometric_crossing_pairs(res.edges), [])


class TestMultiStageConnectedFlowFolding(unittest.TestCase):
    def _six_stage_spec(self) -> dict:
        """A realistic 6-stage, ~36-node end-to-end connected workflow with
        branches, skip-stage bypasses, a late side-feed data table, and convergence."""
        nodes = [
            # Stage 1
            {"id": "enter", "label": "打开应用入口", "kind": "client", "group": "s1"},
            {"id": "sso", "label": "入口鉴权跳转", "kind": "service", "group": "s1"},
            {"id": "cache", "label": "读取本地缓存", "kind": "client", "group": "s1"},
            {"id": "env_ok", "label": "环境信息齐全？", "kind": "plain", "shape": "diamond", "group": "s1"},
            {"id": "fail_env", "label": "提示非受控环境", "kind": "plain", "emphasis": "critical", "group": "s1"},
            # Stage 2
            {"id": "has_acct", "label": "存在主账号？", "kind": "plain", "shape": "diamond", "group": "s2"},
            {"id": "chk_acct", "label": "按账号核验权限", "kind": "external", "group": "s2"},
            {"id": "acct_ok", "label": "账号有效？", "kind": "plain", "shape": "diamond", "group": "s2"},
            {"id": "merge_role", "label": "聚合全部角色", "kind": "service", "emphasis": "primary", "group": "s2"},
            {"id": "guest", "label": "签发受限凭证", "kind": "security", "group": "s2"},
            {"id": "chk_mob", "label": "按手机号核验", "kind": "external", "group": "s2"},
            {"id": "mob_ok", "label": "手机号命中？", "kind": "plain", "shape": "diamond", "group": "s2"},
            {"id": "mob_tok", "label": "签发手机号凭证", "kind": "service", "group": "s2"},
            {"id": "fail_mob", "label": "登录失败", "kind": "plain", "emphasis": "critical", "group": "s2"},
            # Stage 3
            {"id": "pref", "label": "读常用角色表", "kind": "data", "group": "s3"},
            {"id": "pref_ok", "label": "常用角色有效？", "kind": "plain", "shape": "diamond", "group": "s3"},
            {"id": "use_pref", "label": "沿用常用角色", "kind": "plain", "group": "s3"},
            {"id": "use_def", "label": "按优先级取默认", "kind": "plain", "group": "s3"},
            {"id": "issue", "label": "签发完整凭证", "kind": "service", "emphasis": "primary", "group": "s3"},
            # Stage 4
            {"id": "home", "label": "加载首页工作台", "kind": "client", "group": "s4"},
            {"id": "changed", "label": "角色已变更？", "kind": "plain", "shape": "diamond", "group": "s4"},
            {"id": "resign", "label": "重签并刷新首页", "kind": "service", "group": "s4"},
            {"id": "switch", "label": "用户手动切换角色", "kind": "plain", "group": "s4"},
            # Stage 5
            {"id": "ask", "label": "发送提问内容", "kind": "client", "group": "s5"},
            {"id": "has_sess", "label": "已有当前会话？", "kind": "plain", "shape": "diamond", "group": "s5"},
            {"id": "init", "label": "初始化会话上下文", "kind": "service", "group": "s5"},
            {"id": "org_tbl", "label": "查归属编码表", "kind": "data", "group": "s5"},
            {"id": "sync_tbl", "label": "每日 07:00 同步归属表", "kind": "data", "group": "s5"},
            {"id": "call_grp", "label": "调用集团初始化", "kind": "external", "group": "s5"},
            {"id": "init_ok", "label": "初始化成功？", "kind": "plain", "shape": "diamond", "group": "s5"},
            {"id": "fail_init", "label": "提示初始化失败", "kind": "plain", "emphasis": "critical", "group": "s5"},
            {"id": "stat_ok", "label": "计入集团统计？", "kind": "plain", "shape": "diamond", "group": "s5"},
            {"id": "counted", "label": "计入统计", "kind": "plain", "group": "s5"},
            {"id": "missed", "label": "不计入统计", "kind": "plain", "group": "s5"},
            # Stage 6
            {"id": "planner", "label": "规划并生成回答", "kind": "service", "emphasis": "primary", "group": "s6"},
            {"id": "kb_hit", "label": "命中知识库？", "kind": "plain", "shape": "diamond", "group": "s6"},
            {"id": "ans_kb", "label": "流式返回知识库回答", "kind": "service", "group": "s6"},
            {"id": "ans_llm", "label": "本地大模型兜底回答", "kind": "service", "group": "s6"},
            {"id": "timeout", "label": "超时提示稍后重试", "kind": "plain", "emphasis": "critical", "group": "s6"},
            {"id": "save", "label": "保存问答历史", "kind": "data", "group": "s6"},
        ]
        edges = [
            {"from": "enter", "to": "sso", "label": "来源标记"},
            {"from": "sso", "to": "cache", "label": "跳转"},
            {"from": "cache", "to": "env_ok"},
            {"from": "env_ok", "to": "fail_env", "label": "否"},
            {"from": "env_ok", "to": "has_acct", "label": "是"},
            {"from": "has_acct", "to": "chk_acct", "label": "有"},
            {"from": "has_acct", "to": "chk_mob", "label": "没有"},
            {"from": "chk_acct", "to": "acct_ok"},
            {"from": "acct_ok", "to": "merge_role", "label": "是"},
            {"from": "acct_ok", "to": "guest", "label": "否"},
            {"from": "chk_mob", "to": "mob_ok"},
            {"from": "mob_ok", "to": "mob_tok", "label": "是"},
            {"from": "mob_ok", "to": "fail_mob", "label": "否"},
            {"from": "merge_role", "to": "pref"},
            {"from": "mob_tok", "to": "home", "label": "直入首页"},
            {"from": "pref", "to": "pref_ok"},
            {"from": "pref_ok", "to": "use_pref", "label": "是"},
            {"from": "pref_ok", "to": "use_def", "label": "否"},
            {"from": "use_pref", "to": "issue"},
            {"from": "use_def", "to": "issue"},
            {"from": "issue", "to": "home"},
            {"from": "home", "to": "changed"},
            {"from": "home", "to": "switch", "label": "可选"},
            {"from": "changed", "to": "resign", "label": "是"},
            {"from": "changed", "to": "ask", "label": "否"},
            {"from": "resign", "to": "ask"},
            {"from": "switch", "to": "ask"},
            {"from": "ask", "to": "has_sess"},
            {"from": "has_sess", "to": "init", "label": "否"},
            {"from": "has_sess", "to": "planner", "label": "复用会话"},
            {"from": "init", "to": "org_tbl"},
            {"from": "sync_tbl", "to": "org_tbl", "kind": "data", "label": "T-1 刷新"},
            {"from": "org_tbl", "to": "call_grp"},
            {"from": "call_grp", "to": "init_ok"},
            {"from": "call_grp", "to": "stat_ok", "kind": "data"},
            {"from": "sync_tbl", "to": "stat_ok", "kind": "data", "label": "统计口径"},
            {"from": "init_ok", "to": "planner", "label": "是"},
            {"from": "init_ok", "to": "fail_init", "label": "否"},
            {"from": "stat_ok", "to": "counted", "label": "是"},
            {"from": "stat_ok", "to": "missed", "label": "否"},
            {"from": "planner", "to": "kb_hit"},
            {"from": "planner", "to": "timeout", "label": "空闲超时"},
            {"from": "kb_hit", "to": "ans_kb", "label": "是"},
            {"from": "kb_hit", "to": "ans_llm", "label": "否"},
            {"from": "ans_kb", "to": "save", "kind": "data"},
            {"from": "ans_llm", "to": "save", "kind": "data"},
        ]
        return {
            "type": "flow",
            "title": "端到端六阶段完整流程测试",
            "direction": "TB",
            "detail": "standard",
            "style": {"line": "straight", "edges": "rounded", "fill": "solid"},
            "groups": [
                {"id": "s1", "label": "① 入口"},
                {"id": "s2", "label": "② 核验身份"},
                {"id": "s3", "label": "③ 确定角色"},
                {"id": "s4", "label": "④ 进入首页"},
                {"id": "s5", "label": "⑤ 初始化与统计"},
                {"id": "s6", "label": "⑥ 问答"},
            ],
            "nodes": nodes,
            "edges": edges,
        }

    def test_six_stage_connected_flow_passes_showcase_and_readable_routing_fast(self):
        spec = self._six_stage_spec()
        t0 = time.monotonic()
        scene, result, outcome, _attempts = EX.emit(spec, quality="showcase")
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 5.0, f"Multi-stage emit took too long: {elapsed:.2f}s")
        self.assertFalse(outcome.blocking, f"Showcase blocked: {outcome.blocking}")
        self.assertEqual(result.crossings, 0)
        self.assertEqual(L.geometric_crossing_pairs(result.edges), [])

        # Must fold into a balanced multi-column canvas rather than an extreme vertical strip
        real = result.real_nodes()
        w = max(p.x + p.width for p in real.values()) - min(p.x for p in real.values())
        h = max(p.y + p.height for p in real.values()) - min(p.y for p in real.values())
        self.assertGreater(w / h, 0.5, f"Expected balanced folded aspect ratio, got {w:.0f}x{h:.0f}")
        self.assertLess(w / h, 2.2, f"Expected balanced folded aspect ratio, got {w:.0f}x{h:.0f}")

        # Full native Excalidraw geometry audit must pass with 0 findings
        report = RR.assess_scene(scene, layout=L)
        self.assertEqual(report["status"], "pass", f"readable_routing findings: {report['findings']}")

    def test_compact_diamond_wrapping_and_three_vertex_routing(self):
        spec = {
            "type": "flow",
            "direction": "TB",
            "nodes": [
                {"id": "pre", "label": "前置校验", "kind": "service"},
                {"id": "dec", "label": "凭证里是否有有效手机号？", "kind": "plain", "shape": "diamond"},
                {"id": "main", "label": "查询主库档案", "kind": "service"},
                {"id": "step2", "label": "进入首页工作台", "kind": "service"},
                {"id": "fallback", "label": "走兜底人工登录", "kind": "external"},
            ],
            "edges": [
                {"from": "pre", "to": "dec"},
                {"from": "pre", "to": "fallback", "label": "超时"},
                {"from": "dec", "to": "main", "label": "是"},
                {"from": "main", "to": "step2"},
                {"from": "dec", "to": "fallback", "label": "否"},
            ],
        }
        boxes = L.boxes_from_spec(spec)
        dec_box = boxes["dec"]
        # Long question wraps into 2 balanced lines, preventing a 600px+ flat pancake
        self.assertGreaterEqual(len(dec_box.text.lines), 2)
        self.assertLess(dec_box.width, 400.0)
        self.assertLess(dec_box.width / dec_box.height, 2.2)

        result = L.layout(spec, boxes)
        dec_p = result.placed["dec"]
        dec_cx = dec_p.x + dec_p.width / 2.0
        dec_cy = dec_p.y + dec_p.height / 2.0
        e_main = next(e for e in result.edges if e["from"] == "dec" and e["to"] == "main")
        e_side = next(e for e in result.edges if e["from"] == "dec" and e["to"] == "fallback")
        # Side branch exits from left or right vertex even though fallback has in_deg == 2
        sx, sy = e_side["points"][0]
        on_side_vertex = (abs(sy - dec_cy) < 1.0
                          and (abs(sx - dec_p.x) < 1.0 or abs(sx - (dec_p.x + dec_p.width)) < 1.0))
        self.assertTrue(on_side_vertex, f"Expected side vertex exit on diamond, got {e_side['points'][0]} vs {dec_p}")
        # Main branch exits cleanly from bottom center vertex
        mx, my = e_main["points"][0]
        self.assertAlmostEqual(mx, dec_cx, delta=1.0)
        self.assertAlmostEqual(my, dec_p.y + dec_p.height, delta=1.0)

    def test_network_simplex_minimizes_edge_span_and_dummies(self):
        # Delayed-fanout hub: longest-path places hub at rank 1 (total span 15, 6 dummies);
        # Network Simplex pulls hub to rank 2 (optimal total span 13, 4 dummies).
        nodes = ["a", "b", "c", "d", "e", "f", "hub"]
        edges = [
            {"from": u, "to": v}
            for u, v in (
                ("a", "b"), ("b", "c"), ("c", "d"), ("d", "e"), ("e", "f"),
                ("a", "hub"), ("hub", "d"), ("hub", "e"), ("hub", "f"),
            )
        ]
        dag, _ = L.break_cycles(nodes, edges)
        ranks = L.assign_ranks(nodes, dag)
        total_span = sum(ranks[e["to"]] - ranks[e["from"]] for e in dag)
        self.assertEqual(ranks["hub"], 2)
        self.assertEqual(total_span, 13)
        _, _, _, dummies = L.insert_dummies(ranks, dag)
        self.assertEqual(len(dummies), 4)

    def test_brandes_kopf_aligns_chains_cleanly_without_overlap(self):
        spec = {
            "type": "flow",
            "direction": "TB",
            "nodes": [
                {"id": "s", "label": "入口", "kind": "client", "emphasis": "primary"},
                {"id": "a1", "label": "主路径步骤一", "kind": "service", "emphasis": "primary"},
                {"id": "b1", "label": "旁路校验", "kind": "service"},
                {"id": "b2", "label": "旁路告警", "kind": "external"},
                {"id": "a2", "label": "主路径步骤二", "kind": "service", "emphasis": "primary"},
                {"id": "end", "label": "完成落库", "kind": "data", "emphasis": "primary"},
            ],
            "edges": [
                {"from": "s", "to": "a1"},
                {"from": "s", "to": "b1"},
                {"from": "s", "to": "b2"},
                {"from": "a1", "to": "a2"},
                {"from": "a2", "to": "end"},
                {"from": "b1", "to": "end"},
            ],
        }
        boxes = L.boxes_from_spec(spec)
        dag, _ = L.break_cycles([n["id"] for n in spec["nodes"]], spec["edges"])
        ranks = L.assign_ranks([n["id"] for n in spec["nodes"]], dag)
        all_ranks, segs, _, dummies = L.insert_dummies(ranks, dag)
        order, _ = L.order_layers(all_ranks, segs, [n["id"] for n in spec["nodes"]] + dummies, 4)
        all_boxes = dict(boxes)
        for d in dummies:
            all_boxes[d] = L.Box(0.0, 0.0)
        coords = L.assign_coordinates(order, all_boxes, "TB", 70.0, 120.0, edges=dag)
        bk = L._brandes_kopf_align(
            coords.placed, order, segs, "TB", 70.0, set(),
            rank_segments=coords.segments, core_nodes={"s", "a1", "a2", "end"},
        )
        self.assertIsNotNone(bk)
        # Primary spine s -> a1 -> a2 -> end should align closely in x
        spine_xs = [bk[nid].x + bk[nid].width / 2.0 for nid in ("s", "a1", "a2", "end")]
        self.assertLessEqual(max(spine_xs) - min(spine_xs), 1.0)
        # Non-overlapping guarantee on every rank
        for r, layer in order.items():
            reals = [bk[n] for n in layer if not n.startswith(L.DUMMY_PREFIX)]
            for left_n, right_n in zip(reals, reals[1:]):
                self.assertGreaterEqual(right_n.x - (left_n.x + left_n.width), L.NODE_CLEARANCE - 0.5)

    def test_symmetric_four_way_fanout_keeps_full_parallel_clearance(self):
        spec = {
            "type": "flow",
            "direction": "TB",
            "nodes": [
                {"id": "hub", "label": "把问题转给集团 planner（流式返回）", "kind": "external"},
                {"id": "d1", "label": "知识库回答无法回答？", "kind": "plain", "shape": "diamond"},
                {"id": "t1", "label": "超时：提示稍后重试", "kind": "plain"},
                {"id": "t2", "label": "调用异常：提示服务失败", "kind": "plain"},
                {"id": "t3", "label": "用户点击停止", "kind": "plain"},
            ],
            "edges": [
                {"from": "hub", "to": "d1"},
                {"from": "hub", "to": "t1", "label": "空闲超时"},
                {"from": "hub", "to": "t2", "label": "流中断"},
                {"from": "hub", "to": "t3", "label": "用户停止", "kind": "optional"},
            ],
        }
        scene, result, outcome, _ = EX.emit(spec, quality="showcase")
        self.assertFalse(outcome.blocking)
        self.assertEqual(L.geometric_crossing_pairs(result.edges), [])
        report = RR.assess_scene(scene, layout=L)
        parallel_findings = [f for f in report["findings"] if f["code"] == "parallel-clearance"]
        self.assertEqual(parallel_findings, [], f"Unexpected parallel-clearance: {parallel_findings}")


if __name__ == "__main__":
    unittest.main()
