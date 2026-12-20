# Multi-User Finance Architecture

## Decision

Keep the current Streamlit + SQLite workflow operational as the single-user legacy/local mode. Add a synchronous FastAPI service boundary, SQLAlchemy 2 repositories, Alembic migrations, and PostgreSQL for multi-user data. Do not dual-write, automatically migrate, or expose the existing SQLite database. A later migration runs against an explicit copy and maps its records to one explicitly selected owner.

Development and automated tests are Sandbox-only. Production environment selection must fail closed in code, not just in documentation. Do not activate real credentials, link a real account, or deploy a public endpoint without separate approval.

## Tenant Data Model

Use UUID primary keys for platform records, PostgreSQL `NUMERIC` for money, UTC timestamps, and composite tenant foreign keys. Tables:

- `users`: normalized unique email, password hash, active/disabled status, timestamps.
- `sessions`: user ID, hash of opaque session token, expiry/revocation timestamps, CSRF token hash; never store the bearer token.
- `financial_connections`: user ID, Plaid environment constrained to `sandbox`, Plaid Item ID, encrypted-token-vault reference, institution metadata, lifecycle status.
- `financial_accounts`: user ID, connection ID, provider account ID, masked display metadata, type/subtype/currency, balance fields and `balance_as_of`.
- `statement_imports`: user ID, file hash unique per user, parser/version, validation status, statement period and safe source metadata.
- `financial_transactions`: user ID, account ID, normalized signed amount, currency, transaction/authorized/posting dates, description/merchant/category, pending/removed state, created/updated timestamps.
- `transaction_sources`: tenant-scoped links from a canonical transaction to provider transaction IDs or statement file/row IDs, with source type and matching method/confidence. Preserve both lineages when records are reconciled; do not discard ambiguous overlaps.
- `sync_runs`: user ID, connection ID, start/end, outcome, counts and redacted error code/message.
- `sync_state`: user ID, connection ID, product, opaque cursor and update time. Cursor advancement and transaction changes commit atomically after all pages succeed.
- `webhook_events`: connection reference, idempotency digest, event type, received/processed status and retry count; avoid retaining raw financial payloads.
- `audit_events`: actor, action, object reference and correlation ID; never record credentials or full transaction details.

Every tenant-owned row has `user_id NOT NULL`. Composite foreign keys such as `(user_id, connection_id)` and `(user_id, account_id)` prevent cross-tenant references. Enable PostgreSQL RLS as defense in depth; set tenant context only from authenticated server-side identity. Authorization remains mandatory in service/repository methods.

Plaid Item tokens live in an encrypted token vault whose encryption keys are outside PostgreSQL. Relational tables store only a vault reference. In local Sandbox development, a Windows credential-store adapter may remain available; it is not the multi-user production vault.

## Contracts

- Auth routes: `POST /auth/register`, `/auth/login`, `/auth/logout`; `GET /auth/me`. Use Argon2id password hashing, opaque server-side sessions, secure HttpOnly SameSite cookies, CSRF protection, expiry/revocation, and rate limits.
- Connection routes: `POST /api/connections/link-token`, `/api/connections/exchange`; `POST /api/connections/{connection_id}/update-link-token`; `GET /api/connections`.
- Account route: `GET /api/accounts` returns only the authenticated user's account summaries and balance freshness.
- Sync route: `POST /api/connections/{connection_id}/sync` starts a tenant-scoped sync run. `/transactions/sync` changes and the final cursor commit in one database transaction. On failure, leave the old cursor and persist a redacted failure state.
- Transaction route: `GET /api/transactions` accepts validated date/account/category filters and pagination; every query is scoped by the authenticated user in the service layer and reinforced by RLS.
- Disconnect route: `DELETE /api/connections/{connection_id}` revokes the Plaid Item and removes the token reference. Local data retention/deletion is a separate explicit policy/action; disconnect must not silently erase statement imports.
- Webhook route: `POST /api/webhooks/plaid` verifies Plaid's signed verification JWT, age and body hash, persists an idempotency record, acknowledges quickly, and requests a scoped sync. It does not trust an `item_id` until verified and resolved server-side.
- Internal types live in `contracts/platform.py`. All request handlers receive `AuthenticatedUser`; repositories take that scope explicitly. Plaid services receive repository and token-vault interfaces and never receive browser credentials other than the one-time public token.
- `AuthRepository` is the only auth persistence interface; it stores password hashes and session-token hashes, never raw passwords or bearer cookies. `FinanceRepository` is the only finance persistence interface; every method takes `AuthenticatedUser`.
- The Streamlit multi-user UI calls the API client and does not issue arbitrary SQL. Existing local-mode UI behavior remains supported.
- Later analytics tools accept server-created user scope plus bounded filters. The LLM cannot submit user IDs or arbitrary SQL; tools return deterministic values and internal transaction references.

