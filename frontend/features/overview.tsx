"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import { ArrowDownLeft, ArrowRight, ArrowUpRight, ChevronLeft, ChevronRight, CircleDollarSign, Landmark, Sparkles } from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Empty, ErrorState, Loading, Card } from "../components/ui";
import { money, useData } from "../lib/api";

type Amount = string | number;
type MoneyFields = { currency: string };
type CashMonth = MoneyFields & { month: string; income: Amount; expenses: Amount; net: Amount };
type Spending = MoneyFields & { category: string; spending: Amount; transaction_ids: string[] };
type Balance = { account_id: string; currency: string | null; available_balance: Amount | null };
type Anomaly = Spending & { month: string; change_amount: Amount; baseline_transaction_ids: string[] };
type Transaction = { id: string; transaction_date: string; description: string; merchant_name: string | null;
  amount: Amount; currency: string | null; category: string | null; pending: boolean };
type Preference = MoneyFields & { kind: "budget" | "goal"; label: string; amount: Amount;
  progress?: { status: string; spent?: Amount; remaining?: Amount; transaction_ids?: string[] } };
type Query<T> = { data?: T | null; isLoading: boolean; error?: unknown; mutate?: () => Promise<unknown> };

const quiet = "text-muted-foreground";
const link = "inline-flex items-center gap-1.5 rounded-sm text-sm font-medium text-primary hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4";
const control = "inline-flex min-h-9 items-center justify-center gap-1.5 rounded-md border border-border bg-card px-2.5 text-sm hover:bg-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-40";
const monthFormat = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
const shortMonthFormat = new Intl.DateTimeFormat(undefined, { month: "short", timeZone: "UTC" });
const dayFormat = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
const chartOut = "#5379a8";
const chartIn = "var(--color-primary)";

function monthKey(year: number, month: number) {
  const date = new Date(Date.UTC(year, month, 1));
  return date.toISOString().slice(0, 7);
}

function lastDay(month: string) {
  const [year, number] = month.split("-").map(Number);
  return new Date(Date.UTC(year, number, 0)).getUTCDate();
}

function dateLabel(value: string, format: Intl.DateTimeFormat) {
  return format.format(new Date((value.length === 7 ? value + "-01" : value) + "T00:00:00Z"));
}

function range(startMonth: string, endMonth: string, endDay: number) {
  return `start_date=${startMonth}-01&end_date=${endMonth}-${String(endDay).padStart(2, "0")}`;
}

// API amounts use up to four decimal places. Keep sums and differences fixed-point until display.
function units(value: Amount) {
  const text = typeof value === "number" ? value.toFixed(4) : value;
  const [whole, fraction = ""] = text.replace(/^-/, "").split(".");
  const fractionalUnits = BigInt(fraction.padEnd(4, "0").slice(0, 4)) + (Number(fraction[4]) >= 5 ? 1n : 0n);
  return (BigInt(whole || "0") * 10000n + fractionalUnits) *
    (text.startsWith("-") ? -1n : 1n);
}

function display(value: Amount | bigint, currency: string) {
  const scaled = typeof value === "bigint" ? value : units(value);
  if (scaled > -1000000000000000n && scaled < 1000000000000000n) return money(Number(scaled) / 10000, currency);
  const absolute = scaled < 0n ? -scaled : scaled;
  const format = new Intl.NumberFormat("en-US", { style: "currency", currency,
    currencyDisplay: currency === "USD" ? "symbol" : "code", maximumFractionDigits: 4 });
  const fraction = String(absolute % 10000n).padStart(4, "0").replace(/0+$/, "")
    .padEnd(format.resolvedOptions().minimumFractionDigits ?? 0, "0");
  const whole = scaled / 10000n;
  const parts = format.formatToParts(whole);
  if (fraction && !parts.some(part => part.type === "fraction")) {
    const lastInteger = parts.findLastIndex(part => part.type === "integer");
    parts.splice(lastInteger + 1, 0, { type: "decimal", value: "." }, { type: "fraction", value: fraction });
  }
  return parts.map(part => part.type === "fraction" ? fraction : part.value).join("");
}

