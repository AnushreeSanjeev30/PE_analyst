import type { DealStatus } from "./types";

/** Deal stages in pipeline order, with how they read. Mirrors DEAL_STATUSES on the server. */
export const DEAL_STAGES: { value: DealStatus; label: string }[] = [
  { value: "screening", label: "Screening" },
  { value: "diligence", label: "Diligence" },
  { value: "ic_review", label: "IC review" },
  { value: "closed_won", label: "Closed won" },
  { value: "closed_lost", label: "Closed lost" },
];

export function stageLabel(status: DealStatus): string {
  return DEAL_STAGES.find((stage) => stage.value === status)?.label ?? status;
}

/** Activity verbs as sentences ("deal.member_added" -> "added a team member"). */
export function describeActivity(verb: string, details: Record<string, unknown> | null): string {
  const d = details ?? {};
  switch (verb) {
    case "deal.created":
      return "created the deal";
    case "deal.updated":
      return `updated ${Object.keys(d).map((key) => key.replace("_", " ")).join(", ") || "the deal"}`;
    case "deal.status_changed": {
      const change = d.status as { from?: DealStatus; to?: DealStatus } | undefined;
      return change?.to ? `moved the deal to ${stageLabel(change.to)}` : "changed the stage";
    }
    case "deal.archived":
      return "archived the deal";
    case "deal.reopened":
      return "reopened the deal";
    case "deal.member_added":
      return `added ${String(d.email ?? "a team member")}`;
    case "deal.member_removed":
      return d.reason ? `removed a member (${String(d.reason)})` : "removed a team member";
    case "deal.member_left":
      return "left the deal";
    case "document.uploaded":
      return `uploaded ${String(d.file_name ?? "a document")}${Number(d.version) > 1 ? ` (v${d.version})` : ""}`;
    case "document.processed":
      return `finished reading a document${d.document_type ? ` (${String(d.document_type).replace(/_/g, " ")})` : ""}`;
    case "document.processing_failed":
      return "could not read a document";
    case "document.filed":
      return "filed a document in the deal";
    case "document.removed_from_deal":
      return "removed a document from the deal";
    case "document.reclassified":
      return `changed a document's type to ${String(d.to ?? "").replace(/_/g, " ")}`;
    case "fact.accepted":
      return `accepted ${String(d.metric ?? "a figure").replace(/_/g, " ")} ${String(d.period ?? "")}`;
    case "fact.corrected":
      return `corrected ${String(d.metric ?? "a figure").replace(/_/g, " ")} ${String(d.period ?? "")} (${String(d.from)} → ${String(d.to)})`;
    case "fact.rejected":
      return `rejected ${String(d.metric ?? "a figure").replace(/_/g, " ")} ${String(d.period ?? "")}`;
    case "discrepancy.opened":
      return `found documents disagreeing on ${String(d.metric ?? "").replace(/_/g, " ")} ${String(d.period ?? "")}`;
    case "discrepancy.reopened":
      return `reopened a discrepancy on ${String(d.metric ?? "").replace(/_/g, " ")} ${String(d.period ?? "")}`;
    case "discrepancy.resolved":
      return `resolved the discrepancy on ${String(d.metric ?? "").replace(/_/g, " ")} ${String(d.period ?? "")}`;
    case "adjustment.accept":
    case "adjustment.accepted":
      return `accepted an EBITDA adjustment${d.item ? ` (${String(d.item)})` : ""}`;
    case "adjustment.adjust":
    case "adjustment.adjusted":
      return `changed the amount of an EBITDA adjustment${d.item ? ` (${String(d.item)})` : ""}`;
    case "adjustment.reject":
    case "adjustment.rejected":
      return `rejected an EBITDA adjustment${d.item ? ` (${String(d.item)})` : ""}`;
    case "adjustment.add":
    case "adjustment.added":
      return `added a diligence adjustment${d.item ? ` (${String(d.item)})` : ""}`;
    case "adjustment.recategorize":
    case "adjustment.recategorized":
      return "recategorized an EBITDA adjustment";
    case "red_flag.confirmed":
      return `confirmed a red flag${d.title ? `: ${String(d.title)}` : ""}`;
    case "red_flag.dismissed":
      return `dismissed a red flag${d.title ? `: ${String(d.title)}` : ""}`;
    case "red_flag.open":
    case "red_flag.reopened":
      return "reopened a red flag";
    case "questions.generated":
      return `drafted ${String(d.created ?? "")} questions for management`.replace("  ", " ");
    case "question.created":
      return "added a question for management";
    case "question.updated":
      return "edited a question for management";
    case "question.answered":
      return "recorded management's answer to a question";
    default:
      if (verb.startsWith("adjustment.")) return "reviewed an EBITDA adjustment";
      if (verb.startsWith("red_flag.")) return "reviewed a red flag";
      if (verb.startsWith("question.")) return "updated a question for management";
      return verb.replace(/[._]/g, " ");
  }
}
