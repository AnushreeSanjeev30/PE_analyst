// Sign-in and registration frame: what the product does on the left, the form on the right.
// The statements describe only what the software actually does today.
import type { ReactNode } from "react";
import { BrandMark } from "./ui";

const CAPABILITIES = [
  ["01", "Reads CIMs, accounts, scans, Excel and CSV. Every figure keeps its page, cell or region."],
  ["02", "Keeps formulas and saved values apart, and flags totals that no longer add up."],
  ["03", "Runs DCF, comparables, LBO and scenarios in tested, deterministic engines."],
  ["04", "Proposes inputs from the documents; the analyst confirms or corrects them."],
];

export function AuthShell({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return (
    <div className="grid min-h-screen bg-[var(--page-plane)] lg:grid-cols-[1.1fr_1fr]">
      <section className="relative hidden flex-col justify-between overflow-hidden border-r border-[var(--border-hairline)] bg-[var(--surface-1)] p-12 lg:flex">
        {/* Faint ledger grid: the product's subject is rows of figures. */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-60"
          style={{
            backgroundImage:
              "linear-gradient(var(--gridline) 1px, transparent 1px), linear-gradient(90deg, var(--gridline) 1px, transparent 1px)",
            backgroundSize: "100% 36px, 140px 100%",
            maskImage: "linear-gradient(to bottom, black, transparent 85%)",
          }}
        />
        <div className="relative flex items-center gap-3">
          <BrandMark size={28} />
          <div>
            <div className="font-semibold text-[var(--text-primary)]">Deal Intelligence</div>
            <div className="eyebrow">Private equity diligence workspace</div>
          </div>
        </div>
        <div className="relative max-w-lg">
          <h1 className="text-4xl font-semibold leading-tight tracking-tight text-[var(--text-primary)]">
            Fragmented deal documents, turned into figures you can trace.
          </h1>
          <ul className="mt-10 space-y-4">
            {CAPABILITIES.map(([number, text]) => (
              <li key={number} className="flex gap-4 text-sm text-[var(--text-secondary)]">
                <span className="mono text-[var(--accent-text)]">{number}</span>
                <span>{text}</span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative eyebrow">Each organization's documents stay inside that organization.</p>
      </section>

      <section className="flex items-center justify-center px-6 py-12">
        <div className="w-full max-w-sm">
          <div className="mb-8 flex items-center gap-2.5 lg:hidden">
            <BrandMark />
            <span className="font-semibold text-[var(--text-primary)]">Deal Intelligence</span>
          </div>
          <h2 className="text-2xl font-semibold text-[var(--text-primary)]">{title}</h2>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">{subtitle}</p>
          <div className="mt-8">{children}</div>
        </div>
      </section>
    </div>
  );
}

/** A labelled input for the auth forms. */
export function AuthField({
  id,
  label,
  ...input
}: { id: string; label: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <div>
      <label htmlFor={id} className="eyebrow block">
        {label}
      </label>
      <input
        id={id}
        {...input}
        className="mt-1.5 w-full rounded border px-3 py-2 text-sm outline-none focus:border-[var(--focus)]"
      />
    </div>
  );
}
