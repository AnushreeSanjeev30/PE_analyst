import axios, { AxiosError } from "axios";
import type {
  AnalysisComparison,
  DealAnalysisRecord,
  DealAnalysisRequest,
  DealAnalysisSummary,
  DealRoomDetail,
  DealRoomMember,
  DealRoomSummary,
  DealStatus,
  ActivityEvent,
  Discrepancy,
  DiscrepancyResolution,
  Fact,
  FactDetail,
  ReconcileSummary,
  SuggestedInputs,
  DocumentIntelligenceReport,
  DocumentStatus,
  DocumentSummary,
  Organization,
  RAGAnswer,
  RAGQueryRequest,
  SensitivityGrid,
  SensitivityRequest,
  Token,
  UnifiedDealReport,
  UserPublic,
} from "./types";

// Override with VITE_API_BASE_URL in frontend/.env.local, e.g. when port 8000 is taken.
export const API_BASE_URL: string =
  import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";

const TOKEN_STORAGE_KEY = "pe_analyst_token";

// In-memory copy avoids a localStorage read on every request; localStorage keeps
// the session alive across a page reload.
let inMemoryToken: string | null = localStorage.getItem(TOKEN_STORAGE_KEY);

export function getToken(): string | null {
  return inMemoryToken;
}

export function setToken(token: string | null): void {
  inMemoryToken = token;
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

// The organization requests act in (sent as X-Organization-Id). Unset means the server's
// default: the first organization the user joined.
const ORGANIZATION_STORAGE_KEY = "pe_analyst_org";

export function getActiveOrganization(): string | null {
  try {
    return localStorage.getItem(ORGANIZATION_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setActiveOrganization(organizationId: string | null): void {
  try {
    if (organizationId) localStorage.setItem(ORGANIZATION_STORAGE_KEY, organizationId);
    else localStorage.removeItem(ORGANIZATION_STORAGE_KEY);
  } catch {
    // Storage unavailable (private mode): requests fall back to the default organization.
  }
}

// Fired on a 401 so the app shell can redirect to /login without this module
// needing to import React Router directly.
type UnauthorizedListener = () => void;
let unauthorizedListener: UnauthorizedListener | null = null;
export function onUnauthorized(listener: UnauthorizedListener): void {
  unauthorizedListener = listener;
}

export const client = axios.create({ baseURL: API_BASE_URL });

client.interceptors.request.use((config) => {
  const token = getToken();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  const organization = getActiveOrganization();
  if (organization) {
    config.headers["X-Organization-Id"] = organization;
  }
  return config;
});

client.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    if (error.response?.status === 401) {
      setToken(null);
      setActiveOrganization(null);
      unauthorizedListener?.();
    }
    // Removed from the selected organization: fall back to the default one next time.
    const detail = (error.response?.data as { detail?: unknown } | undefined)?.detail;
    if (error.response?.status === 403 && detail === "You are not a member of that organization") {
      setActiveOrganization(null);
    }
    return Promise.reject(error);
  },
);

export function extractErrorMessage(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = (error.response?.data as { detail?: unknown } | undefined)?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      // FastAPI/Pydantic validation errors: a list of {loc, msg, type}.
      return detail
        .map((item) => (typeof item === "object" && item && "msg" in item ? String((item as { msg: unknown }).msg) : JSON.stringify(item)))
        .join("; ");
    }
    if (error.message) return error.message;
  }
  if (error instanceof Error) return error.message;
  return "An unexpected error occurred.";
}

// ---------------------------------------------------------------------------
// Auth
// ---------------------------------------------------------------------------

export async function registerUser(email: string, password: string): Promise<UserPublic> {
  const { data } = await client.post<UserPublic>("/auth/register", { email, password });
  return data;
}

export async function login(email: string, password: string): Promise<Token> {
  const form = new URLSearchParams();
  form.set("username", email);
  form.set("password", password);
  const { data } = await client.post<Token>("/auth/token", form, {
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
  });
  return data;
}

// ---------------------------------------------------------------------------
// Documents
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Organizations and health
// ---------------------------------------------------------------------------

export async function listOrganizations(): Promise<Organization[]> {
  const { data } = await client.get<Organization[]>("/organizations");
  return data;
}

/** True when the API answers its health check. Never throws. */
export async function checkHealth(): Promise<boolean> {
  try {
    const origin = API_BASE_URL.replace(/\/api\/v1\/?$/, "");
    const { data } = await axios.get<{ status: string }>(`${origin}/health`, { timeout: 5000 });
    return data.status === "ok";
  } catch {
    return false;
  }
}

/** File types the server processes; the server checks content, this only filters the picker. */
export const ACCEPTED_DOCUMENT_TYPES = ".pdf,.xlsx,.xlsm,.xls,.csv,.pptx,.png,.jpg,.jpeg,.tif,.tiff";