function signed(value: bigint, currency: string) {
  return `${value > 0 ? "+" : ""}${display(value, currency)}`;
}

function panel(title: string, detail?: string) {
  return <div className="min-w-0">
    <h2 className="text-base font-semibold">{title}</h2>
    {detail && <p className={`mt-1 text-sm ${quiet}`}>{detail}</p>}
  </div>;
}

function Result<T>({ query, children }: { query: Query<T>; children: (data: T) => ReactNode }) {
  if (query.isLoading) return <Loading />;
  if (query.error || query.data == null) return <ErrorState error={query.error} retry={query.mutate && (() => void query.mutate?.())} />;
  return children(query.data);
}

function Evidence({ ids }: { ids: string[] }) {
  const unique = [...new Set(ids)];
  if (!unique.length) return null;
  return <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
    <span className={quiet}>Evidence ({unique.length})</span>
    {unique.slice(0, 3).map((id, index) =>
      <Link className={link} key={id} href={`/transactions?id=${encodeURIComponent(id)}`}>Transaction {index + 1}</Link>)}
  </div>;
}

function AnalystLink({ question, children }: { question: string; children: ReactNode }) {
  return <Link className={link} href={`/analyst?q=${encodeURIComponent(question)}`}>
    {children}<ArrowRight size={15} aria-hidden="true" />
  </Link>;
}

