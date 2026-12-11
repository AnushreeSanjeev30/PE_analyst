// The application shell: top bar (product, breadcrumb, jump-to, organization, theme, user),
// grouped sidebar, and a terminal-style status bar with live API health.
import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import {
  checkHealth,
  getActiveOrganization,
  listOrganizations,
  setActiveOrganization,
} from "../lib/api";
import { getTheme, setTheme } from "../lib/theme";
import type { Theme } from "../lib/theme";
import type { Organization } from "../lib/types";
import { CommandPalette } from "./CommandPalette";
import { BrandMark, StatusDot } from "./ui";

const NAV_SECTIONS = [
  {
    label: "Workspace",
    items: [
      { to: "/deals", label: "Deals", end: false },
      { to: "/documents", label: "Documents", end: false },
    ],
  },
  {
    label: "Analysis",
    items: [
      { to: "/analysis/new", label: "New analysis", end: true },
      { to: "/analyses", label: "Saved analyses", end: false },
      { to: "/sensitivity", label: "Sensitivity", end: true },
    ],
  },
];

function breadcrumb(pathname: string): string[] {
  if (/^\/deals\/[^/]+\/evidence/.test(pathname)) return ["Workspace", "Deals", "Deal", "Figures"];
  if (pathname.startsWith("/deals/")) return ["Workspace", "Deals", "Deal"];
  if (pathname.startsWith("/deals")) return ["Workspace", "Deals"];
  if (pathname.startsWith("/documents/")) return ["Workspace", "Documents", "Document"];
  if (pathname.startsWith("/documents")) return ["Workspace", "Documents"];
  if (pathname.startsWith("/analysis/new")) return ["Analysis", "New"];
  if (pathname.startsWith("/analyses/compare")) return ["Analysis", "Compare"];
  if (pathname.startsWith("/analyses/")) return ["Analysis", "Report"];
  if (pathname.startsWith("/analyses")) return ["Analysis", "Saved"];
  if (pathname.startsWith("/sensitivity")) return ["Analysis", "Sensitivity"];
  return [];
}

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

function OrganizationSwitcher({ organizations, activeId }: { organizations: Organization[]; activeId: string | null }) {
  if (organizations.length === 0) return null;
  if (organizations.length === 1) {
    return (
      <span className="hidden max-w-48 truncate text-sm text-[var(--text-secondary)] md:inline" title="Organization">
        {organizations[0].name}
      </span>
    );
  }
  return (
    <select
      aria-label="Organization"
      value={activeId ?? organizations[0].id}
      onChange={(event) => {
        setActiveOrganization(event.target.value);
        // Every page loads its data for the active organization on mount; reload so nothing
        // from the previous organization stays on screen.
        window.location.reload();
      }}
      className="h-8 max-w-52 rounded border px-2 text-sm"
    >
      {organizations.map((organization) => (
        <option key={organization.id} value={organization.id}>
          {organization.name}
        </option>
      ))}
    </select>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const { email, logout } = useAuth();
  const { pathname } = useLocation();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [theme, setThemeState] = useState<Theme>(getTheme());
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [apiUp, setApiUp] = useState<boolean | null>(null);

  useEffect(() => {
    listOrganizations()
      .then(setOrganizations)
      .catch(() => setOrganizations([]));
  }, []);

  useEffect(() => {
    let cancelled = false;
    const probe = () =>
      checkHealth().then((up) => {
        if (!cancelled) setApiUp(up);
      });
    probe();
    const timer = window.setInterval(probe, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const toggleTheme = useCallback(() => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    setTheme(next);
    setThemeState(next);
  }, [theme]);

  const storedId = getActiveOrganization();
  const active = organizations.find((org) => org.id === storedId) ?? organizations[0] ?? null;
  const crumbs = breadcrumb(pathname);

  return (
    <div className="flex h-screen flex-col bg-[var(--page-plane)]">
      <header className="flex h-12 shrink-0 items-center gap-4 border-b border-[var(--border-hairline)] bg-[var(--surface-1)] pr-3">
        <div className="flex h-full w-56 shrink-0 items-center gap-2.5 border-r border-[var(--border-hairline)] px-4">
          <BrandMark />
          <div className="leading-tight">
            <div className="text-sm font-semibold text-[var(--text-primary)]">Deal Intelligence</div>
            <div className="mono text-[0.65rem] tracking-wider text-[var(--text-muted)]">PE · DILIGENCE</div>
          </div>
        </div>
        <nav aria-label="Breadcrumb" className="eyebrow hidden truncate lg:block">
          {crumbs.join("  /  ")}
        </nav>
        <div className="flex-1" />
        <button
          type="button"
          onClick={() => setPaletteOpen(true)}
          className="hidden h-8 w-64 items-center justify-between gap-3 whitespace-nowrap rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-3 text-sm text-[var(--text-muted)] hover:border-[var(--baseline)] sm:flex"
        >
          <span className="truncate">Jump to...</span>
          <span className="kbd whitespace-nowrap">{isMac ? "⌘K" : "Ctrl K"}</span>
        </button>
        <OrganizationSwitcher organizations={organizations} activeId={active?.id ?? null} />
        <button
          type="button"
          onClick={toggleTheme}
          className="btn btn-ghost h-8 px-2.5 mono text-xs"
          aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
          title={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
        >
          {theme === "dark" ? "LIGHT" : "DARK"}
        </button>
        <div className="flex items-center gap-2 border-l border-[var(--border-hairline)] pl-3">
          <span className="hidden max-w-48 truncate text-sm text-[var(--text-secondary)] md:inline" title={email ?? undefined}>
            {email ?? "Signed in"}
          </span>
          <button type="button" onClick={logout} className="btn btn-ghost h-8 px-2.5 text-xs">
            Log out
          </button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <aside className="w-56 shrink-0 overflow-y-auto border-r border-[var(--border-hairline)] bg-[var(--surface-1)] py-4">
          {NAV_SECTIONS.map((section) => (
            <div key={section.label} className="mb-5">
              <div className="eyebrow px-4 pb-1.5">{section.label}</div>
              {section.items.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  className={({ isActive }) =>
                    `mx-2 flex items-center rounded border-l-2 px-3 py-1.5 text-sm transition-colors ${
                      isActive
                        ? "border-[var(--accent-text)] bg-[var(--accent-soft)] font-medium text-[var(--text-primary)]"
                        : "border-transparent text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                    }`
                  }
                >
                  {item.label}
                </NavLink>
              ))}
            </div>
          ))}
        </aside>

        <main className="min-w-0 flex-1 overflow-y-auto px-8 py-7">{children}</main>
      </div>

      <footer className="flex h-7 shrink-0 items-center gap-5 border-t border-[var(--border-hairline)] bg-[var(--surface-1)] px-4 mono text-[0.7rem] text-[var(--text-muted)]">
        <StatusDot tone={apiUp === null ? "neutral" : apiUp ? "good" : "critical"}>
          {apiUp === null ? "API CHECKING" : apiUp ? "API CONNECTED" : "API UNREACHABLE"}
        </StatusDot>
        {active && (
          <>
            <span className="truncate">ORG {active.name.toUpperCase()}</span>
            <span>ROLE {active.role.toUpperCase()}</span>
          </>
        )}
        <span className="flex-1" />
        <span className="hidden sm:inline">{isMac ? "⌘K" : "CTRL K"} JUMP</span>
      </footer>

      {paletteOpen && <CommandPalette onClose={() => setPaletteOpen(false)} />}
    </div>
  );
}
