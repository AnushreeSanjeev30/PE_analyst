// Types and calls for the diligence layer: dashboards, the EBITDA bridge, red flags,
// questions for management and exports. Amounts are single currency units unless noted.
import { client } from "./api";
import type { DealStatus } from "./types";

export type Locator = Record<string, unknown>;

// ---------------------------------------------------------------------------
// Dashboards
// ---------------------------------------------------------------------------

export interface ProgressStep {
  key: string;
  label: string;
  done: number;
  total: number;
  tab: string;
}

export interface FigureCell {
  value: number | null;
  basis: string | null;
  status: string;
  document_name: string;
  locator: Locator;
}

export interface FigureRow {
  metric: string;
  label: string;
  values: Record<string, FigureCell>;
}

export interface BridgeHeadline {
  period_label: string;
  base: number | null;
  management_adjusted: number | null;
  diligence_adjusted: number | null;
  management_adjustments_total: number | null;
  pending_count: number;
  pending_total: number;
  decided_count: number;
  items: number;
  adjustments_pct_of_base: number | null;
  base_margin: number | null;
  diligence_margin: number | null;
}

export interface DealSummary {
  deal_id: string;
  name: string;
  company_name: string | null;
  sector: string | null;
  status: DealStatus;
  currency: string | null;
  scale: string;
  documents: { total: number; processed: number; in_progress: number; failed: number; by_type: Record<string, number> };
  facts: { total: number; pending: number; accepted: number; corrected: number; rejected: number };
  discrepancies: { open: number; resolved: number };
  flags: { high: number; medium: number; low: number; open: number; confirmed: number; dismissed: number };
  top_flags: RedFlag[];
  bridge: BridgeHeadline | null;
  questions: { total: number; open: number; open_high: number; draft: number; sent: number; answered: number };
  periods: string[];
  key_figures: FigureRow[];
  progress: ProgressStep[];
  progress_ratio: number | null;
  last_activity: string | null;
}

export interface DealRow {
  deal_id: string;
  name: string;
  company_name: string | null;
  status: DealStatus;
  documents: number;
  facts_pending: number;
  open_discrepancies: number;
  high_flags: number;
  open_flags: number;
  pending_adjustments: number;
  open_questions: number;
  period_label: string | null;
  management_adjusted: number | null;
  diligence_adjusted: number | null;
  currency: string | null;
  progress_ratio: number | null;
  last_activity: string | null;
}

export interface Overview {
  totals: {
    deals: number;
    documents: number;
    facts_pending: number;
    open_discrepancies: number;
    high_flags: number;
    pending_adjustments: number;
    open_questions: number;
  };
  by_stage: Partial<Record<DealStatus, number>>;
  deals: DealRow[];
  attention: { deal_id: string; deal_name: string; severity: string; title: string; detail: string; code: string }[];
  activity: {
    id: number;
    deal_id: string | null;
    deal_name: string | null;
    actor_email: string | null;
    verb: string;
    details: Record<string, unknown> | null;
    created_at: string;
  }[];
}

export async function getOverview(): Promise<Overview> {
  const { data } = await client.get<Overview>("/overview");
  return data;
}

export async function getDealSummary(dealId: string): Promise<DealSummary> {
  const { data } = await client.get<DealSummary>(`/deal-rooms/${dealId}/summary`);
  return data;
}

// ---------------------------------------------------------------------------
// EBITDA bridge
// ---------------------------------------------------------------------------

export interface SourceRef {
  document_id: string;
  document_name: string;
  document_type: string | null;
  locator: Locator;
}

export interface Mention extends SourceRef {
  excerpt: string;
  amount_match: boolean;
}

export interface ItemSource extends SourceRef {
  adjustment_id: string;
  label: string;
  reported_amount: number;
  raw_text: string;
  scale: string | null;
  value: number | null;
  confidence: number;
}

export interface DecisionRecord {
  id: number;
  action: string;
  amount: number | null;
  label: string | null;
  category: string | null;
  note: string | null;
  decided_by: string;
  created_at: string;
}

export type ItemState = "pending" | "accepted" | "adjusted" | "rejected" | "added";

export interface BridgeItem {
  key: string;
  label: string;
  category: string;
  category_label: string;
  category_source: string;
  scrutiny: "high" | "medium" | "low";
  origin: "management" | "analyst";
  sources: ItemSource[];
  management_amount: number | null;
  consistent: boolean;
  missing_from: string[];
  state: ItemState;
  diligence_amount: number | null;
  note: string | null;
  history: DecisionRecord[];
  mentions: Mention[];
}

export interface SourceBridge extends SourceRef {
  bridge_id: string;
  primary: boolean;
  start_label: string;
  start_value: number | null;
  end_label: string;
  end_value: number | null;
  adjustments_total: number | null;
  scale: string | null;
  foots: boolean;
  footing_difference: number | null;
}

export interface PeriodBridge {
  period_label: string;
  scale: string | null;
  currency: string | null;
  base: { value: number; reason: string; source: SourceRef | null; fact_id: string | null } | null;
  sources: SourceBridge[];
  items: BridgeItem[];
  management_adjusted: number | null;
  management_adjustments_total: number | null;
  diligence_adjustments_total: number;
  diligence_adjusted: number | null;
  pending_total: number;
  pending_count: number;
  decided_count: number;
  revenue: number | null;
  base_margin: number | null;
  management_margin: number | null;
  diligence_margin: number | null;
  adjustments_pct_of_base: number | null;
  notes: string[];
}

