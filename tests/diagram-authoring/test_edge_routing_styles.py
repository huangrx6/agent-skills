#!/usr/bin/env python3
"""Tests for flexible edge styles (style.edges), barycenter balancing, L-shape routing, and curves."""
from __future__ import annotations

import importlib.util
import json
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "skills" / "diagram-authoring"


def _load(name: str):
    key = f"edge_style_test_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, BASE / "scripts" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


P = _load("palette")
V = _load("validate_spec")
L = _load("layout")
C = _load("check_layout")
R = _load("readable_routing")
E = _load("emit_excalidraw")
D = _load("emit_drawio")
M = _load("emit_mermaid")


def _fanout_spec(direction: str = "LR", edges_style: str | None = None) -> dict:
    spec = {
        "type": "architecture",
        "direction": direction,
        "nodes": [
            {"id": "gw", "label": "API Gateway", "kind": "service", "emphasis": "primary"},
            {"id": "auth", "label": "Auth Service", "kind": "service"},
            {"id": "orders", "label": "Orders Service", "kind": "service"},
            {"id": "billing", "label": "Billing Service", "kind": "service"},
        ],
        "edges": [
            {"from": "gw", "to": "auth"},
            {"from": "gw", "to": "orders"},
            {"from": "gw", "to": "billing"},
        ],
    }
    if edges_style is not None:
        spec["style"] = {"edges": edges_style}
    return spec


class StyleEdgesContractTests(unittest.TestCase):
    def test_palette_declares_edges_axis_and_default_rounded(self):
        self.assertIn("edges", P.STYLE_AXES)
        self.assertEqual(P.STYLE_AXES["edges"], ("rounded", "curved", "sharp", "straight"))
        self.assertEqual(P.STYLE_DEFAULT["edges"], "rounded")
        self.assertEqual(P.edge_style_of(None), "rounded")
        for mode in ("rounded", "curved", "sharp", "straight"):
            self.assertEqual(P.edge_style_of({"edges": mode}), mode)

    def test_validator_accepts_valid_edge_styles_and_rejects_unknown(self):
        for mode in ("rounded", "curved", "sharp", "straight"):
            report = V.validate(_fanout_spec("LR", mode))
            self.assertEqual(report.errors, [], mode)
        bad = V.validate(_fanout_spec("LR", "wavy"))
        self.assertTrue(any(item["code"] == "BAD_STYLE_VALUE" for item in bad.errors))


