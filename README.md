# Finance Ledger Lab

Finance Ledger Lab turns bank statements into searchable spending analytics. It is a local, single-user Python app: upload a PDF or CSV, review the extracted transactions, import them into SQLite, and explore results in Streamlit.

## Run It

The [Next.js web app](frontend/README.md) offers a separate browser frontend
against the same local PostgreSQL API.

For the **local multi-user app**, start with the [Windows setup and smoke-test guide](docs/local-development.md). It covers PostgreSQL, the Streamlit dashboard, statement uploads, dbt, and the optional Plaid Sandbox flow. The commands below run the legacy single-user SQLite app instead.

From the project folder in Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run app/streamlit_app.py --server.address 127.0.0.1
```

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process RemoteSigned`, then activate the environment again. Open the local URL Streamlit prints, usually `http://localhost:8501`.

## Upload a Statement

1. Open **Upload statements** near the top of the app.
2. Select one or more PDF or CSV files. The combined upload limit is 50 MB, with a 25 MB limit per file.
3. Choose **Parse statements for review**. Check the bank/account shown, extracted rows, and any validation warnings.
4. Choose **Import reviewed statements**. Statements with warnings require an additional acknowledgement; statements with no usable transactions are not imported.

After import, the app loads transactions into `outputs/finance_raw.sqlite`, runs dbt to update the cleaned tables and dashboards, and refreshes forecasts. Re-uploading the same file is detected by its content hash. If an analytics refresh fails, use **Rebuild analytics** in the sidebar after resolving the issue.

The dashboard includes monthly spending, category trends, merchant insights, forecasts and spending alerts, category suggestions, and a searchable transaction table.

## Plaid Connection (Optional)

Plaid connection is an optional local workflow. Start in **Sandbox**; Sandbox uses simulated institution data, not your real account. Live bank access is only possible after Plaid enables production access for your account and you authorize the institution in Link. Do not paste Plaid credentials into ChatGPT, an issue, or a commit.

1. Create/configure a Plaid account and obtain Sandbox credentials. Plaid's approval, institution coverage, production availability, and pricing are controlled by Plaid.
2. In PowerShell, from this project folder, start the local connector. The secret is entered with a masked prompt and is only present in this terminal process environment while the connector runs:

   ```powershell
   $env:PLAID_ENV = "sandbox"
   $env:FINANCE_DB_PATH = (Join-Path (Get-Location) "outputs\finance_raw.sqlite")
   $env:PLAID_CLIENT_ID = Read-Host "Plaid client ID"
   $secureSecret = Read-Host "Plaid secret" -AsSecureString
   $env:PLAID_SECRET = [System.Net.NetworkCredential]::new("", $secureSecret).Password
   python -m integration.plaid_local
   ```

3. In a second PowerShell window, go to the same project folder, activate the same Python environment, set the same database path, then start Streamlit:

   ```powershell
   $env:FINANCE_DB_PATH = (Join-Path (Get-Location) "outputs\finance_raw.sqlite")
   streamlit run app/streamlit_app.py --server.address 127.0.0.1
   ```

4. In the dashboard, open **Connect a bank with Plaid**, then **Connect a bank account**. Plaid Link handles bank authorization; this app does not ask for or store bank passwords. Press **Sync connected bank transactions** later to fetch incremental changes. Use **Disconnect and delete Plaid transactions** to revoke the Plaid Item and remove its locally imported transaction rows.
5. Stop the connector with Ctrl+C. Clear the terminal's temporary credentials with `$env:PLAID_SECRET = $null; $env:PLAID_CLIENT_ID = $null`.

The connector binds only to `127.0.0.1`. Plaid access tokens are kept in the operating system credential vault, never the SQLite database; if a secure credential backend is unavailable, the connector refuses to save them. The transaction sync cursor and imported transactions are stored locally so repeated syncs can apply additions, modifications, and removals without duplicating rows. Plaid authorization and transaction retrieval necessarily send data to Plaid; this is **not** an all-local or zero-disclosure workflow. Plaid Link's JavaScript is loaded from Plaid's CDN. The SQLite database itself is ordinary, unencrypted SQLite: protect the computer with OS disk encryption (for example, BitLocker), keep backups private, and never commit/share the database. The supported local SQLite app has no sign-in, tenant isolation, or production security controls; do not host it publicly or use it as a multi-user service.

