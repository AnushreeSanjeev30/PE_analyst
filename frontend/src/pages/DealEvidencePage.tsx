// A deal's extracted figures (the review gate) and the disagreements between its documents.
// Every figure shows its source; nothing is accepted, corrected or resolved without the
// analyst, and corrections and resolutions need a reason.
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { Layout } from "../components/Layout";
import { PdfPageLink } from "../components/PdfPageLink";
import {
  extractErrorMessage,
  getDealRoom,
  listDealFacts,
  listDiscrepancies,
  reconcileDeal,
  resolveDiscrepancy,
  reviewFact,
} from "../lib/api";
import {
  STATUS_TONE,
  asWritten,
  basisText,
  classificationLabel,
  formatMillions,
  locatorText,
} from "../lib/evidence";
import type {
  DealRoomDetail,
  Discrepancy,
  DiscrepancyResolution,
  Fact,
  FactStatus,
  ReconcileSummary,
} from "../lib/types";

type Tab = "figures" | "discrepancies";

function Source({ fact }: { fact: Fact }) {
  const where = locatorText(fact.locator);
  return (
    <span className="text-xs">
      <span className="text-[var(--text-secondary)]">{fact.document_name}</span>{" "}
      {fact.locator.kind === "pdf_page" ? (
        <PdfPageLink documentId={fact.document_id} page={fact.locator.page} title={fact.document_name} className="mono">
          {where}
        </PdfPageLink>
      ) : (
        <span className="mono text-[var(--text-muted)]">{where}</span>
      )}
    </span>
  );
}