Response envelopes are stable JSON objects: auth returns `{user_id,email}` (and `/auth/me` returns `{user_id}`); Link token routes return `{link_token}`; exchange returns `{connection,sync}`; list routes return `{connections:[...]}`, `{accounts:[...]}`, and `{transactions:[...]}`; sync returns `{sync_run}`; disconnect returns `{disconnected:true,local_data_retained:true}`. Browser clients read the `finance_csrf` cookie and send the matching `X-CSRF-Token` header for state-changing cookie-authenticated requests.

## Invariants

1. User identity is derived from the authenticated session, never from request data, filenames, a statement, or the LLM.
2. Every read, write, sync job and analytics query is user-scoped in application code and protected by tenant constraints/RLS.
3. Plaid access tokens, secrets, Link tokens and authorization headers are not returned to browsers, logs, tests, traces or LLMs.
4. The only enabled Plaid environment in development is Sandbox. A production configuration must be rejected until a separately approved change.
5. Same-source ingestion is idempotent by stable source ID. Cross-source matching is explicit, lineage-preserving, and ambiguity-aware; masked account numbers or description similarity alone are not proof of identity.
6. Pending-to-posted replacement, modifications, removals and cursor advancement are atomic and replay-safe.
7. Disconnecting a bank and deleting local financial history are distinct actions with clear user confirmation.
8. Analytics use read-only, parameterized repository queries and deterministic SQL/Python calculations; LangGraph explains results and includes transaction references but cannot mutate financial data.

## Ownership and Dependency Graph

`contracts/platform.py` and this document are the shared interface baseline. Keep subsequent writes disjoint:

```text
contracts + architecture (orchestrator)
        +-------------------------------+
        |               |               |
        v               v               v
Auth/security      PostgreSQL/data    Plaid service
Agent 3            Agent 4            Agent 2
        |               |               |
        +---------- authenticated scoped service contracts
                                |
                                v
                       Streamlit/API client
                           Agent 5
                                |
                                v
               synthetic multi-user integration tests
                                |
                                v
              LangGraph tools only after data/auth gates
```

- Agent 2 owns `integration/` (including a compatibility-preserving evolution of `plaid_local.py`) and Plaid tests. It consumes contracts and repository interfaces; it does not own auth middleware, database migrations, the root Streamlit entrypoint, or shared dependency manifests.
- Agent 3 owns `auth/`, `security/`, auth/session routes and auth/isolation tests. It does not own Plaid/provider code, database migrations, dbt, or the root Streamlit entrypoint.
- Agent 4 owns `db/`, PostgreSQL migrations/repositories, tenant-aware ingestion, dbt model adaptations, and data tests. It does not own auth handlers, Plaid network routes, or Streamlit UI.
- Agent 5 owns new UI components/pages and `app/api_client.py` plus UI tests. It may use mocked API contracts; it does not edit `app/streamlit_app.py`, API implementation, auth, migrations, or shared dependency manifests. The orchestrator owns composition/integration files.
- Only the orchestrator edits `requirements.txt`, the root Streamlit entrypoint, shared contracts, and top-level project documentation during integration.

Each agent works from the accepted interface document and stays within its assigned file scope. For this execution, agents wrote only within disjoint owned paths in the shared checkout; they did not create separate git worktrees. The pre-existing dirty files were preserved. Future parallel changes should use dedicated worktrees where available.

## Implementation Status (2026-12-19)

See [the local completion checklist](completion-checklist.md) and [startup guide](../local-development.md).

The development build now composes signup, statement-only accounts, bounded PDF/CSV
imports, Sandbox connection and sync, tenant analytics, and a local analyst.
PostgreSQL 17 was run from a disposable portable Windows distribution without
installing a service. Alembic applied and the non-owner runtime role passed
cross-tenant SQL and HTTP tests, missing context, pool reuse, and session and
webhook lookups. Four PostgreSQL dbt views built and 18 data tests passed.
The HTTP synthetic scenario reconciles source, API and dbt totals for two users.
The legacy single-user SQLite app remains separate.

Plaid's browser and backend have been tested with fake Sandbox results and
synthetic signatures only. Live Sandbox credentials were unavailable. This
machine has no Docker, so the Compose definition was not launched here.

