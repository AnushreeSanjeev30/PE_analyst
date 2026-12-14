// The deal at a glance: review progress, the EBITDA bridge headline, key figures, the most
// serious flags, plus team, valuation runs and activity.
import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { SeverityBadge } from "../SeverityBadge";
import { addDealRoomMember, removeDealRoomMember } from "../../lib/api";
import { describeActivity } from "../../lib/deals";
import { pct } from "../../lib/diligence";
import type { DealSummary } from "../../lib/diligence";
import { formatMillions } from "../../lib/evidence";
import type { ActivityEvent, DealAnalysisSummary, DealRoomDetail } from "../../lib/types";
import { Card, Progress, SeverityPill} from "./shared";
import { when } from "../../lib/diligence";

function Headline({ label, value, note, strong }: { label: string; value: string; note?: string; strong?: boolean }) {
  return (
    <div className="min-w-0 flex-1">
      <div className="eyebrow">{label}</div>
      <div className={`mt-1 mono tabular-nums text-[var(--text-primary)] ${strong ? "text-2xl" : "text-xl"}`}>{value}</div>
      {note && <div className="mt-0.5 text-xs text-[var(--text-muted)]">{note}</div>}
    </div>
  );
}

export function SummaryPanel({
  summary,
  deal,
  analyses,
  activity,
  run,
  goTo,
  onDelete,
}: {
  summary: DealSummary;
  deal: DealRoomDetail;
  analyses: DealAnalysisSummary[];
  activity: ActivityEvent[];
  run: (action: () => Promise<unknown>, done?: string) => Promise<void>;
  goTo: (tab: string) => void;
  onDelete: () => void;
}) {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const currency = summary.currency;
  const bridge = summary.bridge;
  const emails = new Map(deal.members.map((member) => [member.user_id, member.email]));

  async function addMember(event: FormEvent) {
    event.preventDefault();
    const address = email.trim();
    if (!address) return;
    await run(() => addDealRoomMember(deal.id, address), `${address} can now see this deal.`);
    setEmail("");
  }

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_21rem]">
      <div className="min-w-0 space-y-6">
        {/* Review progress */}
        <Card
          title="Review progress"
          action={
            <span className="mono text-sm text-[var(--text-secondary)]">
              {summary.progress_ratio === null ? "Nothing to review yet" : `${Math.round(summary.progress_ratio * 100)}% complete`}
            </span>
          }
        >
          <ul className="grid gap-x-8 gap-y-2.5 md:grid-cols-2">
            {summary.progress.map((step) => (
              <li key={step.key}>
                <button type="button" onClick={() => goTo(step.tab)} className="w-full text-left">
                  <div className="text-sm text-[var(--text-secondary)] hover:text-[var(--text-primary)]">{step.label}</div>
                  <Progress done={step.done} total={step.total} />
                </button>
              </li>
            ))}
          </ul>
        </Card>

        {/* EBITDA bridge headline */}
        <Card
          title={bridge ? `Adjusted EBITDA · ${bridge.period_label}` : "Adjusted EBITDA"}
          action={
            <button type="button" onClick={() => goTo("bridge")} className="link text-sm">
              Open bridge →
            </button>
          }
        >
          {bridge ? (
            <>
              <div className="flex flex-col gap-4 md:flex-row">
                <Headline
                  label="Reported"
                  value={formatMillions(bridge.base, currency)}
                  note={bridge.base_margin !== null ? `${pct(bridge.base_margin)} margin` : undefined}
                />
                <Headline
                  label="Management adjusted"
                  value={formatMillions(bridge.management_adjusted, currency)}
                  note={bridge.adjustments_pct_of_base !== null ? `adjustments ${pct(bridge.adjustments_pct_of_base)} of reported` : undefined}
                />
                <Headline
                  label="Diligence adjusted"
                  value={formatMillions(bridge.diligence_adjusted, currency)}
                  note={bridge.diligence_margin !== null ? `${pct(bridge.diligence_margin)} margin` : undefined}
                  strong
                />
              </div>
              <p className="mt-3 text-xs text-[var(--text-muted)]">
                {bridge.decided_count} of {bridge.items} adjustments decided.
                {bridge.pending_count > 0 && ` ${formatMillions(bridge.pending_total, currency)} still pending and not counted.`}
              </p>
            </>
          ) : (
            <p className="text-sm text-[var(--text-muted)]">No EBITDA bridge in the documents yet.</p>
          )}
        </Card>

        {/* Key figures */}
        <Card
          title="Key figures"
          action={
            <button type="button" onClick={() => goTo("figures")} className="link text-sm">
              Review figures →
            </button>
          }
        >
          {summary.key_figures.length === 0 ? (
            <p className="text-sm text-[var(--text-muted)]">No figures read yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <thead>
                  <tr className="text-[0.7rem] uppercase text-[var(--text-muted)]">
                    <th className="py-1.5 text-left">Metric</th>
                    {summary.periods.map((period) => (
                      <th key={period} className="mono py-1.5 pl-4 text-right">
                        {period}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--gridline)]">
                  {summary.key_figures.map((row) => (
                    <tr key={row.metric}>
                      <td className="py-1.5 text-[var(--text-secondary)]">{row.label}</td>
                      {summary.periods.map((period) => {
                        const cell = row.values[period];
                        return (
                          <td
                            key={period}
                            className={`mono py-1.5 pl-4 text-right ${cell?.status === "pending" ? "text-[var(--text-muted)]" : "text-[var(--text-primary)]"}`}
                            title={cell ? `${cell.document_name}${cell.basis ? ` · ${cell.basis}` : ""} · ${cell.status}` : undefined}
                          >
                            {cell ? formatMillions(cell.value, currency) : "—"}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 text-xs text-[var(--text-muted)]">
                Most authoritative source per figure (audited first, or your resolution). Grey figures are not reviewed yet.
              </p>
            </div>
          )}
        </Card>

        {/* Flags */}
        <Card
          title={`Red flags · ${summary.flags.high} high · ${summary.flags.medium} medium · ${summary.flags.low} low`}
          action={
            <button type="button" onClick={() => goTo("flags")} className="link text-sm">
              All flags →
            </button>
          }
        >
          {summary.top_flags.length === 0 ? (
            <p className="text-sm text-[var(--text-muted)]">No flags raised.</p>
          ) : (
            <ul className="divide-y divide-[var(--gridline)]">
              {summary.top_flags.map((flag) => (
                <li key={flag.signature} className="flex items-start gap-3 py-2">
                  <SeverityPill severity={flag.severity} />
                  <div className="min-w-0">
                    <div className="text-sm text-[var(--text-primary)]">{flag.title}</div>
                    <div className="truncate text-xs text-[var(--text-muted)]">{flag.detail}</div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {/* Valuation runs */}
        <Card
          title={`Valuation runs (${analyses.length})`}
          action={
            <div className="flex gap-2">
              <button
                type="button"
                disabled={selected.length !== 2}
                onClick={() => navigate(`/analyses/compare?base=${selected[0]}&other=${selected[1]}`)}
                className="btn btn-ghost px-3 py-1 text-xs"
              >
                Compare selected
              </button>
              <Link to={`/analysis/new?deal=${deal.id}`} className="btn btn-secondary px-3 py-1 text-xs">
                New run
              </Link>
            </div>
          }
        >
          {analyses.length === 0 ? (
            <p className="text-sm text-[var(--text-muted)]">No LBO / DCF runs for this deal yet.</p>
          ) : (
            <ul className="divide-y divide-[var(--gridline)]">
              {analyses.map((analysis) => (
                <li key={analysis.id} className="flex items-center gap-3 py-2">
                  <input
                    type="checkbox"
                    aria-label={`Select the ${analysis.company_name} run for comparison`}
                    disabled={analysis.status !== "completed"}
                    checked={selected.includes(analysis.id)}
                    onChange={() =>
                      setSelected((current) =>
                        current.includes(analysis.id) ? current.filter((id) => id !== analysis.id) : [...current, analysis.id].slice(-2),
                      )
                    }
                  />
                  <Link to={`/analyses/${analysis.id}`} className="min-w-0 flex-1 truncate text-sm text-[var(--accent-text)] hover:underline">
                    {analysis.company_name}
                  </Link>
                  <span className="mono text-xs text-[var(--text-muted)]">{when(analysis.created_at)}</span>
                  {analysis.recommendation ? <SeverityBadge level={analysis.recommendation} /> : <span className="text-xs text-[var(--text-muted)]">{analysis.status}</span>}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <aside className="space-y-6">
        <Card title={`Team (${deal.members.length})`}>
          <ul className="space-y-1.5">
            {deal.members.map((member) => (
              <li key={member.user_id} className="flex items-center justify-between gap-3 text-sm">
                <span className="truncate text-[var(--text-primary)]">{member.email}</span>
                <span className="flex shrink-0 items-center gap-3">
                  <span className="text-xs capitalize text-[var(--text-muted)]">{member.role}</span>
                  {deal.can_manage && member.role === "member" && (
                    <button
                      type="button"
                      onClick={() => run(() => removeDealRoomMember(deal.id, member.user_id))}
                      className="text-xs text-[var(--text-muted)] hover:text-[var(--status-critical-fg)]"
                    >
                      Remove
                    </button>
                  )}
                </span>
              </li>
            ))}
          </ul>
          {deal.can_manage && (
            <form onSubmit={addMember} className="mt-3 flex gap-2">
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="colleague@firm.com"
                className="h-8 min-w-0 flex-1 rounded border px-2 text-sm"
              />
              <button type="submit" className="btn btn-secondary px-3 py-1 text-xs">
                Add
              </button>
            </form>
          )}
        </Card>

        <Card title="Activity">
          {activity.length === 0 ? (
            <p className="text-sm text-[var(--text-muted)]">Nothing yet.</p>
          ) : (
            <ol className="max-h-[32rem] space-y-3 overflow-y-auto border-l border-[var(--gridline)] pl-4">
              {activity.map((event) => (
                <li key={event.id} className="relative text-sm">
                  <span className="absolute -left-[1.3rem] top-1.5 h-2 w-2 rounded-full bg-[var(--baseline)]" />
                  <span className="text-[var(--text-primary)]">
                    {event.actor_id === null ? "System" : (emails.get(event.actor_id) ?? "A former member")}
                  </span>{" "}
                  <span className="text-[var(--text-secondary)]">{describeActivity(event.verb, event.details)}</span>
                  <div className="mono text-[0.7rem] text-[var(--text-muted)]">{when(event.created_at)}</div>
                </li>
              ))}
            </ol>
          )}
        </Card>

        {deal.can_manage && (
          <button type="button" onClick={onDelete} className="btn btn-danger w-full">
            Delete this deal
          </button>
        )}
      </aside>
    </div>
  );
}
