// Mirrors the FastAPI backend's JSON contract field-for-field (snake_case kept
// intentionally so shapes can be compared directly against the Python source).
// See: src/pe_analyst/{auth,document_intelligence,rag,deals}/* and src/agents/*, src/lbo/*.

// ---------------------------------------------------------------------------
// Auth
// ---------------------------------------------------------------------------

export interface UserPublic {
  id: string;
  email: string;
  role: string;
}

export interface Token {
  access_token: string;
  token_type: string;
}

// ---------------------------------------------------------------------------
// Document intelligence
// ---------------------------------------------------------------------------

export interface SourceReference {
  page_number: number;
  excerpt: string;
  confidence: number;
}

export type SectionKind =
  | "income_statement"
  | "balance_sheet"
  | "cash_flow_statement"
  | "risk_factors"
  | "notes"
  | "management_discussion"
  | "other"
  | string;

export interface DocumentSection {
  kind: SectionKind;
  title: string;
  pages: number[];
  references: SourceReference[];
}

export interface StatementLineItem {
  statement: SectionKind;
  label: string;
  raw_values: string[];
  parsed_values: (number | null)[];
  source: SourceReference;
}

export interface ExtractedRiskFactor {
  title: string;
  text: string;
  source: SourceReference;
}

export interface ExtractedNote {
  title: string;
  text: string;
  source: SourceReference;
}

export interface IndustryEvidence {
  topic: string;
  source: string;
  page_number: number;
  excerpt: string;
  claim: string;
  confidence: number;
}

export interface DocumentIntelligenceReport {
  document_id: string;
  file_name: string;
  page_count: number;
  sections: DocumentSection[];
  statement_line_items: StatementLineItem[];
  risk_factors: ExtractedRiskFactor[];
  notes: ExtractedNote[];
  management_discussion: SourceReference[];
  industry_evidence: IndustryEvidence[];
  warnings: string[];
}

export interface DocumentSummary {
  document_id: string;
  file_name: string;
  /** file_name without the storage prefix: what to show people. */
  display_name: string;
  page_count: number;
  risk_factor_count: number;
  warning_count: number;
  /** The deal this document is filed in; null when private to its uploader. */
  deal_room_id: string | null;
  uploaded_at: string | null;
  /** Counts above are zero until the document is processed. */
  status: DocumentProcessingStatus;
  error: string | null;
  document_type: string | null;
  version: number;
  family_id: string | null;
}

export type DocumentProcessingStatus = "queued" | "processing" | "processed" | "failed";

/** Where a document is in processing, and what it was classified as. */
export interface DocumentStatus {
  document_id: string;
  file_name: string;
  status: DocumentProcessingStatus;
  error: string | null;
  /** True when the same content was already uploaded; that document is returned. */
  duplicate: boolean;
  version: number;
  family_id: string;
  mime_type: string | null;
  size_bytes: number | null;
  page_count: number;
  document_type: string | null;
  classification_method: "rules" | "llm" | "analyst" | null;
  classification: Record<string, unknown> | null;
  deal_room_id: string | null;
  uploaded_at: string | null;
  processed_at: string | null;
}

// ---------------------------------------------------------------------------
// Deal rooms (a deal and its team)
// ---------------------------------------------------------------------------

export interface DealRoomMember {
  user_id: string;
  email: string;
  role: "owner" | "member";
}

export type DealStatus = "screening" | "diligence" | "ic_review" | "closed_won" | "closed_lost";

export interface DealRoomSummary {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  company_name: string | null;
  sector: string | null;
  status: DealStatus;
  archived_at: string | null;
  owner_id: string;
  created_at: string;
  /** True when the signed-in user may rename the deal, change its team or delete it. */
  can_manage: boolean;
  document_count: number;
  analysis_count: number;
  member_count: number;
}

export interface DealRoomDetail extends DealRoomSummary {
  members: DealRoomMember[];
}

// ---------------------------------------------------------------------------
// RAG
// ---------------------------------------------------------------------------

export interface Citation {
  document_id: string;
  page_number: number;
  excerpt: string;
  score: number;
}

export interface RAGAnswer {
  answer: string;
  citations: Citation[];
  confidence: number;
  warnings: string[];
}

export interface RAGQueryRequest {
  question: string;
  document_id?: string | null;
}

// ---------------------------------------------------------------------------
// Deal analysis - request
// ---------------------------------------------------------------------------

