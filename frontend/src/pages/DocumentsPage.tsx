import { useCallback, useEffect, useRef, useState } from "react";
import type { DragEvent } from "react";
import { Link } from "react-router-dom";
import { Layout } from "../components/Layout";
import { ACCEPTED_DOCUMENT_TYPES, extractErrorMessage, listDocuments, uploadDocument } from "../lib/api";
import type { DocumentProcessingStatus, DocumentSummary } from "../lib/types";

/** How each classified document type reads in the table. */
const DOCUMENT_TYPE_LABELS: Record<string, string> = {
  cim: "CIM",
  annual_report: "Annual report",
  audited_financials: "Audited financials",
  historical_financials: "Historical financials",
  management_accounts: "Management accounts",
  management_adjustment_schedule: "EBITDA adjustment schedule",
  management_presentation: "Management presentation",
  financial_model: "Financial model",
  customer_data: "Customer data",
  legal_contract: "Legal contract",
  other: "Other",
};

const STATUS_STYLES: Record<DocumentProcessingStatus, string> = {
  queued: "text-[var(--text-muted)]",
  processing: "text-[var(--accent-text)]",
  processed: "text-[var(--text-secondary)]",
  failed: "text-[var(--status-critical)]",
};

export function DocumentsPage() {
  const [documents, setDocuments] = useState<DocumentSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadNote, setUploadNote] = useState<string | null>(null);
  const [progress, setProgress] = useState<string>("Uploading...");
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const refresh = useCallback(() => {
    setError(null);
    listDocuments()
      .then(setDocuments)
      .catch((err) => setError(extractErrorMessage(err)));
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  async function handleFiles(files: FileList | null) {
    const file = files?.[0];
    if (!file) return;
    setUploadError(null);
    setUploadNote(null);
    setProgress("Uploading...");
    setUploading(true);
    try {
      const result = await uploadDocument(file, undefined, (status) => {
        setProgress(status.status === "processing" ? "Extracting..." : "Queued for extraction...");
        refresh();
      });
      if (result.duplicate) {
        setUploadNote(`This file was already uploaded as ${result.file_name}; showing that document.`);
      }
    } catch (err) {
      setUploadError(extractErrorMessage(err));
    } finally {
      refresh();
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragOver(false);
    handleFiles(event.dataTransfer.files);
  }

  return (
    <Layout>
      <div className="max-w-5xl">
        <h1 className="page-title">Document Library</h1>
        <p className="mt-1 text-sm text-[var(--text-secondary)]">
          Upload annual reports, CIMs, or other deal PDFs for extraction. Every extracted claim is
          traced back to a page and confidence score.
        </p>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={handleDrop}
          onClick={() => fileInputRef.current?.click()}
          className={`mt-6 cursor-pointer rounded-lg border-2 border-dashed px-6 py-10 text-center transition-colors ${
            dragOver ? "border-[var(--accent)] bg-[var(--seq-100)]" : "border-[var(--baseline)] bg-[var(--surface-1)]"
          }`}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept={ACCEPTED_DOCUMENT_TYPES}
            className="hidden"
            onChange={(e) => handleFiles(e.target.files)}
          />
          <p className="text-sm font-medium text-[var(--text-primary)]">
            {uploading ? progress : "Drag & drop a document here, or click to browse"}
          </p>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            PDF (including scans), Excel (XLSX, XLS), CSV, or an image of a document (PNG, JPEG, TIFF)
          </p>
        </div>
        {uploadError && <p className="mt-2 text-sm text-[var(--status-critical)]">{uploadError}</p>}
        {uploadNote && <p className="mt-2 text-sm text-[var(--text-secondary)]">{uploadNote}</p>}

        <div className="mt-8">
          {error && <p className="text-sm text-[var(--status-critical)]">{error}</p>}
          {documents === null && !error && (
            <p className="text-sm text-[var(--text-muted)]">Loading documents...</p>
          )}
          {documents && documents.length === 0 && (
            <p className="text-sm text-[var(--text-muted)]">No documents uploaded yet.</p>
          )}
          {documents && documents.length > 0 && (
            <div className="overflow-hidden rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-1)]">
              <table className="min-w-full divide-y divide-[var(--gridline)]">
                <thead className="bg-[var(--page-plane)]">
                  <tr>
                    <th className="px-4 py-2 text-left text-xs font-semibold text-[var(--text-muted)] uppercase">File</th>
                    <th className="px-4 py-2 text-left text-xs font-semibold text-[var(--text-muted)] uppercase">Type</th>
                    <th className="px-4 py-2 text-left text-xs font-semibold text-[var(--text-muted)] uppercase">Status</th>
                    <th className="px-4 py-2 text-left text-xs font-semibold text-[var(--text-muted)] uppercase">Pages</th>
                    <th className="px-4 py-2 text-left text-xs font-semibold text-[var(--text-muted)] uppercase">Risk factors</th>
                    <th className="px-4 py-2 text-left text-xs font-semibold text-[var(--text-muted)] uppercase">Warnings</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--gridline)]">
                  {documents.map((doc) => (
                    <tr key={doc.document_id} className="hover:bg-[var(--surface-2)]">
                      <td className="px-4 py-3 text-sm">
                        {doc.status === "processed" ? (
                          <Link
                            to={`/documents/${doc.document_id}`}
                            className="font-medium text-[var(--accent-text)] hover:underline"
                          >
                            {doc.display_name || doc.file_name}
                          </Link>
                        ) : (
                          <span className="font-medium text-[var(--text-primary)]">
                            {doc.display_name || doc.file_name}
                          </span>
                        )}
                        {doc.version > 1 && (
                          <span className="ml-2 text-xs text-[var(--text-muted)]">v{doc.version}</span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-sm text-[var(--text-secondary)]">
                        {doc.document_type ? DOCUMENT_TYPE_LABELS[doc.document_type] ?? doc.document_type : "—"}
                      </td>
                      <td className="px-4 py-3 text-sm">
                        <span className={STATUS_STYLES[doc.status]} title={doc.error ?? undefined}>
                          {doc.status === "failed" ? "Failed" : doc.status.charAt(0).toUpperCase() + doc.status.slice(1)}
                        </span>
                        {doc.status === "failed" && doc.error && (
                          <p className="mt-0.5 max-w-xs text-xs text-[var(--status-critical)]">{doc.error}</p>
                        )}
                      </td>
                      <td className="px-4 py-3 text-sm text-[var(--text-secondary)] tabular-nums">{doc.page_count}</td>
                      <td className="px-4 py-3 text-sm text-[var(--text-secondary)] tabular-nums">{doc.risk_factor_count}</td>
                      <td className="px-4 py-3 text-sm tabular-nums">
                        {doc.warning_count > 0 ? (
                          <span className="text-[var(--status-serious)]">{doc.warning_count}</span>
                        ) : (
                          <span className="text-[var(--text-muted)]">0</span>
                        )}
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