export interface DealBridge {
  periods: PeriodBridge[];
  categories: Record<string, string>;
}

export interface DecisionRequest {
  period_label: string;
  action: "accept" | "adjust" | "reject" | "add" | "recategorize";
  item_key?: string;
  amount?: number;
  label?: string;
  category?: string;
  note?: string;
}

export async function getBridge(dealId: string): Promise<DealBridge> {
  const { data } = await client.get<DealBridge>(`/deal-rooms/${dealId}/ebitda-bridge`);
  return data;
}

export async function decideAdjustment(dealId: string, request: DecisionRequest): Promise<DealBridge> {
  const { data } = await client.post<DealBridge>(`/deal-rooms/${dealId}/ebitda-bridge/decisions`, request);
  return data;
}

// ---------------------------------------------------------------------------
// Red flags
// ---------------------------------------------------------------------------

export type Severity = "high" | "medium" | "low";

export interface RedFlag {
  signature: string;
  code: string;
  category: string;
  severity: Severity;
  title: string;
  detail: string;
  rule: string;
  period_label: string | null;
  metrics: Record<string, number | null>;
  evidence: { document_id: string; document_name: string; locator: Locator; excerpt: string }[];
  status: "open" | "confirmed" | "dismissed";
  review_note: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
}

export async function listRedFlags(dealId: string): Promise<RedFlag[]> {
  const { data } = await client.get<RedFlag[]>(`/deal-rooms/${dealId}/red-flags`);
  return data;
}

export async function reviewRedFlag(
  dealId: string,
  signature: string,
  status: RedFlag["status"],
  note?: string,
): Promise<RedFlag> {
  const { data } = await client.post<RedFlag>(`/deal-rooms/${dealId}/red-flags/${signature}/review`, {
    status,
    note: note || null,
  });
  return data;
}

// ---------------------------------------------------------------------------
// Questions for management
// ---------------------------------------------------------------------------

export const QUESTION_TOPICS = ["revenue", "earnings", "adjustments", "cash", "debt", "customers", "data", "other"] as const;
export const QUESTION_PRIORITIES = ["high", "medium", "low"] as const;
export const QUESTION_STATUSES = ["draft", "ready", "sent", "answered", "closed", "dismissed"] as const;
export type QuestionStatus = (typeof QUESTION_STATUSES)[number];

export interface Question {
  id: string;
  source_kind: string;
  source_ref: Record<string, unknown>;
  topic: string;
  priority: Severity;
  text: string;
  generated_text: string | null;
  edited: boolean;
  evidence: { document_id?: string; document_name?: string; locator?: Locator; excerpt?: string }[];
  status: QuestionStatus;
  answer: string | null;
  answered_at: string | null;
  stale: boolean;
  created_at: string;
  updated_at: string;
}

export async function listQuestions(dealId: string): Promise<Question[]> {
  const { data } = await client.get<Question[]>(`/deal-rooms/${dealId}/questions`);
  return data;
}

export async function generateQuestions(dealId: string): Promise<{ created: number; questions: Question[] }> {
  const { data } = await client.post<{ created: number; questions: Question[] }>(
    `/deal-rooms/${dealId}/questions/generate`,
  );
  return data;
}

export async function createQuestion(
  dealId: string,
  fields: { text: string; topic: string; priority: string },
): Promise<Question> {
  const { data } = await client.post<Question>(`/deal-rooms/${dealId}/questions`, fields);
  return data;
}

export async function updateQuestion(
  questionId: string,
  fields: Partial<Pick<Question, "text" | "topic" | "priority" | "status" | "answer">>,
): Promise<Question> {
  const { data } = await client.patch<Question>(`/questions/${questionId}`, fields);
  return data;
}

// ---------------------------------------------------------------------------
// Exports
// ---------------------------------------------------------------------------

/** Fetches a server-built file with the auth header and saves it under the server's name. */
export async function downloadFile(path: string, params: Record<string, string> = {}, fallback = "export"): Promise<void> {
  const response = await client.get<Blob>(path, { params, responseType: "blob" });
  const disposition = String(response.headers["content-disposition"] ?? "");
  const filename = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? fallback;
  const url = URL.createObjectURL(response.data);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export const DEAL_EXPORTS = [
  { key: "workbook", label: "Diligence workbook (.xlsx)", path: "exports/workbook", params: {} },
  { key: "report-pdf", label: "Screening report (PDF)", path: "exports/screening-report", params: { format: "pdf" } },
  { key: "report-docx", label: "Screening report (Word)", path: "exports/screening-report", params: { format: "docx" } },
  { key: "questions-docx", label: "Questions for management (Word)", path: "exports/questions", params: { format: "docx" } },
] as const;

// ---------------------------------------------------------------------------
// Display helpers
// ---------------------------------------------------------------------------

export const SEVERITY_TONE: Record<string, { bg: string; fg: string; label: string }> = {
  high: { bg: "var(--status-critical-bg)", fg: "var(--status-critical-fg)", label: "High" },
  medium: { bg: "var(--status-warning-bg)", fg: "var(--status-warning-fg)", label: "Medium" },
  low: { bg: "var(--neutral-bg)", fg: "var(--text-secondary)", label: "Low" },
};

export function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export function when(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString(undefined, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}
