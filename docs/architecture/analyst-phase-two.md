# Financial analyst phase two

1. Extend the existing allowlisted workflow; no model-generated arithmetic or
   SQL. Preserve the authorized repository boundary and local execution.
2. Compare posted outflows across defined periods and currencies. Include
   transaction evidence, category and merchant drivers, and the contributions
   of purchase count and average size. Add scenario percentages and route
   balance and forecast questions to the existing read-only tools.
3. Extend PostgreSQL views for account staging and daily account/tenant cash
   flow. Reuse the existing canonical transaction fact and monthly rollups.
4. Verify deterministic fixtures, real RLS, both dbt targets, and the current UI.

Analyst comparisons use transaction dates. dbt daily and monthly views prefer
posting dates, so totals near a cutoff can differ. Default comparisons use
the last two calendar months; "this month" compares month-to-date with the
same day range last month. Explicit start/end dates compare to the immediately
preceding equal-length window. A period without records is not treated as
confirmed zero, and observed records do not establish complete coverage.

The volume contribution uses the prior average outflow; the size contribution
is the remaining change. Merchant and category groupings are separate views
of the same change, not additive. Savings are a what-if on recorded category
outflows, with a stated 10% assumption unless the user supplies a percentage.
There is no FX conversion or guaranteed future saving. Recurring detection
remains a heuristic in the existing service rather than a competing dbt rule.
Merchant labels are not stable merchant identities; no dimension is fabricated.
