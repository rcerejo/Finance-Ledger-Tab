# Local Multi-User Development

This stack is for synthetic data on a developer's machine. It does not migrate the legacy SQLite ledger, require Plaid credentials, or enable production Plaid. Do not proxy or expose any of its ports publicly.

## Start On Windows

Open PowerShell in the repository root. Docker Desktop must be running in Linux-container mode with Compose v2 available; check with `docker info` and `docker compose version`. No native PostgreSQL, Python packages, or changes to Anaconda are needed for this path.

Generate a private environment file once per checkout. The following uses PowerShell's installed .NET runtime, with no separate Python required:

```powershell
$file = 'deployment/local/local.env'
if (Test-Path $file) { throw "$file already exists; preserve its vault key and database passwords." }
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
function New-LocalSecret {
    $bytes = New-Object byte[] 32
    $rng.GetBytes($bytes)
    [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}
Get-Content deployment/local/local.env.example | ForEach-Object {
    if ($_ -match '^(FINANCE_(ADMIN|MIGRATOR|RUNTIME|DBT)_PASSWORD|PLAID_TOKEN_VAULT_KEY)=$') {
        "$($Matches[1])=$(New-LocalSecret)"
    } else { $_ }
} | Set-Content -Encoding ascii $file
$rng.Dispose()
```

Run these commands from the root, also setting `$stack` in each new PowerShell session:

```powershell
$stack = @('--env-file', 'deployment/local/local.env', '-f', 'compose.local.yml')
docker compose @stack config --quiet
docker compose @stack up --build -d
docker compose @stack ps --all
docker compose @stack logs migrate
```

Migration is a one-shot service and should exit with code 0. It upgrades both databases before the API starts. Open [Streamlit](http://127.0.0.1:8501); the loopback API is at `http://127.0.0.1:8000`. If a port is taken, change its `FINANCE_*_HOST_PORT` in `local.env` and use the matching host URL. Containers still use fixed internal ports. To pick up source changes, rerun `up --build -d`; no working-tree bind mount is used for the app.

For a native Windows setup with an already migrated PostgreSQL database, create
a separate Python 3.12 venv; install `requirements.txt` and optionally
`requirements-analyst.txt`. Run `python -m api.dev_server` with the restricted
`FINANCE_DATABASE_URL` and a privately generated `PLAID_TOKEN_VAULT_KEY`.
In a second shell run:

```powershell
./deployment/local/run-ui.ps1 -Python .\.venv\Scripts\python.exe
```

The owner role should run Alembic and grant runtime permissions separately.
Use the role and table grants in `deployment/local/` as the reference. Never
reuse the migration login as the API login.

The conversational analyst needs migration `0003_assistant_persistence` and
its explicit runtime grants. Upgrade and restart the API before opening
**Analyst** on an existing checkout. See the
[conversation and local model guide](architecture/analyst-phase-three.md).

## Roles And Test Defaults

| Role | Access |
| --- | --- |
| `finance_admin` | PostgreSQL bootstrap only; not passed to app, migration, dbt, or test containers |
| `finance_migrator` | Owns the databases and application schema objects; runs Alembic, then applies explicit grants |
| `finance_runtime` | Non-owner, no RLS bypass, no DDL, no truncation; application-table DML only. Test service uses the same role on a separate database |
| `finance_dbt` | Reads three source tables through RLS and owns only the `finance_analytics` output schema; not used by the API |

The API uses database `finance`; the harness deliberately uses only `finance_test`. Compose injects `FINANCE_TEST_POSTGRES_URL` as `postgresql+psycopg://finance_runtime:<runtime-password>@db:5432/finance_test`. An existing host virtual environment can use the same URL with `127.0.0.1:55432` instead of `db:5432` (use your configured port). Use only the disposable test database, never the API database or personal data. Do not run RLS tests as the bootstrap admin or migrator. Keep database passwords URL-safe as generated above.

## Smoke Tests

1. Open Streamlit in two independent browser sessions (for example, regular and private). Register separate synthetic `example.test` addresses. In **Statements**, add a USD statement account for each user. Import a CSV with headers `date,description,amount` and a row such as `2026-05-02,Synthetic coffee,-4.25`. Give the second user a different amount. Check **Transactions**, **Insights**, and **Analyst** (ask “What did I spend the most on?”). Reimport the file and check the total stays the same. Log out of one user and confirm the other stays signed in.
2. Run the live database harness. It must run, not skip; any failure blocks claims of tenant isolation. The harness can leave committed synthetic fixtures in `finance_test`.

   ```powershell
   docker compose @stack run --build --rm test
   ```

3. Run the PostgreSQL dbt models and data tests:

   ```powershell
   docker compose @stack run --build --rm dbt
   ```

   The PostgreSQL profile disables SQLite models and tests. The dbt role can build the tenant views with no tenant context, but under RLS it reads zero source rows by default. A successful empty build is a wiring check, not proof of reconciliation or isolation. After building, signed-in users can compare **Insights → dbt monthly reconciliation** to their transaction history. To exercise dbt tests on known records in `finance`, use a synthetic user's UUID:

   ```powershell
   $tenantId = '<synthetic user UUID>'
   docker compose @stack run --rm -e "PGOPTIONS=-c app.user_id=$tenantId" dbt
   ```

   Keep the dbt login trusted: it can select a tenant context, like the trusted backend. Do not share it with application users or grant runtime access to arbitrary dbt outputs.
4. Optional Plaid smoke: set only Sandbox `PLAID_CLIENT_ID` and `PLAID_SECRET` in the ignored file, then run `docker compose @stack up -d --force-recreate api ui`. Use a Sandbox test institution in Link, sync once, sync again to watch for duplicates, and disconnect. The browser needs network access for the Plaid SDK. No public webhook forwarding is configured; use manual sync.

## Stop And Troubleshoot

- `docker compose @stack down` stops containers while retaining the database and encrypted vault. `docker compose @stack down --volumes` permanently deletes both local volumes; use it only to reset disposable data. Database initialization passwords only take effect on a fresh PostgreSQL volume. Keep the existing vault key with its ciphertext volume.
- For startup errors, use `docker compose @stack logs db migrate api ui`. Avoid printing the resolved configuration or sharing the environment file. Local container administrators can inspect environment values; the file and Compose secrets flow are development-only.
- This setup uses local HTTP, development cookies and rate limiting, and no separate background worker or AI service. RLS is defense in depth against incorrect queries, not an authorization boundary for anyone holding the trusted runtime database credentials.
- The analyst uses a local LangGraph workflow when installed (Compose includes it), otherwise the same deterministic operations run directly. It recognizes supported question types and returns evidence IDs. It does not call an LLM or send prompts/transactions to an external service.
- For a local backup, stop writes, use `pg_dump -Fc` against the correct database, and keep the encrypted Plaid vault and its key separately protected. Restore only to a fresh local database and rerun migrations and tenant tests before using the restore. A backup is still sensitive even when the vault is encrypted. No user-directed account-erasure workflow or durable background worker is included.

References: [Compose startup ordering](https://docs.docker.com/compose/how-tos/startup-order/), [PostgreSQL row security](https://www.postgresql.org/docs/16/ddl-rowsecurity.html), and [dbt PostgreSQL profiles](https://docs.getdbt.com/docs/local/connect-data-platform/postgres-setup).
