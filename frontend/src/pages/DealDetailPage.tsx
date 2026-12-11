import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Layout } from "../components/Layout";
import { SeverityBadge } from "../components/SeverityBadge";
import { StageBadge, Stat } from "../components/ui";
import {
  addDealRoomMember,
  assignDocumentDealRoom,
  deleteDealRoom,
  extractErrorMessage,
  getDealActivity,
  getDealRoom,
  listAnalyses,
  listDiscrepancies,
  setDealArchived,
  updateDealRoom,
  ACCEPTED_DOCUMENT_TYPES,
  listDocuments,
  removeDealRoomMember,
  uploadDocument,
} from "../lib/api";
import { DEAL_STAGES, describeActivity } from "../lib/deals";
import type { ActivityEvent, DealAnalysisSummary, DealRoomDetail, DealStatus, DocumentSummary } from "../lib/types";

const STATUS_LABEL: Record<string, string> = {
  pending: "Queued",
  running: "Running",
  completed: "Completed",
  failed: "Failed",
};

function Card({ title, action, children }: { title: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="panel p-5">
      <div className="flex items-center justify-between gap-3">
        <h2 className="eyebrow">{title}</h2>
        {action}
      </div>
      <div className="mt-3">{children}</div>
    </section>
  );
}

export function DealDetailPage() {
  const { dealId } = useParams<{ dealId: string }>();
  const navigate = useNavigate();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [deal, setDeal] = useState<DealRoomDetail | null>(null);
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [privateDocuments, setPrivateDocuments] = useState<DocumentSummary[]>([]);
  const [analyses, setAnalyses] = useState<DealAnalysisSummary[]>([]);
  const [activity, setActivity] = useState<ActivityEvent[]>([]);
  const [openDiscrepancies, setOpenDiscrepancies] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [uploading, setUploading] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);

  const refresh = useCallback(async () => {
    if (!dealId) return;
    try {
      const [room, roomDocuments, allDocuments, roomAnalyses, events, discrepancies] = await Promise.all([
        getDealRoom(dealId),
        listDocuments(dealId),
        listDocuments(),
        listAnalyses(dealId),
        getDealActivity(dealId),
        listDiscrepancies(dealId),
      ]);
      setDeal(room);
      setActivity(events);
      setOpenDiscrepancies(discrepancies.filter((item) => item.status === "open").length);
      setDocuments(roomDocuments);
      setPrivateDocuments(allDocuments.filter((doc) => doc.deal_room_id === null));
      setAnalyses(roomAnalyses);
      setError(null);
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }, [dealId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load on mount / deal change
    refresh();
  }, [refresh]);

  async function run(action: () => Promise<unknown>, done?: string) {
    setError(null);
    setNotice(null);
    try {
      await action();
      if (done) setNotice(done);
      await refresh();
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }

  async function handleAddMember(event: FormEvent) {
    event.preventDefault();
    if (!dealId || !email.trim()) return;
    const address = email.trim();
    await run(() => addDealRoomMember(dealId, address), `${address} can now see this deal.`);
    setEmail("");
  }

  async function handleUpload(files: FileList | null) {
    if (!dealId || !files?.length) return;
    setUploading(true);
    await run(async () => {
      // One at a time: each upload is extracted and indexed before the next starts.
      for (const file of Array.from(files)) {
        await uploadDocument(file, dealId);
      }
    });
    setUploading(false);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  async function handleDeleteDeal() {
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

  function toggleSelected(id: string) {
    setSelected((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id].slice(-2),
    );
  }

  if (!deal) {
    return (
      <Layout>
        <p className={`text-sm ${error ? "text-[var(--status-critical)]" : "text-[var(--text-muted)]"}`}>
          {error ?? "Loading deal..."}
        </p>
      </Layout>
    );
  }

  const comparable = analyses.filter((analysis) => analysis.status === "completed");
  const latest = analyses.find((analysis) => analysis.recommendation);
  const emails = new Map(deal.members.map((member) => [member.user_id, member.email]));
  const context = [deal.company_name, deal.sector].filter(Boolean).join("  ·  ");

  return (
    <Layout>
      <div className="max-w-6xl space-y-6 pb-16">
        <div>
          <Link to="/deals" className="link text-sm">
            &larr; Pipeline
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
            <div className="flex shrink-0 items-center gap-2">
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
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => run(() => setDealArchived(deal.id, !deal.archived_at))}
                  >
                    {deal.archived_at ? "Reopen" : "Archive"}
                  </button>
                </>
              )}
              <Link to={`/deals/${deal.id}/evidence`} className="btn btn-secondary">
                Figures
              </Link>
              <Link to={`/analysis/new?deal=${deal.id}`} className="btn btn-primary">
                New analysis
              </Link>
            </div>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="Documents" value={documents.length} />
          <Stat label="Analysis runs" value={analyses.length} />
          <Link to={`/deals/${deal.id}/evidence?tab=discrepancies`} className="block hover:opacity-90">
            <Stat
              label="Open discrepancies"
              value={
                <span className={openDiscrepancies ? "text-[var(--status-warning-fg)]" : undefined}>{openDiscrepancies}</span>
              }
              note="Between this deal's documents"
            />
          </Link>
          <Stat
            label="Latest screen"
            value={latest?.recommendation ? <SeverityBadge level={latest.recommendation} /> : "—"}
            note="Internal scorecard, not a decision"
          />
        </div>

        {error && <p className="text-sm text-[var(--status-critical-fg)]">{error}</p>}
        {notice && <p className="text-sm text-[var(--text-secondary)]">{notice}</p>}

        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 space-y-6">
        <Card title={`Documents (${documents.length})`}>
          <p className="text-xs text-[var(--text-muted)]">
            Add everything you have on the company: the CIM, audited accounts, a management presentation. An
            analysis can draw on several at once.
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <input
              ref={fileInputRef}
              type="file"
              accept={ACCEPTED_DOCUMENT_TYPES}
              multiple
              className="hidden"
              onChange={(e) => handleUpload(e.target.files)}
            />
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              className="rounded-md border border-[var(--border-hairline)] px-3 py-1.5 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--surface-2)] disabled:opacity-50"
            >
              {uploading ? "Uploading and reading..." : "Upload documents"}
            </button>
            {privateDocuments.length > 0 && (
              <select
                value=""
                onChange={(e) => {
                  const id = e.target.value;
                  if (id && dealId) run(() => assignDocumentDealRoom(id, dealId));
                }}
                className="rounded-md border border-[var(--border-hairline)] px-3 py-1.5 text-sm outline-none focus:ring-2 focus:ring-[var(--focus)]"
              >
                <option value="">Add one of your private documents...</option>
                {privateDocuments.map((doc) => (
                  <option key={doc.document_id} value={doc.document_id}>
                    {doc.display_name}
                  </option>
                ))}
              </select>
            )}
          </div>
          {documents.length === 0 ? (
            <p className="mt-4 text-sm text-[var(--text-muted)]">No documents in this deal yet.</p>
          ) : (
            <ul className="mt-4 divide-y divide-[var(--gridline)] rounded-md border border-[var(--border-hairline)]">
              {documents.map((doc) => (
                <li key={doc.document_id} className="flex items-center justify-between gap-4 px-4 py-3">
                  <div className="min-w-0">
                    <Link
                      to={`/documents/${doc.document_id}`}
                      className="text-sm font-medium text-[var(--accent-text)] hover:underline"
                    >
                      {doc.display_name}
                    </Link>
                    <div className="text-xs text-[var(--text-muted)] tabular-nums">
                      {doc.page_count} pages &middot; {doc.risk_factor_count} risk factors
                      {doc.warning_count > 0 && <> &middot; {doc.warning_count} extraction warnings</>}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => run(() => assignDocumentDealRoom(doc.document_id, null))}
                    className="shrink-0 text-xs text-[var(--text-muted)] hover:text-[var(--status-critical)]"
                    title="Take this document out of the deal. Only its uploader can do this."
                  >
                    Remove from deal
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card
          title={`Analyses (${analyses.length})`}
          action={
            <button
              type="button"
              disabled={selected.length !== 2}
              onClick={() => navigate(`/analyses/compare?base=${selected[0]}&other=${selected[1]}`)}
              className="rounded-md border border-[var(--border-hairline)] px-3 py-1.5 text-sm font-medium text-[var(--text-primary)] hover:bg-[var(--surface-2)] disabled:opacity-40"
            >
              Compare selected
            </button>
          }
        >
          {analyses.length === 0 ? (
            <p className="text-sm text-[var(--text-muted)]">No analyses in this deal yet.</p>
          ) : (
            <>
              {comparable.length >= 2 && (
                <p className="text-xs text-[var(--text-muted)]">
                  Tick two completed runs to see what changed between them. The first one you tick is the baseline.
                </p>
              )}
              <ul className="mt-3 divide-y divide-[var(--gridline)] rounded-md border border-[var(--border-hairline)]">
                {analyses.map((analysis) => (
                  <li key={analysis.id} className="flex items-center gap-4 px-4 py-3">
                    <input
                      type="checkbox"
                      aria-label={`Select the ${analysis.company_name} run for comparison`}
                      disabled={analysis.status !== "completed"}
                      checked={selected.includes(analysis.id)}
                      onChange={() => toggleSelected(analysis.id)}
                    />
                    <div className="min-w-0 flex-1">
                      <Link
                        to={`/analyses/${analysis.id}`}
                        className="text-sm font-medium text-[var(--accent-text)] hover:underline"
                      >
                        {analysis.company_name}
                      </Link>
                      <div className="text-xs text-[var(--text-muted)] tabular-nums">
                        {new Date(analysis.created_at).toLocaleString()} &middot;{" "}
                        {STATUS_LABEL[analysis.status] ?? analysis.status}
                      </div>
                    </div>
                    {analysis.recommendation && <SeverityBadge level={analysis.recommendation} />}
                  </li>
                ))}
              </ul>
            </>
          )}
        </Card>

        <Card title={`Team (${deal.members.length})`}>
          <ul className="divide-y divide-[var(--gridline)] rounded-md border border-[var(--border-hairline)]">
            {deal.members.map((member) => (
              <li key={member.user_id} className="flex items-center justify-between gap-4 px-4 py-2.5">
                <span className="text-sm text-[var(--text-primary)]">{member.email}</span>
                <span className="flex items-center gap-4">
                  <span className="text-xs capitalize text-[var(--text-muted)]">{member.role}</span>
                  {deal.can_manage && member.role === "member" && (
                    <button
                      type="button"
                      onClick={() => run(() => removeDealRoomMember(deal.id, member.user_id))}
                      className="text-xs text-[var(--text-muted)] hover:text-[var(--status-critical)]"
                    >
                      Remove
                    </button>
                  )}
                </span>
              </li>
            ))}
          </ul>
          {deal.can_manage ? (
            <form onSubmit={handleAddMember} className="mt-4 flex flex-wrap gap-2">
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="colleague@firm.com"
                className="w-full max-w-xs rounded-md border border-[var(--border-hairline)] px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-[var(--focus)]"
              />
              <button
                type="submit"
                className="btn btn-primary"
              >
                Add to deal
              </button>
              <p className="w-full text-xs text-[var(--text-muted)]">
                They must already be in your organization. Once added they can read every document and analysis
                in this deal.
              </p>
            </form>
          ) : (
            <p className="mt-3 text-xs text-[var(--text-muted)]">Only the deal owner can change the team.</p>
          )}
        </Card>

        {deal.can_manage && (
          <button type="button" onClick={handleDeleteDeal} className="btn btn-danger">
            Delete this deal
          </button>
        )}
        </div>

        <aside className="panel h-fit p-5 lg:sticky lg:top-0">
          <h2 className="eyebrow">Activity</h2>
          {activity.length === 0 ? (
            <p className="mt-3 text-sm text-[var(--text-muted)]">Nothing yet.</p>
          ) : (
            <ol className="mt-3 space-y-3 border-l border-[var(--gridline)] pl-4">
              {activity.map((event) => (
                <li key={event.id} className="relative text-sm">
                  <span className="absolute -left-[1.3rem] top-1.5 h-2 w-2 rounded-full bg-[var(--baseline)]" />
                  <span className="text-[var(--text-primary)]">
                    {event.actor_id === null ? "System" : (emails.get(event.actor_id) ?? "A former member")}
                  </span>{" "}
                  <span className="text-[var(--text-secondary)]">{describeActivity(event.verb, event.details)}</span>
                  <div className="mono text-[0.7rem] text-[var(--text-muted)]">
                    {new Date(event.created_at).toLocaleString(undefined, {
                      day: "2-digit",
                      month: "short",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </div>
                </li>
              ))}
            </ol>
          )}
        </aside>
        </div>
      </div>
    </Layout>
  );
}
