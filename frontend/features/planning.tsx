"use client";

import { useRef, useState, type FormEvent } from "react";
import { Calculator, Pencil, Plus, Trash2 } from "lucide-react";
import { Card, Empty, ErrorState, Loading } from "../components/ui";
import { api, money, useData } from "../lib/api";

type Kind = "budget" | "goal";
type Preference = {
  id: string; kind: Kind; label: string; currency: string; amount: string; target_date?: string | null;
  progress?: { status: string; spent?: string; saved?: string; remaining?: string; note?: string; month?: string; transaction_ids?: string[] };
};
type Scenario = {
  baseline: string; adjusted: string; change: string; currency: string; transaction_ids: string[];
};
const preferences = "/api/analyst/preferences";
const field = "mt-1 block w-full min-w-0 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900";
const button = "inline-flex items-center justify-center gap-2 rounded-md bg-teal-700 px-3 py-2 text-sm font-medium text-white hover:bg-teal-800 disabled:opacity-50";
const secondary = "inline-flex items-center gap-2 rounded-md border border-slate-300 px-3 py-2 text-sm hover:bg-slate-50 disabled:opacity-50";

function Evidence({ ids }: { ids?: string[] }) {
  if (!ids?.length) return null;
  return <details className="text-sm">
    <summary className="cursor-pointer text-teal-800">Supporting transactions ({ids.length})</summary>
    <ul className="mt-1 max-h-44 space-y-1 overflow-auto">
      {ids.map((id) => <li key={id}><a className="break-all text-teal-800 underline" href={`/transactions?id=${encodeURIComponent(id)}`}>{id}</a></li>)}
    </ul>
  </details>;
}

