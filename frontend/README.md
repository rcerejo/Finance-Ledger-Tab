# Finance Ledger Lab web app

The Next.js app uses the [Next.js App Router](https://nextjs.org/docs/app/getting-started/installation)
and [Tailwind CSS](https://tailwindcss.com/docs/installation/framework-guides/nextjs).
It runs alongside (and does not replace) the Python API, Streamlit
and the legacy SQLite workflow. Run the API against a migrated local
PostgreSQL database using the restricted runtime role. Existing installations
need Alembic revision `0004_planning_preferences` and the updated planning
column grants in `deployment/local/migrate.py`.

From the repository root:

```powershell
cd frontend
$env:FINANCE_API_ORIGIN = "http://127.0.0.1:8000"
npm ci
npm run dev -- --port 3000
```

Open [the local web app](http://127.0.0.1:3000). The API origin is server-side
configuration, read at build/startup. The app sends requests to the same
origin, uses the API's HTTP-only session and CSRF cookies, and does not put
credentials or transaction data in local storage. Use only trusted local APIs
and synthetic data on the demo. Plaid Link requires Sandbox credentials on the
backend; do not use real bank credentials.

```powershell
npm run typecheck
npm run build
```

The browser integration test is opt-in: set `FINANCE_TEST_NEXT_URL` to a
running instance backed by a disposable database, then run
`python -m pytest -q tests/test_next_web_smoke.py` from the repository root
with Playwright and Chrome available.
