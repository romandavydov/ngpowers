"""Unit tests for messaging and cache stack auto-detection and skill activation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ngpowers.cli.profile_manager import detect_repo_profile
from ngpowers.cli.profile_resolver import resolve_enabled_skills


ROOT = Path(__file__).resolve().parents[2]


class TestMessagingCacheDetection(unittest.TestCase):
    def test_go_mod_detects_messaging_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "go.mod").write_text(
                "module example.com/orders-api\n\n"
                "go 1.24\n\n"
                "require (\n"
                "    github.com/nats-io/nats.go v1.39.0\n"
                "    github.com/redis/go-redis/v9 v9.7.0\n"
                ")\n",
                encoding="utf-8",
            )
            detected = detect_repo_profile(tmp)
            self.assertIn("go", detected["detected_stacks"])
            self.assertIn("messaging", detected["detected_stacks"])
            self.assertIn("cache", detected["detected_stacks"])

    def test_pyproject_detects_messaging_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pyproject.toml").write_text(
                "[project]\nname = 'orders-api'\n"
                "dependencies = [\n"
                '    "aiokafka>=0.11.0",\n'
                '    "valkey>=6.0.0",\n'
                "]\n",
                encoding="utf-8",
            )
            detected = detect_repo_profile(tmp)
            self.assertIn("python", detected["detected_stacks"])
            self.assertIn("messaging", detected["detected_stacks"])
            self.assertIn("cache", detected["detected_stacks"])

    def test_package_json_detects_messaging_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "package.json").write_text(
                json.dumps({
                    "name": "orders-worker",
                    "dependencies": {"kafkajs": "^2.2.4", "ioredis": "^5.4.1"},
                }),
                encoding="utf-8",
            )
            detected = detect_repo_profile(tmp)
            self.assertIn("frontend", detected["detected_stacks"])
            self.assertIn("messaging", detected["detected_stacks"])
            self.assertIn("cache", detected["detected_stacks"])

    def test_docker_compose_detects_messaging_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "docker-compose.yml").write_text(
                "services:\n"
                "  broker:\n"
                "    image: nats:2.10-alpine\n"
                "  cache:\n"
                "    image: valkey/valkey:8-alpine\n",
                encoding="utf-8",
            )
            detected = detect_repo_profile(tmp)
            self.assertIn("messaging", detected["detected_stacks"])
            self.assertIn("cache", detected["detected_stacks"])

    def test_no_false_positives_on_clean_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "go.mod").write_text(
                "module example.com/web-ui\n"
                "// redirect helper and frederic utilities\n"
                "require github.com/go-chi/chi/v5 v5.1.0\n",
                encoding="utf-8",
            )
            (Path(tmp) / "pyproject.toml").write_text(
                "[project]\nname = 'orders-api'\n"
                "# redirect and predispose words must not trigger\n"
                'dependencies = ["fastapi>=0.115.0", "frederic-utils>=1.0.0"]\n',
                encoding="utf-8",
            )
            (Path(tmp) / "docker-compose.yml").write_text(
                "services:\n"
                "  api:\n"
                "    image: python:3.13-slim\n",
                encoding="utf-8",
            )
            detected = detect_repo_profile(tmp)
            self.assertNotIn("messaging", detected["detected_stacks"])
            self.assertNotIn("cache", detected["detected_stacks"])

    def test_resolve_profile_skills_gates_messaging_and_cache(self) -> None:
        base_profile = {
            "lifecycle_scope": "pdlc",
            "pdlc_depth": "lite",
            "pdlc_subscope": "all",
            "include_admin_skills": False,
            "stacks": [],
            "addons": [],
        }
        empty_skills = set(resolve_enabled_skills(base_profile, str(ROOT)))
        self.assertNotIn("ngpowers-messaging", empty_skills)
        self.assertNotIn("ngpowers-caching", empty_skills)

        msg_skills = set(resolve_enabled_skills({**base_profile, "stacks": ["messaging"]}, str(ROOT)))
        self.assertIn("ngpowers-messaging", msg_skills)
        self.assertNotIn("ngpowers-caching", msg_skills)

        cache_skills = set(resolve_enabled_skills({**base_profile, "stacks": ["cache"]}, str(ROOT)))
        self.assertIn("ngpowers-caching", cache_skills)
        self.assertNotIn("ngpowers-messaging", cache_skills)


if __name__ == "__main__":
    unittest.main()
