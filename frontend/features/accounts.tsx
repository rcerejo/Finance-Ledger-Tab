"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { FileUp, Landmark, Link2, Plus, RefreshCw, Unplug } from "lucide-react";
import { Card, Empty, ErrorState, Loading } from "../components/ui";
import { api, money, useData } from "../lib/api";

type Account = {
  id: string; connection_id: string | null; display_name: string; mask: string | null;
  type: string; subtype: string | null; currency: string | null;
  current_balance: string | number | null; available_balance: string | number | null; balance_as_of: string | null;
};
type Connection = {
  id: string; institution_name: string; status: string; last_successful_sync_at: string | null; last_error_code: string | null;
};
type Sync = { status: string; added: number; modified: number; removed: number };
type LinkHandle = { open: () => void; destroy: () => void };
type LinkMetadata = { institution?: { institution_id?: string; name?: string } | null };
type LinkSDK = { create: (options: {
  token: string;
  onSuccess: (publicToken: string, metadata: LinkMetadata) => void;
  onExit: (error: unknown) => void;
}) => LinkHandle };

const input = "mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900";
const button = "inline-flex items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-45";
const primary = "inline-flex items-center justify-center gap-2 rounded-md bg-sky-800 px-3 py-2 text-sm font-medium text-white hover:bg-sky-900 disabled:opacity-45";
const maxBytes = 5 * 1024 * 1024;
const statusLabels: Record<string, string> = {
  pending: "Pending", connected: "Connected", reauth_required: "Reconnect needed",
  sync_error: "Sync error", disconnected: "Disconnected",
};
const messages: Record<string, string> = {
  PLAID_NOT_CONFIGURED: "Plaid Sandbox is not configured on this server. You can still import statements.",
  STATEMENT_ALREADY_MAPPED: "This file was already imported to a different account.",
  MULTIPLE_STATEMENT_ACCOUNTS: "This file contains multiple accounts. Upload one file per account.",
  STATEMENT_CURRENCY_MISMATCH: "The statement currency does not match the selected account.",
  ACCOUNT_CURRENCY_REQUIRED: "The destination account needs a currency before you can import.",
  INCOMPLETE_STATEMENT: "Some transactions could not be read. Check the file before trying again.",
  INVALID_STATEMENT: "The statement format could not be read.",
  STATEMENT_TOO_LARGE: "Choose a file no larger than 5 MiB.",
  UNSUPPORTED_STATEMENT_FORMAT: "Choose a PDF or CSV file.",
  ITEM_LOGIN_REQUIRED: "Reconnect the Sandbox institution before syncing again.",
};

function safeMessage(error: unknown, fallback: string) {
  const code = error && typeof error === "object" && "code" in error ? error.code : undefined;
  return typeof code === "string" && Object.hasOwn(messages, code) ? messages[code] : fallback;
}

let linkLoading: Promise<LinkSDK> | undefined;

function loadLink() {
  const host = window as Window & { Plaid?: LinkSDK };
  if (host.Plaid?.create) return Promise.resolve(host.Plaid);
  if (!linkLoading) {
    linkLoading = new Promise<LinkSDK>((resolve, reject) => {
      const script = document.createElement("script");
      const timer = window.setTimeout(fail, 15_000);
      function fail() {
        window.clearTimeout(timer);
        script.remove();
        reject(new Error("Sandbox Link is unavailable."));
      }
      script.src = "https://cdn.plaid.com/link/v2/stable/link-initialize.js";
      script.async = true;
      script.onerror = fail;
      script.onload = () => {
        window.clearTimeout(timer);
        if (host.Plaid?.create) resolve(host.Plaid);
        else fail();
      };
      document.head.append(script);
    }).catch((error: unknown) => { linkLoading = undefined; throw error; });
  }
  return linkLoading;
}

export function statementMediaType(name: string) {
  if (/\.pdf$/i.test(name)) return "application/pdf";
  if (/\.csv$/i.test(name)) return "text/csv";
  return undefined;
}

function timestamp(value: string | null) {
  return value ? new Date(value).toLocaleString() : "Not yet available";
}

function syncMessage(result: Sync) {
  if (result.status === "waiting_for_data") return "Sandbox is still preparing transactions. Try syncing again later.";
  if (result.status === "succeeded") return `Sync complete: ${result.added} added, ${result.modified} updated, ${result.removed} removed.`;
  return "Sync did not complete. Check the connection status.";
}

