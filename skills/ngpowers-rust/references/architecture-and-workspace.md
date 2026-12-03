# Cargo Workspace Architecture, Domain Boundaries & Module Layout

Reference for [`ngpowers-rust`](../SKILL.md). Covers `Cargo.toml` templates, hexagonal crate boundaries, vertical `axum` slicing, and Type-State / Newtype patterns.

---

## 1. Reference Cargo Workspace Topology

Enforce a strict directed acyclic graph (DAG) of crates with zero circular dependencies:

```text
project-root/
├── Cargo.toml                      # Unified resolver = "2", [workspace.dependencies], [workspace.lints]
├── Cargo.lock                      # Always committed for reproducible service builds
├── crates/
│   ├── <domain>-core/              # Pure Domain: types, Newtypes, business rules, errors (thiserror), port traits
│   │   ├── Cargo.toml              # 0 network/async dependencies!
│   │   └── src/
│   │       ├── lib.rs              # Module declarations & explicit pub use facade only (<= 100 lines)
│   │       ├── types.rs            # Domain primitives & Newtypes
│   │       ├── telemetry.rs        # Submodule root for telemetry/aggregation
│   │       └── telemetry/
│   │           ├── math.rs         # Pure aggregation functions
│   │           └── snapshot.rs
│   ├── <domain>-storage/           # Infrastructure Adapter: RingBuffers, WAL, Cold ZSTD, SQL/Redis
│   ├── <domain>-ingestor/          # Infrastructure Adapter: external WS/REST/gRPC clients, stream parsing
│   ├── <domain>-app/               # Application / Use Cases: workflows, orchestration, FSM
│   └── <app>-server/               # Binary / Transport Adapter: Axum HTTP/SSE/WS, metrics, DI wiring
│       ├── Cargo.toml
│       └── src/
│           ├── main.rs             # Config load, tracing init, graceful shutdown (<= 120 lines)
│           ├── lib.rs              # Router builder shared by main and integration tests
│           ├── state.rs            # AppState / sub-states (FromRef)
│           ├── error.rs            # ApiError -> IntoResponse
│           ├── middleware/         # Auth, rate-limit, request-id
│           └── api/                # Vertical domain slices (<= 300-400 lines/file)
│               ├── events.rs
│               └── events/
│                   ├── routes.rs
│                   ├── handlers.rs
│                   └── dto.rs
```

---

## 2. Root `Cargo.toml` with Strict Workspace Lints

Define compiler guardrails once in root `Cargo.toml` and inherit via `[lints] workspace = true` in every member crate:

```toml
[workspace]
resolver = "2"
members = [
    "crates/domain-core",
    "crates/storage-adapter",
    "crates/event-ingestor",
    "crates/workflow-engine",
    "crates/api-server",
]

[workspace.package]
version = "1.0.0"
edition = "2021" # or "2024" when MSRV supports it
rust-version = "1.82"

[workspace.lints.rust]
unsafe_code = "warn"
rust_2018_idioms = { level = "warn", priority = -1 }
unreachable_pub = "warn"
unused_must_use = "deny"

[workspace.lints.clippy]
all = { level = "warn", priority = -1 }
pedantic = { level = "warn", priority = -1 }
# Production safety guardrails
unwrap_used = "deny"
dbg_macro = "deny"
todo = "deny"
unimplemented = "deny"
await_holding_lock = "deny"
undocumented_unsafe_blocks = "deny"
large_futures = "warn"
large_types_passed_by_value = "warn"
needless_pass_by_value = "warn"
cloned_instead_of_copied = "warn"
implicit_clone = "warn"
# Pragmatic relaxations for pedantic noise
module_name_repetitions = "allow"
missing_errors_doc = "allow"
must_use_candidate = "allow"

[profile.release]
opt-level = 3
lto = "thin"
codegen-units = 1
strip = "symbols"
```

Member crate `crates/<name>/Cargo.toml`:
```toml
[package]
name = "domain-core"
version.workspace = true
edition.workspace = true

[lints]
workspace = true

[dependencies]
serde.workspace = true
thiserror.workspace = true
```

---

## 3. Dependency Inversion: Static vs Dynamic Dispatch

Choose generics (`<R: Repo>`) vs trait objects (`Arc<dyn Repo>`) by execution temperature:

- **Hot path (stream processing, parsing, in-memory aggregation) -> Static Dispatch (`<S: EventFeed>`):**
  Monomorphizes and inlines without `vtable` indirection or heap allocation.
