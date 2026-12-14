// Management EBITDA bridge and the analyst's diligence view of it. Management's figures are
// shown as written with their sources; nothing counts towards diligence EBITDA until the
// analyst accepts, adjusts or adds it, and every change needs a note.
import { useCallback, useEffect, useState } from "react";
import { extractErrorMessage } from "../../lib/api";
import { decideAdjustment, getBridge, pct } from "../../lib/diligence";
import type { BridgeItem, DealBridge, DecisionRequest, PeriodBridge } from "../../lib/diligence";
import { formatMillions } from "../../lib/evidence";
import { Card, Empty, SourceLink, Tone} from "./shared";
import { when } from "../../lib/diligence";

const STATE_TONE = {
  pending: "neutral",
  accepted: "good",
  adjusted: "info",
  rejected: "critical",
  added: "info",
} as const;

const STATE_LABEL = { pending: "Pending", accepted: "Accepted", adjusted: "Adjusted", rejected: "Rejected", added: "Analyst" };

function toUnits(millions: string): number {
  return Number(millions.replace(/,/g, "")) * 1e6;
}

function Figure({ label, value, currency, note, strong }: { label: string; value: number | null; currency: string | null; note?: string; strong?: boolean }) {
  return (
    <div className="min-w-0 flex-1 px-4 py-3">
      <div className="eyebrow">{label}</div>
      <div className={`mt-1 mono tabular-nums ${strong ? "text-2xl text-[var(--text-primary)]" : "text-xl text-[var(--text-primary)]"}`}>
        {formatMillions(value, currency)}
      </div>
      {note && <div className="mt-0.5 text-xs text-[var(--text-muted)]">{note}</div>}
    </div>
  );
}

