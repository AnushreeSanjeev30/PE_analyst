// Small pieces shared by the deal workspace tabs.
import type { ReactNode } from "react";
import { PdfPageLink } from "../PdfPageLink";
import { SEVERITY_TONE } from "../../lib/diligence";
import type { Locator } from "../../lib/diligence";
import { looseLocatorText } from "../../lib/evidence";

/** "Document name p.12": the page opens the PDF at that page when it is a PDF page. */
export function SourceLink({
  documentId,
  documentName,
  locator,
}: {
  documentId?: string;
  documentName?: string;
  locator?: Locator | null;
}) {
  const where = looseLocatorText(locator);
  const page = locator?.kind === "pdf_page" ? Number(locator.page) : null;
  return (
    <span className="text-xs">
      <span className="text-[var(--text-secondary)]">{documentName ?? "Document"}</span>{" "}
      {page && documentId ? (
        <PdfPageLink documentId={documentId} page={page} title={documentName ?? "Document"} className="mono">
          {where}
        </PdfPageLink>
      ) : (
        where && <span className="mono text-[var(--text-muted)]">{where}</span>
      )}
    </span>
  );
}

export function SeverityPill({ severity }: { severity: string }) {
  const tone = SEVERITY_TONE[severity] ?? SEVERITY_TONE.low;
  return (
    <span className="badge" style={{ backgroundColor: tone.bg, color: tone.fg }}>
      {tone.label}
    </span>
  );
}

export function Tone({ tone, children }: { tone: "good" | "warning" | "critical" | "info" | "neutral"; children: ReactNode }) {
  const style = {
    good: { bg: "var(--status-good-bg)", fg: "var(--status-good-fg)" },
    warning: { bg: "var(--status-warning-bg)", fg: "var(--status-warning-fg)" },
    critical: { bg: "var(--status-critical-bg)", fg: "var(--status-critical-fg)" },
    info: { bg: "var(--info-bg)", fg: "var(--info-fg)" },
    neutral: { bg: "var(--neutral-bg)", fg: "var(--text-secondary)" },
  }[tone];
  return (
    <span className="badge" style={{ backgroundColor: style.bg, color: style.fg }}>
      {children}
    </span>
  );
}

export function Card({
  title,
  action,
  children,
  className = "",
}: {
  title: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`panel p-5 ${className}`}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="eyebrow">{title}</h2>
        {action}
      </div>
      <div className="mt-3">{children}</div>
    </section>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-10 text-center text-sm text-[var(--text-muted)]">{children}</p>;
}

/** A thin progress bar with its numbers beside it. */
export function Progress({ done, total, label }: { done: number; total: number; label?: string }) {
  const ratio = total ? done / total : 0;
  return (
    <div className="flex items-center gap-3">
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--surface-2)]">
        <div
          className="h-full rounded-full"
          style={{
            width: `${Math.round(ratio * 100)}%`,
            backgroundColor: total && done >= total ? "var(--status-good)" : "var(--accent-text)",
          }}
        />
      </div>
      <span className="mono w-14 text-right text-xs text-[var(--text-muted)]">
        {label ?? (total ? `${done}/${total}` : "—")}
      </span>
    </div>
  );
}
