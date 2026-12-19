#!/usr/bin/env python3
"""Unit and regression tests for PyPI metadata, ephemeral uvx copy safety, and doctor link checks."""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.cli import installer, installer_links, main as cli_main, run_tests
from ngpowers.core import config as core_config
from setup import _build_pypi_readme
from tests import wheel_smoke


class TestDistributionChecks(unittest.TestCase):
    def test_release_promotes_one_build_only_after_approval(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
        triggers = workflow.get("on", workflow.get(True))  # PyYAML treats "on" as true.
        self.assertIsNone(triggers["workflow_dispatch"])
        self.assertEqual(set(triggers["push"]), {"tags"})
        jobs = workflow["jobs"]
        self.assertEqual(set(jobs["publish-testpypi"]["needs"]),
                         {"validate-and-build", "smoke-test", "test-suite"})
        self.assertEqual(jobs["publish-pypi"]["needs"], "verify-testpypi")
        self.assertEqual(jobs["github-release"]["needs"], "verify-pypi")
        for index in ("testpypi", "pypi"):
            publish = jobs[f"publish-{index}"]
            self.assertIn("github.event_name == 'push'", publish["if"])
            self.assertIn("refs/tags/v", publish["if"])
            self.assertEqual(publish["environment"]["name"], index)
            self.assertIn("uv publish --trusted-publishing always", publish["steps"][-1]["run"])
            verify = jobs[f"verify-{index}"]
            self.assertEqual(verify["needs"], f"publish-{index}")
            self.assertTrue(verify["steps"][-1]["run"].endswith(f"--published {index}"))
            for job in (publish, verify, jobs["github-release"]):
                downloads = [step["with"]["name"] for step in job["steps"]
                             if step.get("uses", "").startswith("actions/download-artifact@")]
                self.assertEqual(downloads, ["ngpowers-release-dist"])
        approval = jobs["publish-pypi"]["steps"][0]["run"]
        self.assertIn("$GITHUB_RUN_ID/approvals", approval)
        self.assertIn('.state == "approved"', approval)
        self.assertIn('.name == "pypi"', approval)

    def test_empty_suite_fails_in_text_and_json(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(run_tests, "get_framework_root", return_value=root):
            for args in ([], ["--list"], ["--fast"], ["--integration"], ["--all"]):
                with self.subTest(args=args):
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        self.assertEqual(run_tests.main(args), 1)
                    self.assertEqual(out.getvalue(), "")
                    self.assertIn("source checkout", err.getvalue())
                    with redirect_stdout(out):
                        self.assertEqual(run_tests.main(args + ["--json"]), 1)
                    data = json.loads(out.getvalue())
                    self.assertFalse(data["passed"])
                    self.assertEqual(data["total_modules"], 0)
                    self.assertIn("ngpowers doctor", data["error"])

    def test_disallowed_members_in_both_formats(self):
        for prefix in ("", "ngpowers-2.3.0/"):
            for name in ("tests/test_cli.py", "pkg/__pycache__/x.pyc", ".git/config",
                         "share/ngpowers/.env", "nested/.venv/bin/python", "../outside"):
                with self.subTest(name=name), self.assertRaises(AssertionError):
                    wheel_smoke._check_members([prefix + name])
        wheel_smoke._check_members(["ngpowers/cli/run_tests.py", "share/ngpowers/.githooks/pre-commit"])

    def test_download_checks_both_files_and_rejects_mismatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "download"
            target.mkdir()
            names = ["ngpowers-1.tar.gz", "ngpowers-1-py3-none-any.whl"]
            for name in names:
                (root / name).write_bytes(name.encode())
            metadata = {"urls": [{"filename": n, "url": "https://example.org/" + n} for n in names]}

            def response(url, timeout):
                if url == "https://test.pypi.org/pypi/ngpowers/1/json":
                    return io.BytesIO(json.dumps(metadata).encode())
                return io.BytesIO(url.rsplit("/", 1)[1].encode())

            with mock.patch.object(wheel_smoke.urllib.request, "urlopen", side_effect=response):
                wheel_smoke._download_published("testpypi", "1", root, target)
                for name in names:
                    self.assertEqual((target / name).read_bytes(), name.encode())
                (root / names[1]).write_bytes(b"changed")
                with self.assertRaisesRegex(AssertionError, "SHA256 mismatch"):
                    wheel_smoke._download_published("testpypi", "1", root, target)


class TestPyPIReadme(unittest.TestCase):
    def render(self, markdown, ref=""):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "README.md"
            path.write_text(markdown, encoding="utf-8")
            result = _build_pypi_readme(path, github_ref=ref)
            self.assertEqual(path.read_text(encoding="utf-8"), markdown)
            return result

    def test_release_links_and_nested_image(self):
        tag = "v" + (ROOT / "VERSION").read_text().strip()
        self.assertEqual(
            self.render('[![demo](./demo.svg)](<docs/intro page.md#start>)', f"refs/tags/{tag}"),
            f"[![demo](https://raw.githubusercontent.com/romandavydov/ngpowers/{tag}/demo.svg)]"
            f"(https://github.com/romandavydov/ngpowers/blob/{tag}/docs/intro%20page.md#start)",
        )

    def test_non_release_links(self):
        for ref in ("", "refs/heads/master", "refs/tags/v0.0.0-invalid"):
            with self.subTest(ref=ref):
                self.assertEqual(
                    self.render('[doc](a b.md "Title")', ref),
                    '[doc](https://github.com/romandavydov/ngpowers/blob/master/a%20b.md "Title")',
                )

    def test_absolute_urls_and_code_are_preserved(self):
        markdown = (
            "[a](https://example.org) ![b](//example.org/i) [c](#part) [d](mailto:a@example.org)\n"
            "`[example](file)` and ``![code](file)``\n"
            "````md\n```\n[a](file)\n````\n~~~\n![b](file)\n~~~\n"
        )
        self.assertEqual(self.render(markdown), markdown)


def _build_minimal_wheel_share(target_share: Path) -> None:
    """Create a realistic minimal `share/ngpowers` asset tree without a `ngpowers/` code dir."""
    target_share.mkdir(parents=True, exist_ok=True)
    for manifest in ("VERSION", "plugin.json"):
        shutil.copy2(ROOT / manifest, target_share / manifest)

    for folder in ("rules", "templates", "agents", ".githooks"):
        shutil.copytree(ROOT / folder, target_share / folder, dirs_exist_ok=True)

    skills_dst = target_share / "skills"
    skills_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "skills" / "catalog.yml", skills_dst / "catalog.yml")
    for skill_name in (
        "ngpowers-agent-team",
        "ngpowers-coder",
        "ngpowers-git",
        "ngpowers-grill-me",
        "ngpowers-plan",
        "ngpowers-purpose",
        "ngpowers-run",
        "ngpowers-security-ciso",
        "ngpowers-verify",
    ):
        src_sk = ROOT / "skills" / skill_name
        if src_sk.is_dir():
            shutil.copytree(src_sk, skills_dst / skill_name, dirs_exist_ok=True)


class TestUvxPackagingAndDoctor(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_uvx_pkg_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_pyproject_metadata_for_pypi_and_pep639(self):
        pyproject_path = ROOT / "pyproject.toml"
        text = pyproject_path.read_text(encoding="utf-8")

        try:
            import tomllib
        except ImportError:  # pragma: no cover - Python < 3.11 fallback
            tomllib = None

        if tomllib is not None:
            data = tomllib.loads(text)
            project = data["project"]
            self.assertEqual(project["name"], "ngpowers")
            self.assertEqual(project["license"], "MIT")
            self.assertEqual(project["license-files"], ["LICENSE"])
            self.assertTrue(project.get("keywords"))
            classifiers = project.get("classifiers", [])
            self.assertTrue(classifiers)
            self.assertFalse(
                any(c.startswith("License ::") for c in classifiers),
                "PEP 639 forbids mixing SPDX `license` with `License ::` classifiers",
            )
            urls = project.get("urls", {})
            self.assertEqual(urls.get("Homepage"), "https://ngpowers.dev")
            self.assertEqual(urls.get("Documentation"), "https://docs.ngpowers.dev")
            self.assertEqual(urls.get("Repository"), "https://github.com/romandavydov/ngpowers")
            self.assertEqual(urls.get("Issues"), "https://github.com/romandavydov/ngpowers/issues")
            self.assertEqual(urls.get("Changelog"), "https://github.com/romandavydov/ngpowers/releases")
        else:
            for token in (
                'Homepage = "https://ngpowers.dev"',
                'Documentation = "https://docs.ngpowers.dev"',
                'Repository = "https://github.com/romandavydov/ngpowers"',
                'Issues = "https://github.com/romandavydov/ngpowers/issues"',
                'Changelog = "https://github.com/romandavydov/ngpowers/releases"',
                "keywords = [",
                "classifiers = [",
            ):
                self.assertIn(token, text)
            self.assertNotIn("License ::", text)

    def test_ephemeral_uvx_path_detection(self):
        self.assertTrue(
            core_config.is_ephemeral_uvx_path(
                r"C:\Users\dev\AppData\Local\uv\cache\archive-v0\abc123\share\ngpowers"
            )
        )
        self.assertTrue(
            core_config.is_ephemeral_uvx_path(
                "/home/dev/.cache/uv/environments-v2/ngpowers-deadbeef/share/ngpowers"
            )
        )
        self.assertTrue(
            core_config.is_ephemeral_uvx_path("/tmp/uv/builds-v0/ngpowers/share/ngpowers")
        )
        self.assertFalse(
            core_config.is_ephemeral_uvx_path(
                "/home/dev/.local/share/uv/tools/ngpowers/share/ngpowers"
            )
        )
        self.assertFalse(core_config.is_ephemeral_uvx_path(str(ROOT)))

        custom_cache = self.tmp / "custom_uv_cache"
        custom_cache.mkdir()
        target_inside = custom_cache / "ephemeral_env" / "share" / "ngpowers"
        with mock.patch.dict(os.environ, {"UV_CACHE_DIR": str(custom_cache)}):
            self.assertTrue(core_config.is_ephemeral_uvx_path(str(target_inside)))

    def test_ephemeral_uvx_install_copies_assets_and_survives_cache_clean(self):
        uv_cache_root = self.tmp / "uv" / "cache" / "environments-v2" / "ngpowers-xyz"
        share_root = uv_cache_root / "share" / "ngpowers"
        _build_minimal_wheel_share(share_root)

        proj = self.tmp / "user_project"
        (proj / ".git" / "hooks").mkdir(parents=True)

        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"FRAMEWORK_ROOT": str(share_root)}):
            with redirect_stdout(buf):
                res = installer.install_ngpowers(
                    str(proj),
                    selected_envs=["cursor", "antigravity", "claude"],
                    install_cli=False,
                    preset="pdlc-lite",
                    mcp_mode="resources",
                    quiet=False,
                )

        stdout_text = buf.getvalue()
        self.assertEqual(res["status"], "success")
        self.assertTrue(res["ephemeral_uvx"])
        self.assertEqual(res["asset_mode"], "copy")
        self.assertTrue(res.get("warnings"))
        self.assertIn("uv tool install ngpowers", stdout_text)

        # Ensure zero symlinks/junctions were created across .ngpowers and IDE directories
        for env_sub in (".ngpowers", ".cursor", ".agents", ".claude"):
            base = proj / env_sub
            self.assertTrue(base.is_dir(), f"Missing {env_sub}")
            for root_dir, dirs, _files in os.walk(base):
                for d_name in dirs:
                    cand = os.path.join(root_dir, d_name)
                    self.assertFalse(
                        installer_links.is_junction_or_symlink(cand),
                        f"Expected materialized copy, found symlink/junction: {cand}",
                    )

        # Ensure ephemeral cache paths were never baked into hooks, MCP configs, or config.yml
        cache_marker = "environments-v2"
        pre_commit_text = (proj / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")
        self.assertNotIn(cache_marker, pre_commit_text)
        self.assertIn("uv tool install ngpowers", pre_commit_text)

        vscode_mcp = json.loads((proj / ".vscode" / "mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(vscode_mcp["mcpServers"]["ngpowers-triage"]["command"], "ngpowers")
        self.assertNotIn(cache_marker, json.dumps(vscode_mcp))

        run_hook_name = "run_hook.cmd" if os.name == "nt" else "run_hook.sh"
        run_hook_text = (proj / ".agents" / "plugins" / "ngpowers-mcp" / run_hook_name).read_text(encoding="utf-8")
        self.assertNotIn(cache_marker, run_hook_text)
        self.assertIn("ngpowers agy-hooks", run_hook_text)

        cfg_data = yaml.safe_load((proj / ".ngpowers" / "config.yml").read_text(encoding="utf-8"))
        self.assertEqual(cfg_data["paths"].get("install_mode"), "ephemeral_uvx_copy")
        self.assertNotIn(cache_marker, cfg_data["paths"].get("framework_root", ""))

        # Simulate `uv cache clean` by deleting the ephemeral cache completely
        shutil.rmtree(uv_cache_root)
        self.assertFalse(share_root.exists())

        # Copied assets must remain readable and valid
        self.assertTrue((proj / ".ngpowers" / "skills" / "ngpowers-coder" / "SKILL.md").is_file())
        self.assertTrue((proj / ".ngpowers" / "rules" / "ngpowers" / "RULES.md").is_file())
        self.assertTrue((proj / ".ngpowers" / "templates" / "config.yml").is_file())
        self.assertTrue((proj / ".cursor" / "rules" / "ngpowers" / "RULES.md").is_file())
        self.assertTrue((proj / ".agents" / "rules" / "ngpowers" / "RULES.md").is_file())

        link_report = installer_links.inspect_env_links(str(proj))
        self.assertEqual(link_report["broken_links"], [])
        self.assertEqual(link_report["ephemeral_links"], [])

        # Preserve custom user files on uninstall while removing NGPowers managed copies
        custom_rule = proj / ".ngpowers" / "rules" / "custom_team.md"
        custom_rule.write_text("# Keep custom rule\n", encoding="utf-8")
        custom_skill = proj / ".cursor" / "skills" / "team-custom" / "SKILL.md"
        custom_skill.parent.mkdir(parents=True, exist_ok=True)
        custom_skill.write_text("# Keep custom skill\n", encoding="utf-8")

        # Re-create empty share root for uninstall's framework reference and run uninstall
        _build_minimal_wheel_share(share_root)
        with mock.patch.dict(os.environ, {"FRAMEWORK_ROOT": str(share_root)}):
            installer.uninstall_ngpowers(str(proj))

        self.assertFalse((proj / ".ngpowers" / "skills" / "ngpowers-coder").exists())
        self.assertFalse((proj / ".cursor" / "rules" / "ngpowers").exists())
        self.assertTrue(custom_rule.is_file())
        self.assertTrue(custom_skill.is_file())

    def test_doctor_supports_wheel_layout_and_detects_broken_and_ephemeral_links(self):
        wheel_share = self.tmp / "tools" / "ngpowers" / "share" / "ngpowers"
        _build_minimal_wheel_share(wheel_share)

        proj = self.tmp / "wheel_proj"
        (proj / ".git" / "hooks").mkdir(parents=True)

        with mock.patch.dict(os.environ, {"FRAMEWORK_ROOT": str(wheel_share)}):
            installer.install_ngpowers(
                str(proj),
                selected_envs=["cursor"],
                install_cli=False,
                preset="pdlc-lite",
                quiet=True,
            )

            # Doctor should pass framework_root check even without <fw>/ngpowers/ directory
            out_ok = io.StringIO()
            with redirect_stdout(out_ok):
                rc_ok = cli_main.run_doctor(target_dir=str(proj), as_json=True)
            rep_ok = json.loads(out_ok.getvalue())
            fw_check = next(c for c in rep_ok["checks"] if c["check"] == "framework_root")
            self.assertEqual(fw_check["status"], "ok")
            links_check = next(c for c in rep_ok["checks"] if c["check"] == "environment_links")
            self.assertEqual(links_check["broken_links"], [])
            self.assertEqual(links_check["ephemeral_links"], [])
            self.assertEqual(rc_ok, 0)

            # Simulate an ephemeral link in .cursor/skills/
            eph_target = self.tmp / "uv" / "archive-v0" / "pkg" / "skills" / "ngpowers-git"
            eph_target.mkdir(parents=True)
            (eph_target / "SKILL.md").write_text("---\nname: ngpowers-git\n---\n", encoding="utf-8")
            eph_link = proj / ".cursor" / "skills" / "ngpowers-git"
            installer_links.create_symlink(str(eph_target), str(eph_link), is_dir=True)

            out_eph = io.StringIO()
            with redirect_stdout(out_eph):
                cli_main.run_doctor(target_dir=str(proj), as_json=True)
            rep_eph = json.loads(out_eph.getvalue())
            links_eph = next(c for c in rep_eph["checks"] if c["check"] == "environment_links")
            self.assertEqual(links_eph["status"], "warning")
            self.assertTrue(links_eph["ephemeral_links"])

            # Delete ephemeral target -> link becomes dangling -> doctor must report error & exit 1
            shutil.rmtree(eph_target)
            out_broken = io.StringIO()
            with redirect_stdout(out_broken):
                rc_broken = cli_main.run_doctor(target_dir=str(proj), as_json=True)
            rep_broken = json.loads(out_broken.getvalue())
            links_broken = next(c for c in rep_broken["checks"] if c["check"] == "environment_links")
            self.assertEqual(rc_broken, 1)
            self.assertEqual(rep_broken["status"], "unhealthy")
            self.assertEqual(links_broken["status"], "error")
            self.assertTrue(any("ngpowers-git" in b["path"] for b in links_broken["broken_links"]))


if __name__ == "__main__":
    unittest.main()
