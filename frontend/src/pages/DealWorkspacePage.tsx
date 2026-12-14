// One page per deal. Tabs keep everything about the deal in one place: summary, documents,
// figures (review and discrepancies), the EBITDA bridge, red flags and questions for
// management. Exports sit in the header. The tab is kept in the URL (?tab=...).
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Layout } from "../components/Layout";
import { BridgePanel } from "../components/deal/BridgePanel";
import { DocumentsPanel } from "../components/deal/DocumentsPanel";
import { FiguresPanel } from "../components/deal/FiguresPanel";
import { FlagsPanel } from "../components/deal/FlagsPanel";
import { QuestionsPanel } from "../components/deal/QuestionsPanel";
import { SummaryPanel } from "../components/deal/SummaryPanel";
import { StageBadge } from "../components/ui";
import {
  deleteDealRoom,
  extractErrorMessage,
  getDealActivity,
  getDealRoom,
  listAnalyses,
  listDocuments,
  setDealArchived,
  updateDealRoom,
} from "../lib/api";
import { DEAL_STAGES } from "../lib/deals";
import { DEAL_EXPORTS, downloadFile, getDealSummary } from "../lib/diligence";
import type { DealSummary } from "../lib/diligence";
import type { ActivityEvent, DealAnalysisSummary, DealRoomDetail, DealStatus, DocumentSummary } from "../lib/types";

const TABS = ["summary", "documents", "figures", "bridge", "flags", "questions"] as const;
type Tab = (typeof TABS)[number];

