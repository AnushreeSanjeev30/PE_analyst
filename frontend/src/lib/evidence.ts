import type { Fact, FactStatus, SourceLocator } from "./types";

/** A normalized value (single currency units) as millions: "$1,050.0m". */
export function formatMillions(value: number | null, currency: string | null): string {
  if (value === null) return "—";
  const symbol = currency && currency.length === 1 ? currency : "";
  const code = currency && currency.length > 1 ? ` ${currency}` : "";
  const millions = value / 1e6;
  const digits = Math.abs(millions) >= 100 ? 1 : 2;
  return `${symbol}${millions.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })}m${code}`;
}

/** The value as the document wrote it, with its stated unit. */
export function asWritten(fact: Fact): string {
  const unit = fact.scale ? (fact.scale === "ones" ? "" : ` (${fact.scale})`) : " (unit not stated)";
  return `${fact.raw_text}${unit}`;
}

export function locatorText(locator: SourceLocator): string {
  if (locator.kind === "pdf_page") return `p.${locator.page}`;
  if (locator.kind === "sheet_range") return `${locator.sheet}!${locator.range}`;
  if (locator.kind === "slide") return `slide ${locator.slide}`;
  return `frame ${locator.frame}`;
}

export const STATUS_TONE: Record<FactStatus, { bg: string; fg: string; label: string }> = {
  pending: { bg: "var(--neutral-bg)", fg: "var(--text-secondary)", label: "Pending" },
  accepted: { bg: "var(--status-good-bg)", fg: "var(--status-good-fg)", label: "Accepted" },
  corrected: { bg: "var(--info-bg)", fg: "var(--info-fg)", label: "Corrected" },
  rejected: { bg: "var(--status-critical-bg)", fg: "var(--status-critical-fg)", label: "Rejected" },
};

export function classificationLabel(fact: Fact): string {
  if (fact.classification === "analyst_confirmed") return "Analyst-confirmed";
  if (fact.classification === "calculated") return `Calculated (${fact.formula ?? "formula"})`;
  return fact.method === "ocr" ? "Reported (OCR)" : "Reported";
}

export function basisText(fact: Fact): string {
  if (!fact.basis) return "basis not stated";
  return fact.basis_source === "document_type" ? `${fact.basis} (from document type)` : fact.basis;
}

/** Any locator the server sends as plain JSON (bridges, flags, questions). */
export function looseLocatorText(locator: Record<string, unknown> | null | undefined): string {
  if (!locator) return "";
  if (locator.kind === "pdf_page") return `p.${String(locator.page)}`;
  if (locator.kind === "sheet_range") return `${String(locator.sheet)}!${String(locator.range)}`;
  if (locator.kind === "slide") return `slide ${String(locator.slide)}`;
  if (locator.kind === "image_region") return `frame ${String(locator.frame)}`;
  return "";
}