function ScenarioForm() {
  const [mode, setMode] = useState<"percent" | "adjustment">("percent");
  const [result, setResult] = useState<Scenario | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);

  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current) return;
    const form = new FormData(event.currentTarget);
    const read = (name: string) => String(form.get(name) || "").trim();
    lock.current = true;
    setResult(null);
    setError("");
    setBusy(true);
    try {
      if (!read("category") || (read("start_date") && read("end_date") && read("start_date") > read("end_date"))) {
        setError("Enter a category and a valid date range.");
        return;
      }
      setResult(await api<Scenario>("/api/analyst/scenarios", {
        method: "POST",
        body: JSON.stringify({
          category: read("category"), currency: read("currency").toUpperCase(), [mode]: read("change"),
          start_date: read("start_date") || undefined, end_date: read("end_date") || undefined,
        }),
      }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not calculate the scenario.");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  return <Card className="space-y-4 p-4 sm:p-5">
    <h2 className="text-lg font-semibold">What-if scenario</h2>
    <form onSubmit={calculate} onChange={() => { setResult(null); setError(""); }} className="space-y-3">
      <fieldset disabled={busy} className="grid gap-3 text-sm sm:grid-cols-2">
        <label>Category<input className={field} name="category" placeholder="Groceries" required maxLength={120} /></label>
        <label>Currency<input className={field} name="currency" defaultValue="USD" pattern="[A-Za-z]{3}" maxLength={3} required /></label>
        <label>Change type<select className={field} value={mode} onChange={(event) => setMode(event.target.value as typeof mode)}>
          <option value="percent">Percentage</option><option value="adjustment">Fixed amount</option>
        </select></label>
        <label>{mode === "percent" ? "Percentage change" : "Amount change"}
          <input key={mode} className={field} name="change" type="number" step="0.0001"
            min={mode === "percent" ? -100 : undefined} max={mode === "percent" ? 10000 : undefined}
            required placeholder={mode === "percent" ? "-25" : "-50.00"} />
        </label>
        <label>From (optional)<input className={field} name="start_date" type="date" /></label>
        <label>To (optional)<input className={field} name="end_date" type="date" /></label>
      </fieldset>
      <button type="submit" className={button} disabled={busy}><Calculator size={16} aria-hidden />{busy ? "Calculating..." : "Calculate scenario"}</button>
    </form>
    {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
    {result && <div className="space-y-3 border-t border-slate-200 pt-3" aria-live="polite">
      <dl className="grid gap-3 text-sm sm:grid-cols-3">
        {([["Baseline", result.baseline], ["Adjusted", result.adjusted], ["Change", result.change]] as const).map(([label, value]) => (
          <div key={label}><dt className="text-slate-600">{label}</dt><dd className="break-words font-semibold">{money(value, result.currency)}</dd></div>
        ))}
      </dl>
      <p className="text-sm text-slate-600">Based on matching posted spending in the selected currency and date range. Adjusted spending cannot go below zero.</p>
      <Evidence ids={result.transaction_ids} />
    </div>}
  </Card>;
}

export default function Planning() {
  const { data, error, isLoading, mutate } = useData<{ preferences: Preference[] }>(preferences);
  const [editing, setEditing] = useState<Preference | "new" | null>(null);
  const [kind, setKind] = useState<Kind>("budget");
  const [removing, setRemoving] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const lock = useRef(false);
  const original = editing && editing !== "new" ? editing : null;
  const items = data?.preferences ?? [];

  function open(item?: Preference) {
    setKind(item?.kind ?? "budget");
    setEditing(item ?? "new");
    setRemoving(null);
    setActionError("");
    setNotice("");
  }

  async function update(options: RequestInit, id?: string) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setActionError("");
    setNotice("");
    try {
      await api(id ? `${preferences}/${encodeURIComponent(id)}` : preferences, options);
      setEditing(null);
      setRemoving(null);
      setNotice(id ? "Plan deleted." : "Plan saved.");
      await mutate();
    } catch (cause) {
      setActionError(cause instanceof Error ? cause.message : "Unable to update the plan.");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const read = (name: string) => String(form.get(name) || "").trim();
    const label = original?.label ?? read("label");
    if (!label) {
      setActionError("Enter a name.");
      return;
    }
    void update({ method: "POST", body: JSON.stringify({
      kind, label, currency: original?.currency ?? read("currency").toUpperCase(),
      amount: read("amount"), ...(kind === "goal" ? { target_date: read("target_date") || null } : {}),
    }) });
  }

  return <div className="space-y-6">
    <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
      <h1 className="text-2xl font-semibold">Planning</h1>
      <button type="button" className={button} disabled={busy} onClick={() => open()}><Plus size={16} aria-hidden />New plan</button>
    </header>
    {actionError && <p role="alert" className="text-sm text-red-800">{actionError}</p>}
    {notice && <p role="status" className="text-sm text-teal-800">{notice}</p>}
    {editing && <Card className="space-y-3 p-4 sm:p-5">
      <h2 className="text-lg font-semibold">{original ? "Edit plan" : "New plan"}</h2>
      <form key={original?.id ?? "new"} onSubmit={save} className="space-y-3">
        <fieldset disabled={busy} className="grid gap-3 text-sm sm:grid-cols-2">
          <label>Plan type<select className={field} value={kind} disabled={!!original} onChange={(event) => setKind(event.target.value as Kind)}>
            <option value="budget">Monthly budget</option><option value="goal">Savings goal</option>
          </select></label>
          <label>{kind === "budget" ? "Category" : "Goal name"}<input className={field} name="label" defaultValue={original?.label}
            readOnly={!!original} required maxLength={120} /></label>
          <label>Currency<input className={field} name="currency" defaultValue={original?.currency ?? "USD"} readOnly={!!original}
            pattern="[A-Za-z]{3}" maxLength={3} required /></label>
          <label>Amount<input className={field} name="amount" type="number" min="0.0001" step="0.0001" defaultValue={original?.amount} required /></label>
          {kind === "goal" && <label>Target date (optional)<input className={field} name="target_date" type="date" defaultValue={original?.target_date ?? ""} /></label>}
        </fieldset>
        <div className="flex gap-2">
          <button type="submit" className={button} disabled={busy}>{busy ? "Saving..." : "Save plan"}</button>
          <button type="button" className={secondary} disabled={busy} onClick={() => { setEditing(null); setActionError(""); }}>Cancel</button>
        </div>
      </form>
    </Card>}
    {error ? <ErrorState error={error} retry={() => void mutate()} /> : isLoading ? <Loading label="Loading plans" /> :
      items.length === 0 ? <Empty title="No budgets or goals yet" /> :
      <div className="grid gap-4 sm:grid-cols-2">
        {items.map((item) => <Card key={item.id} className="min-w-0 space-y-3 p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="text-xs font-medium uppercase text-slate-600">{item.kind === "budget" ? "Monthly budget" : "Savings goal"}</p>
              <h2 className="break-words text-lg font-semibold">{item.label}</h2>
            </div>
            <div className="flex gap-2">
              <button type="button" className={secondary} disabled={busy} title="Edit plan" aria-label={`Edit ${item.label}`} onClick={() => open(item)}><Pencil size={16} aria-hidden /></button>
              <button type="button" className={secondary} disabled={busy} title="Delete plan" aria-label={`Delete ${item.label}`}
                onClick={() => { setRemoving(item.id); setEditing(null); setActionError(""); setNotice(""); }}><Trash2 size={16} aria-hidden /></button>
            </div>
          </div>
          <p className="break-words text-xl font-semibold">{money(item.amount, item.currency)}</p>
          {item.target_date && <p className="text-sm text-slate-600">Target: <time dateTime={item.target_date}>{item.target_date}</time></p>}
          {item.progress && <dl className="space-y-1 text-sm">
            {item.progress.spent != null && item.progress.status !== "no_matching_records" && <div><dt className="inline">Spent {item.progress.month}: </dt><dd className="inline font-medium">{money(item.progress.spent, item.currency)}</dd></div>}
            {item.progress.saved != null && <div><dt className="inline">Reported savings: </dt><dd className="inline font-medium">{money(item.progress.saved, item.currency)}</dd></div>}
            {item.progress.remaining != null && item.progress.status !== "no_matching_records" && <div><dt className="inline">Remaining: </dt><dd className="inline font-medium">{money(item.progress.remaining, item.currency)}</dd></div>}
          </dl>}
          {item.progress?.status === "no_matching_records" && <p className="text-sm text-slate-600">No matching spend in the available records.</p>}
          {item.progress?.status === "unavailable" && <p className="text-sm text-slate-600">Progress is unavailable.</p>}
          {item.progress?.note && <p className="text-sm text-slate-600">{item.progress.note}</p>}
          <Evidence ids={item.progress?.transaction_ids} />
          {removing === item.id && <div className="flex flex-wrap items-center gap-2 border-t border-slate-200 pt-3 text-sm">
            <span>Delete this plan?</span>
            <button type="button" className={secondary} disabled={busy} onClick={() => setRemoving(null)}>Cancel</button>
            <button type="button" className="rounded-md bg-red-700 px-3 py-2 text-white disabled:opacity-50" disabled={busy}
              onClick={() => void update({ method: "DELETE" }, item.id)}>Delete</button>
          </div>}
        </Card>)}
      </div>}
    <ScenarioForm />
  </div>;
}
