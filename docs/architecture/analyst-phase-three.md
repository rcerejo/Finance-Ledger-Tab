# Conversational analyst

1. Add restricted-role PostgreSQL storage first. Acceptance: separate users
   cannot read, append, confirm, or delete one another's conversations.
2. Resolve each analytical turn from a bounded, server-owned checkpoint.
   Acceptance: a spending comparison can narrow to restaurants, perform a
   savings calculation, and propose the resulting budget after a restart.
3. Keep approval outside the analyst workflow. Only an authenticated, CSRF
   protected confirmation can consume the exact stored proposal; replay and
   superseded proposals must not change a preference.
4. Make local intent classification optional. Only the current user question
   goes to the loopback runtime; no database rows or previous turns. Invalid
   model output cannot invoke a tool or create a preference.
5. Integrate conversation history and preference progress in the Streamlit
   analyst tab; verify the workflow on synthetic data through the restricted
   PostgreSQL runtime role and rerun the existing regression suites.

## Usage and boundaries

Open **Analyst**, create a conversation, then ask about a period with data.
Follow with "Which restaurants were responsible?", "What if I cut that
spending by 25%?", and "Make that my monthly budget." A budget inferred
from that scenario needs a full calendar month and a single currency.
Use the separate confirmation button to save it. Other supported examples:

- Find transactions at "Market" over 30 (the price filter uses absolute USD).
- Set budget "Groceries" USD 150.
- Create goal "Emergency fund" USD 1000.
- Record saved "Emergency fund" USD 250 (replaces the reported savings total;
  does not move money).

Budgets show month-to-date posted outflows, not remaining bank balance.
Goals use manually reported progress only. On-demand insights rely on
observed transaction history; there are no scheduled notifications.
Conversation storage holds the latest 30 turns per thread. Inactive
conversations are pruned on successful assistant-store access for their
owner after 90 days by default (`FINANCE_ASSISTANT_RETENTION_DAYS`).
Deleting a thread does not delete independently confirmed preferences.

## Optional local model

Default: no model and no external fallback. A trusted local Ollama daemon
with [cloud features disabled](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)
can classify questions not already handled by deterministic rules. Set
`FINANCE_ANALYST_OLLAMA_URL=http://127.0.0.1:11434`,
`FINANCE_ANALYST_OLLAMA_MODEL`, and optionally
`FINANCE_ANALYST_OLLAMA_TIMEOUT` on the native API process. The container
loopback is not the Windows host; the container defaults to deterministic
mode. The current question is sent to the configured daemon, but histories,
transactions, generated financial results and credentials are not.
The daemon must be trusted; a loopback URL cannot restrict its own network.

On this Windows machine (roughly 16 GiB RAM and Intel UHD graphics), the
already installed `llama3.1:8b` returned the expected JSON intent on one
synthetic prompt in roughly 28 seconds. This is a smoke check, not a
reliability benchmark. A smaller [Qwen2.5 3B model](https://ollama.com/library/qwen2.5)
is a candidate for CPU latency but was not downloaded or measured. Keep the
model off for responsive, predictable use on this machine unless testing it.
