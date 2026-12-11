// Shared building blocks of the design system. Styling lives in index.css (tokens and the
// .btn / .badge / .panel / .eyebrow classes); these components only arrange it.
import type { ReactNode } from "react";
import { stageLabel } from "../lib/deals";
import type { DealStatus } from "../lib/types";

/** The product mark: three ledger lines, the rows of figures the product extracts. */
export function BrandMark({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="6" fill="var(--accent)" />
      <rect x="7" y="9" width="18" height="2.6" rx="1.3" fill="var(--on-accent)" />
      <rect x="7" y="14.7" width="13" height="2.6" rx="1.3" fill="var(--on-accent)" opacity="0.85" />
      <rect x="7" y="20.4" width="8" height="2.6" rx="1.3" fill="var(--accent-text)" />
    </svg>
  );
}

/** A KPI tile: uppercase caption, large tabular figure, optional note. */
export function Stat({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="panel px-4 py-3">
      <div className="eyebrow">{label}</div>
      <div className="mt-1 mono text-xl text-[var(--text-primary)] tabular-nums">{value}</div>
      {note && <div className="mt-0.5 text-xs text-[var(--text-muted)]">{note}</div>}
    </div>
  );
}

/** A deal's stage. Won is the only "good" stage; closed and lost deals are quiet. */
export function StageBadge({ status }: { status: DealStatus }) {
  const tone =
    status === "closed_won"
      ? { bg: "var(--status-good-bg)", fg: "var(--status-good-fg)" }
      : status === "closed_lost"
        ? { bg: "var(--neutral-bg)", fg: "var(--text-muted)" }
        : { bg: "var(--info-bg)", fg: "var(--info-fg)" };
  return (
    <span className="badge" style={{ backgroundColor: tone.bg, color: tone.fg }}>
      {stageLabel(status)}
    </span>
  );
}

/** A small status dot with its label: colour is never the only signal. */
export function StatusDot({
  tone,
  children,
}: {
  tone: "good" | "warning" | "critical" | "neutral";
  children: ReactNode;
}) {
  const color = {
    good: "var(--status-good)",
    warning: "var(--status-warning)",
    critical: "var(--status-critical)",
    neutral: "var(--text-muted)",
  }[tone];
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ backgroundColor: color }} />
      {children}
    </span>
  );
}