class BarycenterAndRoutingTests(unittest.TestCase):
    def test_fanout_parent_centers_between_outer_children(self):
        spec = {
            "type": "flow",
            "direction": "TB",
            "nodes": [
                {"id": "start", "label": "Start", "kind": "client"},
                {"id": "left", "label": "Branch Left", "kind": "service"},
                {"id": "right", "label": "Branch Right", "kind": "service"},
            ],
            "edges": [
                {"from": "start", "to": "left"},
                {"from": "start", "to": "right"},
            ],
        }
        boxes = L.boxes_from_spec(spec)
        res = L.layout(spec, boxes)
        s = res.placed["start"]
        left = res.placed["left"]
        right = res.placed["right"]
        s_cx = s.x + s.width / 2.0
        mid = ((left.x + left.width / 2.0) + (right.x + right.width / 2.0)) / 2.0
        self.assertAlmostEqual(s_cx, mid, delta=2.0)

    def test_offset_fanout_uses_single_bend_l_shape_in_orthogonal_mode(self):
        spec = _fanout_spec("LR", "rounded")
        boxes = L.boxes_from_spec(spec)
        res = L.layout(spec, boxes)
        bends_by_target = {e["to"]: max(0, len(e["points"]) - 2) for e in res.edges}
        # Center child straight (0 bends), upper/lower children use 1-bend L-shape instead of 2-bend Z
        self.assertEqual(bends_by_target["orders"], 0)
        self.assertLessEqual(bends_by_target["auth"], 1)
        self.assertLessEqual(bends_by_target["billing"], 1)

    def test_curved_mode_generates_obstacle_free_arcs_and_passes_showcase(self):
        spec = _fanout_spec("LR", "curved")
        boxes = L.boxes_from_spec(spec)
        res, outcome, _ = C.layout_with_retry(spec, boxes)
        outcome = outcome.promote("showcase")
        self.assertEqual(outcome.blocking, [])
        self.assertEqual(C.check_edge_slant(res, spec), [])
        # Upper and lower branches should be smooth 3-point arcs (not rigid 4-point staircases)
        for edge in res.edges:
            if edge["to"] in ("auth", "billing"):
                self.assertEqual(len(edge["points"]), 3)
            self.assertEqual(L.nodes_hit_by_polyline(edge["points"], res.placed, {edge["from"], edge["to"]}), [])

    def test_curved_mode_does_not_clip_intermediate_node(self):
        spec = {
            "type": "architecture",
            "direction": "LR",
            "style": {"edges": "curved"},
            "nodes": [
                {"id": "a", "label": "Source", "kind": "client", "rank": 0},
                {"id": "mid1", "label": "Middle Top", "kind": "service", "rank": 1},
                {"id": "mid2", "label": "Middle Bot", "kind": "service", "rank": 1},
                {"id": "b", "label": "Sink", "kind": "data", "rank": 2},
            ],
            "edges": [
                {"from": "a", "to": "mid1"},
                {"from": "a", "to": "mid2"},
                {"from": "mid1", "to": "b"},
                {"from": "mid2", "to": "b"},
                {"from": "a", "to": "b"},
            ],
        }
        boxes = L.boxes_from_spec(spec)
        res, outcome, _ = C.layout_with_retry(spec, boxes)
        self.assertEqual(outcome.blocking, [])
        for edge in res.edges:
            self.assertEqual(L.nodes_hit_by_polyline(edge["points"], res.placed, {edge["from"], edge["to"]}), [])

    def test_straight_mode_uses_direct_two_point_chords_when_unobstructed(self):
        spec = _fanout_spec("LR", "straight")
        boxes = L.boxes_from_spec(spec)
        res, outcome, _ = C.layout_with_retry(spec, boxes)
        outcome = outcome.promote("showcase")
        self.assertEqual(outcome.blocking, [])
        for edge in res.edges:
            self.assertEqual(len(edge["points"]), 2)

    def test_readable_routing_preserves_curved_and_straight_modes(self):
        for mode in ("curved", "straight"):
            spec = _fanout_spec("LR", mode)
            ctx = L.P.resolve("doc-inline")
            boxes = L.boxes_from_spec(spec, presentation=ctx)
            res = L.layout(spec, boxes, presentation=ctx)
            refined = R.refine(spec, res, boxes, L, ctx)
            self.assertEqual(refined.edges, res.edges)