export interface FinancialStatementInput {
  revenue: number;
  cost_of_goods_sold: number;
  ebitda: number;
  ebit: number;
  net_income: number;
  operating_cash_flow: number;
  capital_expenditure: number;
  total_assets: number;
  shareholders_equity: number;
  total_debt: number;
  interest_expense: number;
  current_assets: number;
  inventory: number;
  current_liabilities: number;
}

export interface PeerInput {
  name: string;
  enterprise_value: number;
  market_cap: number;
  revenue: number;
  ebitda: number;
  net_income: number;
  book_value: number;
}

/** The analyst's valuation decisions. Rates are decimals (0.08 = 8%). */
export interface ValuationAssumptionInputs {
  revenue_growth: number;
  ebit_margin: number;
  ebitda_margin: number;
  tax_rate: number;
  capex_pct_revenue: number;
  nwc_pct_revenue: number;
  cash: number;
  debt: number;
  shares_outstanding: number;
  current_price_per_share?: number | null;
  entry_multiple: number;
  exit_multiple: number;
  holding_period: number;
  peers: PeerInput[];
  peer_tickers: string[];
}

export interface SuggestionCitation {
  document_id: string;
  source: string;
  page_number: number;
  excerpt: string;
}

export type SuggestionBasis = "Document" | "Calculated" | "Default" | "Needs input";

/** A proposed value for one input, and where it came from. */
export interface Suggestion {
  field: string;
  label: string;
  value: number | string | null;
  basis: SuggestionBasis;
  note: string;
  citation: SuggestionCitation | null;
}

export interface SuggestedInputs {
  current_financials: Partial<FinancialStatementInput>;
  previous_financials: Partial<FinancialStatementInput>;
  missing_financials: string[];
  financial_sources: SuggestionCitation[];
  warnings: string[];
  assumptions: Suggestion[];
  competitive_position: Suggestion;
  market_growth_pct: Suggestion;
  company_name: Suggestion;
}

export interface DealAnalysisRequest {
  company_name: string;
  // Omit both to have the backend read them from the documents in document_ids.
  current_financials?: FinancialStatementInput | null;
  previous_financials?: FinancialStatementInput | null;
  /** Corrections to figures read from the documents: {current: {...}, previous: {...}}. */
  financial_overrides?: Record<string, Record<string, number>> | null;
  /** Send either valuation_assumptions (preferred) or the raw valuation_inputs. */
  valuation_assumptions?: ValuationAssumptionInputs | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  valuation_inputs?: Record<string, any> | null;
  /** Documents to draw on, most authoritative first. */
  document_ids?: string[];
  competitive_position?: string | null;
  market_growth_pct?: number | null;
  /** File the analysis in a deal, sharing it with that deal's team. */
  deal_room_id?: string | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  risk_inputs?: Record<string, any> | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  industry_inputs?: Record<string, any> | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  due_diligence_inputs?: Record<string, any>[] | null;
  document_id?: string | null;
  industry_name?: string;
}

export interface SensitivityRequest {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  lbo_assumptions: Record<string, any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  operating_projection: Record<string, any>[];
  exit_multiples: number[];
  ebitda_multipliers: number[];
}

// ---------------------------------------------------------------------------
// Deal analysis - response (UnifiedDealReport and everything it nests)
// ---------------------------------------------------------------------------

export type RunStatus = "pending" | "running" | "completed" | "failed" | "skipped";

export interface AgentResponse {
  agent_name: string;
  summary: string;
  confidence: number;
  findings: string[];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  metadata: Record<string, any>;
}

export interface AgentRunRecord {
  stage: string;
  agent_name: string;
  status: RunStatus;
  started_at: string | null;
  completed_at: string | null;
  response: AgentResponse | null;
  error: string | null;
}

// Financial
export type FinancialHealth = "Excellent" | "Good" | "Average" | "Weak" | "Distressed";
export type Trend = "Improving" | "Stable" | "Declining";

export interface FinancialFinding {
  title: string;
  description: string;
  severity: string;
}

export interface MetricScore {
  name: string;
  value: number;
  benchmark: number | null;
  unit: string;
}

export interface FinancialSummary {
  company_name: string;
  health: FinancialHealth;
  trend: Trend;
  confidence: number;
  executive_summary: string;
}

export interface FinancialStrength {
  title: string;
  explanation: string;
}

export interface FinancialWeakness {
  title: string;
  explanation: string;
}

export interface FinancialRecommendation {
  recommendation: string;
  reasoning: string;
}

