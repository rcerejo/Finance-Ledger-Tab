"use client";

import { useState, type FormEvent, type ReactNode } from "react";
import { SWRConfig } from "swr";
import { usePathname } from "next/navigation";
import Link from "next/link";
import { ArrowLeftRight, ChevronDown, CircleUserRound, LayoutDashboard, LogOut, NotebookTabs, Settings, ShieldCheck, Sparkles, Target, WalletCards } from "lucide-react";
import { ApiError, api, useData } from "../lib/api";
import { ErrorState, Loading } from "./ui";

const destinations = [
  { path: "/", label: "Overview", icon: LayoutDashboard },
  { path: "/transactions", label: "Transactions", icon: ArrowLeftRight },
  { path: "/analyst", label: "Analyst", icon: Sparkles },
  { path: "/planning", label: "Planning", icon: Target },
  { path: "/accounts", label: "Accounts", icon: WalletCards },
  { path: "/settings", label: "Settings", icon: Settings },
];

function Brand() {
  return <Link href="/" className="brand"><span className="brand-icon"><NotebookTabs size={19} aria-hidden /></span><span>Finance Ledger Lab</span></Link>;
}

function SignIn({ onAuthenticated }: { onAuthenticated: () => unknown }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true); setError("");
    try {
      await api(`/auth/${mode}`, { method: "POST", body: JSON.stringify({ email: form.get("email"), password: form.get("password") }) });
      await onAuthenticated();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Sign-in failed. Please retry.");
    } finally { setBusy(false); }
  }
  return <main className="min-h-dvh grid place-items-center p-5">
    <section className="w-full max-w-[420px]">
      <div className="mb-5"><Brand /></div>
      <div className="panel !p-6 sm:!p-8">
        <div className="grid grid-cols-2 rounded-md bg-muted p-1 gap-1" aria-label="Account mode">
          {(["login","register"] as const).map((item) => <button key={item} className={`rounded px-2 py-2 text-sm font-semibold ${item === mode ? "bg-white text-primary shadow-sm" : "text-muted-foreground"}`}
            aria-pressed={item === mode} onClick={() => { setMode(item); setError(""); }}>{item === "login" ? "Sign in" : "Create account"}</button>)}
        </div>
        <h1 className="mt-5 mb-5 text-2xl font-semibold">{mode === "login" ? "Sign in to your ledger" : "Create your ledger"}</h1>
        <form className="grid gap-4" onSubmit={submit} key={mode}>
          <label className="field">Email<input name="email" type="email" autoComplete="email" required maxLength={254} /></label>
          <div>
            <label className="field">Password<input name="password" type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} required minLength={mode === "register" ? 12 : undefined} maxLength={1024}
              aria-describedby={mode === "register" ? "password-requirement" : undefined} /></label>
            {mode === "register" && <p id="password-requirement" className="mt-1 text-xs text-muted-foreground">At least 12 characters</p>}
          </div>
          {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
          <button className="button primary w-full" type="submit" disabled={busy}>{busy ? "Please wait" : mode === "login" ? "Sign in" : "Create account"}</button>
        </form>
      </div>
      <div className="mt-4 flex items-center gap-2 text-xs text-muted-foreground"><ShieldCheck size={15} aria-hidden /> Local workspace</div>
    </section>
  </main>;
}

function Navigation({ mobile = false }: { mobile?: boolean }) {
  const path = usePathname();
  return <nav className={mobile ? "mobile-nav" : "mt-8 grid gap-1"} aria-label={mobile ? "Mobile navigation" : "Primary navigation"}>
    {destinations.map(({ path: href, label, icon: Icon }) => <Link className="nav-link" key={href} href={href} aria-current={path === href ? "page" : undefined}>
      <Icon size={18} aria-hidden /><span>{label}</span>
    </Link>)}
  </nav>;
}

function AuthenticatedShell({ children, logout }: { children: ReactNode; logout: () => Promise<unknown> }) {
  const path = usePathname();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const accounts = useData<{ connections: { status: string }[] }>("/api/connections");
  const count = accounts.data?.connections.filter((item) => item.status === "connected").length;
  async function signOut() {
    setBusy(true); setError("");
    try { await logout(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Sign-out failed."); }
    finally { setBusy(false); }
  }
  return <div className="ledger-shell">
    <a className="sr-skip" href="#main-content">Skip to content</a>
    <aside className="ledger-sidebar">
      <div className="px-2"><Brand /></div>
      <Navigation />
      <div className="mt-auto border-t border-border px-2 pt-4 flex items-center gap-2 text-xs text-muted-foreground"><ShieldCheck size={16} aria-hidden /> Local workspace</div>
    </aside>
    <div className="min-w-0">
      <header className="ledger-topbar">
        <div className="desktop-crumb text-sm text-muted-foreground">Workspace <span aria-hidden className="px-2">/</span><span className="text-foreground font-semibold">{destinations.find((item) => item.path === path)?.label}</span></div>
        <div className="mobile-brand"><Brand /></div>
        <div className="flex items-center gap-3">
          <Link href="/accounts" className="hidden sm:flex items-center gap-2 text-xs text-muted-foreground">
            <span className={`w-2 h-2 rounded-full ${count ? "bg-primary" : "bg-slate-400"}`} />
            {count === undefined ? "Bank connections" : count ? `${count} connected` : "No linked banks"}
          </Link>
          <details className="relative">
            <summary className="button list-none [&::-webkit-details-marker]:hidden" title="Account menu" aria-label="Account menu"><CircleUserRound size={18} aria-hidden /><ChevronDown size={14} aria-hidden /></summary>
            <div className="absolute right-0 z-20 mt-2 w-44 rounded-md bg-white border border-border shadow-md p-2">
              <Link href="/settings" className="nav-link"><Settings size={16} aria-hidden /> Settings</Link>
              <button type="button" onClick={signOut} disabled={busy} className="nav-link w-full text-left"><LogOut size={16} aria-hidden /> {busy ? "Signing out" : "Sign out"}</button>
              {error && <p className="p-2 text-xs text-destructive" role="alert">{error}</p>}
            </div>
          </details>
        </div>
      </header>
      <main className="ledger-content" id="main-content">{children}</main>
    </div>
    <Navigation mobile />
  </div>;
}

export function Workspace({ children }: { children: ReactNode }) {
  const session = useData<{user_id: string}>("/auth/me");
  if (session.isLoading) return <Loading label="Opening workspace" />;
  if (!session.data) {
    if (session.error instanceof ApiError && session.error.status === 401) return <SignIn onAuthenticated={() => session.mutate()} />;
    return <ErrorState error={session.error} retry={() => void session.mutate()} />;
  }
  return <SWRConfig key={session.data.user_id} value={{provider: () => new Map()}}>
    <AuthenticatedShell logout={async () => { await api("/auth/logout", { method: "POST" }); await session.mutate(undefined, { revalidate: true }); }}>
      {children}
    </AuthenticatedShell>
  </SWRConfig>;
}