- **Composition boundary (HTTP server, dynamic plugin registry) -> Dynamic Dispatch (`Arc<dyn NotificationGateway + Send + Sync>`):**
  Cuts compile time and avoids `AppState<A, B, C, D>` type explosion.

```rust
// In domain-core: narrow consumer-oriented port (ISP)
pub trait EventReader: Send + Sync {
    fn latest_records(&self, stream_key: &str, limit: usize) -> Result<Vec<EventRecord>, DomainError>;
}

// In application crate: generic over port for zero-cost testing & production reuse
pub struct AnomalyDetector<R> {
    reader: R,
    threshold: f64,
}

impl<R: EventReader> AnomalyDetector<R> {
    pub fn new(reader: R, threshold: f64) -> Self {
        Self { reader, threshold }
    }

    pub fn evaluate(&self, stream_key: &str) -> Result<Option<Alert>, DomainError> {
        let records = self.reader.latest_records(stream_key, 24)?;
        // Pure domain logic...
        Ok(None)
    }
}
```

---

## 4. Make Illegal States Unrepresentable: Newtypes & Type-State FSM

### Zero-Cost Newtype with Entry Validation (Parse, Don't Validate)
```rust
use serde::{Deserialize, Serialize};
use thiserror::Error;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum IdentifierError {
    #[error("identifier cannot be empty or exceed 24 ASCII chars: {0}")]
    InvalidFormat(String),
}

#[repr(transparent)]
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
pub struct ResourceKey(Box<str>);

impl ResourceKey {
    pub fn try_new(raw: &str) -> Result<Self, IdentifierError> {
        let trimmed = raw.trim();
        if trimmed.is_empty() || trimmed.len() > 24 || !trimmed.bytes().all(|b| b.is_ascii_alphanumeric()) {
            return Err(IdentifierError::InvalidFormat(raw.to_owned()));
        }
        Ok(Self(trimmed.to_ascii_uppercase().into_boxed_str()))
    }

    #[inline]
    pub fn as_str(&self) -> &str {
        &self.0
    }
}
```

### Type-State Pattern for Job / Transaction Lifecycle
Transitions are verified at compile time — completing an unstarted job cannot compile:
```rust
use std::marker::PhantomData;

pub struct Draft;
pub struct Active {
    pub started_at_ms: i64,
}
pub struct Completed {
    pub duration_ms: i64,
}

pub struct WorkflowJob<State> {
    pub key: ResourceKey,
    pub state: State,
    _marker: PhantomData<State>,
}

impl WorkflowJob<Draft> {
    pub fn start(self, started_at_ms: i64) -> WorkflowJob<Active> {
        WorkflowJob {
            key: self.key,
            state: Active { started_at_ms },
            _marker: PhantomData,
        }
    }
}

impl WorkflowJob<Active> {
    pub fn complete(self, finished_at_ms: i64) -> WorkflowJob<Completed> {
        let duration_ms = (finished_at_ms - self.state.started_at_ms).max(0);
        WorkflowJob {
            key: self.key,
            state: Completed { duration_ms },
            _marker: PhantomData,
        }
    }
}
```

---

## 5. Vertical `axum` Decomposition & Error Handling

MUST NOT cram dozens of endpoints and `AppState` into a single `lib.rs`. Use modular sub-routers, `FromRef` for narrowed state extractors, and a unified `ApiError`:

```rust
// src/error.rs
use axum::{http::StatusCode, response::{IntoResponse, Response}, Json};
use serde::Serialize;

#[derive(Debug, thiserror::Error)]
pub enum ApiError {
    #[error("invalid parameter: {0}")]
    BadRequest(String),
    #[error("unauthorized")]
    Unauthorized,
    #[error("resource not found: {0}")]
    NotFound(String),
    #[error("internal failure")]
    Internal(#[from] anyhow::Error),
}

#[derive(Serialize)]
struct ErrorBody<'a> {
    error: &'a str,
    message: String,
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let (status, code) = match &self {
            Self::BadRequest(_) => (StatusCode::BAD_REQUEST, "bad_request"),
            Self::Unauthorized => (StatusCode::UNAUTHORIZED, "unauthorized"),
            Self::NotFound(_) => (StatusCode::NOT_FOUND, "not_found"),
            Self::Internal(err) => {
                tracing::error!(error = ?err, "unhandled internal error");
                (StatusCode::INTERNAL_SERVER_ERROR, "internal_error")
            }
        };
        let msg = match &self {
            Self::Internal(_) => "internal server error".to_owned(),
            other => other.to_string(),
        };
        (status, Json(ErrorBody { error: code, message: msg })).into_response()
    }
}
```