export interface FinancialReport {
  summary: FinancialSummary;
  findings: FinancialFinding[];
  metrics: MetricScore[];
  strengths: FinancialStrength[];
  weaknesses: FinancialWeakness[];
  recommendation: FinancialRecommendation | null;
}

// Valuation
export type ValuationRecommendation = "Accept" | "Watch" | "Reject" | "Insufficient Data";

export interface ValuationMethod {
  name: string;
  enterprise_value: number | null;
  equity_value: number | null;
  value_per_share: number | null;
  weight: number;
  confidence: number;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  assumptions: Record<string, any>;
}

export interface LBOReturnProfile {
  entry_enterprise_value: number;
  exit_enterprise_value: number;
  exit_equity_value: number;
  irr: number;
  moic: number;
  debt_remaining: number;
  holding_period_years: number;
}

export interface ValuationSummary {
  company_name: string;
  intrinsic_value_per_share: number | null;
  fair_value_per_share: number | null;
  current_price_per_share: number | null;
  upside_downside_pct: number | null;
  margin_of_safety_pct: number | null;
  confidence: number;
  recommendation: ValuationRecommendation;
  executive_summary: string;
}

export interface ValuationFinding {
  title: string;
  description: string;
  severity: string;
}

export interface ScenarioOutcome {
  name: string;
  exit_multiple: number;
  irr: number;
  moic: number;
  exit_equity_value: number;
}

export interface ScenarioAnalysis {
  target_irr: number;
  outcomes: ScenarioOutcome[];
  breakeven_exit_multiple: number | null;
}

export interface ValuationReport {
  summary: ValuationSummary;
  methods: ValuationMethod[];
  lbo_returns: LBOReturnProfile | null;
  scenario_analysis: ScenarioAnalysis | null;
  findings: ValuationFinding[];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  key_assumptions: Record<string, any>;
}

// Risk
export type RiskLevel = "Low" | "Moderate" | "High" | "Critical";

export interface RiskFactor {
  category: string;
  score: number;
  level: RiskLevel;
  rationale: string;
  metric: number | null;
  benchmark: number | null;
}

export interface RiskItem {
  title: string;
  description: string;
  severity: RiskLevel;
  mitigation: string;
}

export interface RiskSummary {
  company_name: string;
  score: number;
  level: RiskLevel;
  confidence: number;
  executive_summary: string;
}

export interface RiskReport {
  summary: RiskSummary;
  factors: RiskFactor[];
  major_risks: RiskItem[];
  mitigations: string[];
  missing_data: string[];
}

// Industry
export type CompetitivePosition = "Leader" | "Strong" | "Neutral" | "Weak";

export interface SourceCitation {
  source: string;
  page_number: number;
  excerpt: string;
  confidence: number;
  /** The uploaded document this came from, so the PDF can be opened at page_number. */
  document_id?: string | null;
}

export interface IndustryFinding {
  title: string;
  analysis: string;
  citations: SourceCitation[];
}

export interface CompetitorProfile {
  name: string;
  market_share_pct: number | null;
  positioning: string;
}

export interface IndustrySummary {
  industry_name: string;
  market_growth_pct: number | null;
  competitive_position: CompetitivePosition;
  confidence: number;
  executive_summary: string;
}

export interface IndustryReport {
  summary: IndustrySummary;
  competitors: CompetitorProfile[];
  findings: IndustryFinding[];
  porter_forces: Record<string, number>;
  management_themes: string[];
  evidence_count: number;
}

// Due diligence
export type RedFlagSeverity = "Low" | "Moderate" | "High" | "Critical";
export type DueDiligenceAssessment = "Clear" | "Caution" | "Critical";

export interface RedFlag {
  title: string;
  category: string;
  severity: RedFlagSeverity;
  rationale: string;
  citation: SourceCitation;
}

export interface DueDiligenceSummary {
  company_name: string;
  assessment: DueDiligenceAssessment;
  red_flag_count: number;
  confidence: number;
  executive_summary: string;
}

export interface DueDiligenceReport {
  summary: DueDiligenceSummary;
  red_flags: RedFlag[];
  items_reviewed: number;
}

// Investment committee (scorecard)
export type CommitteeRecommendation = "BUY" | "HOLD" | "REJECT";

export interface CommitteeVote {
  area: string;
  outcome: string;
  rationale: string;
  weight: number;
}

export interface InvestmentCommitteeSummary {
  company_name: string;
  recommendation: CommitteeRecommendation;
  confidence: number;
  target_price: number | null;
  expected_irr: number | null;
  executive_summary: string;
}