/**
 * Uploads a document and waits until it is processed. Pass dealRoomId to file it in a deal,
 * sharing it with that deal's team. ``onStatus`` hears each status while processing runs.
 * Resolves with the final status (``duplicate`` is true when the same file was already
 * uploaded); rejects with the reason when processing fails.
 */
export async function uploadDocument(
  file: File,
  dealRoomId?: string,
  onStatus?: (status: DocumentStatus) => void,
): Promise<DocumentStatus> {
  const form = new FormData();
  form.append("file", file);
  if (dealRoomId) form.append("deal_room_id", dealRoomId);
  const { data } = await client.post<DocumentStatus>("/documents", form, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  onStatus?.(data);
  const final = await waitForDocument(data.document_id, onStatus);
  return { ...final, duplicate: data.duplicate };
}

export async function getDocumentStatus(documentId: string): Promise<DocumentStatus> {
  const { data } = await client.get<DocumentStatus>(`/documents/${documentId}/status`);
  return data;
}

/** Polls until the document is processed (resolves) or failed (rejects with the reason). */
export async function waitForDocument(
  documentId: string,
  onStatus?: (status: DocumentStatus) => void,
  { intervalMs = 1500, timeoutMs = 10 * 60 * 1000 } = {},
): Promise<DocumentStatus> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const status = await getDocumentStatus(documentId);
    onStatus?.(status);
    if (status.status === "processed") return status;
    if (status.status === "failed") {
      throw new Error(status.error || "Processing failed.");
    }
    if (Date.now() > deadline) {
      throw new Error("Processing is taking longer than expected. Check the document list later.");
    }
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
}

/** Documents the user may read; pass dealRoomId to list one deal's documents only. */
export async function listDocuments(dealRoomId?: string): Promise<DocumentSummary[]> {
  const { data } = await client.get<DocumentSummary[]>("/documents", {
    params: dealRoomId ? { deal_room_id: dealRoomId } : undefined,
  });
  return data;
}

/** The original PDF. Fetched as a blob because the request needs the auth header. */
export async function fetchDocumentFile(documentId: string): Promise<Blob> {
  const { data } = await client.get<Blob>(`/documents/${documentId}/file`, { responseType: "blob" });
  return data;
}

/** Files a document in a deal, or takes it out of its deal with null. */
export async function assignDocumentDealRoom(documentId: string, dealRoomId: string | null): Promise<DocumentSummary> {
  const { data } = await client.put<DocumentSummary>(`/documents/${documentId}/deal-room`, {
    deal_room_id: dealRoomId,
  });
  return data;
}

// ---------------------------------------------------------------------------
// Deal rooms
// ---------------------------------------------------------------------------

/** Deals the user can open; archived deals only when asked for. */
export async function listDealRooms(includeArchived = false): Promise<DealRoomSummary[]> {
  const { data } = await client.get<DealRoomSummary[]>("/deal-rooms", {
    params: includeArchived ? { include_archived: true } : undefined,
  });
  return data;
}

export interface DealFields {
  name?: string;
  description?: string | null;
  company_name?: string | null;
  sector?: string | null;
  status?: DealStatus;
}

export async function createDealRoom(fields: DealFields & { name: string }): Promise<DealRoomDetail> {
  const { data } = await client.post<DealRoomDetail>("/deal-rooms", fields);
  return data;
}

/** Only the fields given are changed. */
export async function updateDealRoom(roomId: string, fields: DealFields): Promise<DealRoomDetail> {
  const { data } = await client.patch<DealRoomDetail>(`/deal-rooms/${roomId}`, fields);
  return data;
}

export async function setDealArchived(roomId: string, archived: boolean): Promise<DealRoomDetail> {
  const { data } = await client.post<DealRoomDetail>(
    `/deal-rooms/${roomId}/${archived ? "archive" : "reopen"}`,
  );
  return data;
}

export async function getDealActivity(roomId: string, limit = 50): Promise<ActivityEvent[]> {
  const { data } = await client.get<ActivityEvent[]>(`/deal-rooms/${roomId}/activity`, { params: { limit } });
  return data;
}

export async function getDealRoom(roomId: string): Promise<DealRoomDetail> {
  const { data } = await client.get<DealRoomDetail>(`/deal-rooms/${roomId}`);
  return data;
}

export async function deleteDealRoom(roomId: string): Promise<void> {
  await client.delete(`/deal-rooms/${roomId}`);
}

export async function addDealRoomMember(roomId: string, email: string): Promise<DealRoomMember> {
  const { data } = await client.post<DealRoomMember>(`/deal-rooms/${roomId}/members`, { email });
  return data;
}

export async function removeDealRoomMember(roomId: string, userId: string): Promise<void> {
  await client.delete(`/deal-rooms/${roomId}/members/${userId}`);
}

