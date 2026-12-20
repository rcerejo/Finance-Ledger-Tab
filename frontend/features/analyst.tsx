"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Plus, Send } from "lucide-react";
import { Empty, ErrorState, Loading } from "../components/ui";
import { api, money } from "../lib/api";

type Conversation = { id: string; title: string };
type Proposal = {
  id: string; kind: string; label: string; currency: string; amount: string; status?: string;
};
type Result = {
  answer: string; transaction_ids?: string[]; evidence_count?: number; proposal?: Proposal;
};
type Thread = Conversation & { messages: { question: string; result: Result }[] };

const prompts = [
  "Why did my spending increase last month?",
  "How did my cash flow change last month?",
  "What if I cut groceries by 25%?",
];
const root = "/api/analyst/conversations";
const input = "rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900";
const action = "rounded-md bg-teal-700 px-4 py-2 font-medium text-white hover:bg-teal-800 disabled:opacity-50";
const quiet = "rounded-md border border-slate-300 px-3 py-2 text-sm hover:bg-slate-50 disabled:opacity-50";

function post(body: unknown): RequestInit {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export default function Analyst() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [id, setId] = useState("");
  const [thread, setThread] = useState<Thread | null>(null);
  const [question, setQuestion] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [busy, setBusy] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [version, setVersion] = useState(0);
  const composer = useRef<HTMLTextAreaElement>(null);
  const lock = useRef(false);

  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    if (query.has("q")) setQuestion((query.get("q") || "").slice(0, 500));
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    api<{ conversations: Conversation[] }>(root, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setConversations(data.conversations); })
      .catch(() => { if (!controller.signal.aborted) setError("Could not load conversations. Try reloading."); });
    return () => controller.abort();
  }, [version]);

  useEffect(() => {
    const controller = new AbortController();
    if (!id) {
      setLoading(false);
      return;
    }
    setLoading(true);
    api<Thread>(`${root}/${encodeURIComponent(id)}`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setThread(data); })
      .catch(() => { if (!controller.signal.aborted) setError("Could not load this conversation. Try reloading."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [id, version]);

  function select(next: string) {
    if (next === id) return;
    setThread(null);
    setError("");
    setNotice("");
    setDeleting(false);
    setQuestion("");
    setStart("");
    setEnd("");
    setId(next);
  }

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = question.trim();
    if (!value || lock.current || (id && thread?.id !== id)) return;
    if (start && end && start > end) {
      setError("The start date must be on or before the end date.");
      return;
    }
    lock.current = true;
    composer.current?.focus();
    setBusy("Investigating your question...");
    setError("");
    setNotice("");
    let active = id;
    try {
      if (!active) {
        const created = await api<Conversation>(root, post({ title: value.slice(0, 120) }));
        active = created.id;
        setId(active);
      }
      await api<Result>(`${root}/${encodeURIComponent(active)}/turns`, post({
        question: value, start_date: start || null, end_date: end || null,
      }));
      setQuestion("");
    } catch {
      setError("Could not complete that request. Review the conversation before trying again.");
    } finally {
      setLoading(!!active);
      setVersion((value) => value + 1);
      setBusy("");
      lock.current = false;
    }
  }

  async function change(proposal?: Proposal) {
    if (!id || lock.current) return;
    lock.current = true;
    setBusy(proposal ? "Saving proposal..." : "Deleting conversation...");
    setError("");
    setNotice("");
    const path = `${root}/${encodeURIComponent(id)}`;
    try {
      if (proposal) {
        await api(`${path}/proposals/${encodeURIComponent(proposal.id)}/confirm`, { method: "POST" });
        setThread((previous) => previous && ({
          ...previous,
          messages: previous.messages.map((message) => message.result.proposal?.id === proposal.id
            ? { ...message, result: { ...message.result, proposal: { ...proposal, status: "confirmed" } } }
            : message),
        }));
        setNotice("Proposal saved.");
      } else {
        await api(path, { method: "DELETE" });
        select("");
      }
    } catch {
      setError(proposal ? "Could not confirm this proposal. Check its refreshed status." : "Could not delete the conversation.");
    } finally {
      setDeleting(false);
      if (proposal) setLoading(true);
      setVersion((value) => value + 1);
      setBusy("");
      lock.current = false;
    }
  }

  const active = thread?.id === id ? thread : null;
  const latestPending = active?.messages.at(-1)?.result.proposal;

  return (
    <div className="grid gap-6 lg:grid-cols-[15rem_minmax(0,1fr)]">
      <aside className="self-start border-b border-slate-200 pb-4 lg:sticky lg:top-6 lg:border-b-0 lg:border-r lg:pr-4">
        <button type="button" className={action} disabled={!!busy} onClick={() => {
          select(""); composer.current?.focus();
        }}><Plus size={16} className="mr-1 inline" aria-hidden />New conversation</button>
        <nav aria-label="Conversation history" className="mt-4 max-h-64 space-y-1 overflow-auto lg:max-h-[65vh]">
          <h2 className="px-2 text-xs font-semibold uppercase text-slate-500">History</h2>
          {conversations.map((item) => (
            <button key={item.id} type="button" disabled={!!busy} aria-current={id === item.id ? "true" : undefined}
              className={`block w-full break-words rounded-md px-2 py-2 text-left text-sm ${id === item.id ? "bg-teal-50 font-semibold text-teal-900" : "hover:bg-slate-100"}`}
              onClick={() => select(item.id)}>{item.title}</button>
          ))}
          {!conversations.length && <p className="px-2 text-sm text-slate-500">No saved conversations</p>}
        </nav>
      </aside>
      <section className="min-w-0 space-y-5">
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-4">
          <h1 className="min-w-0 break-words text-2xl font-semibold">{active?.title || "Financial analyst"}</h1>
          {active && !deleting && <button type="button" className={quiet} disabled={!!busy} onClick={() => setDeleting(true)}>Delete conversation</button>}
          {active && deleting && <div className="flex flex-wrap items-center gap-2 text-sm">
            <span>Delete this conversation?</span>
            <button type="button" className={quiet} disabled={!!busy} onClick={() => setDeleting(false)}>Cancel</button>
            <button type="button" className="rounded-md bg-red-700 px-3 py-2 text-white disabled:opacity-50" disabled={!!busy} onClick={() => void change()}>Delete</button>
          </div>}
        </header>
        {error && <ErrorState message={error} retry={busy ? undefined : () => { setError(""); setVersion((value) => value + 1); }} />}
        {(busy || loading) && <Loading label={busy || "Loading conversation"} />}
        {!busy && !loading && notice && <p role="status" className="text-sm text-teal-800">{notice}</p>}
        {active && !active.messages.length && !busy && <Empty title="No messages yet" />}
        {!id && <div className="flex flex-wrap gap-2" aria-label="Suggested questions">
          {prompts.map((prompt) => <button type="button" className={quiet} key={prompt} disabled={!!busy}
            onClick={() => { setQuestion(prompt); composer.current?.focus(); }}>{prompt}</button>)}
        </div>}
        <ol className="space-y-5" aria-label="Conversation">
          {active?.messages.map(({ question: asked, result }, index) => {
            const proposal = result.proposal;
            return <li key={index} className="space-y-3">
              <p className="ml-auto w-fit max-w-full whitespace-pre-wrap break-words rounded-md bg-slate-100 px-4 py-3 text-sm"><span className="sr-only">You: </span>{asked}</p>
              <div className="min-w-0 border-l-2 border-teal-600 pl-4">
                <p className="mb-1 text-xs font-semibold text-teal-800">Analyst</p>
                <p className="max-w-prose whitespace-pre-wrap break-words text-base leading-relaxed">{result.answer}</p>
                {!!result.transaction_ids?.length && <details className="mt-3 text-sm">
                  <summary className="cursor-pointer font-medium text-teal-800">Evidence ({result.transaction_ids.length}{result.evidence_count && result.evidence_count > result.transaction_ids.length ? ` of ${result.evidence_count}` : ""})</summary>
                  <ul className="mt-2 max-h-52 space-y-1 overflow-auto">
                    {result.transaction_ids.map((ref) => <li key={ref}><a className="break-all text-teal-800 underline" href={`/transactions?id=${encodeURIComponent(ref)}`}>{ref}</a></li>)}
                  </ul>
                </details>}
                {proposal && <div className="mt-3 flex flex-wrap items-center gap-3 rounded-md border border-slate-200 p-3 text-sm">
                  <span className="break-words"><strong>{proposal.label}</strong> · {money(proposal.amount, proposal.currency)} · {proposal.kind}</span>
                  {latestPending?.id === proposal.id && (!proposal.status || proposal.status === "pending")
                    ? <button type="button" className={action} disabled={!!busy || loading}
                        onClick={() => void change(proposal)}>Confirm and save</button>
                    : <span className="capitalize text-slate-600">{proposal.status === "confirmed" ? "Saved" : "No longer pending"}</span>}
                </div>}
              </div>
            </li>;
          })}
        </ol>
        <form className="space-y-3 border-t border-slate-200 bg-background py-4 md:sticky md:bottom-0 md:z-10" onSubmit={send}>
          <label htmlFor="analyst-question" className="block text-sm font-medium">Ask a question</label>
          <textarea id="analyst-question" ref={composer} className={`${input} w-full resize-y focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700`} value={question}
            onChange={(event) => setQuestion(event.target.value)} rows={3} maxLength={500} required readOnly={!!busy} />
          <div className="flex flex-wrap items-end justify-between gap-3">
            <details className="text-sm">
              <summary className="cursor-pointer">Date range (optional)</summary>
              <div className="mt-2 flex flex-wrap gap-2">
                <label>From <input type="date" className={input} value={start} max={end || undefined} disabled={!!busy} onChange={(event) => setStart(event.target.value)} /></label>
                <label>To <input type="date" className={input} value={end} min={start || undefined} disabled={!!busy} onChange={(event) => setEnd(event.target.value)} /></label>
              </div>
            </details>
            <button type="submit" className={action} disabled={!!busy || loading || !question.trim() || (!!id && !active)}>Send <Send size={16} className="ml-1 inline" aria-hidden /></button>
          </div>
        </form>
      </section>
    </div>
  );
}