class BackendEdgeStyleEmissionTests(unittest.TestCase):
    def test_excalidraw_arrow_roundness_across_modes_and_short_leg_guard(self):
        long_edge = {"from": "a", "to": "b", "points": [[0.0, 0.0], [100.0, 0.0], [100.0, 80.0]]}
        cramped_edge = {"from": "a", "to": "b", "points": [[0.0, 0.0], [18.0, 0.0], [18.0, 80.0]]}

        rounded_long = E.arrow_element(long_edge, 0, {"edges": "rounded"})
        rounded_cramped = E.arrow_element(cramped_edge, 0, {"edges": "rounded"})
        curved_cramped = E.arrow_element(cramped_edge, 0, {"edges": "curved"})
        sharp_long = E.arrow_element(long_edge, 0, {"edges": "sharp"})
        straight_long = E.arrow_element(long_edge, 0, {"edges": "straight"})

        self.assertEqual(rounded_long["roundness"], {"type": 2})
        self.assertTrue(rounded_long["elbowed"])
        self.assertIsNone(rounded_cramped["roundness"])
        self.assertTrue(rounded_cramped["elbowed"])
        self.assertEqual(curved_cramped["roundness"], {"type": 2})
        self.assertFalse(curved_cramped["elbowed"])
        self.assertIsNone(sharp_long["roundness"])
        self.assertFalse(sharp_long["elbowed"])
        self.assertIsNone(straight_long["roundness"])
        self.assertFalse(straight_long["elbowed"])

    def test_icon_boxed_node_uses_left_aligned_text_with_zero_icon_overlap(self):
        icon_src = [{"id": "ic1", "type": "rectangle", "x": 0, "y": 0, "width": 32, "height": 32,
                     "strokeColor": "#000000", "backgroundColor": "transparent", "strokeWidth": 2,
                     "roughness": 1, "opacity": 100, "groupIds": [], "frameId": None,
                     "roundness": None, "seed": 1, "version": 1, "versionNonce": 1,
                     "isDeleted": False, "boundElements": None, "updated": 1, "link": None, "locked": False}]
        spec = {
            "type": "flow",
            "direction": "TB",
            "nodes": [
                {"id": "a", "label": "短标题", "detail": "这是一段很长的次要说明用于撑宽盒子校验左右对齐",
                 "kind": "service", "icon": "demo:ic"},
            ],
            "edges": [],
        }
        boxes = L.boxes_from_spec(spec, icon_sizes={"a": (28.0, 28.0)})
        res = L.layout(spec, boxes)
        els = E.node_elements(spec["nodes"][0], res.placed["a"], boxes["a"], [], [], icon_src=icon_src)
        icons_els = [e for e in els if e["id"].startswith("icon-")]
        texts = [e for e in els if e["type"] == "text"]
        self.assertTrue(icons_els and len(texts) == 2)
        icon_right = max(e["x"] + e["width"] for e in icons_els)
        for t in texts:
            self.assertEqual(t["textAlign"], "left")
            self.assertGreaterEqual(t["x"], icon_right + E.layout_gap() - 0.1)
        for ic in icons_els:
            self.assertEqual(ic["roughness"], 0)
            self.assertEqual(ic["strokeWidth"], E.icons.ICON_STROKE_WIDTH)

    def test_drawio_emits_matching_edge_routing_styles(self):
        expectations = {
            "rounded": ("edgeStyle=orthogonalEdgeStyle", "rounded=1", "arcSize=12"),
            "curved": ("curved=1",),
            "sharp": ("edgeStyle=orthogonalEdgeStyle", "rounded=0"),
            "straight": ("edgeStyle=none", "rounded=0"),
        }
        for mode, tokens in expectations.items():
            xml, _res, outcome, _ = D.emit(_fanout_spec("LR", mode), quality="showcase")
            self.assertTrue(xml, f"{mode}: {outcome.blocking}")
            root = ET.fromstring(xml)
            edge_cells = [c for c in root.iter("mxCell") if c.get("edge") == "1"]
            self.assertTrue(edge_cells)
            for cell in edge_cells:
                style = cell.get("style", "")
                for token in tokens:
                    self.assertIn(token, style, f"mode={mode}, style={style}")

    def test_mermaid_maps_edges_style_to_curve_config(self):
        cases = [
            ("LR", "rounded", "monotoneX"),
            ("TB", "rounded", "monotoneY"),
            ("LR", "curved", "basis"),
            ("LR", "sharp", "linear"),
            ("TB", "straight", "linear"),
        ]
        for direction, mode, expected_curve in cases:
            text = M.emit(_fanout_spec(direction, mode))
            self.assertIn(f'"curve": "{expected_curve}"', text, (direction, mode))

    def test_elbowed_fixed_segments_and_wide_title_and_region_backdrop(self):
        # 4+ point rounded orthogonal arrow gets fixedSegments locking interior segments;
        # 2-3 point or sharp/curved arrows get fixedSegments=None.
        edge4 = {"from": "a", "to": "b", "points": [[0, 0], [0, 60], [180, 60], [180, 140]]}
        a_round = E.arrow_element(edge4, 0, {"edges": "rounded"})
        self.assertTrue(a_round["elbowed"])
        self.assertEqual(a_round["fixedSegments"], [{"start": [0, 60], "end": [180, 60], "index": 2}])

        a_sharp = E.arrow_element(edge4, 0, {"edges": "sharp"})
        self.assertFalse(a_sharp["elbowed"])
        self.assertIsNone(a_sharp["fixedSegments"])

        edge3 = {"from": "a", "to": "b", "points": [[0, 0], [120, 0], [120, 90]]}
        a_l = E.arrow_element(edge3, 0, {"edges": "rounded"})
        self.assertTrue(a_l["elbowed"])
        self.assertIsNone(a_l["fixedSegments"])

        # Wide canvas title stays single line when max_width accommodates it
        long_title = "全链路登录选角初始化到智能问答执行总览"
        t_wide = E.title_element(long_title, max_width=1400.0)
        self.assertNotIn("\n", t_wide["text"])

        # Region title backdrop band sits above arrows in z-order
        spec = {
            "type": "flow",
            "title": long_title,
            "direction": "LR",
            "groups": [{"id": "g1", "label": "阶段一"}],
            "nodes": [
                {"id": "a", "label": "入口", "kind": "client", "group": "g1", "emphasis": "primary"},
                {"id": "b", "label": "核心处理", "kind": "service", "group": "g1", "emphasis": "primary"},
                {"id": "c", "label": "落库", "kind": "data", "group": "g1"},
            ],
            "edges": [
                {"from": "a", "to": "b"},
                {"from": "b", "to": "c", "kind": "data"},
            ],
        }
        scene, *_ = E.emit(spec)
        els = scene["elements"]
        arrow_indices = [idx for idx, el in enumerate(els) if el["type"] == "arrow"]
        rtitle_bg_indices = [idx for idx, el in enumerate(els) if el["id"].startswith("rtitle-bg-")]
        rlabel_indices = [idx for idx, el in enumerate(els) if el["id"].startswith("region-label-")]
        self.assertTrue(arrow_indices and rtitle_bg_indices and rlabel_indices)
        self.assertGreater(min(rtitle_bg_indices), max(arrow_indices))
        self.assertGreater(min(rlabel_indices), max(arrow_indices))

        # 3-tier arrow stroke width hierarchy: primary-primary (2.5), data/async (1.5)
        arrows_by_id = {el["id"]: el for el in els if el["type"] == "arrow"}
        ab = next(v for k, v in arrows_by_id.items() if "a-b" in k)
        bc = next(v for k, v in arrows_by_id.items() if "b-c" in k)
        self.assertEqual(ab["strokeWidth"], 2.5)
        self.assertEqual(bc["strokeWidth"], 1.5)

    def test_drawio_parity_stroke_hierarchy_title_backdrop_icons_and_parametric_labels(self):
        import xml.etree.ElementTree as ET
        import check_drawio as CKD

        long_title = "全链路登录选角初始化到智能问答执行总览"
        spec = {
            "type": "flow",
            "title": long_title,
            "direction": "LR",
            "style": {"corners": "round", "edges": "rounded", "stroke": "solid", "line": "straight"},
            "groups": [{"id": "g1", "label": "阶段一"}],
            "nodes": [
                {"id": "a", "label": "入口", "kind": "client", "group": "g1", "emphasis": "primary"},
                {"id": "d", "label": "是否有效？", "kind": "plain", "shape": "diamond", "group": "g1", "emphasis": "primary"},
                {"id": "b", "label": "核心处理", "kind": "service", "group": "g1", "emphasis": "primary"},
                {"id": "c", "label": "落库", "kind": "data", "group": "g1"},
            ],
            "edges": [
                {"from": "a", "to": "d"},
                {"from": "d", "to": "b", "label": "是"},
                {"from": "d", "to": "c", "label": "异步写库", "kind": "data"},
            ],
        }
        xml, _res, out, _ = D.emit(spec, scheme="classic", quality="showcase")
        self.assertTrue(xml)
        self.assertEqual(out.blocking, [])
        self.assertEqual(CKD.check_text(xml), [])

        root = ET.fromstring(xml)
        # 1) Title stays single-line on wide canvas, matching Excalidraw's wrap
        title_cell = root.find('.//mxCell[@id="diagram-title"]')
        self.assertIsNotNone(title_cell)
        self.assertNotIn("<br>", title_cell.get("value", ""))

        # 2) Region title has opaque backdrop fill (not fillColor=none)
        rlabel = root.find('.//mxCell[@id="region-label-g1"]')
        self.assertIsNotNone(rlabel)
        self.assertNotIn("fillColor=none", rlabel.get("style", ""))
        self.assertIn("fillColor=", rlabel.get("style", ""))

        # 3) 3-tier strokeWidth (1 data/async < 1.5 normal < 2 primary-primary) + orthogonal stability
        edges = {c.get("id"): c for c in root.iter("mxCell") if c.get("edge") == "1"}
        self.assertIn("strokeWidth=2", edges["e-0"].get("style", ""))
        self.assertIn("strokeWidth=2", edges["e-1"].get("style", ""))
        self.assertIn("strokeWidth=1", edges["e-2"].get("style", ""))
        for cell in edges.values():
            self.assertIn("jettySize=auto", cell.get("style", ""))
            self.assertIn("orthogonalLoop=1", cell.get("style", ""))
        # Diamond branch edges get parametric x near source (< 0) even on default fit preset
        e1_geom = edges["e-1"].find("mxGeometry")
        self.assertIsNotNone(e1_geom.get("x"))
        self.assertLess(float(e1_geom.get("x")), 0.0)

    def test_drawio_nonrectangular_icon_preserves_true_shape_via_child_cell(self):
        import json
        import os
        import tempfile
        import xml.etree.ElementTree as ET
        import check_drawio as CKD

        # Use a tiny inline-mocked icon library via temporary file
        lib = {
            "type": "excalidrawlib",
            "version": 2,
            "libraryItems": [{
                "id": "db-ic",
                "status": "published",
                "name": "DB",
                "elements": [
                    {"id": "r1", "type": "rectangle", "x": 0, "y": 0, "width": 20, "height": 20,
                     "strokeColor": "#1e293b", "backgroundColor": "transparent", "strokeWidth": 2},
                ],
            }],
        }
        with tempfile.TemporaryDirectory() as td:
            lib_path = os.path.join(td, "mini.excalidrawlib")
            with open(lib_path, "w", encoding="utf-8") as fh:
                json.dump(lib, fh)
            spec = {
                "type": "architecture",
                "direction": "LR",
                "style": {"corners": "sharp", "stroke": "dashed", "line": "sketch"},
                "nodes": [
                    {"id": "cli", "label": "客户端", "kind": "client", "icon": "DB"},
                    {"id": "srv", "label": "订单服务", "kind": "service", "icon": "DB"},
                    {"id": "db", "label": "订单库", "kind": "data", "icon": "DB"},
                ],
                "edges": [
                    {"from": "cli", "to": "srv"},
                    {"from": "srv", "to": "db", "kind": "data"},
                ],
            }
            xml, _res, out, _ = D.emit(spec, library=lib_path, quality="showcase")
            self.assertTrue(xml)
            self.assertEqual(out.blocking, [])
            self.assertEqual(CKD.check_text(xml), [])

            root = ET.fromstring(xml)
            # Round service node uses shape=label with left-aligned text + corners/stroke/line overrides
            srv_cell = root.find('.//UserObject[@id="n-srv"]/mxCell')
            srv_style = srv_cell.get("style", "")
            self.assertIn("shape=label", srv_style)
            self.assertIn("align=left", srv_style)
            self.assertIn("rounded=0", srv_style)
            self.assertIn("dashed=1", srv_style)
            self.assertIn("sketch=1", srv_style)

            # Ellipse (client) and cylinder (data) keep their TRUE shapes + child icon cells
            cli_cell = root.find('.//UserObject[@id="n-cli"]/mxCell')
            db_cell = root.find('.//UserObject[@id="n-db"]/mxCell')
            self.assertIn("ellipse", cli_cell.get("style", ""))
            self.assertNotIn("shape=label", cli_cell.get("style", ""))
            self.assertIn("shape=cylinder3", db_cell.get("style", ""))
            self.assertNotIn("shape=label", db_cell.get("style", ""))

            cli_icon = root.find('.//mxCell[@id="icon-cli"]')
            db_icon = root.find('.//mxCell[@id="icon-db"]')
            self.assertIsNotNone(cli_icon)
            self.assertEqual(cli_icon.get("parent"), "n-cli")
            self.assertIn("shape=image", cli_icon.get("style", ""))
            self.assertIsNotNone(db_icon)
            self.assertEqual(db_icon.get("parent"), "n-db")
            self.assertIn("shape=image", db_icon.get("style", ""))


if __name__ == "__main__":
    unittest.main()
