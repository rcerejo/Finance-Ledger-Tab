"use client";

import { Suspense, useEffect, useRef, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ChevronLeft, ChevronRight, Filter, X } from "lucide-react";
import { Card, Empty, ErrorState, Loading } from "../components/ui";
import { ApiError, money, useData } from "../lib/api";

type Transaction = {
  id: string;
  account_id: string;
  description: string;
  merchant_name: string | null;
  category: string | null;
  currency: string | null;
  amount: string | number;
  pending: boolean;
  transaction_date: string | null;
  posting_date: string | null;
  authorized_date: string | null;
  source_references?: string[];
};

const initial = {
  q: "", merchant: "", category: "", account_id: "", start_date: "", end_date: "",
  min_amount: "", max_amount: "", status: "", sort: "transaction_date", direction: "desc",
};
const pageSize = 25;
const input = "mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900";
const button = "inline-flex items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-40";

export function transactionQuery(filters: typeof initial, page: number) {
  const params = new URLSearchParams({ limit: String(pageSize + 1), offset: String(page * pageSize) });
  for (const [key, value] of Object.entries(filters)) if (value.trim()) params.set(key, value.trim());
  return "/api/transactions?" + params.toString();
}

function amountText(row: Transaction) {
  return row.currency ? money(row.amount, row.currency) : String(row.amount) + " (currency unknown)";
}

function Detail({ id, labels, close }: { id: string; labels: ReadonlyMap<string, string>; close: () => void }) {
  const { data, error, isLoading: loading, mutate } = useData<{ transaction: Transaction }>("/api/transactions/" + encodeURIComponent(id));
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  const row = data?.transaction;
  return (
    <section id="transaction-details" className="mt-4 scroll-mt-4 rounded-lg border border-slate-200 bg-white p-4"
      aria-labelledby="transaction-detail-heading" onKeyDown={(event) => {
        if (event.key === "Escape") { event.stopPropagation(); close(); }
      }}>
      <div className="flex items-start justify-between gap-3">
        <h2 id="transaction-detail-heading" ref={heading} tabIndex={-1} className="text-base font-semibold">Transaction details</h2>
        <button type="button" className={button} onClick={close} aria-label="Close transaction details"><X size={16} /></button>
      </div>
      {loading && <Loading label="Loading transaction" />}
      {error instanceof ApiError && error.status === 404
        ? <ErrorState message="This transaction is no longer available." />
        : error && <ErrorState message="Could not load this transaction." retry={() => void mutate()} />}
      {!error && row && <>
        <p className="mt-2 break-words font-medium">{row.description || row.merchant_name || "No description"}</p>
        <dl className="mt-3 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
          {[
            ["Amount", amountText(row)], ["Account", labels.get(row.account_id) || "Unknown account"],
            ["Status", row.pending ? "Pending" : "Posted"], ["Category", row.category || "Uncategorized"],
            ["Merchant", row.merchant_name], ["Transaction date", row.transaction_date],
            ["Authorized date", row.authorized_date], ["Posting date", row.posting_date],
            ["Transaction ID", row.id],
          ].map(([title, value]) => (
            <div key={title} className="min-w-0"><dt className="text-slate-500">{title}</dt><dd className="break-words">{value || "—"}</dd></div>
          ))}
        </dl>
        {!!row.source_references?.length && <div className="mt-4 text-sm"><h3 className="font-medium">Source references</h3><ul className="mt-1 break-all text-slate-600">
          {row.source_references.map((reference, i) => <li key={i}>{reference}</li>)}
        </ul></div>}
      </>}
    </section>
  );
}

export default function Transactions() {
  return <Suspense fallback={<Loading label="Loading transactions" />}><TransactionExplorer /></Suspense>;
}

