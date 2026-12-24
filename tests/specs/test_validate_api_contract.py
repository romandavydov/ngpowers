"""Unit tests for ngpowers.specs.validate_api_contract improvements."""

from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ngpowers.core import state_db
from ngpowers.quality import qa_verdict
from ngpowers.specs import validate_api_contract, validate_verify


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        check=True,
    )


def _init_git_repo(repo: Path, files: dict[str, str]) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    for rel, content in files.items():
        fp = repo / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


class TestValidateApiContract(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_validate_api_contracts_skips_proto_without_stderr_warning(self) -> None:
        repo = self.tmp / "proto_skip"
        (repo / "api").mkdir(parents=True)
        (repo / "proto").mkdir(parents=True)
        (repo / "cmd").mkdir(parents=True)
        (repo / "api" / "openapi.yaml").write_text(
            "openapi: 3.1.0\n"
            "paths:\n"
            "  /api/v1/orders:\n"
            "    get:\n"
            "      responses:\n"
            "        '200': {}\n",
            encoding="utf-8",
        )
        (repo / "proto" / "orders.proto").write_text(
            'syntax = "proto3";\npackage acme.orders.v1;\nservice Orders { rpc GetOrder (Req) returns (Resp); }\n',
            encoding="utf-8",
        )
        (repo / "cmd" / "server.go").write_text(
            'package main\nfunc main() { http.HandleFunc("GET /api/v1/orders", nil) }\n',
            encoding="utf-8",
        )

        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            res = validate_api_contract.validate_api_contracts(str(repo))

        self.assertEqual(stderr_buf.getvalue(), "")
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["spec_files_count"], 2)
        self.assertEqual(res["openapi_files_count"], 1)
        self.assertEqual(res["proto_files_count"], 1)
        self.assertEqual(res["declared_routes_count"], 1)
        self.assertEqual(res["unmatched_routes"], [])

    def test_normalize_and_match_routes(self) -> None:
        self.assertEqual(
            validate_api_contract._normalize_route_path("GET /api/v1/users/:id/"),
            "/api/v1/users/{param}",
        )
        self.assertEqual(
            validate_api_contract._normalize_route_path("/api/v1/users/[id]"),
            "/api/v1/users/{param}",
        )
        self.assertTrue(
            validate_api_contract._routes_match("/api/v1/users/{id}", "/api/v1/users/:id")
        )
        self.assertTrue(
            validate_api_contract._routes_match("/api/v1/users/{id}", "/api/v1/users/[id]")
        )
        self.assertTrue(
            validate_api_contract._routes_match("/api/v1/users/{id}", "/users/{id}")
        )
        self.assertFalse(
            validate_api_contract._routes_match("/api/v1/users", "/api/v1/users/{id}/roles")
        )
        self.assertFalse(
            validate_api_contract._routes_match("/api/v1/users/{id}/roles", "/api/v1/users")
        )
        self.assertFalse(
            validate_api_contract._routes_match("/api/v1/health", "/")
        )

    def test_scan_actual_code_routes_polyglot_and_ignores_ide_dirs(self) -> None:
        repo = self.tmp / "polyglot_routes"
        files = {
            "py_svc/routes.py": '@router.get("/api/v1/py-orders")\ndef list_orders(): ...\n',
            "go_svc/main.go": 'func main() { http.HandleFunc("GET /api/v1/go-orders", h) }\n',
            "web/src/app/api/orders/[id]/route.ts": "export async function GET() {}\n",
            "rust_svc/lib.rs": '#[get("/api/v1/items")]\nasync fn items() {}\n',
            "cs_svc/Program.cs": 'app.MapPost("/api/v1/cs-orders", () => {});\n',
            ".cursor/ignored.py": 'app.get("/api/v1/hidden")\n',
            "node_modules/pkg/index.js": 'app.get("/api/v1/vendor-hidden")\n',
        }
        for rel, content in files.items():
            fp = repo / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")

        routes = validate_api_contract.scan_actual_code_routes(str(repo))
        norm_paths = {validate_api_contract._normalize_route_path(r["path"]) for r in routes}

        self.assertIn("/api/v1/py-orders", norm_paths)
        self.assertIn("/api/v1/go-orders", norm_paths)
        self.assertIn("/api/orders/{param}", norm_paths)
        self.assertIn("/api/v1/items", norm_paths)
        self.assertIn("/api/v1/cs-orders", norm_paths)
        self.assertNotIn("/api/v1/hidden", norm_paths)
        self.assertNotIn("/api/v1/vendor-hidden", norm_paths)

    def test_validate_contract_diff_runs_buf_lint_and_breaking(self) -> None:
        repo = self.tmp / "buf_lint_repo"
        _init_git_repo(
            repo,
            {
                "buf.yaml": "version: v2\nmodules:\n  - path: proto\nlint:\n  use:\n    - STANDARD\nbreaking:\n  use:\n    - FILE\n",
                "proto/orders.proto": 'syntax = "proto3";\nservice Orders { rpc GetOrder (Req) returns (Resp); }\n',
                "tests/test_orders.py": "def test_o():\n    assert 'GetOrder' and 'CreateOrder'\n",
            },
        )
        (repo / "proto" / "orders.proto").write_text(
            'syntax = "proto3";\nservice Orders {\n  rpc GetOrder (Req) returns (Resp);\n  rpc CreateOrder (Req) returns (Resp);\n}\n',
            encoding="utf-8",
        )

        real_run = subprocess.run
        buf_calls: list[list[str]] = []

        def fake_run(cmd, *args, **kwargs):
            if cmd and str(cmd[0]).endswith("buf"):
                buf_calls.append(list(cmd))
                if "lint" in cmd:
                    return mock.Mock(
                        returncode=1,
                        stdout="proto/orders.proto:1:1:PACKAGE_DEFINED: Files should have a package.",
                        stderr="",
                    )
                if "breaking" in cmd:
                    return mock.Mock(returncode=0, stdout="", stderr="")
            return real_run(cmd, *args, **kwargs)

        with (
            mock.patch("shutil.which", side_effect=lambda t: "/usr/bin/buf" if t == "buf" else None),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            res = validate_api_contract.validate_contract_diff(str(repo))

        self.assertEqual(res["breaking_tool_status"].get("buf"), "installed")
        lint_calls = [c for c in buf_calls if "lint" in c]
        self.assertEqual(len(lint_calls), 1)
        self.assertIn("--path", lint_calls[0])
        self.assertIn("proto/orders.proto", lint_calls[0])
        self.assertTrue(any("breaking" in c for c in buf_calls))
        self.assertFalse(res["passed"])
        self.assertEqual(res["status"], "failed")
        self.assertEqual(len(res["lint_errors"]), 1)
        self.assertIn("PACKAGE_DEFINED", res["lint_errors"][0])

    def test_method_aware_route_matching_and_nextjs_verbs(self) -> None:
        repo = self.tmp / "method_match_repo"
        (repo / "api").mkdir(parents=True)
        (repo / "cs_svc").mkdir(parents=True)
        (repo / "rust_svc").mkdir(parents=True)
        (repo / "web" / "src" / "app" / "api" / "orders" / "[id]").mkdir(parents=True)

        (repo / "api" / "openapi.yaml").write_text(
            "openapi: 3.1.0\n"
            "paths:\n"
            "  /api/v1/orders:\n"
            "    get:\n"
            "      responses:\n"
            "        '200': {}\n"
            "    post:\n"
            "      responses:\n"
            "        '201': {}\n"
            "  /api/v1/untyped:\n"
            "    delete:\n"
            "      responses:\n"
            "        '204': {}\n",
            encoding="utf-8",
        )
        (repo / "cs_svc" / "Program.cs").write_text(
            'app.MapPost("/api/v1/orders", () => {});\n',
            encoding="utf-8",
        )
        (repo / "rust_svc" / "lib.rs").write_text(
            'Router::new().route("/api/v1/untyped", delete(handler));\n',
            encoding="utf-8",
        )
        (repo / "web" / "src" / "app" / "api" / "orders" / "[id]" / "route.ts").write_text(
            "export async function GET() {}\nexport const PATCH = async () => {};\n",
            encoding="utf-8",
        )

        res = validate_api_contract.validate_api_contracts(str(repo))
        unmatched = {(u["method"], u["path"]) for u in res["unmatched_routes"]}
        self.assertIn(("GET", "/api/v1/orders"), unmatched)
        self.assertNotIn(("POST", "/api/v1/orders"), unmatched)
        self.assertNotIn(("DELETE", "/api/v1/untyped"), unmatched)

        routes = validate_api_contract.scan_actual_code_routes(str(repo))
        next_methods = {
            r["method"] for r in routes if r["file"].endswith("orders/[id]/route.ts")
        }
        self.assertEqual(next_methods, {"GET", "PATCH"})

    def test_validate_verify_and_qa_verdict_propagate_lint_errors(self) -> None:
        repo = self.tmp / "lint_prop_repo"
        _init_git_repo(
            repo,
            {
                ".ngpowers/config.yml": (
                    'version: "2.0"\n'
                    "git:\n  target_branch: main\n"
                    "verify:\n  enforce_contract_diff: auto\n"
                ),
                "docs/active/TASK-901/purpose.md": "# Purpose\n",
                "docs/active/TASK-901/prd.md": "# PRD\n",
                "docs/active/TASK-901/task.md": "- [x] Done\n",
                "docs/active/TASK-901/walkthrough.md": "# Walkthrough\nVerified.\n",
            },
        )
        fake_cd = {
            "status": "failed",
            "passed": False,
            "changed_contracts": ["proto/orders.proto"],
            "added_endpoints": [],
            "untested_endpoints": [],
            "breaking_changes": [],
            "lint_errors": ["proto/orders.proto:1:1:PACKAGE_DEFINED"],
            "breaking_tool_status": {"buf": "installed"},
        }
        db_p = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_p)
        db.init_task("TASK-901", "feat/TASK-901", track="feature")
        db.set_artifact_dir("TASK-901", "docs/active/TASK-901")
        db.close()

        with mock.patch.object(validate_api_contract, "validate_contract_diff", return_value=fake_cd):
            vv = validate_verify.validate_verify("TASK-901", str(repo), db_p)
            self.assertFalse(vv["passed"])
            cd_meta = vv.get("contract_diff") or {}
            self.assertEqual(cd_meta.get("lint_count"), 1)
            self.assertTrue(any("lint_errors=1" in iss for iss in vv["issues"]), vv["issues"])

            qv = qa_verdict.build_qa_verdict(project_root=str(repo), task_id="TASK-901", db_path=db_p)
            blockers = qv.get("handoff_payload", {}).get("blockers") or []
            self.assertEqual(qv.get("verdict"), "BLOCKED")
            self.assertIn("ContractDiff:1lint", blockers)

    def test_validate_api_contract_module_stays_under_500_lines(self) -> None:
        mod_path = Path(validate_api_contract.__file__)
        line_count = len(mod_path.read_text(encoding="utf-8").splitlines())
        self.assertLess(line_count, 500)

    def test_generate_mock_response_from_openapi_and_fallback_stub(self) -> None:
        repo = self.tmp / "mock_repo"
        (repo / "api").mkdir(parents=True)
        (repo / "api" / "openapi.yaml").write_text(
            "openapi: 3.1.0\n"
            "paths:\n"
            "  /api/v1/orders/{orderId}:\n"
            "    get:\n"
            "      responses:\n"
            "        '200':\n"
            "          content:\n"
            "            application/json:\n"
            "              schema:\n"
            "                $ref: '#/components/schemas/Order'\n"
            "components:\n"
            "  schemas:\n"
            "    Order:\n"
            "      type: object\n"
            "      properties:\n"
            "        orderId:\n"
            "          type: string\n"
            "          format: uuid\n"
            "        totalCents:\n"
            "          type: integer\n"
            "        paid:\n"
            "          type: boolean\n",
            encoding="utf-8",
        )

        spec_mock = validate_api_contract.generate_mock_response(
            "/api/v1/orders/123", method="GET", project_root=str(repo)
        )
        self.assertEqual(spec_mock["source"], "openapi_schema")
        self.assertFalse(spec_mock["stub"])
        self.assertEqual(spec_mock["status"], 200)
        self.assertEqual(spec_mock["data"]["totalCents"], 0)
        self.assertTrue(spec_mock["data"]["paid"])
        self.assertIn("orderId", spec_mock["data"])

        stub_mock = validate_api_contract.generate_mock_response(
            "/api/v1/unknown", method="GET", project_root=str(repo)
        )
        self.assertEqual(stub_mock["source"], "static_fallback")
        self.assertTrue(stub_mock["stub"])


if __name__ == "__main__":
    unittest.main()
