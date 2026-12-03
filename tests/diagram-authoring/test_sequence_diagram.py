"""Tests for native sequence diagram support across layout and all three backends."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "diagram-authoring"
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))

import check_drawio
import check_semantics
import emit_drawio
import emit_excalidraw
import emit_mermaid
import guide
import layout
import validate_spec

GOLDEN = SKILL / "examples" / "sequence" / "source.diagram.json"


def sample_sequence_spec() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


class TestSequenceValidationAndSemantics(unittest.TestCase):
    def test_sequence_allows_self_calls_while_flow_rejects_them(self):
        seq = {
            "type": "sequence",
            "title": "自调用校验",
            "nodes": [
                {"id": "a", "label": "网关", "kind": "service"},
                {"id": "b", "label": "订单服务", "kind": "service"},
            ],
            "edges": [
                {"from": "a", "to": "a", "label": "校验签名"},
                {"from": "a", "to": "b", "label": "转发请求"},
            ],
        }
        self.assertEqual(validate_spec.validate(seq).errors, [])

        flow = dict(seq, type="flow")
        issues = validate_spec.validate(flow)
        self.assertTrue(any(err.get("code") == "SELF_LOOP" for err in issues.errors))

    def test_unlabeled_sequence_message_triggers_semantic_warning(self):
        spec = {
            "type": "sequence",
            "nodes": [
                {"id": "a", "label": "A", "kind": "client"},
                {"id": "b", "label": "B", "kind": "service"},
            ],
            "edges": [{"from": "a", "to": "b"}],
        }
        findings = check_semantics.check(spec)
        codes = {item["code"] for item in findings}
        self.assertIn("semantic/unlabeled-message", codes)

        spec["edges"][0]["label"] = "发起调用"
        clean_codes = {item["code"] for item in check_semantics.check(spec)}
        self.assertNotIn("semantic/unlabeled-message", clean_codes)

    def test_guide_recommends_sequence(self):
        for prompt in ("画 API 调用时序图", "微服务交互 sequence diagram"):
            res = guide.recommend(prompt)
            self.assertEqual(res["recommended"], "sequence")


class TestSequenceLayout(unittest.TestCase):
    def test_chronological_rows_actor_order_and_self_loop(self):
        spec = sample_sequence_spec()
        node_ids = [n["id"] for n in spec["nodes"]]
        boxes = {n["id"]: layout.Box(width=180.0, height=72.0) for n in spec["nodes"]}
        res = layout.layout(spec, boxes, {})

        self.assertEqual(res.direction, "SEQUENCE")
        self.assertEqual(res.crossings, 0)

        # Actors stay strictly left-to-right in declaration order.
        xs = [res.placed[nid].x for nid in node_ids]
        self.assertEqual(xs, sorted(xs))
        self.assertEqual(len(set(xs)), len(node_ids))

        # Messages step strictly downward in edge declaration order.
        row_ys = [route["points"][0][1] for route in res.edges]
        for prev_y, cur_y in zip(row_ys, row_ys[1:]):
            self.assertGreater(cur_y, prev_y)

        # Self-call edge (gw -> gw) routes as a 4-point right-side loop.
        self_routes = [r for r in res.edges if r["from"] == r["to"]]
        self.assertEqual(len(self_routes), 1)
        pts = self_routes[0]["points"]
        self.assertEqual(len(pts), 4)
        self.assertGreater(pts[1][0], pts[0][0])
        self.assertEqual(pts[1][0], pts[2][0])
        self.assertEqual(pts[0][0], pts[3][0])
        self.assertGreater(pts[3][1], pts[0][1])

        # Lifeline bottom sits below the last message.
        bottom = layout.sequence_lifeline_bottom(res.placed, res.edges)
        self.assertGreater(bottom, max(pt[1] for r in res.edges for pt in r["points"]))


class TestSequenceBackends(unittest.TestCase):
    def test_excalidraw_emits_lifelines_aligned_groups_and_clear_multihop_labels(self):
        spec = sample_sequence_spec()
        scene, _res, outcome, _adjustments = emit_excalidraw.emit(spec, quality="showcase")
        self.assertEqual(outcome.blocking, [])

        elems = scene["elements"]
        lifelines = [e for e in elems if str(e.get("id", "")).startswith("lifeline-")]
        self.assertEqual(len(lifelines), len(spec["nodes"]))
        for lf in lifelines:
            self.assertEqual(lf["strokeStyle"], "dashed")

        # Sequence message arrows are horizontal/self-loop and unbound from actor boxes.
        arrows = [e for e in elems if e.get("type") == "arrow"]
        self.assertEqual(len(arrows), len(spec["edges"]))
        for arr in arrows:
            self.assertIsNone(arr["startBinding"])
            self.assertIsNone(arr["endBinding"])

        # Participant group rectangles share the exact same top and bottom coordinates.
        regions = [
            e for e in elems
            if e.get("type") == "rectangle" and str(e.get("id", "")).startswith("region-")
        ]
        self.assertEqual(len(regions), len(spec["groups"]))
        tops = {round(r["y"], 1) for r in regions}
        bottoms = {round(r["y"] + r["height"], 1) for r in regions}
        self.assertEqual(len(tops), 1)
        self.assertEqual(len(bottoms), 1)

        # Multi-hop message label ("6. 发布 OrderCreated 事件") avoids intermediate lifeline x.
        lifeline_xs = sorted(lf["x"] for lf in lifelines)
        db_x = lifeline_xs[3]  # 订单库 lifeline between 订单服务 and 消息队列
        multihop_labels = [
            e for e in elems
            if e.get("type") == "text" and "OrderCreated" in e.get("text", "")
        ]
        self.assertEqual(len(multihop_labels), 1)
        lbl = multihop_labels[0]
        left, right = lbl["x"], lbl["x"] + lbl["width"]
        self.assertFalse(left - 2 <= db_x <= right + 2)

    def test_drawio_emits_valid_sequence_xml(self):
        import xml.etree.ElementTree as ET
        spec = sample_sequence_spec()
        xml_text, _res, outcome, _adjustments = emit_drawio.emit(spec, scheme="classic", quality="showcase")
        self.assertEqual(outcome.blocking, [])
        self.assertEqual(check_drawio.check_text(xml_text), [])
        self.assertIn("lifeline-", xml_text)
        self.assertIn("sourcePoint", xml_text)
        self.assertIn("targetPoint", xml_text)

        root = ET.fromstring(xml_text)
        # Self-call edge (index 1: gw -> gw) aligns label cleanly to the right of the loop
        self_edge = root.find('.//mxCell[@id="e-1"]')
        self.assertIn("align=left", self_edge.get("style", ""))
        self.assertIn("verticalAlign=middle", self_edge.get("style", ""))
        # Multi-hop async message (index 5: order_svc -> mq across order_db) shifts label off center
        # and uses auxiliary thin stroke (1) while sync request (index 0) uses normal stroke (1.5)
        sync_edge = root.find('.//mxCell[@id="e-0"]')
        self.assertIn("strokeWidth=1.5", sync_edge.get("style", ""))
        multihop_edge = root.find('.//mxCell[@id="e-5"]')
        self.assertIn("strokeWidth=1", multihop_edge.get("style", ""))
        mh_geom = multihop_edge.find("mxGeometry")
        self.assertIsNotNone(mh_geom.get("x"))
        self.assertGreater(abs(float(mh_geom.get("x"))), 0.2)

    def test_mermaid_emits_native_sequence_diagram(self):
        spec = sample_sequence_spec()
        mmd = emit_mermaid.emit(spec)
        self.assertIn("sequenceDiagram", mmd)
        self.assertIn("box ", mmd)
        self.assertIn("participant ", mmd)
        self.assertIn("->>", mmd)
        self.assertIn("-->>", mmd)
        self.assertIn("Note over ", mmd)


if __name__ == "__main__":
    unittest.main()