function ItemRow({
  item,
  period,
  categories,
  decide,
}: {
  item: BridgeItem;
  period: PeriodBridge;
  categories: Record<string, string>;
  decide: (request: DecisionRequest) => Promise<string | null>;
}) {
  const [mode, setMode] = useState<"adjust" | "reject" | "recategorize" | null>(null);
  const [open, setOpen] = useState(false);
  const [amount, setAmount] = useState(item.management_amount !== null ? String(item.management_amount / 1e6) : "");
  const [note, setNote] = useState("");
  const [category, setCategory] = useState(item.category);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const currency = period.currency;

  async function submit(action: DecisionRequest["action"]) {
    setBusy(true);
    const failure = await decide({
      period_label: period.period_label,
      action,
      item_key: item.key,
      amount: action === "adjust" ? toUnits(amount) : undefined,
      note: note.trim() || undefined,
      category: action === "recategorize" ? category : undefined,
    });
    setBusy(false);
    setError(failure);
    if (!failure) {
      setMode(null);
      setNote("");
    }
  }

  return (
    <>
      <tr className="align-top hover:bg-[var(--surface-2)]">
        <td className="px-3 py-2.5">
          <button type="button" onClick={() => setOpen(!open)} className="text-left text-sm text-[var(--text-primary)] hover:underline">
            {item.label}
          </button>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-[var(--text-muted)]">{item.category_label}</span>
            {item.scrutiny === "high" && <Tone tone="warning">High scrutiny</Tone>}
            {!item.consistent && <Tone tone="warning">Differs between documents</Tone>}
            {item.missing_from.length > 0 && <Tone tone="warning">Not in {item.missing_from.join(", ")}</Tone>}
            {item.mentions.some((m) => m.amount_match) && <Tone tone="good">Supported elsewhere</Tone>}
          </div>
        </td>
        <td className="px-3 py-2.5 text-right mono text-sm text-[var(--text-secondary)]">
          {item.origin === "analyst" ? "—" : formatMillions(item.management_amount, currency)}
        </td>
        <td className="px-3 py-2.5 text-right mono text-sm text-[var(--text-primary)]">
          {item.state === "pending" ? <span className="text-[var(--text-muted)]">—</span> : formatMillions(item.diligence_amount, currency)}
        </td>
        <td className="px-3 py-2.5">
          <Tone tone={STATE_TONE[item.state]}>{STATE_LABEL[item.state]}</Tone>
          {item.note && <div className="mt-1 max-w-56 text-xs text-[var(--text-muted)]" title={item.note}>{item.note}</div>}
        </td>
        <td className="px-3 py-2.5 text-right whitespace-nowrap">
          {item.origin === "management" && (
            <>
              <button type="button" disabled={busy || item.state === "accepted"} onClick={() => submit("accept")} className="btn btn-ghost px-2 py-1 text-xs">
                Accept
              </button>
              <button type="button" disabled={busy} onClick={() => setMode(mode === "adjust" ? null : "adjust")} className="btn btn-ghost px-2 py-1 text-xs">
                Adjust
              </button>
              <button type="button" disabled={busy || item.state === "rejected"} onClick={() => setMode(mode === "reject" ? null : "reject")} className="btn btn-ghost px-2 py-1 text-xs">
                Reject
              </button>
            </>
          )}
          <button type="button" disabled={busy} onClick={() => setMode(mode === "recategorize" ? null : "recategorize")} className="btn btn-ghost px-2 py-1 text-xs">
            Category
          </button>
        </td>
      </tr>
      {mode && (
        <tr className="bg-[var(--surface-2)]">
          <td colSpan={5} className="px-3 py-3">
            <div className="flex flex-wrap items-end gap-3">
              {mode === "adjust" && (
                <label className="block">
                  <span className="eyebrow">Diligence amount (millions)</span>
                  <input value={amount} onChange={(e) => setAmount(e.target.value)} className="mono mt-1 block w-36 rounded border px-2 py-1.5 text-sm" />
                </label>
              )}
              {mode === "recategorize" ? (
                <label className="block">
                  <span className="eyebrow">Category</span>
                  <select value={category} onChange={(e) => setCategory(e.target.value)} className="mt-1 block h-9 rounded border px-2 text-sm">
                    {Object.entries(categories).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
              ) : (
                <label className="block min-w-72 flex-1">
                  <span className="eyebrow">Note (required)</span>
                  <input
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder={mode === "adjust" ? "e.g. only the one-off portion is supported by invoices" : "e.g. recurring cost, not an add-back"}
                    className="mt-1 block w-full rounded border px-2 py-1.5 text-sm"
                  />
                </label>
              )}
              <button
                type="button"
                disabled={busy || (mode !== "recategorize" && !note.trim()) || (mode === "adjust" && !amount.trim())}
                onClick={() => submit(mode)}
                className="btn btn-primary"
              >
                {mode === "adjust" ? "Save amount" : mode === "reject" ? "Reject adjustment" : "Save category"}
              </button>
              <button type="button" onClick={() => setMode(null)} className="btn btn-ghost">
                Cancel
              </button>
            </div>
            {error && <p className="mt-1 text-xs text-[var(--status-critical-fg)]">{error}</p>}
          </td>
        </tr>
      )}
      {open && (
        <tr className="bg-[var(--page-plane)]">
          <td colSpan={5} className="px-3 py-3 text-sm">
            <div className="grid gap-4 md:grid-cols-3">
              <div>
                <div className="eyebrow">As management wrote it</div>
                <ul className="mt-1 space-y-1">
                  {item.sources.length === 0 && <li className="text-xs text-[var(--text-muted)]">Added by the analyst.</li>}
                  {item.sources.map((source) => (
                    <li key={source.adjustment_id}>
                      <span className="mono text-xs text-[var(--text-primary)]">{source.raw_text}</span>{" "}
                      <span className="text-xs text-[var(--text-muted)]">“{source.label}”</span>
                      <div>
                        <SourceLink documentId={source.document_id} documentName={source.document_name} locator={source.locator} />
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <div className="eyebrow">Possible support elsewhere</div>
                {item.mentions.length === 0 ? (
                  <p className="mt-1 text-xs text-[var(--text-muted)]">Nothing found in the other documents.</p>
                ) : (
                  <ul className="mt-1 space-y-1.5">
                    {item.mentions.map((mention, i) => (
                      <li key={i} className="text-xs">
                        <span className="text-[var(--text-secondary)]">“{mention.excerpt}”</span>
                        {mention.amount_match && <span className="ml-1 text-[var(--status-good-fg)]">amount matches</span>}
                        <div>
                          <SourceLink documentId={mention.document_id} documentName={mention.document_name} locator={mention.locator} />
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div>
                <div className="eyebrow">Decisions</div>
                {item.history.length === 0 ? (
                  <p className="mt-1 text-xs text-[var(--text-muted)]">None yet.</p>
                ) : (
                  <ol className="mt-1 space-y-1 text-xs text-[var(--text-secondary)]">
                    {item.history.map((record) => (
                      <li key={record.id}>
                        <span className="text-[var(--text-primary)]">{record.action}</span>
                        {record.amount !== null && <span className="mono"> {formatMillions(record.amount, period.currency)}</span>}
                        {record.category && <span> → {categories[record.category] ?? record.category}</span>}
                        {record.note && <span> · {record.note}</span>}
                        <span className="mono ml-1 text-[var(--text-muted)]">{when(record.created_at)}</span>
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

function AddAdjustment({ period, decide }: { period: PeriodBridge; decide: (request: DecisionRequest) => Promise<string | null> }) {
  const [label, setLabel] = useState("");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    const failure = await decide({ period_label: period.period_label, action: "add", label, amount: toUnits(amount), note });
    setBusy(false);
    setError(failure);
    if (!failure) {
      setLabel("");
      setAmount("");
      setNote("");
    }
  }

  return (
    <div className="flex flex-wrap items-end gap-3">
      <label className="block min-w-48 flex-1">
        <span className="eyebrow">Your adjustment</span>
        <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Normalise rent to market" className="mt-1 block w-full rounded border px-2 py-1.5 text-sm" />
      </label>
      <label className="block">
        <span className="eyebrow">Amount (m, negative reduces)</span>
        <input value={amount} onChange={(e) => setAmount(e.target.value)} className="mono mt-1 block w-36 rounded border px-2 py-1.5 text-sm" />
      </label>
      <label className="block min-w-64 flex-1">
        <span className="eyebrow">Note (required)</span>
        <input value={note} onChange={(e) => setNote(e.target.value)} className="mt-1 block w-full rounded border px-2 py-1.5 text-sm" />
      </label>
      <button type="button" disabled={busy || !label.trim() || !amount.trim() || !note.trim()} onClick={submit} className="btn btn-secondary">
        Add
      </button>
      {error && <p className="w-full text-xs text-[var(--status-critical-fg)]">{error}</p>}
    </div>
  );
}

export function BridgePanel({ dealId, onChange }: { dealId: string; onChange?: () => void }) {
  const [bridge, setBridge] = useState<DealBridge | null>(null);
  const [periodLabel, setPeriodLabel] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setBridge(await getBridge(dealId));
      setError(null);
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }, [dealId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load on mount / deal change
    load();
  }, [load]);

  const decide = useCallback(
    async (request: DecisionRequest): Promise<string | null> => {
      try {
        setBridge(await decideAdjustment(dealId, request));
        onChange?.();
        return null;
      } catch (err) {
        return extractErrorMessage(err);
      }
    },
    [dealId, onChange],
  );

  if (error) return <p className="text-sm text-[var(--status-critical-fg)]">{error}</p>;
  if (!bridge) return <p className="text-sm text-[var(--text-muted)]">Loading...</p>;
  if (bridge.periods.length === 0) {
    return (
      <Empty>
        No EBITDA bridge found yet. Upload a CIM or management adjustment schedule with an EBITDA to adjusted EBITDA
        reconciliation.
      </Empty>
    );
  }

  const periods = bridge.periods;
  const period = periods.find((p) => p.period_label === periodLabel) ?? periods[periods.length - 1];
  const currency = period.currency;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <div role="tablist" aria-label="Period" className="inline-flex rounded border border-[var(--border-hairline)] p-0.5">
          {periods.map((p) => (
            <button
              key={p.period_label}
              type="button"
              role="tab"
              aria-selected={p.period_label === period.period_label}
              onClick={() => setPeriodLabel(p.period_label)}
              className={`mono rounded px-3 py-1 text-sm ${p.period_label === period.period_label ? "bg-[var(--accent-soft)] text-[var(--text-primary)]" : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"}`}
            >
              {p.period_label}
            </button>
          ))}
        </div>
        <p className="text-xs text-[var(--text-muted)]">
          {period.pending_count > 0
            ? `${period.pending_count} adjustments (${formatMillions(period.pending_total, currency)}) still need your decision and are not counted yet.`
            : "Every adjustment in this period has a decision."}
        </p>
      </div>

      <div className="panel flex flex-col divide-y divide-[var(--gridline)] md:flex-row md:divide-x md:divide-y-0">
        <Figure
          label="Reported EBITDA"
          value={period.base?.value ?? null}
          currency={currency}
          note={period.base ? `${period.base.reason}${period.base_margin !== null ? ` · ${pct(period.base_margin)} margin` : ""}` : "Not found in the documents"}
        />
        <Figure
          label="Management adjusted"
          value={period.management_adjusted}
          currency={currency}
          note={
            period.management_adjustments_total !== null
              ? `${formatMillions(period.management_adjustments_total, currency)} of adjustments${period.adjustments_pct_of_base !== null ? ` (${pct(period.adjustments_pct_of_base)} of reported)` : ""}`
              : undefined
          }
        />
        <Figure
          label="Diligence adjusted"
          value={period.diligence_adjusted}
          currency={currency}
          strong
          note={`${period.decided_count} decided${period.diligence_margin !== null ? ` · ${pct(period.diligence_margin)} margin` : ""}`}
        />
      </div>

      {period.notes.length > 0 && (
        <ul className="space-y-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-4 py-3 text-sm text-[var(--status-warning-fg)]">
          {period.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}

      <div className="panel overflow-x-auto">
        <table className="min-w-full">
          <thead className="bg-[var(--surface-2)]">
            <tr>
              {["Adjustment", "Management", "Diligence", "Decision", ""].map((heading, i) => (
                <th key={heading || i} className={`px-3 py-2 text-[0.7rem] uppercase text-[var(--text-muted)] ${i === 1 || i === 2 ? "text-right" : "text-left"}`}>
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--gridline)]">
            {period.items.map((item) => (
              <ItemRow key={item.key} item={item} period={period} categories={bridge.categories} decide={decide} />
            ))}
          </tbody>
        </table>
        <div className="border-t border-[var(--border-hairline)] px-3 py-3">
          <AddAdjustment period={period} decide={decide} />
        </div>
      </div>

      <Card title="Bridges in the documents">
        <table className="min-w-full text-sm">
          <thead>
            <tr className="text-[0.7rem] uppercase text-[var(--text-muted)]">
              <th className="py-1 text-left">Source</th>
              <th className="py-1 text-right">Start</th>
              <th className="py-1 text-right">Adjustments</th>
              <th className="py-1 text-right">End</th>
              <th className="py-1 pl-3 text-left">Arithmetic</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--gridline)]">
            {period.sources.map((source) => (
              <tr key={source.bridge_id}>
                <td className="py-2">
                  <SourceLink documentId={source.document_id} documentName={source.document_name} locator={source.locator} />
                  {source.primary && <span className="ml-2"><Tone tone="info">Primary</Tone></span>}
                </td>
                <td className="py-2 text-right mono">{source.start_value ?? "—"}</td>
                <td className="py-2 text-right mono">{source.adjustments_total ?? "—"}</td>
                <td className="py-2 text-right mono">{source.end_value ?? "—"}</td>
                <td className="py-2 pl-3">
                  {source.foots ? (
                    <Tone tone="good">Foots</Tone>
                  ) : (
                    <Tone tone="critical">Off by {source.footing_difference}</Tone>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-[var(--text-muted)]">Figures as written, in each document's own unit ({period.sources[0]?.scale ?? "as stated"}).</p>
      </Card>
    </div>
  );
}