export async function getDocument(documentId: string): Promise<DocumentIntelligenceReport> {
  const { data } = await client.get<DocumentIntelligenceReport>(`/documents/${documentId}`);
  return data;
}

// ---------------------------------------------------------------------------
// RAG
// ---------------------------------------------------------------------------

export async function queryRag(request: RAGQueryRequest): Promise<RAGAnswer> {
  const { data } = await client.post<RAGAnswer>("/rag/query", request);
  return data;
}

// ---------------------------------------------------------------------------
// Deals
// ---------------------------------------------------------------------------

/** Runs an analysis and waits for it. Prefer startAnalysis: a narrated run can take minutes. */
export async function analyzeDeal(request: DealAnalysisRequest): Promise<UnifiedDealReport> {
  const { data } = await client.post<UnifiedDealReport>("/deals/analyze", request);
  return data;
}

/** Starts an analysis in the background; poll getAnalysis(id) until it completes or fails. */
export async function startAnalysis(request: DealAnalysisRequest): Promise<DealAnalysisSummary> {
  const { data } = await client.post<DealAnalysisSummary>("/deals/analyses", request);
  return data;
}

/** Analyses the user may read; pass dealRoomId to list one deal's analyses only. */
export async function listAnalyses(dealRoomId?: string): Promise<DealAnalysisSummary[]> {
  const { data } = await client.get<DealAnalysisSummary[]>("/deals/analyses", {
    params: dealRoomId ? { deal_room_id: dealRoomId } : undefined,
  });
  return data;
}

/** Proposes financials and valuation assumptions from documents, for the analyst to confirm. */
export async function suggestInputs(documentIds: string[]): Promise<SuggestedInputs> {
  const { data } = await client.post<SuggestedInputs>("/deals/suggest-inputs", { document_ids: documentIds });
  return data;
}

export type ExportFormat = "pdf" | "docx";

/**
 * Downloads a server-built PDF or Word file and saves it under the name the server gives it.
 * Fetched as a blob because the request needs the auth header a plain link cannot send.
 */
export async function downloadExport(
  path: string,
  format: ExportFormat,
  params: Record<string, string> = {},
): Promise<void> {
  const response = await client.get<Blob>(path, { params: { ...params, format }, responseType: "blob" });
  const disposition = String(response.headers["content-disposition"] ?? "");
  const filename = /filename="?([^";]+)"?/.exec(disposition)?.[1] ?? `report.${format}`;
  const url = URL.createObjectURL(response.data);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** What changed between two saved runs, in the inputs and in the outcome. */
export async function compareAnalyses(baseId: string, otherId: string): Promise<AnalysisComparison> {
  const { data } = await client.get<AnalysisComparison>("/deals/analyses/compare", {
    params: { base: baseId, other: otherId },
  });
  return data;
}

export async function getAnalysis(analysisId: string): Promise<DealAnalysisRecord> {
  const { data } = await client.get<DealAnalysisRecord>(`/deals/analyses/${analysisId}`);
  return data;
}

export async function deleteAnalysis(analysisId: string): Promise<void> {
  await client.delete(`/deals/analyses/${analysisId}`);
}

export async function sensitivityGrid(request: SensitivityRequest): Promise<SensitivityGrid> {
  const { data } = await client.post<SensitivityGrid>("/deals/sensitivity", request);
  return data;
}

// ---------------------------------------------------------------------------
// Evidence: facts, reviews, discrepancies
// ---------------------------------------------------------------------------

export async function listDealFacts(dealId: string): Promise<Fact[]> {
  const { data } = await client.get<Fact[]>(`/deal-rooms/${dealId}/facts`);
  return data;
}

export async function getFact(factId: string): Promise<FactDetail> {
  const { data } = await client.get<FactDetail>(`/facts/${factId}`);
  return data;
}

export async function reviewFact(
  factId: string,
  review: { action: "accept" | "correct" | "reject"; corrected_value?: number; reason?: string },
): Promise<FactDetail> {
  const { data } = await client.post<FactDetail>(`/facts/${factId}/reviews`, review);
  return data;
}

export async function listDiscrepancies(dealId: string): Promise<Discrepancy[]> {
  const { data } = await client.get<Discrepancy[]>(`/deal-rooms/${dealId}/discrepancies`);
  return data;
}

export async function reconcileDeal(dealId: string): Promise<ReconcileSummary> {
  const { data } = await client.post<ReconcileSummary>(`/deal-rooms/${dealId}/reconcile`);
  return data;
}

export async function resolveDiscrepancy(
  discrepancyId: string,
  resolution: DiscrepancyResolution,
  note: string,
): Promise<Discrepancy> {
  const { data } = await client.post<Discrepancy>(`/discrepancies/${discrepancyId}/resolve`, {
    resolution,
    note,
  });
  return data;
}

