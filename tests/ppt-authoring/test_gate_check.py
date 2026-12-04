import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "skills/ppt-authoring/scripts/gate_check.py"
SPEC = importlib.util.spec_from_file_location("gate_check", SCRIPT)
gate_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate_check)


class StyleConfirmationTest(unittest.TestCase):
    def test_confirms_theme_before_rendering_and_tracks_selected_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            record = root / "design.md"
            pending = (
                "## 视觉主题与配色\n- 视觉主题：纸面编辑\n- 配色：\n- 确认依据：待确认\n"
                "\n## 样页选择\n- 选定版本：\n"
            )
            record.write_text(pending, encoding="utf-8")
            missing = gate_check.evidence_problems(root, "G2")
            self.assertEqual(len(missing), 2)
            self.assertTrue(any("「配色」" in issue for issue in missing))
            self.assertTrue(any("「确认依据」" in issue for issue in missing))

            confirmed = pending.replace("配色：\n", "配色：暖白底、深青强调\n")
            confirmed = confirmed.replace("待确认", "用户确认主题和色板")
            record.write_text(confirmed, encoding="utf-8")
            self.assertEqual(gate_check.evidence_problems(root, "G2"), [])
            self.assertTrue(any("选定的版本" in issue for issue in gate_check.evidence_problems(root, "G3")))

            record.write_text(confirmed.replace("选定版本：\n", "选定版本：B\n"), encoding="utf-8")
            self.assertFalse(any("选定的版本" in issue for issue in gate_check.evidence_problems(root, "G3")))

    def test_recognizes_older_approved_records(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "design.md").write_text("## 参考拆解\n已摘取视觉关系\n- 用户依据：沿用批准的参考\n", encoding="utf-8")
            (root / "refs").mkdir()
            (root / "refs" / "source.txt").touch()
            self.assertEqual(gate_check.evidence_problems(root, "G2"), [])
