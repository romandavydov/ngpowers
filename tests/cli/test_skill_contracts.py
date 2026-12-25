"""Permanent regression tests for cross-skill contracts, frontmatter, config keys, templates, and Turn-0 budgets."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List, Set

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.cli import catalog as cli_catalog
from ngpowers.cli import profile_manager
from ngpowers.skills_tools import quick_validate

ALLOWED_FRONTMATTER_KEYS = frozenset({
    "name",
    "description",
    "license",
    "compatibility",
    "metadata",
    "allowed-tools",
})

KNOWN_CONFIG_SECTIONS = frozenset({
    "project", "profile", "templates", "specs", "documentation", "components",
    "git", "tracker", "governance", "harness", "telemetry", "network", "updates",
    "verify", "test_honesty", "pslc", "observability", "product", "security",
    "worktrees", "hooks", "context_budget", "parallelism", "circuit_breaker",
    "board", "events",
})

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
_CMD_INVOKE_RE = re.compile(r"`ngpowers\s+([a-z][a-z0-9\-]*)(?:\s|`)")
_CONFIG_KEY_RE = re.compile(
    r"(?<![A-Za-z0-9_/.\-])("
    + "|".join(sorted(KNOWN_CONFIG_SECTIONS))
    + r")(?:\.[a-z][a-z0-9_]*){1,5}\b"
)
_SKILL_REF_RE = re.compile(r"\b(ngpowers-[a-z0-9][a-z0-9\-]*)\b")

_WILDCARD_CONFIG_PREFIXES = (
    "components.",
    "pslc.ci.services.",
    "pslc.ci.custom_cli.",
    "pslc.environments.",
    "pslc.context_connectors.local_commands.",
    "observability.prometheus.queries.",
    "observability.loki.queries.",
    "observability.opensearch.queries.",
    "observability.opensearch.auth.",
    "observability.clickhouse.queries.",
    "observability.clickhouse.auth.",
    "observability.datadog.queries.",
    "observability.posthog.queries.",
    "observability.http_json.endpoints.",
    "observability.custom_pipes.pipes.",
    "observability.local_commands.",
    "observability.mcp_hints.",
    "board.cli_runner.",
)

_CONFIG_KEY_IGNORE_EXACT = frozenset({
    "profile.release",  # Cargo.toml [profile.release]
    "project.scripts", "project.name", "project.version", "project.dependencies",
    "git.branch", "git.commit", "git.status", "git.diff", "git.log",
    "git.fetch", "git.push", "git.pull", "git.tag", "git.ignore", "git.config",
    "events.on", "events.emit", "events.list", "events.create", "events.status",
    "events.inbox", "events.proposals", "events.doctor", "events.link",
    "observability.auth",
})


def _flatten_yaml_keys(data: Any, prefix: str = "") -> Set[str]:
    keys: Set[str] = set()
    if isinstance(data, dict):
        for k, v in data.items():
            full = f"{prefix}.{k}" if prefix else str(k)
            keys.add(full)
            keys.update(_flatten_yaml_keys(v, full))
    return keys


def _parse_frontmatter(text: str):
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return None, text
    return yaml.safe_load(m.group(1)), text[m.end():]


def _iter_contract_files() -> List[Path]:
    files: List[Path] = []
    files.extend(sorted((ROOT / "skills").glob("*/SKILL.md")))
    files.extend(sorted((ROOT / "skills").glob("*/references/*.md")))
    files.extend(sorted((ROOT / "agents").glob("*.md")))
    for rel in ("rules/ngpowers.mdc", "rules/ngpowers/RULES.md"):
        p = ROOT / rel
        if p.is_file():
            files.append(p)
    files.extend(sorted((ROOT / "templates" / "flows").glob("*.yaml")))
    return files


class TestSkillContracts(unittest.TestCase):
    def test_all_skills_pass_strict_quick_validate_and_standard_frontmatter(self):
        skill_dirs = sorted(
            p for p in (ROOT / "skills").iterdir()
            if p.is_dir() and p.name.startswith("ngpowers-")
        )
        self.assertGreaterEqual(len(skill_dirs), 50)
        failures: List[str] = []
        for sdir in skill_dirs:
            ok, msg, warns = quick_validate.inspect_skill(sdir)
            if not ok or warns:
                failures.append(f"{sdir.name}: valid={ok} msg={msg} warns={warns}")
            meta, _ = _parse_frontmatter((sdir / "SKILL.md").read_text(encoding="utf-8"))
            self.assertIsInstance(meta, dict, sdir.name)
            extra = sorted(set(meta.keys()) - ALLOWED_FRONTMATTER_KEYS)
            if extra:
                failures.append(f"{sdir.name}: non-standard frontmatter keys {extra}")
            if not str(meta.get("license") or "").strip():
                failures.append(f"{sdir.name}: missing license")
            desc = str(meta.get("description") or "")
            if "Triggers:" not in desc:
                failures.append(f"{sdir.name}: description missing Triggers:")
        self.assertEqual(failures, [], "Skill frontmatter/strict validation issues:\n" + "\n".join(failures))

    def test_cli_commands_referenced_in_skills_agents_rules_flows_exist_in_catalog(self):
        valid_names: Set[str] = set(cli_catalog.BUILTIN_ONLY_COMMANDS)
        for cmd in cli_catalog.COMMANDS:
            valid_names.add(cmd.name)
            valid_names.update(cmd.aliases)
        prose_skip = {"cli", "core", "skills", "rules", "agents", "hooks", "mcp", "sdlc"}

        unknown: List[str] = []
        for fp in _iter_contract_files():
            rel = fp.relative_to(ROOT).as_posix()
            text = fp.read_text(encoding="utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), start=1):
                for m in _CMD_INVOKE_RE.finditer(line):
                    cmd_tok = m.group(1)
                    if cmd_tok in prose_skip:
                        continue
                    if cmd_tok not in valid_names:
                        unknown.append(f"{rel}:{lineno}: unknown command `ngpowers {cmd_tok}`")
        self.assertEqual(unknown, [], "Unknown CLI commands referenced:\n" + "\n".join(unknown))

    def test_config_keys_referenced_in_skills_exist_in_templates(self):
        cfg = yaml.safe_load((ROOT / "templates" / "config.yml").read_text(encoding="utf-8")) or {}
        ev_cfg = yaml.safe_load((ROOT / "templates" / "events_config.yml").read_text(encoding="utf-8")) or {}
        valid_keys = _flatten_yaml_keys(cfg) | _flatten_yaml_keys(ev_cfg, "events") | _flatten_yaml_keys(ev_cfg)
        ignore_suffixes = (
            ".py", ".md", ".yml", ".yaml", ".json", ".toml", ".js", ".css", ".html",
            ".jsonl", ".sql", ".go", ".rs", ".ts", ".tsx", ".cs", ".sh", ".ps1", ".env",
            ".txt", ".db", ".sqlite",
        )
        drift: List[str] = []
        for fp in _iter_contract_files():
            rel = fp.relative_to(ROOT).as_posix()
            for lineno, line in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                low = line.lower()
                if any(cue in low for cue in ("must not", "do not write", "nonexistent", "legacy fallback", "removed key")):
                    continue
                for m in _CONFIG_KEY_RE.finditer(line):
                    key = m.group(0)
                    if key in valid_keys or key in _CONFIG_KEY_IGNORE_EXACT:
                        continue
                    if key.endswith(ignore_suffixes):
                        continue
                    if any(key.startswith(wp) for wp in _WILDCARD_CONFIG_PREFIXES):
                        continue
                    drift.append(f"{rel}:{lineno}: unknown config key `{key}`")
        self.assertEqual(drift, [], "Config key drift detected:\n" + "\n".join(drift))

    def test_en_ru_template_pack_structural_parity(self):
        en_tpls = {p.name: p for p in (ROOT / "templates").glob("*.md")}
        ru_tpls = {p.name: p for p in (ROOT / "templates" / "packs" / "ru").glob("*.md")}
        self.assertEqual(sorted(en_tpls.keys()), sorted(ru_tpls.keys()))
        diffs: List[str] = []
        for name in sorted(en_tpls.keys()):
            en_meta, en_body = _parse_frontmatter(en_tpls[name].read_text(encoding="utf-8"))
            ru_meta, ru_body = _parse_frontmatter(ru_tpls[name].read_text(encoding="utf-8"))
            en_keys = sorted(en_meta.keys()) if isinstance(en_meta, dict) else []
            ru_keys = sorted(ru_meta.keys()) if isinstance(ru_meta, dict) else []
            en_sub = sorted(en_meta.get("metadata", {}).keys()) if isinstance(en_meta, dict) and isinstance(en_meta.get("metadata"), dict) else []
            ru_sub = sorted(ru_meta.get("metadata", {}).keys()) if isinstance(ru_meta, dict) and isinstance(ru_meta.get("metadata"), dict) else []
            en_h2 = len(re.findall(r"^##\s+", en_body, re.M))
            ru_h2 = len(re.findall(r"^##\s+", ru_body, re.M))
            if en_keys != ru_keys or en_sub != ru_sub or en_h2 != ru_h2:
                diffs.append(f"{name}: keys={en_keys}/{ru_keys} meta={en_sub}/{ru_sub} h2={en_h2}/{ru_h2}")
        self.assertEqual(diffs, [], "EN/RU template pack parity diffs:\n" + "\n".join(diffs))

    def test_turn0_skill_budget_within_warn_cap_for_all_presets(self):
        catalog = profile_manager.load_skill_catalog(str(ROOT))
        desc_bytes: Dict[str, int] = {}
        all_stacks = sorted({m["stack"] for m in catalog.values() if m.get("stack")})
        for sname in catalog:
            meta, _ = _parse_frontmatter((ROOT / "skills" / sname / "SKILL.md").read_text(encoding="utf-8"))
            desc_bytes[sname] = len(str(meta.get("description") or "").strip().encode("utf-8"))
        scenarios = (
            ("typical", ["go", "frontend", "sql"], []),
            ("all", all_stacks, ["events", "board"]),
        )
        for preset_name in sorted(profile_manager.PRESETS.keys()):
            for sc_name, stacks, addons in scenarios:
                prof = profile_manager.apply_preset(preset_name, {"stacks": stacks, "addons": addons})
                enabled = sorted(profile_manager.resolve_enabled_skills(prof, str(ROOT)))
                total = sum(desc_bytes.get(sk, 0) for sk in enabled)
                self.assertLessEqual(
                    total,
                    15360,
                    f"Turn-0 budget exceeded WARN cap (15360 B) for {preset_name}/{sc_name}: {total} B ({len(enabled)} skills)",
                )

    def test_flows_reference_valid_skills_and_agents(self):
        catalog = profile_manager.load_skill_catalog(str(ROOT))
        valid_refs = set(catalog.keys()) | {p.stem for p in (ROOT / "agents").glob("ngpowers-*.md")}
        bad: List[str] = []
        for fp in sorted((ROOT / "templates" / "flows").glob("*.yaml")):
            text = fp.read_text(encoding="utf-8")
            for m in _SKILL_REF_RE.finditer(text):
                if m.group(1) not in valid_refs:
                    bad.append(f"{fp.name}: unknown ref {m.group(1)}")
        self.assertEqual(bad, [], "Invalid skill/agent references in flows:\n" + "\n".join(bad))


if __name__ == "__main__":
    unittest.main()
