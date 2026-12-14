// Red flags: fixed rules over the deal's figures and documents. Each flag states its rule
// and evidence; the analyst confirms it or dismisses it with a reason.
import { useCallback, useEffect, useState } from "react";
import { extractErrorMessage } from "../../lib/api";
import { listRedFlags, reviewRedFlag } from "../../lib/diligence";
import type { RedFlag } from "../../lib/diligence";
import { Empty, SeverityPill, SourceLink, Tone} from "./shared";
import { when } from "../../lib/diligence";

const STATUS_FILTERS = [
  ["live", "To review"],
  ["confirmed", "Confirmed"],
  ["dismissed", "Dismissed"],
  ["all", "All"],
] as const;
type Filter = (typeof STATUS_FILTERS)[number][0];

function FlagCard({ flag, review }: { flag: RedFlag; review: (status: RedFlag["status"], note?: string) => Promise<string | null> }) {
  const [dismissing, setDismissing] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(status: RedFlag["status"]) {
    setBusy(true);
    const failure = await review(status, status === "dismissed" ? note : undefined);
    setBusy(false);
    setError(failure);
    if (!failure) setDismissing(false);
  }

  return (
    <section className={`panel p-4 ${flag.status === "dismissed" ? "opacity-70" : ""}`}>
      <div className="flex flex-wrap items-start gap-3">
        <SeverityPill severity={flag.severity} />
        <div className="min-w-0 flex-1">
          <h3 className="font-semibold text-[var(--text-primary)]">{flag.title}</h3>
          <p className="mt-0.5 text-sm text-[var(--text-secondary)]">{flag.detail}</p>
        </div>
        {flag.status === "confirmed" && <Tone tone="critical">Confirmed</Tone>}
        {flag.status === "dismissed" && <Tone tone="neutral">Dismissed</Tone>}
      </div>
      <div className="mt-3 grid gap-3 text-xs md:grid-cols-2">
        <div>
          <div className="eyebrow">Rule</div>
          <p className="mt-0.5 text-[var(--text-secondary)]">{flag.rule}</p>
        </div>
        <div>
          <div className="eyebrow">Evidence</div>
          {flag.evidence.length === 0 ? (
            <p className="mt-0.5 text-[var(--text-muted)]">Computed from reviewed figures.</p>
          ) : (
            <ul className="mt-0.5 space-y-1">
              {flag.evidence.slice(0, 4).map((item, i) => (
                <li key={i}>
                  <span className="text-[var(--text-secondary)]">“{item.excerpt}”</span>{" "}
                  <SourceLink documentId={item.document_id} documentName={item.document_name} locator={item.locator} />
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
      {flag.review_note && (
        <p className="mt-3 text-xs text-[var(--text-secondary)]">
          <span className="eyebrow mr-2">Note</span>
          {flag.review_note}
          <span className="mono ml-2 text-[var(--text-muted)]">{when(flag.reviewed_at)}</span>
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--border-hairline)] pt-3">
        {flag.status !== "confirmed" && (
          <button type="button" disabled={busy} onClick={() => submit("confirmed")} className="btn btn-secondary px-3 py-1 text-xs">
            Confirm
          </button>
        )}
        {flag.status !== "dismissed" && (
          <button type="button" disabled={busy} onClick={() => setDismissing(!dismissing)} className="btn btn-ghost px-3 py-1 text-xs">
            Dismiss
          </button>
        )}
        {flag.status !== "open" && (
          <button type="button" disabled={busy} onClick={() => submit("open")} className="btn btn-ghost px-3 py-1 text-xs">
            Reopen
          </button>
        )}
        {dismissing && (
          <>
            <input
              aria-label="Why dismiss"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Why (required), e.g. explained by the 2023 acquisition"
              className="h-8 min-w-72 flex-1 rounded border px-2 text-sm"
            />
            <button type="button" disabled={busy || !note.trim()} onClick={() => submit("dismissed")} className="btn btn-primary px-3 py-1 text-xs">
              Dismiss flag
            </button>
          </>
        )}
      </div>
      {error && <p className="mt-1 text-xs text-[var(--status-critical-fg)]">{error}</p>}
    </section>
  );
}

export function FlagsPanel({ dealId, onChange }: { dealId: string; onChange?: () => void }) {
  const [flags, setFlags] = useState<RedFlag[] | null>(null);
  const [filter, setFilter] = useState<Filter>("live");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setFlags(await listRedFlags(dealId));
      setError(null);
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }, [dealId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load on mount / deal change
    load();
  }, [load]);

  if (error) return <p className="text-sm text-[var(--status-critical-fg)]">{error}</p>;
  if (!flags) return <p className="text-sm text-[var(--text-muted)]">Loading...</p>;

  const counts: Record<Filter, number> = {
    live: flags.filter((f) => f.status === "open").length,
    confirmed: flags.filter((f) => f.status === "confirmed").length,
    dismissed: flags.filter((f) => f.status === "dismissed").length,
    all: flags.length,
  };
  const shown = flags.filter((f) => filter === "all" || (filter === "live" ? f.status === "open" : f.status === filter));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <div role="tablist" aria-label="Flag status" className="inline-flex rounded border border-[var(--border-hairline)] p-0.5">
          {STATUS_FILTERS.map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={filter === value}
              onClick={() => setFilter(value)}
              className={`flex items-center gap-2 rounded px-3 py-1 text-sm ${filter === value ? "bg-[var(--accent-soft)] text-[var(--text-primary)]" : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"}`}
            >
              {label}
              <span className="mono text-xs text-[var(--text-muted)]">{counts[value]}</span>
            </button>
          ))}
        </div>
        <p className="text-xs text-[var(--text-muted)]">Raised by fixed rules with stated thresholds, never by judgement. You decide what stands.</p>
      </div>
      {shown.length === 0 ? (
        <Empty>{flags.length === 0 ? "No rule fires on this deal's documents." : "Nothing in this view."}</Empty>
      ) : (
        shown.map((flag) => (
          <FlagCard
            key={flag.signature}
            flag={flag}
            review={async (status, note) => {
              try {
                const updated = await reviewRedFlag(dealId, flag.signature, status, note);
                setFlags((current) => (current ?? []).map((f) => (f.signature === updated.signature ? updated : f)));
                onChange?.();
                return null;
              } catch (err) {
                return extractErrorMessage(err);
              }
            }}
          />
        ))
      )}
    </div>
  );
}
