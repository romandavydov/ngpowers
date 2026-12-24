# Testing Pyramid & Numeric/Domain Invariants in Rust

Reference for [`ngpowers-rust`](../SKILL.md). Covers unit, integration, property-based, and benchmark testing plus numeric/time safety rules.

---

## 1. 4-Tier Testing Pyramid

### Tier 1: Unit Tests (`#[cfg(test)] mod tests`)
Place at the bottom of `.rs` files for fast verification of domain functions, parsers, and FSMs without network or disk I/O.
- Name tests `<unit>_<condition>_<expected>` (e.g., `moving_avg_with_nan_input_falls_back_to_prev`).
- Link NGPowers specs via `// @scenario: SCN-CORE-01` or function prefix `test_scn_core_01_...`.
- Prefer workspace `clippy.toml` (`allow-unwrap-in-tests = true`, `allow-expect-in-tests = true`). When an inline override is needed, scope `#[expect(clippy::unwrap_used, clippy::expect_used, reason = "test assertions")]` **strictly** to `mod tests`.

```rust
#[cfg(test)]
mod tests {
    use super::*;

    // @scenario: SCN-MATH-01
    #[test]
    fn sanitize_finite_replaces_nan_and_inf_with_fallback() {
        assert_eq!(sanitize_finite(f64::NAN, 0.0), 0.0);
        assert_eq!(sanitize_finite(f64::INFINITY, -1.0), -1.0);
        assert_eq!(sanitize_finite(42.5, 0.0), 42.5);
    }
}
```

### Tier 2: Crate Integration & In-Memory `axum` Tests (`tests/*.rs`)
Files in `crates/<name>/tests/*.rs` compile as external consumers and verify only the public API. Test `axum` routers via `tower::ServiceExt::oneshot` to avoid TCP port conflicts and run hundreds of HTTP tests in parallel in milliseconds:

```rust
use axum::{body::Body, http::{Request, StatusCode}};
use http_body_util::BodyExt;
use tower::ServiceExt;

#[tokio::test]
async fn health_endpoint_returns_ok_json() {
    let app = api_server::build_router(api_server::TestState::in_memory());

    let response = app
        .oneshot(
            Request::builder()
                .uri("/api/health")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();

    assert_eq!(response.status(), StatusCode::OK);
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    let payload: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(payload["status"], "ok");
}
```

### Tier 3: Property-Based Invariant Tests (`proptest`) & Mutation Testing
Mandatory for binary codecs (WAL, ZSTD, network frames), ring buffers, and streaming algorithms:
1. **Codec Roundtrip & Fuzzing:** Decoder MUST NOT panic on arbitrary `&[u8]`, and `decode(encode(x)) == Ok(x)`.
2. **Causal / Prefix Consistency (No Lookahead):** A streaming aggregator output at step `t` given prefix `items[..=t]` MUST match bit-for-bit the output at index `t` given the full slice `items[..N]`.

```rust
use proptest::prelude::*;

const WARMUP_LEN: usize = 20;

proptest! {
    #[test]
    fn rolling_aggregator_is_causal_and_prefix_consistent(
        samples in prop::collection::vec(1.0f64..100_000.0, (WARMUP_LEN + 10)..120)
    ) {
        let full_series = compute_rolling_metric(&samples);
        for t in WARMUP_LEN..samples.len() {
            let prefix_series = compute_rolling_metric(&samples[..=t]);
            prop_assert_eq!(
                prefix_series[t].to_bits(),
                full_series[t].to_bits(),
                "Prefix inconsistency detected at index {}", t
            );
        }
    }
}
```

For diff-first mutation testing (`cargo-mutants` via `ngpowers mutate --engine rust --diff`), delegate workflow and survived-mutant triage to `ngpowers-mutation-testing` *(when enabled)*.

### Tier 4: Performance & Allocation Benchmarks (`criterion` / `divan`)
Every hot-path optimization (`crates/*/benches/*.rs`) MUST be backed by before/after throughput and allocation measurements (`cargo bench`).

---

## 2. Numeric & Time Guardrails

1. **Money, balances & exact accounting — zero `f64` drift:**
   - Compute balances, prices, quotas, and fees in `rust_decimal::Decimal` or integer minor units (`i64`) using `checked_add`, `checked_sub`, `checked_mul`.
   - MUST NOT compare `f64` with `==` (use `(a - b).abs() <= eps` for analytics only).
2. **`NaN` / `Inf` contamination barrier:**
   - Guard divisions in streaming metrics with `denom.abs() <= f64::EPSILON || !denom.is_finite()`. A single `NaN` entering a recursive accumulator (EMA / Welford) poisons the metric until restart.
3. **Monotonic vs wall-clock timestamps:**
   - Use `std::time::Instant` (monotonic, immune to NTP jumps) for local timeouts and latency; use UTC timestamps (`i64` Unix ms, `chrono::DateTime<Utc>`, or `time::OffsetDateTime`) for business events.
