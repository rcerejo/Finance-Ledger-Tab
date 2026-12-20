"use client";

import useSWR from "swr";

export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) { super(message); }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  if (!/^\/(auth|api)\//.test(path) || path.includes("\\")) throw new Error("Invalid API path");
  const headers = new Headers(options.headers);
  const method = (options.method ?? "GET").toUpperCase();
  if (options.body && !headers.has("Content-Type") && typeof options.body === "string") headers.set("Content-Type", "application/json");
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    const cookie = document.cookie.split("; ").find((value) => value.startsWith("finance_csrf="));
    if (cookie) headers.set("X-CSRF-Token", decodeURIComponent(cookie.slice("finance_csrf=".length)));
  }
  const response = await fetch(path, {...options, headers, credentials: "same-origin", cache: "no-store"});
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload?.detail;
    const code = typeof detail?.code === "string" && /^[A-Z0-9_]+$/.test(detail.code) ? detail.code : undefined;
    const message = typeof detail === "string" ? detail : (code?.replaceAll("_", " ").toLowerCase() ?? `Request failed (${response.status}).`);
    throw new ApiError(response.status, message, code);
  }
  return payload as T;
}

export function useData<T>(path: string | null) {
  return useSWR<T, Error>(path, api<T>, { shouldRetryOnError: false, revalidateOnFocus: false });
}

export function money(value: number | string | null | undefined, currency?: string | null): string {
  if (value == null || !Number.isFinite(Number(value))) return "Unavailable";
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return `${Number(value).toLocaleString("en-US", {maximumFractionDigits: 4})} (currency unknown)`;
  return new Intl.NumberFormat("en-US", { style: "currency", currency, currencyDisplay: currency === "USD" ? "symbol" : "code", maximumFractionDigits: 4 }).format(Number(value));
}