function ExportMenu({ dealId, onError }: { dealId: string; onError: (message: string) => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [open]);

  async function download(key: string, path: string, params: Record<string, string>) {
    setBusy(key);
    try {
      await downloadFile(`/deal-rooms/${dealId}/${path}`, params);
      setOpen(false);
    } catch (err) {
      onError(extractErrorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div ref={ref} className="relative">
      <button type="button" onClick={() => setOpen(!open)} className="btn btn-secondary" aria-expanded={open}>
        Export ▾
      </button>
      {open && (
        <div className="panel absolute right-0 z-20 mt-1 w-72 py-1 shadow-lg">
          {DEAL_EXPORTS.map((item) => (
            <button
              key={item.key}
              type="button"
              disabled={busy !== null}
              onClick={() => download(item.key, item.path, { ...item.params })}
              className="block w-full px-4 py-2 text-left text-sm text-[var(--text-primary)] hover:bg-[var(--surface-2)] disabled:opacity-50"
            >
              {busy === item.key ? "Preparing..." : item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function DealWorkspacePage() {
  const { dealId } = useParams<{ dealId: string }>();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab");
  // Old links used ?tab=discrepancies on the separate figures page.
  const tab: Tab = requested === "discrepancies" ? "figures" : TABS.includes(requested as Tab) ? (requested as Tab) : "summary";

  const [deal, setDeal] = useState<DealRoomDetail | null>(null);
  const [summary, setSummary] = useState<DealSummary | null>(null);
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [privateDocuments, setPrivateDocuments] = useState<DocumentSummary[]>([]);
  const [analyses, setAnalyses] = useState<DealAnalysisSummary[]>([]);
  const [activity, setActivity] = useState<ActivityEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const refreshSummary = useCallback(async () => {
    if (!dealId) return;
    try {
      const [next, events] = await Promise.all([getDealSummary(dealId), getDealActivity(dealId)]);
      setSummary(next);
      setActivity(events);
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }, [dealId]);

  const refresh = useCallback(async () => {
    if (!dealId) return;
    try {
      const [room, roomDocuments, allDocuments, roomAnalyses] = await Promise.all([
        getDealRoom(dealId),
        listDocuments(dealId),
        listDocuments(),
        listAnalyses(dealId),
      ]);
      setDeal(room);
      setDocuments(roomDocuments);
      setPrivateDocuments(allDocuments.filter((doc) => doc.deal_room_id === null));
      setAnalyses(roomAnalyses);
      setError(null);
    } catch (err) {
      setError(extractErrorMessage(err));
    }
    await refreshSummary();
  }, [dealId, refreshSummary]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load on mount / deal change
    refresh();
  }, [refresh]);

  // While documents are being read, poll so counts and tabs fill in without a reload.
  const reading = documents.some((doc) => doc.status === "queued" || doc.status === "processing");
  useEffect(() => {
    if (!reading) return;
    const timer = window.setInterval(refresh, 5000);
    return () => window.clearInterval(timer);
  }, [reading, refresh]);

  const run = useCallback(
    async (action: () => Promise<unknown>, done?: string) => {
      setError(null);
      setNotice(null);
      try {
        await action();
        if (done) setNotice(done);
        await refresh();
      } catch (err) {
        setError(extractErrorMessage(err));
      }
    },
    [refresh],
  );

  function goTo(next: string) {
    setParams(next === "summary" ? {} : { tab: next });
  }

  async function handleDelete() {
    if (!deal) return;
    const message =
      `Delete the deal "${deal.name}"? Its documents and analyses are kept, but go back to being ` +
      "private to whoever created them. This cannot be undone.";
    if (!window.confirm(message)) return;
    try {
      await deleteDealRoom(deal.id);
      navigate("/deals");
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }

  if (!deal || !dealId) {
    return (
      <Layout>
        <p className={`text-sm ${error ? "text-[var(--status-critical-fg)]" : "text-[var(--text-muted)]"}`}>
          {error ?? "Loading deal..."}
        </p>
      </Layout>
    );
  }

  const context = [deal.company_name, deal.sector].filter(Boolean).join("  ·  ");
  const tabs: { key: Tab; label: string; count?: number; alert?: boolean }[] = [
    { key: "summary", label: "Summary" },
    { key: "documents", label: "Documents", count: documents.length },
    {
      key: "figures",
      label: "Figures",
      count: summary ? summary.facts.pending + summary.discrepancies.open : undefined,
      alert: (summary?.discrepancies.open ?? 0) > 0,
    },
    { key: "bridge", label: "EBITDA bridge", count: summary?.bridge?.pending_count },
    { key: "flags", label: "Red flags", count: summary?.flags.open, alert: (summary?.flags.high ?? 0) > 0 },
    { key: "questions", label: "Questions", count: summary?.questions.open },
  ];

  return (
    <Layout>
      <div className="max-w-7xl space-y-5 pb-16">
        <div>
          <Link to="/deals" className="link text-sm">
            &larr; Deals
          </Link>
          <div className="mt-3 flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              {context && <div className="eyebrow">{context}</div>}
              <div className="mt-1 flex flex-wrap items-center gap-3">
                <h1 className="page-title">{deal.name}</h1>
                <StageBadge status={deal.status} />
                {deal.archived_at && (
                  <span className="badge" style={{ backgroundColor: "var(--neutral-bg)", color: "var(--text-muted)" }}>
                    Archived
                  </span>
                )}
              </div>
              {deal.description && <p className="mt-1 text-sm text-[var(--text-secondary)]">{deal.description}</p>}
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {deal.can_manage && (
                <>
                  <label className="sr-only" htmlFor="deal-stage">
                    Stage
                  </label>
                  <select
                    id="deal-stage"
                    value={deal.status}
                    onChange={(e) => run(() => updateDealRoom(deal.id, { status: e.target.value as DealStatus }))}
                    className="h-9 rounded border px-2 text-sm"
                  >
                    {DEAL_STAGES.map((stage) => (
                      <option key={stage.value} value={stage.value}>
                        {stage.label}
                      </option>
                    ))}
                  </select>
                  <button type="button" className="btn btn-ghost" onClick={() => run(() => setDealArchived(deal.id, !deal.archived_at))}>
                    {deal.archived_at ? "Reopen" : "Archive"}
                  </button>
                </>
              )}
              <ExportMenu dealId={deal.id} onError={setError} />
              <Link to={`/analysis/new?deal=${deal.id}`} className="btn btn-primary">
                Run valuation
              </Link>
            </div>
          </div>
        </div>

        <div role="tablist" aria-label="Deal sections" className="flex gap-1 overflow-x-auto border-b border-[var(--border-hairline)]">
          {tabs.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={tab === item.key}
              onClick={() => goTo(item.key)}
              className={`-mb-px flex shrink-0 items-center gap-2 border-b-2 px-3 py-2 text-sm ${
                tab === item.key
                  ? "border-[var(--accent-text)] font-medium text-[var(--text-primary)]"
                  : "border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              {item.label}
              {item.count !== undefined && item.count > 0 && (
                <span
                  className="mono rounded px-1.5 text-xs"
                  style={
                    item.alert
                      ? { backgroundColor: "var(--status-critical-bg)", color: "var(--status-critical-fg)" }
                      : { backgroundColor: "var(--surface-2)", color: "var(--text-muted)" }
                  }
                >
                  {item.count}
                </span>
              )}
            </button>
          ))}
        </div>

        {error && <p className="text-sm text-[var(--status-critical-fg)]">{error}</p>}
        {notice && <p className="text-sm text-[var(--text-secondary)]">{notice}</p>}
        {reading && (
          <p className="text-sm text-[var(--text-muted)]">Reading documents... this page updates as each one finishes.</p>
        )}

        {tab === "summary" &&
          (summary ? (
            <SummaryPanel
              summary={summary}
              deal={deal}
              analyses={analyses}
              activity={activity}
              run={run}
              goTo={goTo}
              onDelete={handleDelete}
            />
          ) : (
            <p className="text-sm text-[var(--text-muted)]">Loading summary...</p>
          ))}
        {tab === "documents" && (
          <DocumentsPanel dealId={dealId} documents={documents} privateDocuments={privateDocuments} run={run} />
        )}
        {tab === "figures" && (
          <FiguresPanel
            key={requested ?? "figures"}
            dealId={dealId}
            initialView={requested === "discrepancies" ? "discrepancies" : "figures"}
            onChange={refreshSummary}
          />
        )}
        {tab === "bridge" && <BridgePanel dealId={dealId} onChange={refreshSummary} />}
        {tab === "flags" && <FlagsPanel dealId={dealId} onChange={refreshSummary} />}
        {tab === "questions" && <QuestionsPanel dealId={dealId} onChange={refreshSummary} />}
      </div>
    </Layout>
  );
}
