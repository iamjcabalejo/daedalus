---
name: rust
detect:
  files: ["**/*.rs", "Cargo.toml", "Cargo.lock"]
  signals: ["axum", "actix-web", "tokio", "clap", "serde", "sqlx", "sea-orm", "reqwest"]
evidence: seed — unvalidated
---

# Rust (services, CLIs, workers)

Rust crates and workspaces (Axum/Actix services, Tokio workers, clap CLIs). Combine with `sql-migrations` when SQL migration folders are present.

## Build

- **Edition and MSRV:** take the edition and toolchain from `Cargo.toml` / `rust-toolchain.toml`; don't require a newer compiler than the repo pins.
- **Errors:** use `Result` and crate error types (`thiserror` / `anyhow` as the repo does); propagate with `?`; never `.unwrap()` / `.expect()` on recoverable I/O in library or request paths.
- **Async:** Tokio (or the repo's runtime); every outbound call needs a timeout (`tokio::time::timeout`, reqwest timeouts); cancel via `CancellationToken` or task abort where appropriate.
- **When Axum or Actix-web is detected:**
  - thin handlers → services → data access;
  - extractors for auth and validated bodies; reject unauthorized before side effects;
  - one JSON error shape and correct status codes; no panic messages to clients.
- **Data:** sqlx / sea-orm / diesel with bound parameters only; short transactions; UTC timestamps.
- **Concurrency:** prefer message passing; document `Send`/`Sync` bounds; avoid holding locks across `.await` (Tokio).
- **Config:** env or clap flags validated at startup; no secrets in source.

## Review

### How the failure modes show up
- **FM-01 Partial failure:** a batch that returns one error and drops remaining items without per-item status.
- **FM-02 Unknown outcome:** `reqwest` without timeout; retrying after a write timeout without idempotency.
- **FM-04 Duplicates:** queue/consumer handlers that aren't idempotent under at-least-once delivery.
- **FM-05 Loops:** pagination or retry loops without a clear stop; backoff that never resets on success.
- **FM-06 Budgets:** blocking (`std::fs`, `std::thread::sleep`, sync Mutex) on the async runtime; missing request timeouts.
- **FM-07 Concurrency:** holding a `Mutex`/`RwLock` guard across `.await`; shared mutable state without synchronization.
- **FM-08 Silent degradation:** `let _ =` on `Result` for side effects; logging and continuing without metrics.
- **FM-13 Authz:** handlers that skip the auth extractor used elsewhere; trusting client-supplied tenant ids.
- **FM-14 Secrets:** tokens in `println!`/`dbg!`, committed `.env`, or URLs.
- **FM-16 Perf:** unbounded `fetch_all` into memory; N+1 queries in a loop.

### Stack-only checks
- **`unwrap`/`expect` on request paths** — raise when user or network input can trigger them.
- **`unsafe` blocks** need a safety comment and a clear invariant; raise when new `unsafe` lacks justification.
- **Workspace pins:** member crates use compatible dependency versions; lockfile updated with dependency changes.

## Test

- **Runner:** `cargo test` (unit + integration under `tests/`).
- **Async:** `tokio::test` or the repo's macro; don't leave futures unawaited.
- **HTTP:** `axum::test` / tower `oneshot` or Actix test helpers when present; prefer a disposable DB for sqlx tests.
- **Cases:** happy path, validation errors, auth failures, and the regression; assert on status and types, not panic strings.

## Commands

- **test:** `cargo test` (from `Cargo.toml`).
- **build:** `cargo build`.
- **lint / format:** `cargo clippy`, `cargo fmt --check` when used.
- **Unsafe:** migrate, deploy, publish (`cargo publish`) — never auto-run against shared environments.

## Entry points (scan mode)
- `main.rs` / `lib.rs` and `[[bin]]` targets;
- Axum/Actix router modules;
- Tokio task spawns and workers;
- clap CLI command definitions;
- `Cargo.toml` workspace members.
