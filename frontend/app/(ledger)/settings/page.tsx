"use client";

import { Check, Database, LockKeyhole, ShieldCheck } from "lucide-react";
import { Card } from "../../../components/ui";
import { useData } from "../../../lib/api";

export default function Settings() {
  const model = useData<{enabled: boolean; ready: boolean; status: string}>("/api/analyst/model-health");
  return <div className="grid gap-5 max-w-3xl">
    <h1 className="text-2xl font-semibold">Settings</h1>
    <Card>
      <h2 className="font-semibold flex items-center gap-2"><ShieldCheck size={17} aria-hidden /> Privacy and data</h2>
      <dl className="mt-3 divide-y divide-border text-sm">
        <div className="flex items-center justify-between gap-3 py-3"><dt className="flex gap-2 items-center"><Database size={15} aria-hidden /> Ledger storage</dt><dd>Local backend</dd></div>
        <div className="flex items-center justify-between gap-3 py-3"><dt className="flex gap-2 items-center"><LockKeyhole size={15} aria-hidden /> Bank connectivity</dt><dd>Plaid Sandbox only</dd></div>
        <div className="flex items-center justify-between gap-3 py-3"><dt>External AI fallback</dt><dd className="flex gap-1 items-center"><Check size={15} aria-hidden /> None</dd></div>
      </dl>
    </Card>
    <Card>
      <h2 className="font-semibold">Analyst runtime</h2>
      <p role="status" className="mt-2 text-sm text-muted-foreground">
        {model.isLoading ? "Checking status" : model.error ? "Status unavailable" : model.data?.ready ? "Local model ready" : model.data?.enabled ? "Local model unavailable; deterministic analysis active" : "Deterministic analysis active"}
      </p>
    </Card>
  </div>;
}
