/**
 * PdfReviewPane.tsx
 * Left pane of the split-screen review workspace.
 * Shows the source document via iframe (PDF) or OCR text fallback.
 */

import { useTranslation } from "react-i18next";
import { useEffect, useState } from "react";

interface Props {
  sourceDocumentId: number | null;
  /** S3 / storage URL for the source PDF */
  documentUrl?: string | null;
  /** OCR text fallback */
  ocrText?: string | null;
  filename?: string | null;
}

export function PdfReviewPane({
  sourceDocumentId,
  documentUrl,
  ocrText,
  filename,
}: Props) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<"pdf" | "text">(
    documentUrl ? "pdf" : "text"
  );
  // The preview link arrives after the first render: show the PDF as soon as it does.
  useEffect(() => {
    if (documentUrl) setMode("pdf");
  }, [documentUrl]);

  if (!sourceDocumentId && !documentUrl && !ocrText) {
    return (
      <div className="flex flex-col h-full items-center justify-center text-slate-400 bg-slate-50 rounded-xl border border-slate-200">
        <svg
          className="w-12 h-12 mb-3 opacity-40"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={1.5}
            d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
          />
        </svg>
        <p className="text-sm font-medium">{t("workflows.noSourceDocument")}</p>
        <p className="text-xs mt-1">{t("workflows.noSourceDocumentHint")}</p>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full rounded-xl border border-slate-200 overflow-hidden bg-white">
      {/* Toolbar */}
      <div className="flex items-center justify-between px-4 py-2 border-b border-slate-100 bg-slate-50 flex-shrink-0">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium text-slate-700 truncate max-w-xs" dir="auto">
            {filename || t("workflows.sourceDocument")}
          </span>
          {sourceDocumentId && (
            <span className="text-xs text-slate-600">#{sourceDocumentId}</span>
          )}
        </div>
        <div className="flex items-center gap-1">
          {documentUrl && (
            <button
              type="button"
              aria-pressed={mode === "pdf"}
              onClick={() => setMode("pdf")}
              className={`px-2.5 py-1 rounded text-xs font-medium transition-colors ${
                mode === "pdf"
                  ? "bg-primary-800 text-white"
                  : "text-slate-600 hover:bg-slate-200"
              }`}
            >
              PDF
            </button>
          )}
          {ocrText && (
            <button
              type="button"
              aria-pressed={mode === "text"}
              onClick={() => setMode("text")}
              className={`px-2.5 py-1 rounded text-xs font-medium transition-colors ${
                mode === "text"
                  ? "bg-primary-800 text-white"
                  : "text-slate-600 hover:bg-slate-200"
              }`}
            >
              {t("workflows.text")}
            </button>
          )}
          {documentUrl && (
            <a
              href={documentUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="ms-1 px-2 py-1 rounded text-xs text-slate-600 hover:bg-slate-200 transition-colors"
              title={t("workflows.openInNewTab")}
              aria-label={t("workflows.openInNewTab")}
            >
              <span aria-hidden="true">↗</span>
            </a>
          )}
        </div>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-hidden">
        {mode === "pdf" && documentUrl ? (
          <iframe
            id="source-document-iframe"
            src={documentUrl}
            className="w-full h-full border-0"
            title={filename || t("workflows.sourceDocument")}
          />
        ) : (
          <div className="h-full overflow-y-auto p-4">
            {ocrText ? (
              <pre className="whitespace-pre-wrap text-sm text-slate-700 font-mono leading-relaxed" dir="auto">
                {ocrText}
              </pre>
            ) : (
              <p className="text-sm text-slate-600 italic">{t("documentViewer.ocrNotAvailable")}</p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
