# Security Invariants: Rust (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-security cargo-audit`, `ngpowers triage-security cargo-deny`, `ngpowers triage-security owasp-scan`, `ngpowers triage-rust lint`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `RS-SEC-01` | `unsafe` without soundness proof, `&mut` aliasing, bare `Send`/`Sync` (`CWE-119`) | `#![forbid(unsafe_code)]` in app crates; `// SAFETY:` + `cargo +nightly miri test` for every `unsafe` | CRIT |
| `RS-SEC-02` | `MaybeUninit::assume_init()` or `mem::transmute` on untrusted bytes (`CWE-416`) | Use safe `TryFrom`, `from_le_bytes`, or `zerocopy` without reading uninitialized memory | CRIT |
| `RS-SEC-03` | `a * b` / `a + b` or `val as u32` on external data in `--release` (`CWE-190/681`) | `checked_*`/`saturating_*` + `TryFrom` (release wraps on overflow); `rust_decimal` + `is_finite()` | HIGH |
| `RS-SEC-04` | `.unwrap()`, `.expect()`, `slice[idx]` outside `#[cfg(test)]` or `std::sync::Mutex` (`CWE-248`) | Use `?`, `.get(idx)`, `thiserror`, `parking_lot::Mutex`, `CatchPanicLayer` (no stack traces) | HIGH |
| `RS-SEC-05` | Holding `MutexGuard` across `.await` or sync I/O/CPU inside `async fn` (`CWE-400`) | Drop sync lock before `.await`; offload heavy CPU/I/O to `tokio::task::spawn_blocking` / `rayon` | HIGH |
| `RS-SEC-06` | `tokio::sync::mpsc::unbounded_channel` for external data streams (`CWE-400`) | Bounded `mpsc::channel(cap)` with explicit backpressure (`try_send` / timeout / 429) | HIGH |
| `RS-SEC-07` | Non-cancel-safe operations inside `tokio::select!` (`CWE-362`) | Verify cancellation safety of `select!` branches (pin future or commit state atomically) | MED |
| `RS-SEC-08` | `bincode` (`RUSTSEC-2025-0141` unmaintained), unbounded deserialization, or `serde` DTO without `deny_unknown_fields` (`CWE-502/770`) | Use maintained codecs (`postcard`, `wincode`, `rkyv`) with bounded size limits + `DefaultBodyLimit` + `#[serde(deny_unknown_fields)]` | HIGH |
| `RS-SEC-09` | `sqlx::query(&format!(...))` with interpolated parameters (`CWE-89`) | Strictly `sqlx::query!` / `.bind(...)`; allow-list sort columns via `match`/enum | CRIT |
| `RS-SEC-10` | `Command::new("sh").arg("-c")` or user CLI args without `--` (`CWE-78`) | Direct `Command::new(bin)` with arg array, allow-list, `--` separator, and `env_clear` when needed | CRIT |
| `RS-SEC-11` | `Path::join(user_path)` (resets base on leading `/`) or raw ZIP extract (`CWE-22`) | Use `cap_std::fs::Dir` or allow only `Component::Normal` and reject symlinks | HIGH |
| `RS-SEC-12` | `reqwest` default redirects or `danger_accept_invalid_certs(true)` (`CWE-918/295`) | `redirect::Policy::none()`, custom `reqwest::dns::Resolve` blocking private/IMDS IPs, forbid TLS bypass | CRIT |
| `RS-SEC-13` | `String` for secrets, `==` for tokens, OpenSSL instead of `rustls` (`OWASP A04:2025`) | `secrecy::SecretBox`/`ZeroizeOnDrop`, `subtle::ConstantTimeEq`, `rustls` (`aws-lc-rs` + `X25519MLKEM768`), `argon2` + `OsRng` | HIGH |
| `RS-SEC-14` | Missing `Cargo.lock` in service, unaudited `build.rs`, `cargo-nextest < 0.9.150` `--rerun` on untrusted archives (`RUSTSEC-2026-0412`), or missing AuthZ in `axum` (`A03/A01`) | `Cargo.lock` + `--locked`, `cargo-audit`/`cargo-deny`, optional CI `min-publish-age` (Rust 1.100+), `cargo-nextest >= 0.9.150`, isolate untrusted `build.rs`, `AuthenticatedUser` extractor | HIGH |

## PR / Verify Gate
- **BLOCKED if** `ngpowers triage-rust lint` or `ngpowers triage-security cargo-audit` / `owasp-scan` reports violations or CRITICAL/HIGH CVEs.
- **BLOCKED if** production code (outside `#[cfg(test)]`) adds `.unwrap()`, `.expect()`, `slice[i]`, `unbounded_channel`, or `danger_accept_invalid_certs(true)`.
- **BLOCKED if** an `unsafe` block lacks a `// SAFETY:` comment or leaks into the public API.