function StatusBadge({ status }: { status: FactStatus }) {
  const tone = STATUS_TONE[status];
  return (
    <span className="badge" style={{ backgroundColor: tone.bg, color: tone.fg }}>
      {tone.label}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Figures: the review gate
// ---------------------------------------------------------------------------

function ReviewRow({ fact, onDone }: { fact: Fact; onDone: () => Promise<void> }) {
  const [mode, setMode] = useState<"correct" | "reject" | null>(null);
  const [value, setValue] = useState(String(fact.current_reported_value));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(action: "accept" | "correct" | "reject") {
    setBusy(true);
    setError(null);
    try {
      await reviewFact(fact.id, {
        action,
        corrected_value: action === "correct" ? Number(value.replace(/,/g, "")) : undefined,
        reason: action === "accept" ? undefined : reason,
      });
      setMode(null);
      setReason("");
      await onDone();
    } catch (err) {
      setError(extractErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const changed = fact.status === "corrected";
  return (
    <>
      <tr className="align-top hover:bg-[var(--surface-2)]">
        <td className="px-3 py-2 text-sm">
          <div className="mono text-[var(--text-primary)]">{fact.period_label ?? "—"}</div>
          <div className="text-xs text-[var(--text-muted)]">{basisText(fact)}</div>
        </td>
        <td className="px-3 py-2 text-right">
          <div className={`mono text-sm ${fact.status === "rejected" ? "text-[var(--text-muted)] line-through" : "text-[var(--text-primary)]"}`}>
            {formatMillions(fact.status === "rejected" ? fact.value : fact.current_value, fact.currency)}
          </div>
          <div className="mono text-[0.7rem] text-[var(--text-muted)]">
            {changed ? (
              <>
                was {fact.raw_text} → {fact.current_reported_value.toLocaleString()}
              </>
            ) : (
              asWritten(fact)
            )}
          </div>
        </td>
        <td className="px-3 py-2">
          <div className="text-xs text-[var(--text-secondary)]" title={fact.raw_label}>
            “{fact.raw_label}”
          </div>
          <Source fact={fact} />
        </td>
        <td className="px-3 py-2 text-xs text-[var(--text-secondary)]">
          {classificationLabel(fact)}
          <div className="mono text-[var(--text-muted)]">{Math.round(fact.confidence * 100)}% conf.</div>
        </td>
        <td className="px-3 py-2">
          <StatusBadge status={fact.status} />
          {fact.review_reason && (
            <div className="mt-1 max-w-48 text-xs text-[var(--text-muted)]" title={fact.review_reason}>
              {fact.review_reason}
            </div>
          )}
        </td>
        <td className="px-3 py-2 text-right whitespace-nowrap">
          <button type="button" disabled={busy || fact.status === "accepted"} onClick={() => submit("accept")} className="btn btn-ghost px-2 py-1 text-xs">
            Accept
          </button>
          <button type="button" disabled={busy} onClick={() => setMode(mode === "correct" ? null : "correct")} className="btn btn-ghost px-2 py-1 text-xs">
            Correct
          </button>
          <button type="button" disabled={busy || fact.status === "rejected"} onClick={() => setMode(mode === "reject" ? null : "reject")} className="btn btn-ghost px-2 py-1 text-xs">
            Reject
          </button>
        </td>
      </tr>
      {mode && (
        <tr className="bg-[var(--surface-2)]">
          <td colSpan={6} className="px-3 py-3">
            <div className="flex flex-wrap items-end gap-3">
              {mode === "correct" && (
                <label className="block">
                  <span className="eyebrow">Value as the document should read ({fact.scale ?? "as written"})</span>
                  <input value={value} onChange={(e) => setValue(e.target.value)} className="mono mt-1 block w-44 rounded border px-2 py-1.5 text-sm" />
                </label>
              )}
              <label className="block min-w-72 flex-1">
                <span className="eyebrow">Reason (required)</span>
                <input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder={mode === "correct" ? "e.g. OCR misread 18 as 13" : "e.g. superseded working, not a reported figure"}
                  className="mt-1 block w-full rounded border px-2 py-1.5 text-sm"
                />
              </label>
              <button type="button" disabled={busy || !reason.trim()} onClick={() => submit(mode)} className="btn btn-primary">
                {mode === "correct" ? "Save correction" : "Reject figure"}
              </button>
              <button type="button" onClick={() => setMode(null)} className="btn btn-ghost">
                Cancel
              </button>
            </div>
            <p className="mt-2 text-xs text-[var(--text-muted)]">
              The extracted value is kept; your decision is recorded beside it with your name and reason.
            </p>
            {error && <p className="mt-1 text-xs text-[var(--status-critical-fg)]">{error}</p>}
          </td>
        </tr>
      )}
    </>
  );
}

function FiguresTab({ facts, reload }: { facts: Fact[]; reload: () => Promise<void> }) {
  const [status, setStatus] = useState<FactStatus | "all">("pending");
  const [documentId, setDocumentId] = useState("");
  const [metric, setMetric] = useState("");

  const counts = useMemo(() => {
    const result: Record<string, number> = { all: facts.length };
    for (const fact of facts) result[fact.status] = (result[fact.status] ?? 0) + 1;
    return result;
  }, [facts]);
  const documents = useMemo(
    () => [...new Map(facts.map((f) => [f.document_id, f.document_name])).entries()],
    [facts],
  );
  const metrics = useMemo(
    () => [...new Map(facts.map((f) => [f.metric, f.metric_label])).entries()],
    [facts],
  );
  const shown = facts.filter(
    (fact) =>
      (status === "all" || fact.status === status) &&
      (!documentId || fact.document_id === documentId) &&
      (!metric || fact.metric === metric),
  );
  const grouped = useMemo(() => {
    const groups = new Map<string, Fact[]>();
    for (const fact of shown) {
      const key = fact.metric_label;
      groups.set(key, [...(groups.get(key) ?? []), fact]);
    }
    return [...groups.entries()];
  }, [shown]);

  if (facts.length === 0) {
    return (
      <p className="py-10 text-center text-sm text-[var(--text-muted)]">
        No figures yet. Upload financial statements, a CIM or a workbook to this deal.
      </p>
    );
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3">
        <div role="tablist" aria-label="Review status" className="flex gap-1">
          {(["pending", "accepted", "corrected", "rejected", "all"] as const).map((value) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={status === value}
              onClick={() => setStatus(value)}
              className={`rounded px-2.5 py-1 text-sm ${status === value ? "bg-[var(--accent-soft)] text-[var(--text-primary)]" : "text-[var(--text-secondary)] hover:bg-[var(--surface-2)]"}`}
            >
              {value === "all" ? "All" : STATUS_TONE[value].label}{" "}
              <span className="mono text-xs text-[var(--text-muted)]">{counts[value] ?? 0}</span>
            </button>
          ))}
        </div>
        <span className="flex-1" />
        <select aria-label="Document" value={documentId} onChange={(e) => setDocumentId(e.target.value)} className="h-8 rounded border px-2 text-sm">
          <option value="">All documents</option>
          {documents.map(([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
        <select aria-label="Metric" value={metric} onChange={(e) => setMetric(e.target.value)} className="h-8 rounded border px-2 text-sm">
          <option value="">All metrics</option>
          {metrics.map(([id, label]) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
      </div>

      {shown.length === 0 ? (
        <p className="py-10 text-center text-sm text-[var(--text-muted)]">Nothing in this view.</p>
      ) : (
        <div className="panel mt-4 overflow-x-auto">
          <table className="min-w-full">
            <thead className="bg-[var(--surface-2)]">
              <tr>
                {["Period", "Value", "Label and source", "How obtained", "Status", ""].map((heading, i) => (
                  <th key={heading || i} className={`px-3 py-2 text-[0.7rem] text-[var(--text-muted)] uppercase ${i === 1 ? "text-right" : "text-left"}`}>
                    {heading}
                  </th>
                ))}
              </tr>
            </thead>
            {grouped.map(([label, items]) => (
              <tbody key={label} className="divide-y divide-[var(--gridline)] border-t border-[var(--border-hairline)]">
                <tr>
                  <td colSpan={6} className="eyebrow bg-[var(--page-plane)] px-3 py-1.5">
                    {label}
                  </td>
                </tr>
                {items.map((fact) => (
                  <ReviewRow key={fact.id} fact={fact} onDone={reload} />
                ))}
              </tbody>
            ))}
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Discrepancies
// ---------------------------------------------------------------------------

const RESOLUTION_LABEL: Record<DiscrepancyResolution, string> = {
  a_correct: "First figure stands",
  b_correct: "Second figure stands",
  both_valid: "Both valid (different definitions or bases)",
  neither: "Neither: needs follow-up",
};

function Side({ label, fact, value }: { label: string; fact: Fact; value: number }) {
  return (
    <div className="min-w-0 flex-1 rounded border border-[var(--border-hairline)] p-3">
      <div className="eyebrow">{label}</div>
      <div className="mt-1 mono text-lg text-[var(--text-primary)]">{formatMillions(value, fact.currency)}</div>
      <div className="mono text-[0.7rem] text-[var(--text-muted)]">{asWritten(fact)}</div>
      <div className="mt-2">
        <Source fact={fact} />
      </div>
      <div className="mt-1 text-xs text-[var(--text-muted)]">
        {fact.document_type?.replace(/_/g, " ") ?? "unclassified"} · {basisText(fact)} · {classificationLabel(fact)}
      </div>
    </div>
  );
}

function DiscrepancyCard({ item, onDone }: { item: Discrepancy; onDone: () => Promise<void> }) {
  const [resolution, setResolution] = useState<DiscrepancyResolution>("a_correct");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await resolveDiscrepancy(item.id, resolution, note);
      await onDone();
    } catch (err) {
      setError(extractErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const pct = item.pct_difference === null ? null : `${item.pct_difference >= 0 ? "+" : ""}${(item.pct_difference * 100).toFixed(1)}%`;
  const statusTone =
    item.status === "open"
      ? { bg: "var(--status-warning-bg)", fg: "var(--status-warning-fg)" }
      : item.status === "resolved"
        ? { bg: "var(--status-good-bg)", fg: "var(--status-good-fg)" }
        : { bg: "var(--neutral-bg)", fg: "var(--text-muted)" };
  return (
    <section className="panel p-4">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="font-semibold text-[var(--text-primary)]">
          {item.metric_label} <span className="mono text-[var(--text-secondary)]">{item.period_label}</span>
        </h3>
        <span className="badge" style={{ backgroundColor: statusTone.bg, color: statusTone.fg }}>
          {item.status}
        </span>
        <span className="flex-1" />
        <span className="mono text-sm text-[var(--text-secondary)]">
          Δ {formatMillions(item.difference, item.a.currency)} {pct && <>({pct})</>}
        </span>
      </div>
      <div className="mt-3 flex flex-col gap-3 md:flex-row">
        <Side label="First figure" fact={item.a} value={item.value_a} />
        <Side label="Second figure" fact={item.b} value={item.value_b} />
      </div>
      <div className="mt-3">
        <div className="eyebrow">Possible explanations (not conclusions)</div>
        <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm text-[var(--text-secondary)]">
          {item.reasons.map((reason) => (
            <li key={reason.code}>{reason.text}</li>
          ))}
        </ul>
      </div>
      {item.status === "open" ? (
        <div className="mt-4 border-t border-[var(--border-hairline)] pt-3">
          <div className="eyebrow">Your resolution</div>
          <div className="mt-2 flex flex-wrap items-end gap-3">
            <select aria-label="Resolution" value={resolution} onChange={(e) => setResolution(e.target.value as DiscrepancyResolution)} className="h-9 rounded border px-2 text-sm">
              {(Object.keys(RESOLUTION_LABEL) as DiscrepancyResolution[]).map((value) => (
                <option key={value} value={value}>
                  {RESOLUTION_LABEL[value]}
                </option>
              ))}
            </select>
            <input
              aria-label="Resolution note"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Why (required), e.g. CIM includes a contract signed after year end"
              className="h-9 min-w-72 flex-1 rounded border px-2 text-sm"
            />
            <button type="button" disabled={busy || !note.trim()} onClick={submit} className="btn btn-primary">
              Resolve
            </button>
          </div>
          {error && <p className="mt-1 text-xs text-[var(--status-critical-fg)]">{error}</p>}
        </div>
      ) : (
        item.resolution && (
          <p className="mt-3 border-t border-[var(--border-hairline)] pt-3 text-sm text-[var(--text-secondary)]">
            <span className="text-[var(--text-primary)]">{RESOLUTION_LABEL[item.resolution]}.</span> {item.resolution_note}
            {item.resolved_at && (
              <span className="mono ml-2 text-xs text-[var(--text-muted)]">{new Date(item.resolved_at).toLocaleString()}</span>
            )}
          </p>
        )
      )}
    </section>
  );
}

function DiscrepanciesTab({
  items,
  summary,
  reload,
  rerun,
}: {
  items: Discrepancy[];
  summary: ReconcileSummary | null;
  reload: () => Promise<void>;
  rerun: () => Promise<void>;
}) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <p className="text-sm text-[var(--text-secondary)]">
          Figures for the same metric and period are compared across documents after units are applied. Nothing is
          chosen for you: each disagreement waits for your resolution.
        </p>
        <span className="flex-1" />
        <button type="button" onClick={rerun} className="btn btn-secondary">
          Compare again
        </button>
      </div>
      {summary && (
        <div className="panel p-4 text-sm text-[var(--text-secondary)]">
          <span className="mono">{summary.compared_groups}</span> metric-period groups compared.
          {Object.keys(summary.gaps).length > 0 && (
            <div className="mt-2">
              <span className="eyebrow">Missing years</span>
              <ul className="mt-1 list-disc pl-5">
                {Object.entries(summary.gaps).map(([metric, years]) => (
                  <li key={metric}>
                    {metric.replace(/_/g, " ")}: {years.join(", ")}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {summary.not_comparable.length > 0 && (
            <div className="mt-2">
              <span className="eyebrow">Not compared</span>
              <ul className="mt-1 list-disc pl-5">
                {summary.not_comparable.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      {items.length === 0 ? (
        <p className="py-10 text-center text-sm text-[var(--text-muted)]">
          No disagreements between this deal's documents.
        </p>
      ) : (
        items.map((item) => <DiscrepancyCard key={item.id} item={item} onDone={reload} />)
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export function DealEvidencePage() {
  const { dealId } = useParams<{ dealId: string }>();
  const [params, setParams] = useSearchParams();
  const tab: Tab = params.get("tab") === "discrepancies" ? "discrepancies" : "figures";
  const [deal, setDeal] = useState<DealRoomDetail | null>(null);
  const [facts, setFacts] = useState<Fact[] | null>(null);
  const [discrepancies, setDiscrepancies] = useState<Discrepancy[]>([]);
  const [summary, setSummary] = useState<ReconcileSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    if (!dealId) return;
    try {
      const [room, allFacts, found] = await Promise.all([
        getDealRoom(dealId),
        listDealFacts(dealId),
        listDiscrepancies(dealId),
      ]);
      setDeal(room);
      setFacts(allFacts);
      setDiscrepancies(found);
      setError(null);
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }, [dealId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load on mount / deal change
    reload();
  }, [reload]);

  async function rerun() {
    if (!dealId) return;
    try {
      setSummary(await reconcileDeal(dealId));
      await reload();
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }

  const open = discrepancies.filter((d) => d.status === "open").length;
  const pending = (facts ?? []).filter((f) => f.status === "pending").length;

  return (
    <Layout>
      <div className="max-w-7xl space-y-5 pb-16">
        <div>
          <Link to={`/deals/${dealId}`} className="link text-sm">
            &larr; {deal?.name ?? "Deal"}
          </Link>
          <h1 className="page-title mt-3">Figures and discrepancies</h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Every figure read from this deal's documents, with its source. Review them before relying on them.
          </p>
        </div>
        {error && <p className="text-sm text-[var(--status-critical-fg)]">{error}</p>}
        <div role="tablist" aria-label="View" className="flex gap-1 border-b border-[var(--border-hairline)]">
          {(
            [
              ["figures", "Figures to review", pending],
              ["discrepancies", "Discrepancies", open],
            ] as const
          ).map(([value, label, count]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={tab === value}
              onClick={() => setParams(value === "figures" ? {} : { tab: value })}
              className={`-mb-px flex items-center gap-2 border-b-2 px-3 py-2 text-sm ${tab === value ? "border-[var(--accent-text)] text-[var(--text-primary)]" : "border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]"}`}
            >
              {label}
              <span className="mono text-xs text-[var(--text-muted)]">{count}</span>
            </button>
          ))}
        </div>
        {facts === null && !error ? (
          <p className="text-sm text-[var(--text-muted)]">Loading...</p>
        ) : tab === "figures" ? (
          <FiguresTab facts={facts ?? []} reload={reload} />
        ) : (
          <DiscrepanciesTab items={discrepancies} summary={summary} reload={reload} rerun={rerun} />
        )}
      </div>
    </Layout>
  );
}