The analyst uses an allowlisted LangGraph workflow when installed and deterministic
route/lookup/explain functions otherwise. It has no external model, checkpoint,
arbitrary SQL, credential access, or financial write tool. Evidence IDs come
from the same tenant-scoped reads that computed the metrics. Questions use the
selected window or available history, not unrestricted natural-language date
interpretation. Recurring and forecast results are estimates, not confirmations.

Remaining production blockers include shared rate limits, hardened sessions and
secret management, durable workers and webhook processing, upload isolation and
resource quotas, monitoring, auditing, account erasure, and verified backup
and restore. Exact-file retries are safe; ambiguous overlaps remain visible.
Positive credits are not necessarily wages: the application does not reliably
classify refunds, transfers, or reversals as separate semantic transaction types.

### Previous prototype record

The auth, scoped repository, Sandbox service, webhook verification, tenant ingestion, dbt tenant view, Plaid Link component, and multi-user Streamlit modules are prototypes in this repository. The legacy `app/streamlit_app.py` remains the supported local SQLite application. The multi-user modules are not yet a launchable product: Plaid Link is wired but was not visually exercised against Plaid; the local API runner needs PostgreSQL and a vault key; its encrypted file vault and process-local rate limiter are development-only. Do not expose this prototype publicly or use real accounts.

For local-only API experiments, `python -m api.dev_server` expects a PostgreSQL database URL, `PLAID_ENV=sandbox`, and a base64url AES key in `PLAID_TOKEN_VAULT_KEY`; the ciphertext vault directory defaults outside the repository. This runner binds to loopback and uses an in-process rate limiter only. The API factory is injectable for tests and other controlled local compositions. These development defaults are not production deployment guidance.

PostgreSQL RLS, the migration, and the exact session-hash / signed Sandbox webhook lookup policies have not been exercised against PostgreSQL in this environment. Docker, `psql`, WSL, and a local PostgreSQL service are unavailable. The integration test is opt-in via `FINANCE_TEST_POSTGRES_URL` and remains skipped. Webhook work is currently synchronous rather than durably queued, and DB-backed webhook claim behavior still needs a live concurrency/retry test. No legacy SQLite migration command is implemented; migration must remain a separately reviewed, explicit task against a user-selected copy.

Deterministic read-only analytics are available at `/api/analytics/*`; they use bounded tenant-scoped repository reads and include transaction references. Recurring-transaction detection and spending-change alerts are transparent heuristics, not verified classifications. These endpoints currently calculate from normalized PostgreSQL repository rows, not from dbt marts. The tenant dbt model has not been run against PostgreSQL or proven safe with the runtime role; it must not be exposed as an analytics source until security-invoker/tenant behavior is verified. The multi-user statement importer has no upload route/UI yet, and the legacy SQLite uploader remains local-only. LangGraph agents were not started because the tenant authorization and PostgreSQL gates are not yet validated. Production Plaid, public deployment, real-bank connections, and real credentials remain disabled.

Analytics response contracts: `GET /api/analytics/spending` returns `{items:[{month,merchant,category,spending,transaction_ids}]}`; `/trends` and `/cash-flow` return monthly `{income,expenses,net,transaction_ids}`; `/recurring` returns candidate merchant, direction, cadence, amount, occurrence count, and evidence IDs; `/unusual-spending` compares the latest month to up to three preceding months and flags only when spend exceeds 150% of baseline and is at least 50 currency units higher; `/balances` returns account balances and freshness. Expenses are negative in storage and returned as positive spending magnitudes; positive refunds/credits contribute to income and net. Recurrence candidates require at least three merchant-matched transactions within 5% amount variance and a cadence near weekly, monthly, quarterly, or annual. These are explainable indicators for review, not financial advice.

## Migration and Gates

Do not migrate the user's live SQLite file automatically. An explicit migration command accepts a user-selected database copy and owner identity, preserves legacy IDs and raw lineage, and reports counts/totals without dropping duplicates. Plaid credentials are not migrated; the owner reconnects in Sandbox.

Acceptance order: (1) interfaces and ownership accepted; (2) tenant schema, auth, and cross-user isolation tests; (3) Sandbox Plaid lifecycle and sync tests; (4) statement/Plaid lineage and dbt reconciliation tests; (5) mocked UI + two-synthetic-user end-to-end tests; (6) read-only analytics evaluation; (7) independent security/release review. Production and public deployment are outside these gates and require separate approval.
