// Home: every open deal at a glance. What is waiting for review, which deals have serious
// flags, how far each deal's review has got, and what the team did recently.
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Layout } from "../components/Layout";
import { Progress, SeverityPill} from "../components/deal/shared";
import { when } from "../lib/diligence";
import { StageBadge } from "../components/ui";
import { extractErrorMessage } from "../lib/api";
import { DEAL_STAGES, describeActivity } from "../lib/deals";
import { getOverview } from "../lib/diligence";
import type { Overview } from "../lib/diligence";
import { formatMillions } from "../lib/evidence";

function Tile({ label, value, note, to }: { label: string; value: number; note: string; to?: string }) {
  const body = (
    <div className="panel h-full px-4 py-3 transition-colors hover:border-[var(--baseline)]">
      <div className="eyebrow">{label}</div>
      <div className={`mt-1 mono text-2xl tabular-nums ${value > 0 && to ? "text-[var(--text-primary)]" : "text-[var(--text-secondary)]"}`}>
        {value.toLocaleString()}
      </div>
      <div className="mt-0.5 text-xs text-[var(--text-muted)]">{note}</div>
    </div>
  );
  return to ? (
    <Link to={to} className="block">
      {body}
    </Link>
  ) : (
    body
  );
}

/** Deals per stage: one hue, every bar labelled with its count. */
function Pipeline({ byStage }: { byStage: Overview["by_stage"] }) {
  const max = Math.max(1, ...DEAL_STAGES.map((stage) => byStage[stage.value] ?? 0));
  return (
    <ul className="space-y-2.5">
      {DEAL_STAGES.map((stage) => {
        const count = byStage[stage.value] ?? 0;
        return (
          <li key={stage.value} className="grid grid-cols-[6.5rem_minmax(0,1fr)_2rem] items-center gap-3" title={`${stage.label}: ${count} deals`}>
            <span className="text-sm text-[var(--text-secondary)]">{stage.label}</span>
            <div className="h-3 rounded-sm bg-[var(--surface-2)]">
              {count > 0 && (
                <div className="h-full rounded-r" style={{ width: `${(count / max) * 100}%`, backgroundColor: "var(--accent-text)" }} />
              )}
            </div>
            <span className="mono text-right text-sm text-[var(--text-primary)]">{count}</span>
          </li>
        );
      })}
    </ul>
  );
}

function Count({ value, alert, to }: { value: number; alert?: boolean; to: string }) {
  if (!value) return <span className="text-[var(--text-muted)]">—</span>;
  return (
    <Link
      to={to}
      className="mono rounded px-1.5 py-0.5 text-sm hover:underline"
      style={alert ? { backgroundColor: "var(--status-critical-bg)", color: "var(--status-critical-fg)" } : { color: "var(--text-primary)" }}
    >
      {value}
    </Link>
  );
}

