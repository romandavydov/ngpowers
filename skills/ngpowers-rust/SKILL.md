---
name: ngpowers-rust
description: 'Rust standard for services, crates, and CLI (Edition 2024, Tokio/Axum, ownership, triage-rust). Use for .rs or Cargo.toml edits. Triggers: rust, cargo, язык rust.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Rust Development (`ngpowers-rust`)

Engineering standard for Rust services, domain crates, CLI tools, and low-latency systems in NGPowers.

## Deep-Dive References (Progressive Disclosure)

Load via `read_file` only when the task matches:
- **Workspaces, `Cargo.toml` lints, `axum` 0.8+ routers, Type-State FSMs:** [`references/architecture-and-workspace.md`](./references/architecture-and-workspace.md) — load when scaffolding crates, changing lints, or designing HTTP routers/state machines.
- **Memory (`#[repr(C)]`, RingBuffer/Arena), ownership, concurrency (`tokio`/`parking_lot`/`rayon`/`unsafe`):** [`references/memory-and-concurrency.md`](./references/memory-and-concurrency.md) — load for hot-path layout, locking, backpressure, or `unsafe`/FFI work.
- **Testing pyramid (`#[cfg(test)]`, `oneshot`, `proptest`) and numeric invariants:** [`references/testing-and-numeric-invariants.md`](./references/testing-and-numeric-invariants.md) — load when writing tests, benchmarks, or financial/streaming math.
- **Rust security invariants (`unsafe`/FFI, integer overflow, async DoS, supply chain):** [`templates/security/rust.md`](../../templates/security/rust.md) — load when handling untrusted input, crypto, TLS, SQL, commands, or dependencies.

---

## 1. Default Technology Stack

Before adding dependencies, MUST inspect root `Cargo.toml` (`edition`, `rust-version`, `[workspace.dependencies]`). For greenfield projects, default to:
- **Async runtime & networking:** `tokio`, `axum` 0.8+ (path syntax `/{id}`, native async traits, `OptionalFromRequestParts`), `tower` / `tower-http`, `tokio-tungstenite`, `reqwest` 0.13+ (`rustls` is default with `aws-lc-rs`; use `rustls-no-provider` + `ring` when `cmake`/musl cross-compile is constrained; opt in to `query`/`form` explicitly; never use OpenSSL).
- **CPU parallelism & sync:** `rayon` (heavy batch compute), `parking_lot` (short O(1) synchronous locks).
- **Errors:** `thiserror` (domain/library crates), `anyhow` (binary entrypoints and top-level workers only).
- **Serialization & compression:** `serde`, `serde_json`, `zstd` / `flate2`. For compact binary codecs, use maintained crates (`postcard`, `wincode`, `rkyv`) with bounded limits — MUST NOT adopt unmaintained `bincode` (`RUSTSEC-2025-0141`).
- **Observability:** `tracing` + `tracing-subscriber` (`json` / `env-filter`), isolated Prometheus exporter without high-cardinality labels (`user_id=`, `request_id=`).
- **Exact math:** `rust_decimal` or integer minor units (`i64`/`u64`) for accounting; guarded `f64` (`is_finite()`) for streaming telemetry/statistics.

---

## 2. Clean Architecture & Domain Boundaries

Organize multi-module projects as a **Cargo Workspace** (**Edition 2024**, `resolver = "3"`, or match existing repo MSRV) with a strict DAG of dependencies:

1. **`crates/<domain>-core` (Pure Domain Core):**
   - Entities, `Newtype` wrappers, pure logic, business rules, domain errors, and port traits.
   - **HARD INVARIANT:** `*-core` MUST NOT depend on `tokio`, `axum`, `reqwest`, `sqlx`, or the filesystem.
2. **`crates/<domain>-storage` & `crates/<domain>-adapters` (Infrastructure Adapters):**
   - Storage traits (DB, caches, WAL, ZSTD archives, RingBuffers) and external clients (HTTP/gRPC/WebSocket).
3. **`crates/<domain>-app` / `<domain>-services` (Application / Use Cases):**
   - Orchestrate workflows and FSMs using narrow ISP traits: static dispatch `<S: EventStore>` / `impl Trait` on hot paths, `Arc<dyn EventStore + Send + Sync>` at composition boundaries.
4. **`crates/<app>-server` / `<app>-cli` (Transport & Composition):**
   - Wire DI graph (`main.rs`), mount `axum` routers, start bounded Tokio workers. MUST NOT contain domain formulas.

