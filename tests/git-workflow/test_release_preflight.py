#!/usr/bin/env python3
"""`release_preflight.py` 与 `git_state.py` 新增守卫的回归测试。"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.join(os.path.dirname(os.path.dirname(HERE)), "skills", os.path.basename(HERE))
SCRIPTS = os.path.join(SKILL, "scripts")


def _load(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"加载不了 {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


STATE = _load("git_state_ext", os.path.join(SCRIPTS, "git_state.py"))
PREFLIGHT = _load("release_preflight", os.path.join(SCRIPTS, "release_preflight.py"))


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_AUTHOR_NAME"] = "Test User"
    env["GIT_AUTHOR_EMAIL"] = "test@example.com"
    env["GIT_COMMITTER_NAME"] = "Test User"
    env["GIT_COMMITTER_EMAIL"] = "test@example.com"
    return env


class GitRepoCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="git-workflow-rel-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.env = _clean_env()

    def git(self, repo: str, *args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", repo, *args],
            env=self.env, capture_output=True, text=True, check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
        return proc.stdout

    def make_repo(self, name: str = "app") -> str:
        path = os.path.join(self.tmp, name)
        os.makedirs(path, exist_ok=True)
        self.git(path, "init", "-b", "main")
        self.git(path, "config", "user.name", "Test User")
        self.git(path, "config", "user.email", "test@example.com")
        self.write(path, "README.md", "# app\n")
        self.git(path, "add", "README.md")
        self.git(path, "commit", "-m", "chore: init")
        return path

    def write(self, repo: str, rel: str, content: str) -> str:
        full = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(content)
        return full


class TestRemoteUrlParsing(unittest.TestCase):
    def test_parses_ssh_scp_url(self) -> None:
        info = PREFLIGHT.parse_github_remote("git@github.com:acme/widget.git")
        self.assertEqual("https://github.com/acme/widget", info["repo_url"])
        self.assertEqual("https://github.com/acme/widget/actions", info["actions_url"])

    def test_parses_https_url_without_dot_git(self) -> None:
        info = PREFLIGHT.parse_github_remote("https://github.com/acme/widget")
        self.assertEqual("https://github.com/acme/widget", info["repo_url"])
        self.assertEqual("https://github.com/acme/widget/actions", info["actions_url"])

    def test_parses_ssh_scheme_url(self) -> None:
        info = PREFLIGHT.parse_github_remote("ssh://git@github.com/acme/widget.git")
        self.assertEqual("https://github.com/acme/widget", info["repo_url"])

    def test_non_github_remote_leaves_actions_empty(self) -> None:
        info = PREFLIGHT.parse_github_remote("git@gitlab.example.com:team/widget.git")
        self.assertEqual("non-github", info["host"])
        self.assertEqual("", info["actions_url"])
        self.assertEqual("", info["repo_url"])


class TestWorkflowTagDetection(unittest.TestCase):
    def test_block_list_on_push_tags(self) -> None:
        wf = """
name: Release
on:
  push:
    tags:
      - 'v*'
      - "release-*"
jobs:
  build:
    runs-on: ubuntu-latest
"""
        info = PREFLIGHT.inspect_workflow_text(wf, ".github/workflows/release.yml")
        self.assertTrue(info["triggers_on_tags"])
        self.assertEqual(["v*", "release-*"], info["tag_patterns"])
        self.assertEqual("Release", info["name"])

    def test_inline_list_and_quoted_on_key(self) -> None:
        wf = """
name: Publish
'on':
  push:
    tags: ['v*.*.*'] # semver tags
"""
        info = PREFLIGHT.inspect_workflow_text(wf, ".github/workflows/publish.yml")
        self.assertTrue(info["triggers_on_tags"])
        self.assertEqual(["v*.*.*"], info["tag_patterns"])

    def test_flow_mapping_on_push_tags(self) -> None:
        wf = "name: Fast\non: { push: { tags: ['v*'] } }\n"
        info = PREFLIGHT.inspect_workflow_text(wf, ".github/workflows/fast.yml")
        self.assertTrue(info["triggers_on_tags"])
        self.assertEqual(["v*"], info["tag_patterns"])

    def test_branches_only_or_tags_ignore_is_not_tag_triggered(self) -> None:
        wf = """
name: CI
on:
  push:
    branches: [main]
    tags-ignore:
      - 'v*'
  pull_request:
