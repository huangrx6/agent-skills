#!/usr/bin/env python3
"""Generate one tool-free HTML candidate with the same brief for every skill revision."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CONTRACT = """
本轮只制作可编译的 source.html。答复只包含一个完整、显式闭合的 HTML 文档，
可以用 HTML 代码围栏。评测器在本地统一编译和导出，你无需交付其他文件。

画布基准 1600×900。每页是 body 的直接子元素：
<section class="slide" data-slide="1" data-title="播放器标题">…</section>。
连续编号，保留 slide 类，可加项目视觉类。把 CSS 放在 head 的 style 中。
只用文档内排印、CSS 和可选的内联 SVG。没有外链素材、远程字体或自定义脚本。
按需使用 data-reveal="fade|rise|wipe"、data-at、data-duration；
单位为秒，动画在该页 data-enter 内结束。时间轴由编译器提供。
需要可编辑表格时使用 HTML table。需要可编辑图表时在可见的 HTML 图形容器
加 data-pptx-chart JSON（type、title、categories、series；每个 series
含 name、values、可选 color；type 可以用 line 或 col）。容器仍需自己画出 HTML 图表。
""".strip()


def skill_text(revision: str) -> tuple[str, str]:
    if revision == "worktree":
        return (HERE.parent / "SKILL.md").read_text(encoding="utf-8"), revision
    commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "--verify", f"{revision}^{{commit}}"], text=True
    ).strip()
    content = subprocess.check_output(
        ["git", "-C", str(ROOT), "show", f"{commit}:skills/ppt-authoring/SKILL.md"], text=True
    )
    return content, commit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=sorted(p.stem for p in (HERE / "fixtures").glob("*.md")), required=True)
    parser.add_argument("--revision", required=True, help="Git revision or worktree")
    parser.add_argument("--model", required=True, help="Configured Pi provider/model")
    parser.add_argument("--thinking", default="low")
    parser.add_argument("--timeout", type=int, default=240, help="Seconds allowed for each generation")
    parser.add_argument("--out", type=Path, required=True, help="New candidate directory")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    instructions, revision = skill_text(args.revision)
    brief = (HERE / "fixtures" / (args.case + ".md")).read_text(encoding="utf-8")
    args.out.mkdir(parents=True)
    prompt = f"按以下制作说明完成用户材料。评测约定优先。\n\n{CONTRACT}\n\n--- 制作说明 ---\n{instructions}\n--- 用户材料 ---\n{brief}"
    (args.out / "prompt.txt").write_text(prompt, encoding="utf-8")
    started = time.monotonic()
    command = [
        "pi", "--offline", "--no-extensions", "--no-mcp", "--no-skills", "--no-context-files",
        "--no-prompt-templates", "--no-themes", "--no-tools", "--no-session", "--print",
        "--model", args.model, "--thinking", args.thinking, "--", prompt,
    ]
    try:
        result = subprocess.run(command, cwd=args.out, capture_output=True, text=True, timeout=args.timeout)
    except subprocess.TimeoutExpired:
        result = subprocess.CompletedProcess(command, 124, "", f"Model did not finish within {args.timeout} seconds.")
    report = {
        "case": args.case, "model": args.model, "thinking": args.thinking, "revision": revision,
        "skillSha256": hashlib.sha256(instructions.encode()).hexdigest(),
        "promptSha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "elapsedSeconds": round(time.monotonic() - started, 1), "timeoutSeconds": args.timeout,
        "returncode": result.returncode,
    }
    (args.out / "run.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if result.returncode:
        (args.out / "model-error.txt").write_text(result.stderr or result.stdout, encoding="utf-8")
        print(f"Model run failed ({result.returncode}): {args.out}")
        return 1
    matches = re.findall(r"(?:<!doctype html>\s*)?<html\b[\s\S]*?</html>", result.stdout, re.IGNORECASE)
    if len(matches) != 1:
        (args.out / "model-output.txt").write_text(result.stdout, encoding="utf-8")
        print(f"Need exactly one HTML document: {args.out}")
        return 1
    (args.out / "source.html").write_text(matches[0] + "\n", encoding="utf-8")
    print(f"Rendered source ready: {args.out / 'source.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
