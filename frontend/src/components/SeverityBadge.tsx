// Status colours are reserved for state (never reused for chart series) and always paired with
// a text label, so the meaning never depends on colour alone. Tokens keep both themes readable.
type Tone = "good" | "warning" | "serious" | "critical" | "neutral";

const TONE_STYLE: Record<Tone, { bg: string; fg: string }> = {
  good: { bg: "var(--status-good-bg)", fg: "var(--status-good-fg)" },
  warning: { bg: "var(--status-warning-bg)", fg: "var(--status-warning-fg)" },
  serious: { bg: "var(--status-serious-bg)", fg: "var(--status-serious-fg)" },
  critical: { bg: "var(--status-critical-bg)", fg: "var(--status-critical-fg)" },
  neutral: { bg: "var(--neutral-bg)", fg: "var(--neutral-fg)" },
};

const LEVEL_TONE: Record<string, Tone> = {
  Low: "good",
  Moderate: "warning",
  High: "serious",
  Critical: "critical",
  Clear: "good",
  Caution: "warning",
  Veto: "critical",
  Conditional: "warning",
  BUY: "good",
  HOLD: "warning",
  REJECT: "critical",
};

export function SeverityBadge({ level }: { level: string }) {
  const style = TONE_STYLE[LEVEL_TONE[level] ?? "neutral"];
  return (
    <span className="badge" style={{ backgroundColor: style.bg, color: style.fg }}>
      {level}
    </span>
  );
}
