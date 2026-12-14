// Ctrl/Cmd+K: jump to any page, deal or document by typing part of its name.
// It is mounted only while open, so each opening starts empty, and deals and documents are
// loaded fresh for the active organization.
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { listDealRooms, listDocuments } from "../lib/api";

interface Item {
  id: string;
  group: "Pages" | "Deals" | "Documents";
  label: string;
  hint?: string;
  to: string;
}

const PAGES: Item[] = [
  { id: "p-overview", group: "Pages", label: "Overview", hint: "Dashboard", to: "/overview" },
  { id: "p-deals", group: "Pages", label: "Deals", hint: "Pipeline", to: "/deals" },
  { id: "p-docs", group: "Pages", label: "Documents", hint: "Library and uploads", to: "/documents" },
  { id: "p-analyses", group: "Pages", label: "Valuation runs", hint: "LBO / DCF", to: "/analyses" },
  { id: "p-new", group: "Pages", label: "New valuation run", to: "/analysis/new" },
  { id: "p-sens", group: "Pages", label: "Sensitivity explorer", to: "/sensitivity" },
];

export function CommandPalette({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [records, setRecords] = useState<Item[]>([]);

  useEffect(() => {
    let cancelled = false;
    Promise.allSettled([listDealRooms(), listDocuments()]).then(([deals, documents]) => {
      if (cancelled) return;
      const items: Item[] = [];
      if (deals.status === "fulfilled") {
        for (const deal of deals.value) {
          items.push({
            id: `d-${deal.id}`,
            group: "Deals",
            label: deal.name,
            hint: deal.company_name ?? undefined,
            to: `/deals/${deal.id}`,
          });
        }
      }
      if (documents.status === "fulfilled") {
        for (const doc of documents.value) {
          items.push({
            id: `f-${doc.document_id}`,
            group: "Documents",
            label: doc.display_name || doc.file_name,
            hint: doc.status === "processed" ? undefined : doc.status,
            to: `/documents/${doc.document_id}`,
          });
        }
      }
      setRecords(items);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const results = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const all = [...PAGES, ...records];
    const matched = needle
      ? all.filter((item) => `${item.label} ${item.hint ?? ""}`.toLowerCase().includes(needle))
      : all;
    return matched.slice(0, 40);
  }, [query, records]);

  function choose(item: Item | undefined) {
    if (!item) return;
    onClose();
    navigate(item.to);
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "Escape") onClose();
    else if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((index) => Math.min(index + 1, results.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => Math.max(index - 1, 0));
    } else if (event.key === "Enter") {
      event.preventDefault();
      choose(results[active]);
    }
  }

  let lastGroup = "";
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-[var(--overlay)] px-4 pt-[12vh]"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Jump to"
    >
      <div
        className="panel w-full max-w-xl overflow-hidden shadow-2xl"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={onKeyDown}
      >
        <div className="flex items-center gap-2 border-b border-[var(--border-hairline)] px-3">
          <span className="mono text-[var(--text-muted)]">&gt;</span>
          <input
            ref={inputRef}
            autoFocus
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(0);
            }}
            placeholder="Jump to a page, deal or document..."
            className="w-full border-0 !bg-transparent py-3 text-sm outline-none focus-visible:outline-none"
            role="combobox"
            aria-expanded="true"
            aria-controls="command-results"
            aria-activedescendant={results[active]?.id}
          />
          <span className="kbd">esc</span>
        </div>
        <ul id="command-results" role="listbox" className="max-h-[50vh] overflow-y-auto py-1">
          {results.length === 0 && (
            <li className="px-4 py-6 text-center text-sm text-[var(--text-muted)]">No matches</li>
          )}
          {results.map((item, index) => {
            const header = item.group !== lastGroup ? item.group : null;
            lastGroup = item.group;
            return (
              <li key={item.id}>
                {header && <div className="eyebrow px-4 pb-1 pt-3">{header}</div>}
                <div
                  id={item.id}
                  role="option"
                  aria-selected={index === active}
                  onMouseEnter={() => setActive(index)}
                  onClick={() => choose(item)}
                  className={`mx-1 flex cursor-pointer items-center justify-between rounded px-3 py-1.5 text-sm ${
                    index === active
                      ? "bg-[var(--accent-soft)] text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)]"
                  }`}
                >
                  <span className="truncate">{item.label}</span>
                  {item.hint && (
                    <span className="ml-3 shrink-0 mono text-xs text-[var(--text-muted)]">{item.hint}</span>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
