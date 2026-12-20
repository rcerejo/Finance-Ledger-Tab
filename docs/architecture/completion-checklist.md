# Local completion checklist

1. **PostgreSQL:** migrate a disposable instance; run tests with a non-owner,
   non-superuser runtime role. Verify missing scope, pooled connections, and
   cross-user access at SQL and HTTP boundaries.
2. **Ingestion:** test statement-only accounts, bounded PDF/CSV uploads, retries,
   lineage, and two-user totals. Test initial sync, updates, removal, and retry
   with a mocked Sandbox provider; separately exercise real Sandbox Link.
3. **dbt:** build tenant views on PostgreSQL and reconcile posted totals by
   currency under the runtime role. Rerun the unaffected SQLite pipeline.
4. **Analytics and UI:** compare displayed totals to source data and marts;
   keep pending, unclear transaction types, and estimates explicit.
5. **Analyst:** only after data and auth integration pass, expose typed read-only
   operations through LangGraph, verify the evidence, and use deterministic
   responses by default. Do not send financial data to an external provider.
6. **Runbook:** document bootstrap, local smoke tests, backups, and remaining
   risks. Live Sandbox and Docker verification must not be inferred from mocks
   or Compose configuration.
