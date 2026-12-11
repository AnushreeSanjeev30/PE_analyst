import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Layout } from "../components/Layout";
import { StageBadge } from "../components/ui";
import { createDealRoom, extractErrorMessage, listDealRooms } from "../lib/api";
import { DEAL_STAGES } from "../lib/deals";
import type { DealRoomSummary, DealStatus } from "../lib/types";

type Filter = DealStatus | "all" | "archived";

const inputClass = "mt-1 w-full rounded border px-3 py-2 text-sm outline-none focus:border-[var(--focus)]";

export function DealsPage() {
  const navigate = useNavigate();
  const [deals, setDeals] = useState<DealRoomSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({ name: "", company_name: "", sector: "", description: "", status: "screening" as DealStatus });
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    let cancelled = false;
    // One request with archived deals included; the tabs filter locally.
    listDealRooms(true)
      .then((rooms) => {
        if (!cancelled) setDeals(rooms);
      })
      .catch((err) => {
        if (!cancelled) setError(extractErrorMessage(err));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const counts = useMemo(() => {
    const result: Record<string, number> = { all: 0, archived: 0 };
    for (const deal of deals ?? []) {
      if (deal.archived_at) {
        result.archived += 1;
        continue;
      }
      result.all += 1;
      result[deal.status] = (result[deal.status] ?? 0) + 1;
    }
    return result;
  }, [deals]);

  const visible = useMemo(
    () =>
      (deals ?? []).filter((deal) =>
        filter === "archived"
          ? deal.archived_at !== null
          : deal.archived_at === null && (filter === "all" || deal.status === filter),
      ),
    [deals, filter],
  );

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    if (!form.name.trim()) return;
    setCreating(true);
    setError(null);
    try {
      const room = await createDealRoom({
        name: form.name.trim(),
        company_name: form.company_name.trim() || null,
        sector: form.sector.trim() || null,
        description: form.description.trim() || null,
        status: form.status,
      });
      navigate(`/deals/${room.id}`);
    } catch (err) {
      setError(extractErrorMessage(err));
      setCreating(false);
    }
  }

  const tabs: { value: Filter; label: string }[] = [
    { value: "all", label: "All open" },
    ...DEAL_STAGES,
    { value: "archived", label: "Archived" },
  ];

  return (
    <Layout>
      <div className="max-w-6xl">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="page-title">Deal pipeline</h1>
            <p className="mt-1 text-sm text-[var(--text-secondary)]">
              Each deal holds its documents, analyses and team. Everything filed in a deal is shared with its team;
              anything outside one stays private to you.
            </p>
          </div>
          <button type="button" className="btn btn-primary" onClick={() => setShowForm((open) => !open)}>
            {showForm ? "Cancel" : "New deal"}
          </button>
        </div>

        {showForm && (
          <form onSubmit={handleCreate} className="panel mt-6 p-5">
            <div className="eyebrow">New deal</div>
            <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-4">
              <label className="block">
                <span className="text-xs text-[var(--text-secondary)]">Deal name</span>
                <input
                  required
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="Project Meridian"
                  className={inputClass}
                />
              </label>
              <label className="block">
                <span className="text-xs text-[var(--text-secondary)]">Company</span>
                <input
                  value={form.company_name}
                  onChange={(e) => setForm({ ...form, company_name: e.target.value })}
                  placeholder="Target company"
                  className={inputClass}
                />
              </label>
              <label className="block">
                <span className="text-xs text-[var(--text-secondary)]">Sector</span>
                <input
                  value={form.sector}
                  onChange={(e) => setForm({ ...form, sector: e.target.value })}
                  placeholder="Vertical software"
                  className={inputClass}
                />
              </label>
              <label className="block">
                <span className="text-xs text-[var(--text-secondary)]">Stage</span>
                <select
                  value={form.status}
                  onChange={(e) => setForm({ ...form, status: e.target.value as DealStatus })}
                  className={inputClass}
                >
                  {DEAL_STAGES.map((stage) => (
                    <option key={stage.value} value={stage.value}>
                      {stage.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block md:col-span-3">
                <span className="text-xs text-[var(--text-secondary)]">Description (optional)</span>
                <input
                  value={form.description}
                  onChange={(e) => setForm({ ...form, description: e.target.value })}
                  placeholder="Carve-out, sell-side process run by ..."
                  className={inputClass}
                />
              </label>
              <div className="flex items-end">
                <button type="submit" disabled={creating} className="btn btn-primary w-full">
                  {creating ? "Creating..." : "Create deal"}
                </button>
              </div>
            </div>
          </form>
        )}

        <div role="tablist" aria-label="Filter by stage" className="mt-6 flex flex-wrap gap-1 border-b border-[var(--border-hairline)]">
          {tabs.map((tab) => {
            const selected = filter === tab.value;
            return (
              <button
                key={tab.value}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setFilter(tab.value)}
                className={`-mb-px flex items-center gap-2 border-b-2 px-3 py-2 text-sm ${
                  selected
                    ? "border-[var(--accent-text)] text-[var(--text-primary)]"
                    : "border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                {tab.label}
                <span className="mono text-xs text-[var(--text-muted)]">{counts[tab.value] ?? 0}</span>
              </button>
            );
          })}
        </div>

        <div className="mt-4">
          {error && <p className="text-sm text-[var(--status-critical-fg)]">{error}</p>}
          {deals === null && !error && <p className="text-sm text-[var(--text-muted)]">Loading deals...</p>}
          {deals && visible.length === 0 && (
            <p className="py-10 text-center text-sm text-[var(--text-muted)]">
              {deals.length === 0 ? "No deals yet. Start one with New deal." : "No deals in this view."}
            </p>
          )}
          {visible.length > 0 && (
            <div className="panel overflow-hidden">
              <table className="min-w-full divide-y divide-[var(--gridline)]">
                <thead className="bg-[var(--surface-2)]">
                  <tr>
                    {["Deal", "Company", "Sector", "Stage", "Docs", "Runs", "Team", "Opened"].map((heading) => (
                      <th key={heading} className="px-4 py-2 text-left text-[0.7rem] text-[var(--text-muted)] uppercase">
                        {heading}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--gridline)]">
                  {visible.map((deal) => (
                    <tr
                      key={deal.id}
                      className="cursor-pointer hover:bg-[var(--surface-2)]"
                      onClick={() => navigate(`/deals/${deal.id}`)}
                    >
                      <td className="px-4 py-2.5 text-sm">
                        <Link
                          to={`/deals/${deal.id}`}
                          onClick={(e) => e.stopPropagation()}
                          className="font-medium text-[var(--text-primary)] hover:text-[var(--accent-text)]"
                        >
                          {deal.name}
                        </Link>
                        {deal.description && (
                          <div className="max-w-md truncate text-xs text-[var(--text-muted)]">{deal.description}</div>
                        )}
                      </td>
                      <td className="px-4 py-2.5 text-sm text-[var(--text-secondary)]">{deal.company_name ?? "—"}</td>
                      <td className="px-4 py-2.5 text-sm text-[var(--text-secondary)]">{deal.sector ?? "—"}</td>
                      <td className="px-4 py-2.5">
                        <StageBadge status={deal.status} />
                      </td>
                      <td className="px-4 py-2.5 mono text-sm text-[var(--text-secondary)]">{deal.document_count}</td>
                      <td className="px-4 py-2.5 mono text-sm text-[var(--text-secondary)]">{deal.analysis_count}</td>
                      <td className="px-4 py-2.5 mono text-sm text-[var(--text-secondary)]">{deal.member_count}</td>
                      <td className="px-4 py-2.5 mono text-xs text-[var(--text-muted)]">
                        {new Date(deal.created_at).toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" })}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </Layout>
  );
}