**Make Illegal States Unrepresentable:**
- Wrap primitives (`String`, `f64`, `u64`) in `#[repr(transparent)]` **Newtypes** validated in `try_new`.
- Encode lifecycle states (`Draft -> Active -> Completed`) via closed `enum`s or **Type-State** so invalid transitions fail to compile.

---

## 3. Project, Module & File Layout

- **File size limit:** Target **300–400 lines** of production code (excluding `#[cfg(test)]`); critical ceiling **> 600 lines** (aligned with `ngpowers-audit` *(when enabled)*). Monolithic 1000+ line `lib.rs` files are **strictly forbidden**.
- **Modern module hierarchy (no `mod.rs`):** Use `src/telemetry.rs` + submodules `src/telemetry/ring.rs`, `src/telemetry/metrics.rs`. Avoid `mod.rs`.
- **Clean `lib.rs` facade & no `pub use *`:** `lib.rs` MUST contain only `//!` crate docs, module declarations, and **explicit** re-exports. Wildcard `pub use module::*;` is forbidden.
- **Vertical HTTP/WS slicing (`axum`):** Group endpoints by feature (`src/api/<feature>/{routes,handlers,dto}.rs`, `src/state.rs`, `src/error.rs`). Compose with `Router::new().nest(...)`; keep handlers thin (validate -> call service -> map DTO).
- **Workspace lints:** Configure `[workspace.lints.rust]` and `[workspace.lints.clippy]` in root `Cargo.toml` and inherit via `lints.workspace = true` in every crate.

---

## 4. Memory, Ownership & Concurrency

### Ownership & Allocation Discipline
- **No crutch `.clone()`:** MUST NOT add `.clone()` merely to silence borrow checker errors (`E0382`/`E0502`). Revisit lifetimes, borrow ordering, or pass by reference first.
- **Function signatures:** Accept `&str` over `&String`, `&[T]` over `&Vec<T>`, `impl AsRef<Path>` over `&PathBuf`. Use `Cow<'_, str>` for conditional string mutation.
- **Compact RAM layout:**
  - Use `Arc<str>` and `Arc<[T]>` / `Box<[T]>` for immutable shared IDs and snapshots instead of `Arc<String>` or over-allocated `Vec<T>`.
  - Preallocate (`Vec::with_capacity(n)`), reuse buffers in loops (`buf.clear()`), and use `SmallVec` on hot paths.
  - For binary time-series/buffer structs, use `#[repr(C)]`, order fields descending `8B` -> `1B` (zero hidden padding), and enforce size at compile time (see `TelemetrySlot` in `references/memory-and-concurrency.md`):
    ```rust
    const _: () = assert!(std::mem::size_of::<TelemetrySlot>() == 32);
    ```

### `tokio`, Locking & `unsafe` Rules
- **No sync locks across `.await`:** `parking_lot::{Mutex, RwLock}` are allowed only for short O(1) in-memory ops. Drop the guard before `.await` in an explicit scope `{ let data = state.cache.read().get(&k).cloned(); }`.
- **Protect async workers:** MUST NOT run `std::thread::sleep`, blocking file I/O, or heavy CPU work (> 100 us: ZSTD, crypto, large array crunching) inside `async fn` — offload to `tokio::task::spawn_blocking` or `rayon`.
- **Bounded channels & backpressure:** `tokio::sync::mpsc::unbounded_channel` is forbidden for external feeds. Use `mpsc::channel(cap)` with explicit overflow handling and handle `RecvError::Lagged` in `broadcast`.
- **Strict `unsafe` policy:** Disallow by default (`unsafe_code = "warn"` / `"forbid"`). Every justified `unsafe` block MUST carry a `// SAFETY: ...` invariant proof.

---

## 5. Error Handling & Numeric Safety

- **No production panics:** `.unwrap()`, `.expect()`, `panic!()`, `todo!()`, `unimplemented!()`, `dbg!()`, and unchecked `slice[idx]` are forbidden outside tests. Use `?`, `.get(idx)`, `let Some(x) = ... else { return ... }`. Only exception for `.expect("...")`: proven static startup invariant.
- **Typed errors:** Define domain `enum`s with `thiserror::Error` preserving error chains (`#[source]` / `#[from]`). At HTTP boundaries, map via `axum::response::IntoResponse` without leaking stack traces or raw DB/parser errors.
- **Numeric hygiene:**
  - Compute money, balances, quotas, and billing in `Decimal` or integer minor units (`i64`) with `checked_add` / `checked_mul` / `saturating_sub`.
  - Filter streaming `f64` inputs and divisions with `val.is_finite()` to block `NaN` / `Inf` contamination.

