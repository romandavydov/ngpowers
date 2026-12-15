import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import tracker_detector


def _git(repo_dir: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    _ = proc


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.email", "test@example.com")
    _git(repo_dir, "config", "user.name", "Test User")


def _commit_file(repo_dir: Path, rel_path: str, content: str, message: str, commit_date: str = "2026-12-10T10:00:00Z") -> None:
    target = repo_dir / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo_dir, "add", rel_path)
    env = {"GIT_AUTHOR_DATE": commit_date, "GIT_COMMITTER_DATE": commit_date}
    import os
    merged_env = {**os.environ, **env}
    subprocess.run(
        ["git", "-C", str(repo_dir), "commit", "-m", message],
        capture_output=True,
        text=True,
        env=merged_env,
        check=True,
    )


class TrackerDetectorTests(unittest.TestCase):
    def _tmp_dir(self) -> Path:
        td = tempfile.TemporaryDirectory(prefix="ngp_trk_")
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def test_no_git_and_conventional_commits_detect_local_ephemeral_with_ngp_default(self):
        root = self._tmp_dir()
        proj = root / "CardMate"
        proj.mkdir()
        rep_no_git = tracker_detector.detect_tracker_topology(str(proj))
        self.assertFalse(rep_no_git["has_git"])
        self.assertEqual(rep_no_git["detected_mode"], "local_ephemeral")
        self.assertEqual(rep_no_git["recommended_config"]["tracker"]["default_prefix"], "NGP")
        self.assertEqual(rep_no_git["suggested_project_prefix"], "CM")
        self.assertEqual(len(rep_no_git["onboarding_questions"]), 2)

        # Conventional commits without issue keys (noise like UTF-8 / 152-FZ ignored)
        _init_git_repo(proj)
        _commit_file(proj, "README.md", "hello\n", "feat(core): initial setup with UTF-8 and 152-FZ guard")
        _commit_file(proj, "main.py", "print(1)\n", "fix(api): handle HTTP-2 timeout")
        rep_conv = tracker_detector.detect_tracker_topology(str(proj))
        self.assertTrue(rep_conv["has_git"])
        self.assertEqual(rep_conv["detected_mode"], "local_ephemeral")
        self.assertEqual(rep_conv["repos"][0]["conventional_commits"], 2)
        self.assertEqual(rep_conv["repos"][0]["active_prefixes"], [])

    def test_external_single_repo_detection(self):
        root = self._tmp_dir()
        _init_git_repo(root)
        _commit_file(root, "a.py", "1\n", "PROJ-41: init auth")
        _commit_file(root, "b.py", "2\n", "PROJ-42: add jwt")
        rep = tracker_detector.detect_tracker_topology(str(root))
        self.assertEqual(rep["detected_mode"], "external_single")
        self.assertEqual(rep["recommended_config"]["tracker"]["default_prefix"], "PROJ")
        self.assertEqual(rep["repos"][0]["active_prefixes"][0]["max_number"], 42)

    def test_polyrepo_per_component_detection(self):
        root = self._tmp_dir()
        (root / ".ngpowers").mkdir()
        (root / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ncomponents:\n  campus:\n    path: campus\n  legio:\n    path: legio\n",
            encoding="utf-8",
        )
        _init_git_repo(root / "campus")
        _commit_file(root / "campus", "c.go", "package main\n", "CMP-10: init")
        _commit_file(root / "campus", "d.go", "package main\n", "CMP-11: contracts")
        _init_git_repo(root / "legio")
        _commit_file(root / "legio", "l.rs", "fn main(){}\n", "LEG-20: deploy")
        _commit_file(root / "legio", "m.rs", "fn main(){}\n", "LEG-21: rollback")

        rep = tracker_detector.detect_tracker_topology(str(root))
        self.assertEqual(rep["detected_mode"], "polyrepo_per_component")
        self.assertEqual(rep["recommended_config"]["tracker"]["default_prefix"], "NGP")
        self.assertEqual(rep["recommended_config"]["components"]["campus"]["tracker_prefix"], "CMP")
        self.assertEqual(rep["recommended_config"]["components"]["legio"]["tracker_prefix"], "LEG")

    def test_monorepo_multi_tracker_and_legacy_prefix_detection(self):
        root = self._tmp_dir()
        _init_git_repo(root)
        _commit_file(root, "legacy.txt", "0\n", "OLD-99: legacy setup", commit_date="2026-01-01T10:00:00Z")
        _commit_file(root, "services/billing/a.py", "1\n", "PAY-10: invoice", commit_date="2026-12-01T10:00:00Z")
        _commit_file(root, "services/billing/b.py", "2\n", "PAY-11: refund", commit_date="2026-12-02T10:00:00Z")
        _commit_file(root, "services/auth/a.py", "1\n", "AUTH-5: login", commit_date="2026-12-03T10:00:00Z")
        _commit_file(root, "services/auth/b.py", "2\n", "AUTH-6: oauth", commit_date="2026-12-04T10:00:00Z")

        rep = tracker_detector.detect_tracker_topology(str(root))
        self.assertEqual(rep["detected_mode"], "monorepo_multi_tracker")
        self.assertIn("OLD", rep["recommended_config"]["tracker"]["legacy_prefixes"])
        comps = rep["recommended_config"].get("components", {})
        self.assertEqual(comps.get("services/billing", {}).get("tracker_prefix"), "PAY")
        self.assertEqual(comps.get("services/auth", {}).get("tracker_prefix"), "AUTH")

    def test_hybrid_polyrepo_cli_json(self):
        root = self._tmp_dir()
        (root / ".ngpowers").mkdir()
        (root / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ncomponents:\n  core:\n    path: core\n  portal:\n    path: portal\n",
            encoding="utf-8",
        )
        _init_git_repo(root / "core")
        _commit_file(root / "core", "a.py", "1\n", "CORE-7: engine")
        _commit_file(root / "core", "b.py", "2\n", "CORE-8: metrics")
        _init_git_repo(root / "portal")
        _commit_file(root / "portal", "index.ts", "export {}\n", "feat(ui): dashboard")

        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "tracker_detector.py"), "--project-root", str(root), "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        rep = json.loads(proc.stdout)
        self.assertEqual(rep["detected_mode"], "hybrid")
        self.assertEqual(rep["recommended_config"]["components"]["core"]["tracker_prefix"], "CORE")
        self.assertNotIn("portal", rep["recommended_config"].get("components", {}))


if __name__ == "__main__":
    unittest.main()