function TransactionExplorer() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const linkedId = searchParams.get("id");
  const validLinkedId = linkedId && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(linkedId) ? linkedId : null;
  const [draft, setDraft] = useState(initial);
  const [filters, setFilters] = useState(initial);
  const [validation, setValidation] = useState("");
  const [page, setPage] = useState(0);
  const [selection, setSelection] = useState<{ id: string; from: string | null } | null>(null);
  const selectedId = selection?.from === linkedId ? selection?.id : null;
  const detailId = selectedId ?? validLinkedId;
  const trigger = useRef<HTMLButtonElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const { data: accountData, error: accountError, mutate: reloadAccounts } = useData<{ accounts: { id: string; display_name: string; mask: string | null }[] }>("/api/accounts");
  const { data, error, isLoading: loading, mutate } = useData<{ transactions: Transaction[] }>(transactionQuery(filters, page));
  const accounts = accountData?.accounts ?? [];
  const labels = new Map(accounts.map((a) => [a.id, a.display_name + (a.mask ? " ••" + a.mask : "")]));
  const rows = data?.transactions ?? [];
  const accountLabel = (id: string) => labels.get(id) || "Unknown account";
  const change = (key: keyof typeof initial, value: string) => setDraft((prev) => ({ ...prev, [key]: value }));
  const move = (value: number) => { setPage(value); setSelection(null); trigger.current = null; };

  function closeDetail() {
    setSelection(null);
    if (linkedId) {
      const params = new URLSearchParams(searchParams.toString());
      params.delete("id");
      const query = params.toString();
      router.replace(query ? "/transactions?" + query : "/transactions", { scroll: false });
    }
    (trigger.current?.isConnected ? trigger.current : title.current)?.focus();
  }

  function apply(event: FormEvent) {
    event.preventDefault();
    if (draft.start_date && draft.end_date && draft.start_date > draft.end_date) {
      setValidation("The start date must be on or before the end date.");
      return;
    }
    if (draft.min_amount && draft.max_amount && Number(draft.min_amount) > Number(draft.max_amount)) {
      setValidation("The minimum amount must not exceed the maximum.");
      return;
    }
    setValidation("");
    setFilters(draft);
    move(0);
  }

  return (
    <div className="space-y-4">
      <h1 ref={title} tabIndex={-1} className="text-2xl font-semibold text-slate-900">Transactions</h1>
      {linkedId && !validLinkedId && <ErrorState message="This transaction link is invalid." />}
      {!selectedId && detailId && <Detail key={detailId} id={detailId} labels={labels} close={closeDetail} />}
      <Card>
        <form aria-label="Transaction filters" onSubmit={apply} className="grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-4">
          {([
            ["q", "Search", "search"], ["merchant", "Merchant", "text"], ["category", "Category", "text"],
            ["start_date", "From", "date"], ["end_date", "Through", "date"],
            ["min_amount", "Minimum amount", "number"], ["max_amount", "Maximum amount", "number"],
          ] as const).map(([key, label, kind]) => (
            <label key={key} className="min-w-0 text-sm font-medium">{label}
              <input className={input} type={kind} maxLength={128} step={kind === "number" ? "any" : undefined}
                value={draft[key]} onChange={(e) => change(key, e.target.value)} />
            </label>
          ))}
          <label className="min-w-0 text-sm font-medium">Account<select className={input} value={draft.account_id} onChange={(e) => change("account_id", e.target.value)}>
            <option value="">All accounts</option>{accounts.map((a) => <option key={a.id} value={a.id}>{accountLabel(a.id)}</option>)}
          </select></label>
          <label className="text-sm font-medium">Status<select aria-label="Status" className={input} value={draft.status} onChange={(e) => change("status", e.target.value)}>
            <option value="">All statuses</option><option value="posted">Posted</option><option value="pending">Pending</option>
          </select></label>
          <label className="text-sm font-medium">Sort by<select aria-label="Sort by" className={input} value={draft.sort} onChange={(e) => change("sort", e.target.value)}>
            <option value="transaction_date">Date</option><option value="amount">Amount</option><option value="merchant_name">Merchant</option>
            <option value="category">Category</option><option value="description">Description</option>
            <option value="authorized_date">Authorized date</option><option value="posting_date">Posting date</option>
          </select></label>
          <label className="text-sm font-medium">Direction<select className={input} value={draft.direction} onChange={(e) => change("direction", e.target.value)}>
            <option value="desc">Descending</option><option value="asc">Ascending</option>
          </select></label>
          <div className="flex flex-wrap items-end gap-2">
            <button className={button} type="submit"><Filter size={15} /> Apply filters</button>
            <button className={button} type="button" onClick={() => { setDraft(initial); setFilters(initial); setValidation(""); move(0); }}>Clear</button>
          </div>
          {validation && <p role="alert" className="text-sm text-red-700 sm:col-span-2">{validation}</p>}
        </form>
        {accountError && <ErrorState message="Account names and filter options could not load." retry={() => void reloadAccounts()} />}
      </Card>
      <Card>
        {loading ? <Loading label="Loading transactions" />
          : error ? <ErrorState message="Could not load transactions." retry={() => void mutate()} />
          : !rows.length ? <Empty title="No matching transactions" />
          : <div className="overflow-x-auto focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-sky-700"
            role="region" aria-label="Transaction results" tabIndex={0}>
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600"><tr>
                {["Date", "Transaction", "Account", "Category", "Status", "Amount"].map((label) => <th key={label} scope="col" className={"px-4 py-3 " + (label === "Amount" ? "text-right" : "")}>{label}</th>)}
              </tr></thead>
              <tbody className="divide-y divide-slate-100">{rows.slice(0, pageSize).map((row) => <tr key={row.id} className="hover:bg-slate-50">
                <td className="whitespace-nowrap px-4 py-3">{row.transaction_date || "—"}</td>
                <td className="min-w-40 break-words px-4 py-3"><button className="text-left font-semibold text-sky-800 hover:underline" type="button"
                  aria-expanded={detailId === row.id} aria-controls={detailId === row.id ? "transaction-details" : undefined} onClick={(event) => {
                    trigger.current = event.currentTarget;
                    if (detailId === row.id) closeDetail();
                    else setSelection({ id: row.id, from: linkedId });
                  }}>{row.merchant_name || row.description || "View transaction"}</button></td>
                <td className="min-w-32 break-words px-4 py-3">{accountLabel(row.account_id)}</td>
                <td className="break-words px-4 py-3">{row.category || "Uncategorized"}</td>
                <td className="px-4 py-3"><span className={row.pending ? "font-medium text-amber-800" : "text-slate-600"}>{row.pending ? "Pending" : "Posted"}</span></td>
                <td className="whitespace-nowrap px-4 py-3 text-right font-semibold tabular-nums">{amountText(row)}</td>
              </tr>)}</tbody>
            </table>
          </div>}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 px-4 py-3 text-sm">
          <span className="text-slate-600" aria-live="polite">Page {page + 1}</span>
          <div className="flex gap-2">
            <button type="button" className={button} disabled={!page} onClick={() => move(page - 1)}><ChevronLeft size={16} /> Previous</button>
            <button type="button" className={button} disabled={loading || !!error || rows.length <= pageSize} onClick={() => move(page + 1)}>Next <ChevronRight size={16} /></button>
          </div>
        </div>
      </Card>
      {selectedId && <Detail key={selectedId} id={selectedId} labels={labels} close={closeDetail} />}
    </div>
  );
}
