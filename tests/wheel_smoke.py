#!/usr/bin/env python3
"""
Cross-platform clean-room wheel & uvx smoke test for NGPowers.

Validates:
1. Built sdist (.tar.gz) and wheel (.whl) contain all required package and share/ngpowers assets.
2. Persistent `uv tool install <wheel>` works outside the repository on Windows and Linux.
3. Ephemeral `uvx --from <wheel> ngpowers init` materializes local copies (zero uv-cache links),
   emits a clear warning, avoids embedding cache paths into hooks, and survives `uv cache clean`.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Dict, List


REQUIRED_WHEEL_ASSETS = (
    "ngpowers/contracts/telemetry/telemetry-v1.schema.json",
    "ngpowers/contracts/telemetry/error-taxonomy-v1.json",
    "share/ngpowers/VERSION",
    "share/ngpowers/plugin.json",
    "share/ngpowers/skills/catalog.yml",
    "share/ngpowers/templates/config.yml",
    "share/ngpowers/rules/ngpowers/RULES.md",
    "share/ngpowers/agents/ngpowers-backend-dev.md",
    "share/ngpowers/.githooks/pre-commit",
)

REQUIRED_SDIST_SUFFIXES = (
    "/ngpowers/contracts/telemetry/telemetry-v1.schema.json",
    "/ngpowers/contracts/telemetry/error-taxonomy-v1.json",
    "/VERSION",
    "/plugin.json",
    "/LICENSE",
    "/README.md",
    "/skills/catalog.yml",
    "/templates/config.yml",
    "/rules/ngpowers/RULES.md",
    "/agents/ngpowers-backend-dev.md",
    "/.githooks/pre-commit",
)


def _run(cmd: List[str], cwd: Path, env: Dict[str, str], check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def _is_link(path: Path) -> bool:
    if os.path.islink(path):
        return True
    if hasattr(os.path, "isjunction") and os.path.isjunction(path):
        return True
    if sys.platform == "win32":
        try:
            st = os.lstat(path)
            if hasattr(st, "st_file_attributes") and (st.st_file_attributes & 0x400):
                return True
        except OSError:
            pass
    return False


def _check_members(names):
    forbidden = {"tests", ".git", ".github", ".venv", "__pycache__", ".pytest_cache",
                 ".ngpowers", ".env", "node_modules", ".idea", ".vscode", ".cursor"}
    for name in names:
        parts = name.replace("\\", "/").lower().split("/")
        if (forbidden.intersection(parts) or ".." in parts or parts[0] == ""
                or parts[-1].endswith((".pyc", ".pyo", ".pem", ".key", ".sqlite", ".db"))
                or parts[-1].startswith(".env.")):
            raise AssertionError(f"Unexpected distribution member: {name}")


def _verify_archives(dist_dir: Path, expected_version: str) -> Path:
    wheel_path = dist_dir / f"ngpowers-{expected_version}-py3-none-any.whl"
    sdist_path = dist_dir / f"ngpowers-{expected_version}.tar.gz"
    files = {p for p in dist_dir.iterdir() if p.name != ".gitignore"}
    if files != {wheel_path, sdist_path}:
        raise AssertionError(f"Expected only the wheel and sdist for {expected_version}: {files}")

    with zipfile.ZipFile(wheel_path, "r") as zf:
        names = zf.namelist()
        _check_members(names)
        if not any(n.startswith("ngpowers/cli/main.py") for n in names):
            raise AssertionError("Wheel is missing ngpowers/cli/main.py")
        for req in REQUIRED_WHEEL_ASSETS:
            if not any(n.endswith(req) for n in names):
                raise AssertionError(f"Wheel is missing required asset: {req}")

    with tarfile.open(sdist_path, "r:gz") as tf:
        s_names = [m.name for m in tf.getmembers()]
        _check_members(s_names)
        for suffix in REQUIRED_SDIST_SUFFIXES:
            if not any(n.endswith(suffix) for n in s_names):
                raise AssertionError(f"Sdist is missing required file suffix: {suffix}")

    print(f"[OK] Verified wheel ({wheel_path.name}) & sdist ({sdist_path.name}) for v{expected_version}")
    return wheel_path


def _download_published(index, version, dist_dir, target):
    """Fetch exact archives from one index. Never resolve dependencies there."""
    host = {"testpypi": "test.pypi.org", "pypi": "pypi.org"}[index]
    url = f"https://{host}/pypi/ngpowers/{version}/json"
    for attempt in range(12):
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                urls = {item["filename"]: item["url"] for item in json.load(response)["urls"]}
            for archive in dist_dir.glob("ngpowers-*"):
                if archive.name not in urls:
                    break
                with urllib.request.urlopen(urls[archive.name], timeout=30) as response:
                    data = response.read()
                if hashlib.sha256(data).digest() != hashlib.sha256(archive.read_bytes()).digest():
                    raise AssertionError(f"Published SHA256 mismatch: {archive.name}")
                (target / archive.name).write_bytes(data)
            else:
                return
        except urllib.error.HTTPError as exc:
            if exc.code != 404 and exc.code < 500:
                raise
        except (urllib.error.URLError, TimeoutError):
            pass
        if attempt < 11:
            time.sleep(10)
    raise RuntimeError(f"Could not retrieve both ngpowers {version} archives from {host}")


def _check_install(archive, version, work_dir, env):
    # A separate environment for each format catches missing build inputs in the sdist.
    prefix = work_dir / ("wheel" if archive.suffix == ".whl" else "source")
    scripts = prefix / ("Scripts" if os.name == "nt" else "bin")
    _run(["uv", "venv", str(prefix)], work_dir, env)
    _run(["uv", "pip", "install", "--python", str(prefix), str(archive)], work_dir, env)
    for name in ("ngpowers", "ngp"):
        cli = str(scripts / (name + (".exe" if os.name == "nt" else "")))
        if _run([cli, "--version"], work_dir, env).stdout.strip() != f"ngpowers {version}":
            raise AssertionError(f"Unexpected {name} version from {archive.name}")
    _run([cli, "help", "test"], work_dir, env)
    _run([cli, "test", "--help"], work_dir, env)
    result = _run([cli, "test", "--all", "--json"], work_dir, env, check=False)
    report = json.loads(result.stdout)
    if result.returncode != 1 or report["passed"] or report["total_modules"] or not report["error"]:
        raise AssertionError(f"Unexpected installed test result: {report}")
    print(f"[OK] Installed and checked {archive.name}")


def _clean_env(tool_dir: Path, bin_dir: Path, cache_dir: Path) -> Dict[str, str]:
    env = dict(os.environ)
    for key in ("FRAMEWORK_ROOT", "NGPOWERS_ROOT", "PROJECT_ROOT", "PYTHONPATH", "VIRTUAL_ENV"):
        env.pop(key, None)
    env["UV_TOOL_DIR"] = str(tool_dir)
    env["UV_TOOL_BIN_DIR"] = str(bin_dir)
    env["UV_CACHE_DIR"] = str(cache_dir)
    env["NGPOWERS_DISABLE_TELEMETRY"] = "1"
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    return env


def run_smoke(dist_dir: Path, expected_version: str) -> None:
    wheel_path = _verify_archives(dist_dir, expected_version)

    # Keep uv's nested sdist build paths below MAX_PATH on Windows.
    tmp_root = Path(tempfile.mkdtemp(prefix="n"))
    try:
        tool_dir = tmp_root / "uv_tools"
        bin_dir = tmp_root / "uv_bin"
        cache_dir = tmp_root / "c"
        work_dir = tmp_root / "workspace"
        for d in (tool_dir, bin_dir, cache_dir, work_dir):
            d.mkdir(parents=True, exist_ok=True)

        env = _clean_env(tool_dir, bin_dir, cache_dir)
        _check_install(wheel_path, expected_version, work_dir, env)
        _check_install(dist_dir / f"ngpowers-{expected_version}.tar.gz", expected_version, work_dir, env)
        exe_name = "ngpowers.exe" if sys.platform == "win32" else "ngpowers"
        ngp_bin = bin_dir / exe_name

        # Scenario A: Persistent install via `uv tool install`
        _run(["uv", "tool", "install", "--force", str(wheel_path)], cwd=work_dir, env=env)
        if not ngp_bin.is_file():
            raise AssertionError(f"Expected CLI binary at {ngp_bin}")

        ver_out = _run([str(ngp_bin), "--version"], cwd=work_dir, env=env).stdout.strip()
        if expected_version not in ver_out:
            raise AssertionError(f"Unexpected --version output: {ver_out!r}, expected {expected_version!r}")

        list_out = _run([str(ngp_bin), "list"], cwd=work_dir, env=env).stdout
        if "installer" not in list_out or "Available NGPowers Modules (0)" in list_out:
            raise AssertionError(f"'ngpowers list' failed inside wheel install:\n{list_out}")

        proj_a = work_dir / "proj_persistent"
        proj_a.mkdir()
        _run(["git", "init"], cwd=proj_a, env=env)

        _run(
            [
                str(ngp_bin),
                "init",
                "--dir",
                str(proj_a),
                "--preset",
                "pdlc-lite",
                "--env",
                "cursor",
                "antigravity",
                "--non-interactive",
            ],
            cwd=proj_a,
            env=env,
        )

        doc_a = _run([str(ngp_bin), "doctor", "--dir", str(proj_a), "--json"], cwd=proj_a, env=env)
        rep_a = json.loads(doc_a.stdout)
        if rep_a.get("status") != "healthy":
            raise AssertionError(f"Scenario A doctor unhealthy: {json.dumps(rep_a, indent=2)}")
        links_a = next(c for c in rep_a["checks"] if c["check"] == "environment_links")
        if links_a.get("broken_links"):
            raise AssertionError(f"Scenario A broken_links non-empty: {links_a['broken_links']}")

        _run([str(ngp_bin), "update", "--dir", str(proj_a), "--quiet"], cwd=proj_a, env=env)
        _run([str(ngp_bin), "uninstall", "--dir", str(proj_a)], cwd=proj_a, env=env)
        print("[OK] Scenario A passed (`uv tool install` -> init -> doctor -> update -> uninstall)")

        # Scenario B: Ephemeral `uvx` run + `uv cache clean` survival
        uvx_cache = tmp_root / "uvx_ephemeral_cache"
        uvx_bin_empty = tmp_root / "empty_bin"
        uvx_cache.mkdir(parents=True, exist_ok=True)
        uvx_bin_empty.mkdir(parents=True, exist_ok=True)
        uvx_env = _clean_env(tmp_root / "uvx_tools", uvx_bin_empty, uvx_cache)
        # Ensure persistent ngpowers binary from Scenario A is NOT picked up on PATH during uvx
        uvx_env["PATH"] = os.pathsep.join(
            p for p in uvx_env.get("PATH", "").split(os.pathsep) if Path(p) != bin_dir
        )

        proj_b = work_dir / "proj_uvx"
        proj_b.mkdir()
        _run(["git", "init"], cwd=proj_b, env=uvx_env)

        uvx_res = _run(
            [
                "uvx",
                "--from",
                str(wheel_path),
                "ngpowers",
                "init",
                "--dir",
                str(proj_b),
                "--preset",
                "pdlc-lite",
                "--env",
                "cursor",
                "antigravity",
                "--non-interactive",
            ],
            cwd=proj_b,
            env=uvx_env,
        )
        if "uv tool install ngpowers" not in uvx_res.stdout:
            raise AssertionError(f"Expected uvx warning in stdout, got:\n{uvx_res.stdout}")

        for env_sub in (".ngpowers", ".cursor", ".agents"):
            base = proj_b / env_sub
            for root_dir, dirs, _files in os.walk(base):
                for d_name in dirs:
                    cand = Path(root_dir) / d_name
                    if _is_link(cand):
                        raise AssertionError(f"Ephemeral uvx created unexpected link/junction: {cand}")

        pre_commit = (proj_b / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")
        if str(uvx_cache) in pre_commit:
            raise AssertionError("Ephemeral uvx cache path leaked into .git/hooks/pre-commit")

        # Clean uvx cache completely and verify workspace assets still survive
        _run(["uv", "cache", "clean"], cwd=work_dir, env=uvx_env)
        shutil.rmtree(uvx_cache, ignore_errors=True)

        for must_exist in (
            proj_b / ".ngpowers" / "skills" / "ngpowers-coder" / "SKILL.md",
            proj_b / ".ngpowers" / "rules" / "ngpowers" / "RULES.md",
            proj_b / ".ngpowers" / "templates" / "config.yml",
            proj_b / ".cursor" / "rules" / "ngpowers" / "RULES.md",
            proj_b / ".agents" / "rules" / "ngpowers" / "RULES.md",
        ):
            if not must_exist.is_file():
                raise AssertionError(f"Asset disappeared after uv cache clean: {must_exist}")

        # Verify via persistent `ngpowers doctor` that zero broken/ephemeral links exist
        doc_b = _run([str(ngp_bin), "doctor", "--dir", str(proj_b), "--json"], cwd=proj_b, env=env, check=False)
        rep_b = json.loads(doc_b.stdout)
        links_b = next(c for c in rep_b["checks"] if c["check"] == "environment_links")
        if links_b.get("broken_links"):
            raise AssertionError(f"Scenario B broken_links non-empty after cache clean: {links_b['broken_links']}")
        if links_b.get("ephemeral_links"):
            raise AssertionError(f"Scenario B ephemeral_links non-empty: {links_b['ephemeral_links']}")

        print("[OK] Scenario B passed (ephemeral `uvx` copy mode + `uv cache clean` survival)")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run clean-room wheel & uvx smoke tests.")
    parser.add_argument("--dist-dir", default="dist", help="Directory containing built .whl and .tar.gz files")
    parser.add_argument(
        "--version",
        default=Path(__file__).resolve().parent.parent.joinpath("VERSION").read_text(encoding="utf-8").strip(),
        help="Expected package version",
    )
    parser.add_argument("--published", choices=("testpypi", "pypi"),
                        help="Verify published archives against the build before installing them")
    args = parser.parse_args()
    dist = Path(args.dist_dir).resolve()
    version = args.version.strip()
    if args.published:
        _verify_archives(dist, version)
        with tempfile.TemporaryDirectory() as tmp:
            _download_published(args.published, version, dist, Path(tmp))
            run_smoke(Path(tmp), version)
    else:
        run_smoke(dist, version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