function post<T>(path: string, body?: object) {
  return api<T>(path, { method: "POST", body: body && JSON.stringify(body) });
}

export default function Accounts() {
  const accountData = useData<{ accounts: Account[] }>("/api/accounts");
  const connectionData = useData<{ connections: Connection[] }>("/api/connections");
  const accounts = accountData.data?.accounts ?? [];
  const connections = connectionData.data?.connections ?? [];
  const [name, setName] = useState("");
  const [currency, setCurrency] = useState("USD");
  const [destination, setDestination] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [notice, setNotice] = useState<{ text: string; error?: boolean }>();
  const [busy, setBusy] = useState("");
  const active = useRef(false);
  const mounted = useRef(false);
  const link = useRef<LinkHandle | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);
  const disconnectTrigger = useRef<HTMLButtonElement>(null);
  const cancelDisconnect = useRef<HTMLButtonElement>(null);
  const connectionHeading = useRef<HTMLHeadingElement>(null);

  useEffect(() => { if (confirm) cancelDisconnect.current?.focus(); }, [confirm]);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; link.current?.destroy(); link.current = null; };
  }, []);

  function begin(action: string) {
    if (active.current) return false;
    active.current = true;
    setBusy(action);
    setNotice(undefined);
    return true;
  }

  function finish() {
    active.current = false;
    if (mounted.current) setBusy("");
  }

  const refresh = () => Promise.allSettled([accountData.mutate(), connectionData.mutate()]);

  async function run(action: string, work: () => Promise<string | { text: string; error: boolean }>, fallback: string) {
    if (!begin(action)) return;
    try {
      const result = await work();
      setNotice(typeof result === "string" ? { text: result } : result);
    } catch (error) {
      setNotice({ text: safeMessage(error, fallback), error: true });
    } finally {
      await refresh();
      finish();
    }
  }

  async function openLink(connection?: Connection) {
    if (!begin("link")) return;
    const base = "/api/connections";
    const existing = connection && base + "/" + encodeURIComponent(connection.id);
    let settled = false;
    const close = () => {
      settled = true;
      const handle = link.current;
      link.current = null;
      handle?.destroy();
    };
    try {
      const { link_token } = await post<{ link_token: string }>(existing ? existing + "/update-link-token" : base + "/link-token");
      if (!link_token?.startsWith("link-sandbox-")) throw new Error("Expected a Sandbox Link token.");
      if (!mounted.current) return finish();
      const plaid = await loadLink();
      if (!mounted.current) return finish();
      link.current = plaid.create({
        token: link_token,
        onSuccess: async (publicToken, metadata) => {
          if (settled || !mounted.current) return;
          close();
          let linked = false;
          try {
            let result: Sync;
            if (existing) {
              ({ sync: result } = await post<{ sync: Sync }>(existing + "/update-complete"));
            } else {
              const { connection: created } = await post<{ connection: { connection_id: string } }>(base + "/exchange", {
                public_token: publicToken,
                institution_id: metadata?.institution?.institution_id?.slice(0, 128) ?? null,
                institution_name: metadata?.institution?.name?.slice(0, 120) || "Financial institution",
              });
              linked = true;
              const path = base + "/" + encodeURIComponent(created.connection_id);
              await post(path + "/accounts/refresh");
              result = await post<Sync>(path + "/sync");
            }
            if (mounted.current) setNotice({ text: syncMessage(result), error: result.status === "failed" });
          } catch (error) {
            if (mounted.current) setNotice({ error: true, text: safeMessage(error, linked
              ? "Sandbox is connected, but setup did not complete. Use Refresh balances or Sync transactions below."
              : "Could not complete Sandbox Link. Check the connection status before trying again.") });
          } finally {
            if (mounted.current) await refresh();
            finish();
          }
        },
        onExit: (error) => {
          if (settled || !mounted.current) return;
          close();
          setNotice(error ? { text: "Sandbox Link ended with an error. Start again to get a new session.", error: true }
            : { text: "Sandbox Link was cancelled." });
          finish();
        },
      });
      link.current.open();
    } catch (error) {
      close();
      if (mounted.current) setNotice({ error: true, text: safeMessage(error, "Sandbox Link could not open. Try again.") });
      finish();
    }
  }

  function addAccount(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || !/^[A-Z]{3}$/.test(currency.trim())) {
      setNotice({ error: true, text: "Enter an account name and a three-letter currency code." });
      return;
    }
    void run("create", async () => {
      const result = await post<{ account_id: string }>("/api/accounts/statement", { name: name.trim(), currency: currency.trim() });
      setName("");
      setDestination(result.account_id);
      return "Statement account added.";
    }, "Could not add the statement account.");
  }

  function importFile(event: FormEvent) {
    event.preventDefault();
    const mediaType = file && statementMediaType(file.name);
    if (!accounts.some((account) => account.id === destination) || !file || !mediaType || !file.size || file.size > maxBytes) {
      const message = !accounts.some((account) => account.id === destination) ? "Choose a destination account."
        : !file || !mediaType ? "Choose a PDF or CSV file."
        : !file.size ? "This file is empty. Choose another file." : messages.STATEMENT_TOO_LARGE;
      setNotice({ error: true, text: message });
      return;
    }
    void run("upload", async () => {
      const { statement } = await api<{ statement: { status: string; created: number; matched: number } }>(
        "/api/accounts/" + encodeURIComponent(destination) + "/statements",
        { method: "POST", headers: { "Content-Type": mediaType }, body: file },
      );
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      return statement.status === "duplicate" ? "Already imported. No transactions were added."
        : `Import complete: ${statement.created} added, ${statement.matched} matched existing transactions.`;
    }, "Could not confirm the import. Retrying the same file is safe.");
  }

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold text-slate-900">Accounts</h1>
      {notice && <p role={notice.error ? "alert" : "status"}
        className={notice.error ? "rounded-md bg-red-50 p-3 text-sm text-red-800" : "rounded-md bg-sky-50 p-3 text-sm text-sky-900"}>{notice.text}</p>}
      <Card className="p-4">
        <h2 className="font-semibold">Account balances</h2>
        {accountData.isLoading ? <Loading label="Loading accounts" />
          : accountData.error ? <ErrorState message="Could not load accounts." retry={() => void accountData.mutate()} />
          : !accounts.length ? <Empty title="No accounts yet" />
          : <ul className="mt-2 divide-y divide-slate-200">{accounts.map((account) => <li key={account.id} className="grid gap-2 py-3 text-sm sm:grid-cols-3">
            <div className="min-w-0 break-words"><div className="font-medium">{account.display_name}{account.mask && " ••" + account.mask}</div>
              <div className="text-slate-600">{account.connection_id
                ? connections.find((item) => item.id === account.connection_id)?.institution_name || "Plaid Sandbox"
                : "Statement account"}</div></div>
            <div><span className="block text-slate-600">Current balance</span><span className="font-semibold tabular-nums">{money(account.current_balance, account.currency)}</span></div>
            <div><span className="block text-slate-600">Available balance</span><span className="font-semibold tabular-nums">{money(account.available_balance, account.currency)}</span></div>
            {account.balance_as_of && <div className="text-xs text-slate-600 sm:col-span-3">Balance as of {timestamp(account.balance_as_of)}</div>}
          </li>)}</ul>}
      </Card>
      <div className="grid gap-4 xl:grid-cols-2">
        <Card className="p-4">
          <h2 className="font-semibold">Add statement account</h2>
          <form className="mt-3 flex flex-wrap items-end gap-3" aria-label="Add statement account" onSubmit={addAccount}>
            <label className="w-full min-w-0 text-sm font-medium sm:w-auto sm:flex-1">Account name
              <input className={input} value={name} onChange={(event) => setName(event.target.value)} required maxLength={120} />
            </label>
            <label className="w-24 text-sm font-medium">Currency
              <input className={input} value={currency} onChange={(event) => setCurrency(event.target.value.toUpperCase())}
                required maxLength={3} pattern="[A-Z]{3}" />
            </label>
            <button type="submit" className={button} disabled={!!busy}><Plus size={16} />{busy === "create" ? "Adding…" : "Add account"}</button>
          </form>
        </Card>
        <Card className="p-4">
          <h2 className="font-semibold">Import statement</h2>
          <form className="mt-3 min-w-0 space-y-3" aria-label="Import statement" onSubmit={importFile}>
            <label className="block text-sm font-medium">Destination account
              <select aria-label="Destination account" className={input} value={destination} onChange={(event) => setDestination(event.target.value)} required disabled={busy === "upload"}>
                <option value="">Select account</option>{accounts.map((item) => <option key={item.id} value={item.id}>{item.display_name}{item.mask ? " ••" + item.mask : ""}</option>)}
              </select>
            </label>
            <label className="block text-sm font-medium">Statement file (PDF or CSV, up to 5 MiB)
              <input ref={fileInput} className={input + " min-w-0 file:mr-2"} type="file" accept=".pdf,.csv,application/pdf,text/csv" required disabled={busy === "upload"}
                onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
            </label>
            <button type="submit" className={primary} disabled={!!busy || !accounts.length}><FileUp size={16} />{busy === "upload" ? "Importing…" : "Import statement"}</button>
          </form>
        </Card>
      </div>
      <Card className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><h2 ref={connectionHeading} tabIndex={-1} className="flex items-center gap-2 font-semibold"><Landmark size={18} /> Plaid Sandbox</h2>
            <p className="mt-1 text-sm text-slate-600">Read-only test connections. Use a Sandbox institution and test credentials only.</p></div>
          <button type="button" className={primary} disabled={!!busy} onClick={() => void openLink()}><Link2 size={16} />{busy === "link" ? "Link in progress…" : "Connect test bank"}</button>
        </div>
        {connectionData.isLoading ? <Loading label="Loading bank connections" />
          : connectionData.error ? <ErrorState message="Could not load bank connections." retry={() => void connectionData.mutate()} />
          : !connections.length ? <Empty title="No Sandbox connections" />
          : <ul className="mt-3 divide-y divide-slate-200">{connections.map((item) => {
            const path = "/api/connections/" + encodeURIComponent(item.id);
            return <li key={item.id} className="space-y-2 py-3 text-sm">
              <div className="flex flex-wrap items-center gap-2"><h3 className="break-words font-semibold">{item.institution_name}</h3>
                <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">{statusLabels[item.status] ?? "Unknown"}</span></div>
              <p className="text-slate-600">Last successful sync: {timestamp(item.last_successful_sync_at)}</p>
              {item.last_error_code && <p className="text-red-700">{safeMessage({ code: item.last_error_code }, "The last connection operation did not complete.")}</p>}
              {item.status !== "disconnected" && <div className="flex flex-wrap gap-2">
                <button type="button" className={button} disabled={!!busy || item.status === "reauth_required"}
                  onClick={() => void run("sync", async () => {
                    const result = await post<Sync>(path + "/sync");
                    return { text: syncMessage(result), error: result.status === "failed" };
                  }, "Could not sync Sandbox transactions.")}>
                  <RefreshCw size={15} />{busy === "sync" ? "Syncing…" : "Sync transactions"}</button>
                <button type="button" className={button} disabled={!!busy || item.status === "reauth_required"}
                  onClick={() => void run("refresh", async () => { await post(path + "/accounts/refresh"); return "Balances refreshed."; }, "Could not refresh balances.")}>Refresh balances</button>
                <button type="button" className={button} disabled={!!busy} onClick={() => void openLink(item)}><Link2 size={15} /> Reconnect</button>
                <button type="button" className={button} disabled={!!busy} aria-expanded={confirm === item.id}
                  onClick={(event) => { disconnectTrigger.current = event.currentTarget; setConfirm(item.id); }}><Unplug size={15} /> Disconnect</button>
              </div>}
              {confirm === item.id && <div role="group" aria-labelledby={"disconnect-" + item.id} className="rounded-md border border-amber-300 p-3">
                <p id={"disconnect-" + item.id} className="mb-2 break-words">Disconnect {item.institution_name}? Existing transactions will stay in your ledger.</p>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className={button} disabled={!!busy} onClick={() => void run("disconnect", async () => {
                    await api(path, { method: "DELETE" }); setConfirm(null);
                    connectionHeading.current?.focus();
                    return "Disconnected. Existing transactions were retained.";
                  }, "Could not disconnect the Sandbox institution.")}>Confirm disconnect</button>
                  <button ref={cancelDisconnect} type="button" className={button} disabled={!!busy}
                    onClick={() => { setConfirm(null); disconnectTrigger.current?.focus(); }}>Cancel</button>
                </div>
              </div>}
            </li>;
          })}</ul>}
      </Card>
    </div>
  );
}
