# Rust Stack Audit Card (`rust`)

Apply when `rust` is present in `detected_stacks`.

---

## 1. Pillar 1: Test Coverage, Determinism & Panic-Free Production

- **No Production Panics:** Outside `#[cfg(test)]` and `tests/`, flag `.unwrap()`, `.expect()`, `panic!()`, `todo!()`, `unimplemented!()`, and unchecked `.partial_cmp()` unless proven infallible with an inline invariant comment.
- **Coverage (`>= 80.0%`):** Run `ngpowers triage-rust test --with-coverage` (captures `.ngpowers/cache/coverage/lcov.info` via `cargo-llvm-cov`, auto-discovered by `ngpowers audit`). Inspect `tarpaulin` XML (`cobertura.xml`) when configured.
- **Determinism:** Unit tests MUST NOT depend on live external networks, shared global files, or wall-clock `std::thread::sleep` timing races.
- **Triage:** Run `ngpowers triage-rust test` and `ngpowers triage-rust lint` (`cargo clippy --all-targets -- -D warnings`).

---

## 2. Pillar 2: Cargo Workspace DAG, 2018+ Modules & Async Shutdown

- **Unidirectional Crate DAG:** `domain`/`core` -> `storage`/`wal` -> `ingestor`/`strategy` -> `server`/`binary`. Flag cyclic or inverted dependencies.
- **Rust 2018+ Module Layout:** Flag legacy `mod.rs` files (`foo.rs` + `foo/` preferred) and wildcard `pub use ...::*;` re-exports that obscure crate boundaries.
- **Workspace Governance:** Verify unified `[workspace.lints]` and `[workspace.dependencies]` in root `Cargo.toml` for multi-crate workspaces.
- **Structured Async Cancellation:** Flag detached `tokio::spawn` tasks lacking `CancellationToken` / `JoinSet` tracking or graceful drain on `SIGTERM`/`ctrl_c`.

---

## 3. Pillar 3 & 4: God-Files, Safety & CISO (`templates/security/rust.md`)

- **God-file ceiling:** Production `.rs` files `<= 400` LOC optimal, `> 600` LOC critical; tests `<= 600` optimal, `> 900` critical. Split large modules into cohesive submodules by domain responsibility.
- **Memory & `unsafe` Audit:** Every `unsafe` block MUST carry a `// SAFETY:` invariant proof; verify FFI boundaries and integer arithmetic (`checked_*` / `saturating_*` on financial/index math).
- **Supply Chain & SAST:** Run `ngpowers triage-security cargo-audit --dir "<target_path>"` and `ngpowers triage-security cargo-deny --dir "<target_path>"`. When configured in the repository, also review `cargo vet` supply-chain delta audits (optional; do not fail if unconfigured). Audit auth/session guards, constant-time secret comparisons (`subtle` / `ring`), TLS certificate validation, and bounded HTTP/WS payload sizes.

---

## 4. Pillar 5–7: Integrations, Async Hot-Paths & Workspace Hygiene

- **Async Executor Safety (`tokio`):**
  - Flag `std::sync::Mutex` / `std::sync::RwLock` in `async fn` paths (`clippy::await_holding_lock = "deny"`).
  - Flag blocking `std::fs`, `std::thread::sleep`, or CPU-heavy tight loops directly inside Tokio tasks without `spawn_blocking`.
  - Flag unbounded `broadcast` / `mpsc::unbounded_channel` in hot streams without backpressure/drop metrics.
- **Integrations:** Trace cross-crate IPC, WS/SSE feeds, and persistence recovery (WAL/DB) to `tests/*.rs` integration suites.
- **Hygiene:** Check `Cargo.lock` presence for binaries, clean `target/` exclusion in `.gitignore`, zero committed binaries.
