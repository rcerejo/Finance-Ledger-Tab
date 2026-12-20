import type { ComponentPropsWithoutRef, ReactNode } from "react";
import { CircleAlert, Inbox, LoaderCircle } from "lucide-react";

export function Card({ children, className = "", ...props }: ComponentPropsWithoutRef<"section">) {
  return <section className={`panel ${className}`} {...props}>{children}</section>;
}
export function Empty({ title = "Nothing to show yet", children, description }: { title?: string; children?: ReactNode; description?: ReactNode }) {
  return <div className="state"><Inbox size={22} aria-hidden /><strong>{title}</strong>{(description || children) && <div>{description || children}</div>}</div>;
}
export function Loading({ label = "Loading" }: { label?: string }) {
  return <div className="state" role="status"><LoaderCircle size={22} className="animate-spin" aria-hidden />{label}</div>;
}
export function ErrorState({ error, message, retry, onRetry }: { error?: unknown; message?: string; retry?: () => void; onRetry?: () => void }) {
  const action = retry ?? onRetry;
  return <div className="state" role="alert"><CircleAlert size={22} aria-hidden /><strong>Couldn't load this view</strong><p>{message ?? (error instanceof Error ? error.message : "Try again in a moment.")}</p>{action && <button className="button" onClick={action}>Retry</button>}</div>;
}
