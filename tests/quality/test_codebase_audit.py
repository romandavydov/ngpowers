import json
import sys
import tempfile
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.quality import codebase_audit


class TestCodebaseAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_audit_")
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name)

    def _write(self, rel: str, content: str) -> Path:
        p = self.ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_rust_only_repo_detects_rust_and_skips_go_checks(self):
        self._write("Cargo.toml", '[package]\nname = "demo"\nversion = "0.1.0"\n')
        self._write("src/mod.rs", "pub mod inner;\n")
        self._write(
            "src/lib.rs",
            "\n".join([
                "pub use crate::inner::*;",
                "use std::sync::Mutex;",
                "async fn work() {}",
                "pub async fn run(m: &Mutex<i32>) {",
                "    let v = Some(1).unwrap();",
                "    if let Ok(guard) = m.lock() {",
                "        work().await;",
                "        let _ = (*guard, v);",
                "    }",
                "}",
                "#[cfg(test)]",
                "mod tests {",
                "    #[test]",
                "    fn ok() {",
                "        assert_eq!(Some(1).unwrap(), 1);",
                "    }",
                "}",
            ]),
        )
        summary = codebase_audit.run_audit(self.ws)
        self.assertEqual(summary.detected_stacks, ["rust"])
        self.assertEqual(summary.parallel_test_stats, {})
        codes = {f.code for f in summary.findings}
        self.assertIn("RUST-LEGACY-MOD-RS", codes)
        self.assertIn("RUST-WILDCARD-REEXPORT", codes)
        self.assertIn("RUST-AWAIT-LOCK", codes)
        # Exactly one prod .unwrap() outside #[cfg(test)]
        panic_findings = [f for f in summary.findings if f.code == "RUST-PROD-PANIC"]
        self.assertEqual(len(panic_findings), 1)
        self.assertIn("1 panicking", panic_findings[0].message)

        md = codebase_audit.render_markdown(summary)
        self.assertIn("Detected Stacks**: `rust`", md)
        self.assertNotIn("t.Parallel()", md)

    def test_rust_await_lock_and_frontend_cleanup_precision(self):
        self._write("Cargo.toml", '[package]\nname = "demo"\nversion = "0.1.0"\n')
        self._write(
            "src/lib.rs",
            "\n".join([
                "#[cfg(test)]",
                "mod extra_tests;",
                "use std::sync::{Mutex, RwLock};",
                "async fn work() {}",
                "pub async fn bad_mutex(m: &Mutex<i32>) {",
                "    let guard = m.lock().ok();",
                "    work().await;",
                "    let _ = guard;",
                "}",
                "pub async fn bad_rwlock(rw: &RwLock<i32>) {",
                "    let guard = rw.write().ok();",
                "    work().await;",
                "    let _ = guard;",
                "}",
                "pub async fn good_dropped(m: &Mutex<i32>) {",
                "    let guard = m.lock().ok();",
                "    drop(guard);",
                "    work().await;",
                "}",
                "pub async fn good_scoped(m: &Mutex<i32>) {",
                "    {",
                "        let _g = m.lock().ok();",
                "    }",
                "    work().await;",
                "}",
                "pub async fn good_tokio(m: &tokio::sync::Mutex<i32>) {",
                "    let _g = m.lock().await;",
                "    work().await;",
                "}",
            ]),
        )
        self._write(
            "src/extra_tests.rs",
            "pub fn helper() { let _ = Some(1).unwrap(); }\n",
        )
        self._write("web/package.json", '{"name":"demo-ui"}\n')
        self._write(
            "web/src/bad.tsx",
            "\n".join([
                "import { useEffect } from 'react';",
                "export function Bad() {",
                "  useEffect(() => {",
                "    window.addEventListener('resize', () => {});",
                "  }, []);",
                "  useEffect(() => {",
                "    setInterval(() => {}, 1000);",
                "  }, []);",
                "  return null;",
                "}",
            ]),
        )
        self._write(
            "web/src/good.tsx",
            "\n".join([
                "import { useEffect } from 'react';",
                "export function Good() {",
                "  useEffect(() => {",
                "    const onResize = () => {};",
                "    window.addEventListener('resize', onResize);",
                "    return () => window.removeEventListener('resize', onResize);",
                "  }, []);",
                "  useEffect(() => () => unsub(), []);",
                "  return null;",
                "}",
            ]),
        )

        summary = codebase_audit.run_audit(self.ws)
        await_lock_lines = sorted(
            f.line for f in summary.findings if f.code == "RUST-AWAIT-LOCK"
        )
        # Only bad_mutex (line 7) and bad_rwlock (line 12) hold a std::sync guard across .await
        self.assertEqual(await_lock_lines, [7, 12])

        # External #[cfg(test)] mod extra_tests; must be excluded from RUST-PROD-PANIC
        panic_findings = [f for f in summary.findings if f.code == "RUST-PROD-PANIC"]
        self.assertEqual(panic_findings, [])

        # Frontend cleanup detection: flag both bad effects, neither good effect
        fe_bad = [
            f for f in summary.findings
            if f.code == "FE-EFFECT-NO-CLEANUP" and f.file.endswith("bad.tsx")
        ]
        fe_good = [
            f for f in summary.findings
            if f.code == "FE-EFFECT-NO-CLEANUP" and f.file.endswith("good.tsx")
        ]
        self.assertEqual(len(fe_bad), 2)
        self.assertEqual(fe_good, [])

    def test_go_stack_architecture_coverage_and_firewall_checks(self):
        self._write("services/orders/go.mod", "module example.local/orders\n")
        self._write(
            "services/orders/internal/domain/order.go",
            'package domain\nimport "gorm.io/gorm"\nvar _ gorm.DB\n',
        )
        self._write(
            "services/orders/internal/app/server.go",
            "\n".join([
                "package app",
                "import (",
                '    "net/http"',
                '    "os/signal"',
                '    "time"',
                ")",
                "func Run() {",
                "    signal.Notify(nil)",
                "    t := time.NewTicker(time.Second)",
                "    _ = t",
                '    _ = http.Server{Addr: ":8080"}',
                "}",
            ]),
        )
        self._write(
            "services/orders/internal/app/server_test.go",
            "\n".join([
                "package app",
                'import ("net"; "testing"; "time")',
                "func TestRun(t *testing.T) {",
                "    _, _ = net.Listen(\"tcp\", \":0\")",
                "    time.Sleep(time.Millisecond)",
                "    srv.Run()",
                "}",
            ]),
        )
        self._write(
            "services/orders/coverage.out",
            "\n".join([
                "mode: set",
                "example.local/orders/cmd/app/main.go:10.1,20.2 10 0",
                "example.local/orders/internal/domain/order.go:10.1,20.2 8 8",
                "example.local/orders/mocks/mock_repo.go:10.1,20.2 10 0",
            ]),
        )
        summary = codebase_audit.run_audit(self.ws)
        self.assertEqual(summary.detected_stacks, ["go"])
        codes = {f.code for f in summary.findings}
        self.assertIn("ARCH-DOMAIN-LEAK", codes)
        self.assertIn("ARCH-DETACHED-TICKER", codes)
        self.assertIn("TEST-FIREWALL-BIND", codes)
        self.assertIn("TEST-TIME-SLEEP", codes)
        self.assertIn("ARCH-TEST-WILDCARD-LISTEN", codes)

        self.assertEqual(len(summary.coverage_reports), 1)
        cov = summary.coverage_reports[0]
        self.assertEqual(cov.service, "services/orders")
        self.assertEqual(cov.clean_prod_pct, 100.0)
        self.assertTrue(cov.passed_gate)
        self.assertIn("services/orders", summary.parallel_test_stats)
        self.assertEqual(summary.parallel_test_stats["services/orders"].test_funcs, 1)
        self.assertEqual(summary.parallel_test_stats["services/orders"].parallel_calls, 0)

    def test_frontend_python_csharp_sql_and_god_files(self):
        self._write("apps/web/package.json", '{"name":"web"}')
        self._write(
            "apps/web/src/app/api/orders/route.ts",
            "export async function GET() { return new Response('ok'); }\n",
        )
        # God-file TSX (> 500 LOC) + missing useEffect cleanup + dangerouslySetInnerHTML
        big_tsx = "\n".join([
            "import { useEffect } from 'react';",
            "export function Widget() {",
            "  useEffect(() => { window.addEventListener('resize', () => {}); }, []);",
            "  return <div dangerouslySetInnerHTML={{ __html: 'x' }} />;",
            "}",
        ] + ["// filler"] * 505)
        self._write("apps/web/src/Widget.tsx", big_tsx)
        self._write("apps/web/lcov.info", "SF:src/a.ts\nLF:10\nLH:9\nend_of_record\n")

        self._write("py_svc/pyproject.toml", '[project]\nname="pysvc"\n')
        self._write(
            "py_svc/worker.py",
            "import time\nasync def work():\n    time.sleep(1)\n",
        )
        self._write("py_svc/coverage.xml", '<coverage line-rate="0.85"></coverage>\n')

        self._write("cs_svc/App.csproj", "<Project></Project>")
        self._write(
            "cs_svc/Service.cs",
            "public class Svc {\n  public async void Bad() { await System.Threading.Tasks.Task.Delay(1); }\n}\n",
        )
        self._write("db/migrations/001_init.up.sql", "CREATE TABLE t(id INT);\n")

        summary = codebase_audit.run_audit(self.ws)
        self.assertEqual(summary.detected_stacks, ["csharp", "frontend", "python", "sql"])
        self.assertTrue(any(g.path.endswith("Widget.tsx") and g.status == "GOD_FILE" for g in summary.god_files))
        codes = {f.code for f in summary.findings}
        self.assertIn("A05-XSS-HTML", codes)
        self.assertIn("FE-EFFECT-NO-CLEANUP", codes)
        self.assertIn("PY-BLOCKING-ASYNC", codes)
        self.assertIn("CS-ASYNC-VOID", codes)
        self.assertTrue(any(ip.kind == "INT-BFF-PROXY" for ip in summary.integration_points))
        self.assertTrue(any("001_init.up.sql" in h for h in summary.hygiene_issues))
        self.assertEqual({c.stack for c in summary.coverage_reports}, {"frontend", "python"})

    def test_polyrepo_components_and_stacks_filter(self):
        repo_a = self.ws / "svc-go"
        repo_b = self.ws / "svc-py"
        (repo_a / "go.mod").parent.mkdir(parents=True, exist_ok=True)
        (repo_a / "go.mod").write_text("module svc-go\n", encoding="utf-8")
        (repo_a / "main.go").write_text('package main\nimport "fmt"\nfunc main(){ fmt.Println("hi") }\n', encoding="utf-8")
        (repo_b / "pyproject.toml").parent.mkdir(parents=True, exist_ok=True)
        (repo_b / "pyproject.toml").write_text('[project]\nname="svc-py"\n', encoding="utf-8")
        (repo_b / "app.py").write_text("try:\n    pass\nexcept:\n    pass\n", encoding="utf-8")

        hub = self.ws / "hub"
        (hub / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (hub / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump({
                "version": "2.0",
                "components": {
                    "svc-go": {"path": "../svc-go"},
                    "svc-py": {"path": "../svc-py"},
                },
            }),
            encoding="utf-8",
        )

        # Restrict to python only via --stacks
        summary_py = codebase_audit.run_audit(hub, explicit_stacks="python")
        self.assertEqual(summary_py.detected_stacks, ["python"])
        self.assertEqual([f.code for f in summary_py.findings], ["PY-BARE-EXCEPT"])

        # CLI JSON + Markdown output smoke test
        report_md = hub / "out" / "audit.md"
        old_argv = sys.argv
        try:
            sys.argv = ["codebase_audit.py", "--project-root", str(hub), "--output", str(report_md)]
            rc = codebase_audit.main()
            self.assertEqual(rc, 0)
            self.assertTrue(report_md.is_file())
            txt = report_md.read_text(encoding="utf-8")
            self.assertIn("go, python", txt)
        finally:
            sys.argv = old_argv

    def test_coverage_tree_discovery_and_combined_json_output(self):
        self._write("go.mod", "module example.local/demo\n")
        self._write("main.go", "package main\nfunc main() {}\n")
        self._write("apps/web/package.json", '{"name":"web"}\n')
        self._write("apps/web/src/app.ts", "export const x = 1;\n")
        self._write("cs_svc/App.csproj", "<Project></Project>\n")
        self._write("cs_svc/Svc.cs", "public class Svc {}\n")

        # Coverage artifacts in ignored directories (.ngpowers/cache/coverage and coverage/)
        self._write(
            ".ngpowers/cache/coverage/coverage.out",
            "\n".join([
                "mode: set",
                "example.local/demo/internal/svc/a.go:1.1,5.2 8 1",
                "example.local/demo/internal/svc/b.go:1.1,2.2 2 0",
            ]),
        )
        self._write(
            ".ngpowers/cache/coverage/11111111-2222-3333-4444-555555555555/coverage.cobertura.xml",
            '<coverage line-rate="0.9"></coverage>\n',
        )
        self._write(
            "apps/web/coverage/coverage-summary.json",
            json.dumps({"total": {"lines": {"pct": 88.5}}}),
        )
        # Ordinary source files placed inside ignored directories MUST NOT be scanned
        self._write(".ngpowers/cache/coverage/ignored.go", "package ignored\nfunc f() {}\n")
        self._write("apps/web/coverage/ignored.ts", "export const bad = eval('1');\n")

        summary = codebase_audit.run_audit(self.ws)
        by_stack = {c.stack: c.clean_prod_pct for c in summary.coverage_reports}
        self.assertEqual(by_stack.get("go"), 80.0)
        self.assertEqual(by_stack.get("csharp"), 90.0)
        self.assertEqual(by_stack.get("frontend"), 88.5)
        self.assertFalse(any(".ngpowers/cache/coverage/coverage.out" in h for h in summary.hygiene_issues))
        self.assertEqual(summary.total_files_scanned, 3)
        self.assertFalse(any(f.file.endswith("ignored.ts") for f in summary.findings))

        # Combined --output + --json writes Markdown report AND prints valid JSON summary
        import io
        from contextlib import redirect_stdout

        report_md = self.ws / "out" / "combined_audit.md"
        buf = io.StringIO()
        old_argv = sys.argv
        try:
            sys.argv = [
                "codebase_audit.py",
                "--project-root",
                str(self.ws),
                "--output",
                str(report_md),
                "--json",
            ]
            with redirect_stdout(buf):
                rc = codebase_audit.main()
            self.assertEqual(rc, 0)
            self.assertTrue(report_md.is_file())
            self.assertIn("Detected Stacks", report_md.read_text(encoding="utf-8"))
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["total_files_scanned"], 3)
            self.assertEqual(len(parsed["coverage_reports"]), 3)
        finally:
            sys.argv = old_argv


if __name__ == "__main__":
    unittest.main()