export interface InvestmentCommitteeReport {
  summary: InvestmentCommitteeSummary;
  votes: CommitteeVote[];
  investment_thesis: string[];
  top_risks: string[];
  conditions_precedent: string[];
}

// IC simulation (the debate)
export type PartnerPosition = "Advocate" | "Neutral" | "Oppose";

export interface DealPartnerOpinion {
  position: PartnerPosition;
  thesis: string[];
  rationale: string;
}

export type RiskOfficerVerdict = "Clear" | "Conditional" | "Veto";

export interface RiskOfficerOpinion {
  verdict: RiskOfficerVerdict;
  objections: string[];
  required_conditions: string[];
  rationale: string;
}

export type ValueCreationPotential = "Strong" | "Moderate" | "Limited";

export interface OperatingPartnerOpinion {
  potential: ValueCreationPotential;
  value_levers: string[];
  rationale: string;
}

export interface DissentingView {
  member: string;
  position: string;
  rationale: string;
}

export type DriverDirection = "Supports" | "Against";

/** One factor behind the ruling, what it rests on, and the document passages that back it. */
export interface DecisionDriver {
  area: string;
  direction: DriverDirection;
  weight: number | null;
  statement: string;
  basis: string;
  basis_detail: string;
  evidence: SourceCitation[];
}

export interface DecisionExplanation {
  recommendation: string;
  headline: string;
  deciding_rule: string;
  support_weight: number;
  drivers: DecisionDriver[];
  conditions: string[];
  what_would_change: string[];
  evidence_gaps: string[];
}

export interface ICDecision {
  company_name: string;
  final_recommendation: string;
  unanimous: boolean;
  chair_rationale: string;
  committee_vote: InvestmentCommitteeReport;
  deal_partner: DealPartnerOpinion;
  risk_officer: RiskOfficerOpinion;
  operating_partner: OperatingPartnerOpinion;
  dissent: DissentingView[];
  explanation: DecisionExplanation | null;
}

export interface ScenarioCase {
  name: string;
  probability: number;
  revenue_multiplier: number;
  ebitda_multiplier: number;
  exit_multiple: number;
  irr: number;
  moic: number;
  exit_equity_value: number;
  meets_target: boolean;
}

export interface ScenarioReport {
  summary: {
    company_name: string;
    resilience: "Resilient" | "Balanced" | "Fragile";
    target_irr: number;
    probability_weighted_irr: number;
    probability_weighted_moic: number;
    confidence: number;
    executive_summary: string;
  };
  cases: ScenarioCase[];
  breakeven_exit_multiple: number | null;
  capital_preservation_exit_multiple: number | null;
  probability_of_meeting_target: number;
  downside_capital_loss: boolean;
  sensitivity: SensitivityGrid | null;
  findings: string[];
}

export interface InvestmentMemo {
  company_name: string;
  recommendation: string;
  sections: { heading: string; body: string; bullets: string[] }[];
  llm_draft: string | null;
  llm_warnings: string[];
  markdown: string;
}

/** LLM commentary over an agent's deterministic output (absent when no LLM key is set). */
export interface Narrative {
  agent: string;
  commentary: string;
  key_points: string[];
  provider: string | null;
  model: string | null;
  ungrounded_numbers: string[];
  warnings: string[];
}

export interface UnifiedDealReport {
  run_id: string;
  company_name: string;
  status: RunStatus;
  started_at: string | null;
  completed_at: string | null;
  stages: AgentRunRecord[];
  financial_report: FinancialReport | null;
  valuation_report: ValuationReport | null;
  scenario_report: ScenarioReport | null;
  risk_report: RiskReport | null;
  industry_report: IndustryReport | null;
  due_diligence_report: DueDiligenceReport | null;
  investment_committee_report: InvestmentCommitteeReport | null;
  ic_decision: ICDecision | null;
  investment_memo: InvestmentMemo | null;
  narratives: Record<string, Narrative>;
  final_recommendation: string | null;
  failed_stage: string | null;
  error: string | null;
}

// ---------------------------------------------------------------------------
// Sensitivity grid
// ---------------------------------------------------------------------------

export type AnalysisStatus = "pending" | "running" | "completed" | "failed";

/** A saved analysis as shown in the history list. */
export interface DealAnalysisSummary {
  id: string;
  company_name: string;
  status: AnalysisStatus;
  recommendation: string | null;
  document_id: string | null;
  deal_room_id: string | null;
  owner_id: string | null;
  error: string | null;
  created_at: string;
  completed_at: string | null;
}

