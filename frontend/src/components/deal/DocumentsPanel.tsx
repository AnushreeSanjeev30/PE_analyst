// The deal's documents: upload, file a private document into the deal, open or remove one.
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ACCEPTED_DOCUMENT_TYPES, assignDocumentDealRoom, uploadDocument } from "../../lib/api";
import type { DocumentSummary } from "../../lib/types";
import { Empty, Tone} from "./shared";
import { when } from "../../lib/diligence";

const STATUS_TONE = {
  queued: ["neutral", "Queued"],
  processing: ["info", "Reading"],
  processed: ["good", "Read"],
  failed: ["critical", "Failed"],
} as const;

export function DocumentsPanel({
  dealId,
  documents,
  privateDocuments,
  run,
}: {
  dealId: string;
  documents: DocumentSummary[];
  privateDocuments: DocumentSummary[];
  run: (action: () => Promise<unknown>, done?: string) => Promise<void>;
}) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);

  async function handleUpload(files: FileList | null) {
    if (!files?.length) return;
    setUploading(true);
    await run(async () => {
      // One at a time: each upload is queued for reading before the next starts.
      for (const file of Array.from(files)) {
        await uploadDocument(file, dealId);
      }
    }, `${files.length} document${files.length === 1 ? "" : "s"} uploaded. Figures, bridges and flags update as each one is read.`);
    setUploading(false);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  return (
    <div className="space-y-4">
      <div className="panel flex flex-wrap items-center gap-3 p-4">
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPTED_DOCUMENT_TYPES}
          multiple
          className="hidden"
          onChange={(e) => handleUpload(e.target.files)}
        />
        <button type="button" onClick={() => fileInputRef.current?.click()} disabled={uploading} className="btn btn-primary">
          {uploading ? "Uploading..." : "Upload documents"}
        </button>
        {privateDocuments.length > 0 && (
          <select
            value=""
            onChange={(e) => {
              const id = e.target.value;
              if (id) run(() => assignDocumentDealRoom(id, dealId));
            }}
            className="h-9 rounded border px-2 text-sm"
          >
            <option value="">Add one of your private documents...</option>
            {privateDocuments.map((doc) => (
              <option key={doc.document_id} value={doc.document_id}>
                {doc.display_name}
              </option>
            ))}
          </select>
        )}
        <p className="text-xs text-[var(--text-muted)]">
          CIM, audited accounts, management accounts, adjustment schedules, presentations. PDF (including scans), Excel,
          CSV, PowerPoint and images.
        </p>
      </div>

      {documents.length === 0 ? (
        <Empty>No documents in this deal yet.</Empty>
      ) : (
        <div className="panel overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead className="bg-[var(--surface-2)]">
              <tr className="text-[0.7rem] uppercase text-[var(--text-muted)]">
                <th className="px-4 py-2 text-left">Document</th>
                <th className="px-4 py-2 text-left">Type</th>
                <th className="px-4 py-2 text-left">Status</th>
                <th className="px-4 py-2 text-right">Pages</th>
                <th className="px-4 py-2 text-left">Uploaded</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--gridline)]">
              {documents.map((doc) => {
                const [tone, label] = STATUS_TONE[doc.status] ?? STATUS_TONE.queued;
                return (
                  <tr key={doc.document_id} className="hover:bg-[var(--surface-2)]">
                    <td className="px-4 py-2.5">
                      <Link to={`/documents/${doc.document_id}`} className="font-medium text-[var(--accent-text)] hover:underline">
                        {doc.display_name}
                      </Link>
                      {doc.version > 1 && <span className="mono ml-2 text-xs text-[var(--text-muted)]">v{doc.version}</span>}
                      {doc.warning_count > 0 && (
                        <div className="text-xs text-[var(--status-warning-fg)]">{doc.warning_count} reading warnings</div>
                      )}
                      {doc.error && <div className="text-xs text-[var(--status-critical-fg)]">{doc.error}</div>}
                    </td>
                    <td className="px-4 py-2.5 text-[var(--text-secondary)]">{doc.document_type?.replace(/_/g, " ") ?? "—"}</td>
                    <td className="px-4 py-2.5">
                      <Tone tone={tone}>{label}</Tone>
                    </td>
                    <td className="mono px-4 py-2.5 text-right text-[var(--text-secondary)]">{doc.page_count || "—"}</td>
                    <td className="mono px-4 py-2.5 text-xs text-[var(--text-muted)]">{when(doc.uploaded_at)}</td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        type="button"
                        onClick={() => run(() => assignDocumentDealRoom(doc.document_id, null))}
                        className="text-xs text-[var(--text-muted)] hover:text-[var(--status-critical-fg)]"
                        title="Take this document out of the deal. Only its uploader can do this."
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