---

## 6. Testing, Verification Loop & Linting

Every new module MUST include tests:
1. **Unit tests (`#[cfg(test)] mod tests`):** Bottom of file for fast pure-function and edge-case checks. Configure `clippy.toml` (`allow-unwrap-in-tests = true`, `allow-expect-in-tests = true`) instead of sprinkling `#[allow(...)]`; when an inline exemption is required, use `#[expect(clippy::<lint_name>, reason = "...")]` scoped strictly to `mod tests`.
2. **Integration tests (`crates/<name>/tests/*.rs`):** Test public contracts; verify `axum` routers in-memory via `tower::ServiceExt::oneshot` without binding TCP ports.
3. **Property tests (`proptest`):** Verify codecs, ring buffers, parsers, and FSMs.

### Token-Efficient Verification Loop (`triage-rust`)
Run checks through NGPowers wrappers to avoid raw `cargo` log bloat:
1. **Fast syntax check after edit:** `ngpowers fast-lint <file.rs>` *(edition-aware `rustfmt` AST check)*
2. **Fast typecheck:** `ngpowers triage-rust check` *(adds `--workspace` unless `-p`/`--package`/`--manifest-path` is passed)*
3. **Strict Clippy:** `ngpowers triage-rust lint` *(adds `--workspace` by default and runs `cargo clippy --all-targets -- -D warnings`; set `NGPOWERS_ISOLATED_TARGET=1` to use `target-clippy`)*
4. **Tests:** `ngpowers triage-rust test [--with-coverage]` *(uses `cargo-nextest` when installed — version not auto-checked by wrapper — unless `NGPOWERS_RUST_NO_NEXTEST=1` or `--doc`; `--with-coverage` writes `.ngpowers/cache/coverage/lcov.info` via `cargo-llvm-cov`)*
5. **Build:** `ngpowers triage-rust build`
6. **Dependency CVE audit:** `ngpowers triage-security cargo-audit` *(or `cargo-deny`)*
7. **Large `.rs` files (> 300 lines):** Run `ngpowers code-map <path>` *(alias: `repo-skeletonizer`)* first, then targeted `read_file`.

**Lint suppression:**
- MUST NOT use blanket `#[allow(clippy::all)]` or bare `#[allow(...)]`.
- In rare justified cases, use `#[expect(clippy::<lint_name>, reason = "Clear architectural justification")]`.

---

## 7. Preconditions, Failure Handling & Boundaries

- **Preconditions:** MUST inspect root `Cargo.toml` (`edition`, `rust-version`, `[workspace.dependencies]`, `[workspace.lints]`) before editing code or adding crates.
- **Fail-Closed:**
  - Non-Rust repository (no `Cargo.toml`): **STOP** and report; do not scaffold Cargo files unless requested.
  - `triage-rust` exits `1` (`tool_not_installed` / `failed`) or times out (`300s`): report exact top-3 diagnostics; never claim checks passed.
  - `cargo-llvm-cov` missing: surface `coverage_hint` explicitly as an uncovered gap.
  - `triage-security cargo-audit` / `cargo-deny` exits `2` (`scanner_missing`): report incomplete SCA coverage; never treat as clean.
  - **Supply chain:** MUST NOT run `cargo nextest run --rerun` on untrusted portable recordings (`RUSTSEC-2026-0412`) or execute untrusted `build.rs` / proc-macros; prefer `min-publish-age` cooldowns in online CI (Rust 1.100+).
- **Delegation Boundaries:**
  - Diff-first mutation testing (`ngpowers mutate --engine rust --diff`, `cargo-mutants`) -> `ngpowers-mutation-testing` *(when enabled)*.
  - Full 6-phase CISO / ASVS audit -> `ngpowers-security-ciso` *(when enabled)*.
  - Repo-wide read-only 7-pillar audit -> `ngpowers-audit` *(when enabled)*.
  - Phase 4 gate, walkthrough & archive -> `ngpowers-verify` *(when enabled)*.
  - Shared `target/` caching across worktrees -> `ngpowers-worktrees` *(when enabled)*.