export default function Overview() {
  const [offset, setOffset] = useState(0);
  const [requestedCurrency, setCurrency] = useState("");
  const now = new Date();
  const at = (delta: number) => monthKey(now.getFullYear(), now.getMonth() + offset + delta);
  const month = at(0);
  const previousMonth = at(-1);
  const endDay = offset === 0 ? now.getDate() : lastDay(month);
  const previousDay = offset === 0 ? Math.min(endDay, lastDay(previousMonth)) : lastDay(previousMonth);
  const selectedRange = range(month, month, endDay);
  const historyRange = range(at(-5), month, endDay);

  const history = useData<{ months: CashMonth[] }>(`/api/analytics/cash-flow?${historyRange}`);
  const partialPrior = useData<{ months: CashMonth[] }>(offset === 0 ? `/api/analytics/cash-flow?${range(previousMonth, previousMonth, previousDay)}` : null);
  const current = history;
  const previous = offset === 0 ? partialPrior : history;
  const spending = useData<{ items: Spending[] }>(`/api/analytics/spending?${selectedRange}`);
  const balances = useData<{ accounts: Balance[] }>("/api/analytics/balances");
  const activity = useData<{ transactions: Transaction[] }>(`/api/transactions?${selectedRange}&limit=100`);
  const anomalies = useData<{ anomalies: Anomaly[] }>(`/api/analytics/unusual-spending?${historyRange}`);
  const preferences = useData<{ preferences: Preference[] }>("/api/analyst/preferences");
  const currencyCodes = [...new Set([
    ...(current.data?.months ?? []).map(row => row.currency),
    ...(previous.data?.months ?? []).map(row => row.currency),
    ...(history.data?.months ?? []).map(row => row.currency),
    ...(spending.data?.items ?? []).map(row => row.currency),
    ...(activity.data?.transactions ?? []).map(row => row.currency),
    ...(balances.data?.accounts ?? []).map(row => row.currency),
    ...(preferences.data?.preferences ?? []).map(row => row.currency),
  ].map(code => code?.trim().toUpperCase()).filter((code): code is string => Boolean(code && /^[A-Z]{3}$/.test(code))))].sort();
  const currency = requestedCurrency || (currencyCodes.includes("USD") ? "USD" : currencyCodes[0]);
  const sameCurrency = (row: { currency: string | null }) => Boolean(currency) && row.currency?.trim().toUpperCase() === currency;
  const selected = current.data?.months.find(row => row.month === month && sameCurrency(row));
  const prior = previous.data?.months.find(row => row.month === previousMonth && sameCurrency(row));
  const summary = [
    { name: "Money in", field: "income", icon: ArrowDownLeft },
    { name: "Money out", field: "expenses", icon: ArrowUpRight },
    { name: "Net cash flow", field: "net", icon: CircleDollarSign },
  ] as const;

  return <div className="mx-auto grid max-w-7xl gap-5 pb-8 sm:gap-6">
    <header className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold sm:text-3xl">Overview</h1>
        <p className={`mt-1 text-sm ${quiet}`}>Your balances, spending, and cash flow at a glance.</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Link className="button primary" href="/analyst?q=What%20should%20I%20review%3F"><Sparkles size={16} aria-hidden="true" />Ask Analyst</Link>
        <div className={`flex items-center gap-1.5 ${control} px-0`}>
          <button className="inline-grid size-9 place-items-center rounded-md hover:bg-muted focus-visible:outline disabled:opacity-40" aria-label="Previous month" disabled={offset <= -119} onClick={() => setOffset(value => value - 1)}><ChevronLeft size={16} aria-hidden="true" /></button>
          <span className="min-w-28 text-center font-medium tabular-nums" aria-live="polite">{dateLabel(month, monthFormat)}</span>
          <button className="inline-grid size-9 place-items-center rounded-md hover:bg-muted focus-visible:outline disabled:opacity-40" aria-label="Next month" disabled={offset >= 0} onClick={() => setOffset(value => value + 1)}><ChevronRight size={16} aria-hidden="true" /></button>
        </div>
        {(currency || currencyCodes.length > 0) && <select className={control} aria-label="Currency" value={currency} onChange={event => setCurrency(event.target.value)}>
          {[...new Set([...(currency ? [currency] : []), ...currencyCodes])].sort().map(code => <option key={code}>{code}</option>)}
        </select>}
      </div>
    </header>

    <section aria-label="Financial summary">
      <div className="grid grid-cols-1 gap-3 min-[360px]:grid-cols-2 xl:grid-cols-4">
        <Card>
          <div className={`flex items-center gap-2 text-sm font-medium ${quiet}`}><Landmark size={16} aria-hidden="true" />Available balances</div>
          <Result query={balances}>{({ accounts }) => {
            const matching = accounts.filter(sameCurrency);
            const covered = matching.filter(account => account.available_balance != null);
            const total = covered.reduce((sum, account) => sum + units(account.available_balance!), BigInt(0));
            return <><div className="mt-2 break-all text-xl font-semibold tabular-nums">{covered.length && currency ? display(total, currency) : "—"}</div>
              <p className={`mt-1 text-xs ${quiet}`}>{matching.length ? `Reported by ${covered.length} of ${matching.length} ${currency} accounts` : "No reported account balances"}</p></>;
          }}</Result>
        </Card>
        {summary.map(({ name, field, icon: Icon }) => <Card key={field}>
          <div className={`flex items-center gap-2 text-sm font-medium ${quiet}`}><Icon size={16} aria-hidden="true" />{name}</div>
          <Result query={current}>{() => <><div className="mt-2 break-all text-xl font-semibold tabular-nums">{selected && currency ? display(selected[field], currency) : "—"}</div>
            <p className={`mt-1 text-xs ${quiet}`}>
              {!selected || !currency ? "No posted activity found"
                : previous.isLoading ? "Loading comparison"
                  : previous.error ? "Comparison unavailable"
                    : prior ? `${signed(units(selected[field]) - units(prior[field]), currency)} vs. prior period` : "No prior-period activity found"}
            </p></>}</Result>
        </Card>)}
      </div>
      <p className={`mt-2 text-xs ${quiet}`}>Posted cash flow is not a balance change or an income statement. Refunds count as money in, and transfers can appear on both sides. Coverage may be incomplete. {offset === 0 ? "Compared with the same days of the prior month, up to its last day." : "Compared with the previous calendar month."}</p>
    </section>

    <section aria-label="Spending charts" className="grid min-w-0 gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Card>
        {panel("Cash flow over time", `Six months of posted activity through ${dateLabel(month + "-" + String(endDay).padStart(2, "0"), dayFormat)}`)}
        <Result query={history}>{({ months }) => {
          const matching = months.filter(sameCurrency);
          if (!matching.length || !currency) return <Empty />;
          const points = Array.from({ length: 6 }, (_, index) => {
            const key = at(index - 5);
            const row = matching.find(item => item.month === key);
            return { month: key, income: row ? Number(row.income) : null, expenses: row ? Number(row.expenses) : null, row };
          });
          return <>
            <div className="mt-4 flex flex-wrap gap-4 text-xs">
              <span className="flex items-center gap-2"><span className="size-2.5 rounded-sm" style={{ background: chartIn }} />Income</span>
              <span className="flex items-center gap-2"><span className="size-2.5 rounded-sm" style={{ background: chartOut }} />Expenses</span>
            </div>
            <div className="mt-2 h-56 min-w-0">
              <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                <BarChart data={points} accessibilityLayer margin={{ top: 8, left: 0, right: 4, bottom: 0 }}>
                  <CartesianGrid vertical={false} stroke="var(--color-border)" strokeDasharray="3 4" />
                  <XAxis dataKey="month" tickFormatter={value => dateLabel(value, shortMonthFormat)} tickLine={false} axisLine={false} fontSize={12} />
                  <YAxis width={42} tickFormatter={value => Intl.NumberFormat(undefined, { notation: "compact" }).format(value)} tickLine={false} axisLine={false} fontSize={11} />
                  <Tooltip labelFormatter={value => dateLabel(String(value), monthFormat)} formatter={value => money(Number(value), currency)} />
                  <Bar dataKey="income" name="Income" fill={chartIn} radius={[3, 3, 0, 0]} maxBarSize={28} isAnimationActive={false} />
                  <Bar dataKey="expenses" name="Expenses" fill={chartOut} radius={[3, 3, 0, 0]} maxBarSize={28} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <details className={`mt-1 text-xs ${quiet}`}><summary className="cursor-pointer">View monthly values</summary>
              <table className="mt-2 w-full text-right tabular-nums">
                <thead><tr><th className="text-left" scope="col">Month</th><th scope="col">Income</th><th scope="col">Expenses</th></tr></thead>
                <tbody>{points.map(point => <tr key={point.month}><th scope="row" className="py-1 text-left font-normal">{dateLabel(point.month, monthFormat)}</th><td>{point.row ? display(point.row.income, currency) : "—"}</td><td>{point.row ? display(point.row.expenses, currency) : "—"}</td></tr>)}</tbody>
              </table>
            </details>
          </>;
        }}</Result>
      </Card>
      <Card>
        {panel("Top spending categories", dateLabel(month, monthFormat))}
        <Result query={spending}>{({ items }) => {
          const grouped = new Map<string, bigint>();
          for (const row of items.filter(sameCurrency)) grouped.set(row.category, (grouped.get(row.category) ?? BigInt(0)) + units(row.spending));
          const rows = [...grouped].sort((a, b) => a[1] === b[1] ? a[0].localeCompare(b[0]) : a[1] > b[1] ? -1 : 1);
          const largest = rows[0]?.[1];
          if (!largest || !currency) return <Empty />;
          return <ul className="mt-4 grid gap-3">{rows.slice(0, 6).map(([category, total]) => <li key={category}>
            <div className="flex flex-wrap justify-between gap-x-3 text-sm"><span className="min-w-0 break-words">{category}</span><span className="font-medium tabular-nums">{display(total, currency)}</span></div>
            <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden="true"><div className="h-full rounded-full" style={{ width: `${Number(total) / Number(largest) * 100}%`, background: chartOut }} /></div>
          </li>)}</ul>;
        }}</Result>
      </Card>
    </section>

    <section aria-label="Insights and budgets" className="grid min-w-0 gap-4 lg:grid-cols-2">
      <Card>
        <div className="flex items-center gap-2"><Sparkles size={16} aria-hidden="true" />{panel("Worth a look")}</div>
        <Result query={anomalies}>{data => {
          const matches = data.anomalies.filter(row => row.month === month && sameCurrency(row))
            .sort((a, b) => Number(b.change_amount) - Number(a.change_amount)).slice(0, 3);
          return <div className="mt-3 grid gap-4">
            {!matches.length || !currency ? <p className={`text-sm ${quiet}`}>No unusual spending flagged. Limited history can prevent a comparison.</p> :
              matches.map(row => <div key={row.category}>
                <p className="break-words text-sm font-medium">{row.category} was {display(row.change_amount, currency)} above its observed monthly baseline.</p>
                <p className={`mt-1 text-xs ${quiet}`}>Review the charges to see whether the increase was a one-time expense.</p>
                <Evidence ids={[...row.transaction_ids.slice(0, 1), ...row.baseline_transaction_ids.slice(0, 1), ...row.transaction_ids, ...row.baseline_transaction_ids]} />
              </div>)}
            <AnalystLink question="Why did my spending increase last month?">Investigate with Analyst</AnalystLink>
          </div>;
        }}</Result>
      </Card>
      <Card>
        {panel("Monthly budgets", "Current month, regardless of the period selected above")}
        <Result query={preferences}>{data => {
          const budgets = data.preferences.filter(row => row.kind === "budget" && sameCurrency(row));
          return <div className="mt-3 grid gap-4">
            {!budgets.length || !currency ? <p className={`text-sm ${quiet}`}>No active budgets for this currency.</p> :
              budgets.map(row => {
                const progress = row.progress;
                const limit = Number(row.amount);
                const spent = progress?.status === "observed" && progress.spent != null ? units(progress.spent) : null;
                const remaining = progress?.status === "observed" && progress.remaining != null ? units(progress.remaining) : null;
                return <div key={row.label}>
                  <div className="flex flex-wrap justify-between gap-x-3 text-sm"><span className="break-words font-medium">{row.label}</span><span className="tabular-nums">{display(row.amount, currency)} limit</span></div>
                  {spent !== null && remaining !== null ? <>
                    {limit > 0 && <progress aria-label={`${row.label} budget used`} className="mt-1.5 block h-2 w-full accent-primary" value={Math.min(Number(spent) / 10000, limit)} max={limit} />}
                    <p className={`mt-1 text-xs tabular-nums ${quiet}`}>{display(spent, currency)} spent · {display(remaining < 0n ? -remaining : remaining, currency)} {remaining < 0n ? "over limit" : "remaining"}</p>
                  </> : <p className={`mt-1 text-xs ${quiet}`}>{row.progress?.status === "no_matching_records" ? "No matching posted transactions yet" : "Progress unavailable"}</p>}
                </div>;
              })}
            <AnalystLink question="How am I doing against my budgets?">Review budgets with Analyst</AnalystLink>
          </div>;
        }}</Result>
      </Card>
    </section>

    <Card aria-label="Recent transactions">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {panel("Recent transactions", "Latest activity in the selected period")}
        <Link href="/transactions" className={link}>All transactions <ArrowRight size={15} aria-hidden="true" /></Link>
      </div>
      <Result query={activity}>{({ transactions }) => {
        const recent = transactions.filter(sameCurrency).slice(0, 6);
        if (!recent.length || !currency) return <p className={`mt-3 text-sm ${quiet}`}>{transactions.length >= 100 ? "No matches among the latest 100 transactions." : "No transactions for this period and currency."}</p>;
        return <ul className="mt-3 divide-y divide-border">{recent.map(row => <li key={row.id}>
          <Link href={`/transactions?id=${encodeURIComponent(row.id)}`} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 rounded-sm py-3 text-sm hover:bg-muted focus-visible:outline focus-visible:outline-2">
            <span className="min-w-0"><span className="block break-words font-medium">{row.merchant_name || row.description}</span>
              <span className={`block break-words text-xs ${quiet}`}>{dateLabel(row.transaction_date, dayFormat)} · {row.category || "Uncategorized"}{row.pending ? " · Pending" : ""}</span>
            </span>
            <span className="font-medium tabular-nums">{display(row.amount, currency)}</span>
          </Link>
        </li>)}</ul>;
      }}</Result>
    </Card>
  </div>;
}