Sandbox success verifies the connection and sync mechanics against test data only. It does not prove real institution connectivity, production approval, historical-data availability, or OAuth behavior; some institutions require production redirect/OAuth configuration that a localhost-only app cannot satisfy.

## What Happens to Your Data

- The app stores the SQLite database and generated files under `outputs/`, which is excluded from Git.
- Temporary files used to parse an upload are deleted. Uploaded content remains in the Streamlit session until that session expires.
- Parsing and storage run on the machine hosting Streamlit. If you run the app on a remote host, statements are sent to that host.
- Do not commit statements, exports, or the SQLite database to GitHub.
- Plaid-linked data is shared with Plaid after your authorization. The local database is not application-encrypted; see **Plaid Connection (Optional)** for the privacy boundary.

The supported local SQLite app does not have sign-in or per-user data separation. An experimental multi-user API and Streamlit entrypoint are present, but PostgreSQL/RLS has not been tested against a live PostgreSQL server and the prototype has not been approved for real accounts or public hosting. Keep using the local app only with your own database until the launch gates in [LAUNCH_READINESS.md](LAUNCH_READINESS.md) are met.

## Parsing and AI

The parser has dedicated formats for Alliant, Bank of America, and Capital One, plus CSV mapping and a generic fallback for other text-based PDFs. Bank formats vary, so review every preview and validation report. Scanned/image-only PDFs are not supported without OCR.

For an unfamiliar text-based PDF, you can optionally enable **Try local Ollama** in the upload panel. Install Ollama and download a model first:

```powershell
ollama pull llama3.1:8b
```

The app sends fallback requests to the Ollama service on the machine running Streamlit. AI results are still previews that need human review. No hosted AI service is configured by default.

## Classification and Forecasts

- dbt rules provide the main merchant normalization and category assignments. Edit `finance_dbt/seeds/merchant_rules.csv` or `finance_dbt/seeds/category_rules.csv`, then select **Rebuild analytics**.
- The optional TF-IDF classifier suggests categories for uncategorized transactions. Run it from the project folder:

  ```powershell
  python ml/tfidf_category_classifier.py --db outputs/finance_raw.sqlite
  ```

- Forecasts use a recent rolling average with a simple trend. Spending alerts compare the latest month with recent history. These are transparent baselines, not advanced predictive models. Treat results cautiously when the newest statement covers only part of a month.
- Category suggestions are for review and do not overwrite dbt assignments. The TF-IDF evaluation measures agreement with existing rule labels, not independently verified real-world accuracy.

## Command-Line Parsing

To parse and ingest without the dashboard:

```powershell
python ingestion/statement_parser.py "C:\path\to\statement.pdf" --ingest --db outputs/finance_raw.sqlite -o outputs/transactions.csv
```

For standalone dbt commands, make a local profile and set its database path:

```powershell
Copy-Item finance_dbt\profiles.example.yml finance_dbt\profiles.yml
$env:FINANCE_DB_PATH = (Join-Path (Get-Location) "outputs/finance_raw.sqlite")
$env:FINANCE_DB_DIR = (Join-Path (Get-Location) "outputs")
dbt seed --project-dir finance_dbt --profiles-dir finance_dbt
dbt run --project-dir finance_dbt --profiles-dir finance_dbt
dbt test --project-dir finance_dbt --profiles-dir finance_dbt
python forecasting/baseline_forecasts.py --db outputs/finance_raw.sqlite
```

## Tests

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
python tests/run_dbt_integration.py
```

The integration test uses synthetic data and does not test parsing accuracy across every bank.

## Project Layout

- `app/`: Streamlit dashboard and upload workflow
- `api/`, `auth/`, `security/`: experimental multi-user API and session controls
- `db/`, `migrations/`, `contracts/`: PostgreSQL models, RLS migration, and service interfaces
- `analytics/`: deterministic read-only multi-user analytics prototypes
- `ingestion/`: PDF/CSV parsing, validation, and SQLite loading
- `finance_dbt/`: dbt staging, deduplication, merchant/category rules, and analytics marts
- `ml/`: TF-IDF and optional local Ollama category suggestions
- `forecasting/`: baseline forecasts and spending anomaly checks
- `tests/`: unit and synthetic integration tests
- `outputs/`: local database and generated artifacts; not tracked by Git

See [LAUNCH_READINESS.md](LAUNCH_READINESS.md) before considering a multi-user or public deployment.
