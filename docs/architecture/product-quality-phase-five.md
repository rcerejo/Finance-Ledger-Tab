# Product quality checks

## Priorities

1. Make gross flows distinct from actual earnings/spending and bank balances.
   Keep per-currency totals, source rows and transaction evidence traceable.
2. Remove duplicate Overview fetches and redundant analyst intent routing.
   Compare the same local production builds in Chromium before and after.
3. Improve tablet/mobile navigation, motion preferences, search navigation,
   keyboard focus, upload feedback and analyst message readability.
4. Check six routes at 375, 768 and 1440 pixels, then rerun both dbt targets
   and the backend and browser workflows.

## Running the checks

Use the migrated local PostgreSQL API and restricted role described in
[local setup](../local-development.md). From the repository root after
installing frontend dependencies:

```powershell
./frontend/run-local.ps1 -Port 3038 -ApiPort 8027
```

Set `FINANCE_TEST_NEXT_URL` to the disposable preview. Run
`python -m pytest -qs tests/test_web_quality.py` to check responsive
overflow, page landmarks, current-page state and initial keyboard focus.
Timings include Chromium's network-idle wait and are smoke measurements,
not user-perceived latency or a Lighthouse score.

The year fixture validates exact signed-flow totals and row references by
currency. It intentionally does not imply that transfers are matched or
that refunds are netted against purchases. Confirmed transfer pairing and
refund attribution need explicit, auditable lineage rather than guesses
based on merchant names or equal amounts. Net cash flow is not a balance
statement. No live bank credentials are required for these checks.