export function OverviewPage() {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getOverview()
      .then(setData)
      .catch((err) => setError(extractErrorMessage(err)));
  }, []);

  return (
    <Layout>
      <div className="max-w-7xl space-y-6 pb-16">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <div className="eyebrow">Overview</div>
            <h1 className="page-title mt-1">What needs your attention</h1>
          </div>
          <div className="flex gap-2">
            <Link to="/documents" className="btn btn-secondary">
              Upload documents
            </Link>
            <Link to="/deals" className="btn btn-primary">
              All deals
            </Link>
          </div>
        </div>

        {error && <p className="text-sm text-[var(--status-critical-fg)]">{error}</p>}
        {!data && !error && <p className="text-sm text-[var(--text-muted)]">Loading...</p>}

        {data && data.totals.deals === 0 && (
          <section className="panel p-8 text-center">
            <h2 className="text-lg font-semibold text-[var(--text-primary)]">Start with a deal</h2>
            <p className="mx-auto mt-2 max-w-lg text-sm text-[var(--text-secondary)]">
              Create a deal and upload its CIM, accounts and adjustment schedule. Figures are read with their sources,
              compared across documents, and turned into an EBITDA bridge, red flags and questions for management.
            </p>
            <Link to="/deals" className="btn btn-primary mt-4 inline-flex">
              Create a deal
            </Link>
          </section>
        )}

        {data && data.totals.deals > 0 && (
          <>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
              <Tile label="Open deals" value={data.totals.deals} note={`${data.totals.documents} documents`} />
              <Tile label="Figures to review" value={data.totals.facts_pending} note="Read, not yet checked" to="/deals" />
              <Tile label="Discrepancies" value={data.totals.open_discrepancies} note="Documents disagree" to="/deals" />
              <Tile label="High flags" value={data.totals.high_flags} note="Not dismissed" to="/deals" />
              <Tile label="Adjustments" value={data.totals.pending_adjustments} note="Awaiting a decision" to="/deals" />
              <Tile label="Open questions" value={data.totals.open_questions} note="For management" to="/deals" />
            </div>

            <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
              <section className="panel min-w-0">
                <h2 className="eyebrow border-b border-[var(--border-hairline)] px-5 py-3">Deals</h2>
                <div className="overflow-x-auto">
                  <table className="min-w-full text-sm">
                    <thead>
                      <tr className="text-[0.7rem] uppercase text-[var(--text-muted)]">
                        <th className="px-5 py-2 text-left">Deal</th>
                        <th className="px-3 py-2 text-left">Review progress</th>
                        <th className="px-3 py-2 text-right" title="Figures to review">Figures</th>
                        <th className="px-3 py-2 text-right" title="Open discrepancies">Disc.</th>
                        <th className="px-3 py-2 text-right" title="Open red flags (highlighted when any are high)">Flags</th>
                        <th className="px-3 py-2 text-right" title="Adjustments awaiting a decision">Adj.</th>
                        <th className="px-3 py-2 text-right" title="Diligence adjusted EBITDA, latest period">Adj. EBITDA</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--gridline)]">
                      {data.deals.map((deal) => (
                        <tr key={deal.deal_id} className="hover:bg-[var(--surface-2)]">
                          <td className="px-5 py-2.5">
                            <Link to={`/deals/${deal.deal_id}`} className="font-medium text-[var(--accent-text)] hover:underline">
                              {deal.name}
                            </Link>
                            <div className="mt-0.5 flex items-center gap-2">
                              <StageBadge status={deal.status} />
                              <span className="mono text-[0.7rem] text-[var(--text-muted)]">{when(deal.last_activity)}</span>
                            </div>
                          </td>
                          <td className="w-48 px-3 py-2.5">
                            {deal.progress_ratio === null ? (
                              <span className="text-xs text-[var(--text-muted)]">Nothing to review</span>
                            ) : (
                              <div title={`${Math.round(deal.progress_ratio * 100)}% of review steps done`}>
                                <Progress done={Math.round(deal.progress_ratio * 100)} total={100} label={`${Math.round(deal.progress_ratio * 100)}%`} />
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2.5 text-right">
                            <Count value={deal.facts_pending} to={`/deals/${deal.deal_id}?tab=figures`} />
                          </td>
                          <td className="px-3 py-2.5 text-right">
                            <Count value={deal.open_discrepancies} to={`/deals/${deal.deal_id}?tab=discrepancies`} />
                          </td>
                          <td className="px-3 py-2.5 text-right">
                            <Count value={deal.open_flags} alert={deal.high_flags > 0} to={`/deals/${deal.deal_id}?tab=flags`} />
                          </td>
                          <td className="px-3 py-2.5 text-right">
                            <Count value={deal.pending_adjustments} to={`/deals/${deal.deal_id}?tab=bridge`} />
                          </td>
                          <td className="mono px-3 py-2.5 text-right text-[var(--text-primary)]">
                            {deal.diligence_adjusted !== null ? formatMillions(deal.diligence_adjusted, deal.currency) : "—"}
                            {deal.period_label && <div className="text-[0.7rem] text-[var(--text-muted)]">{deal.period_label}</div>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              <div className="space-y-6">
                <section className="panel p-5">
                  <h2 className="eyebrow">Pipeline by stage</h2>
                  <div className="mt-3">
                    <Pipeline byStage={data.by_stage} />
                  </div>
                </section>

                <section className="panel p-5">
                  <h2 className="eyebrow">High-severity flags</h2>
                  {data.attention.length === 0 ? (
                    <p className="mt-3 text-sm text-[var(--text-muted)]">None open.</p>
                  ) : (
                    <ul className="mt-3 space-y-3">
                      {data.attention.map((item, i) => (
                        <li key={`${item.deal_id}-${item.code}-${i}`}>
                          <Link to={`/deals/${item.deal_id}?tab=flags`} className="group block">
                            <div className="flex items-center gap-2">
                              <SeverityPill severity={item.severity} />
                              <span className="truncate text-xs text-[var(--text-muted)]">{item.deal_name}</span>
                            </div>
                            <div className="mt-0.5 text-sm text-[var(--text-primary)] group-hover:underline">{item.title}</div>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              </div>
            </div>

            <section className="panel p-5">
              <h2 className="eyebrow">Recent activity</h2>
              {data.activity.length === 0 ? (
                <p className="mt-3 text-sm text-[var(--text-muted)]">Nothing yet.</p>
              ) : (
                <ul className="mt-3 divide-y divide-[var(--gridline)]">
                  {data.activity.map((event) => (
                    <li key={event.id} className="flex flex-wrap items-baseline gap-x-2 py-2 text-sm">
                      <span className="mono w-28 shrink-0 text-[0.7rem] text-[var(--text-muted)]">{when(event.created_at)}</span>
                      <span className="text-[var(--text-primary)]">{event.actor_email ?? "System"}</span>
                      <span className="text-[var(--text-secondary)]">{describeActivity(event.verb, event.details)}</span>
                      {event.deal_id && (
                        <Link to={`/deals/${event.deal_id}`} className="link text-xs">
                          {event.deal_name}
                        </Link>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </div>
    </Layout>
  );
}
