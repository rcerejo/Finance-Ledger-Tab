# Finance Ledger Lab

Finance Ledger Lab turns PDF and CSV bank statements into a searchable spending dashboard. The local app uses Python, Streamlit, SQLite, and dbt to parse statements, review transactions before import, and refresh spending reports and forecasts.

## Try it locally

From the repository root in Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run app/streamlit_app.py --server.address 127.0.0.1
```

Open [the local dashboard](http://127.0.0.1:8501), upload a sample PDF or CSV, then choose **Parse statements for review**. Check the rows and any warnings before choosing **Import reviewed statements**. The dashboard shows spending by month, category and merchant, plus forecasts and a searchable transaction table. Use synthetic statements for a demo.

## How it works

| Stage | Implementation |
| --- | --- |
| Ingest | The [statement parser](ingestion/statement_parser.py) handles several bank PDF formats, generic text-based PDFs, and CSV. |
| Validate and store | The [upload workflow](ingestion/upload_workflow.py) previews rows and flags warnings. Content hashes detect repeat uploads before writing to SQLite. |
| Transform | [dbt](finance_dbt/dbt_project.yml) normalizes merchants, applies category rules, and builds spending summaries. |
| Analyze | [Streamlit](app/streamlit_app.py) presents the results. [Baseline forecasts](forecasting/baseline_forecasts.py) use recent history, and an optional classifier suggests categories for review. |

## Choose a workflow

- [Single-user ledger guide](LOCAL_LEDGER.md) covers statement privacy, command-line parsing, optional Plaid Sandbox and Ollama, and tests.
- [PostgreSQL development guide](docs/local-development.md) covers the experimental multi-user API and dashboard with synthetic data. The [Next.js frontend](frontend/README.md) uses that API.

The SQLite app is intended for local single-user use. The PostgreSQL workflows are development previews. See [launch readiness](LAUNCH_READINESS.md) for public deployment requirements.