// ---------------------------------------------------------------------------
// Comparing two saved analyses
// ---------------------------------------------------------------------------

export interface ComparisonRun {
  id: string;
  company_name: string;
  status: string;
  recommendation: string | null;
  created_at: string;
}

export interface MetricChange {
  key: string;
  label: string;
  unit: "percent" | "multiple" | "number" | "money" | "text";
  base: number | string | null;
  other: number | string | null;
  delta: number | null;
  changed: boolean;
}

export interface DriverChange {
  area: string;
  base_direction: string | null;
  other_direction: string | null;
  base_statement: string | null;
  other_statement: string | null;
  changed: boolean;
}

export interface InputChange {
  path: string;
  /** The input in plain words. */
  label: string;
  base: unknown;
  other: unknown;
}

export interface AnalysisComparison {
  base: ComparisonRun;
  other: ComparisonRun;
  recommendation_changed: boolean;
  summary: string;
  metrics: MetricChange[];
  drivers: DriverChange[];
  input_changes: InputChange[];
  input_changes_truncated: boolean;
}

/** A saved analysis with its report, which is null until the run finishes. */
export interface DealAnalysisRecord extends DealAnalysisSummary {
  report: UnifiedDealReport | null;
}

export interface SensitivityCell {
  exit_multiple: number;
  ebitda_multiplier: number;
  irr: number;
  moic: number;
}

export interface SensitivityGrid {
  exit_multiples: number[];
  ebitda_multipliers: number[];
  cells: SensitivityCell[];
}

// ---------------------------------------------------------------------------
// Organizations
// ---------------------------------------------------------------------------

export interface Organization {
  id: string;
  name: string;
  /** The current user's role here: "owner" | "admin" | "member". */
  role: string;
}

/** Something that happened in a deal: who (actor_id; null for the system) did what, when. */
export interface ActivityEvent {
  id: number;
  actor_id: string | null;
  verb: string;
  object_type: string;
  object_id: string | null;
  details: Record<string, unknown> | null;
  created_at: string;
}

// ---------------------------------------------------------------------------
// Evidence: financial facts, reviews, discrepancies
// ---------------------------------------------------------------------------

export type FactStatus = "pending" | "accepted" | "corrected" | "rejected";

export type SourceLocator =
  | { kind: "pdf_page"; page: number; bbox: Record<string, number | string> | null }
  | { kind: "sheet_range"; sheet: string; range: string }
  | { kind: "image_region"; frame: number; bbox: Record<string, number | string> | null }
  | { kind: "slide"; slide: number; shape: string | null; cell: string | null };

/** One extracted figure. Extraction fields never change; review fields show its current state. */
export interface Fact {
  id: string;
  document_id: string;
  document_name: string;
  document_type: string | null;
  metric: string;
  metric_label: string;
  raw_label: string;
  period_label: string | null;
  period_type: string | null;
  fiscal_year: number | null;
  basis: string | null;
  basis_source: string | null;
  reported_value: number;
  raw_text: string;
  scale: string | null;
  value: number | null;
  currency: string | null;
  status: FactStatus;
  current_value: number | null;
  current_reported_value: number;
  classification: "reported" | "calculated" | "analyst_confirmed";
  method: string;
  confidence: number;
  locator: SourceLocator;
  derived_from: string[] | null;
  formula: string | null;
  review_reason: string | null;
  reviewed_at: string | null;
}

export interface FactReview {
  id: number;
  reviewer_id: string;
  reviewer_email: string | null;
  action: "accept" | "correct" | "reject";
  corrected_value: number | null;
  reason: string | null;
  created_at: string;
}

export interface FactDetail extends Fact {
  history: FactReview[];
}

export type DiscrepancyResolution = "a_correct" | "b_correct" | "both_valid" | "neither";

export interface Discrepancy {
  id: string;
  metric: string;
  metric_label: string;
  period_label: string;
  a: Fact;
  b: Fact;
  value_a: number;
  value_b: number;
  difference: number;
  pct_difference: number | null;
  reasons: { code: string; text: string }[];
  status: "open" | "resolved" | "obsolete";
  resolution: DiscrepancyResolution | null;
  resolution_note: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
  created_at: string;
}

export interface ReconcileSummary {
  open: number;
  resolved: number;
  compared_groups: number;
  gaps: Record<string, number[]>;
  not_comparable: string[];
}