"""
        info = PREFLIGHT.inspect_workflow_text(wf, ".github/workflows/ci.yml")
        self.assertFalse(info["triggers_on_tags"])
        self.assertEqual([], info["tag_patterns"])


class TestReleasePreflightCollect(GitRepoCase):
    def test_first_release_without_tags_falls_back_cleanly(self) -> None:
        repo = self.make_repo()
        self.git(repo, "remote", "add", "origin", "git@github.com:acme/demo.git")
        data = PREFLIGHT.collect(repo, tag="v0.1.0")
        self.assertTrue(data["is_first_release"])
        self.assertEqual("", data["previous_tag"])
        self.assertEqual(1, data["commit_total"])
        self.assertEqual("https://github.com/acme/demo/commits/v0.1.0", data["compare_url"])
        self.assertFalse(data["target_tag_exists_local"])

    def test_collects_commits_since_previous_tag_and_workflows(self) -> None:
        repo = self.make_repo()
        self.git(repo, "remote", "add", "origin", "https://github.com/acme/demo.git")
        self.git(repo, "tag", "v1.0.0")
        self.write(repo, "a.txt", "1\n")
        self.git(repo, "add", "a.txt")
        self.git(repo, "commit", "-m", "feat: add alpha")
        self.write(repo, ".github/workflows/release.yml",
                   "name: Release\non:\n  push:\n    tags:\n      - 'v*'\n")
        self.git(repo, "add", ".github/workflows/release.yml")
        self.git(repo, "commit", "-m", "ci: add release workflow")

        data = PREFLIGHT.collect(repo, tag="v1.1.0")
        self.assertFalse(data["is_first_release"])
        self.assertEqual("v1.0.0", data["previous_tag"])
        self.assertEqual("v1.0.0..HEAD", data["commit_range"])
        self.assertEqual(2, data["commit_total"])
        self.assertEqual("https://github.com/acme/demo/compare/v1.0.0...v1.1.0", data["compare_url"])
        self.assertEqual("https://github.com/acme/demo/actions", data["remote"]["actions_url"])
        self.assertEqual(1, len(data["workflows"]["tag_triggered"]))

        # Verify CLI --json output and exit code 0
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = PREFLIGHT.main(["--repo", repo, "--tag", "v1.1.0", "--json"])
        self.assertEqual(0, code)
        parsed = json.loads(buf.getvalue())
        self.assertEqual("v1.0.0", parsed["previous_tag"])

    def test_detects_existing_local_tag(self) -> None:
        repo = self.make_repo()
        self.git(repo, "tag", "v1.0.0")
        data = PREFLIGHT.collect(repo, tag="v1.0.0")
        self.assertTrue(data["target_tag_exists_local"])
        self.assertTrue(bool(data["target_tag_commit"]))


class TestStateSubmoduleAndLargeFiles(GitRepoCase):
    def test_submodule_is_not_misreported_as_worktree(self) -> None:
        parent = self.make_repo("parent")
        child = self.make_repo("child")
        # Git requires protocol.file.allow=always for local file submodules
        proc = subprocess.run(
            ["git", "-C", parent, "-c", "protocol.file.allow=always",
             "submodule", "add", child, "libs/child"],
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stderr)
        sub_path = os.path.join(parent, "libs", "child")
        snap = STATE.snapshot(sub_path)
        self.assertTrue(snap["is_repo"])
        self.assertTrue(snap["branch"]["in_submodule"])
        self.assertFalse(snap["branch"]["in_worktree"])
        self.assertIn("[在子模块里]", STATE.render(snap))
        self.assertNotIn("[在 worktree 里]", STATE.render(snap))

    def test_large_files_warn_and_limit_classification(self) -> None:
        repo = self.make_repo("large")
        small = self.write(repo, "small.txt", "ok\n")
        big_warn = self.write(repo, "medium.bin", "x" * 200)
        big_limit = self.write(repo, "huge.bin", "y" * 500)
        self.assertTrue(os.path.isfile(small) and os.path.isfile(big_warn) and os.path.isfile(big_limit))

        entries = STATE.dirty_entries(repo)
        flagged = STATE.large_files(repo, entries, warn_bytes=150, limit_bytes=400)
        self.assertEqual(["huge.bin", "medium.bin"], [item["path"] for item in flagged])
        self.assertTrue(flagged[0]["exceeds_limit"])
        self.assertFalse(flagged[1]["exceeds_limit"])


if __name__ == "__main__":
    unittest.main()
