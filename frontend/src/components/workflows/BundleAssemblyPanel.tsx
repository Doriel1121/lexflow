/**
 * BundleAssemblyPanel.tsx
 * Shows court bundle assembly status, progress checklist,
 * and download links for final bundle and chunks.
 */

import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";
import { CourtBundleSummary, Workflow } from "../../services/workflows";
import workflowsApi from "../../services/workflows";
import { useSnackbar } from "../../context/SnackbarContext";
import { getApiErrorMessage } from "../../lib/apiError";

interface Props {
  workflow: Workflow;
  bundle: CourtBundleSummary | null;
  onBundleUpdated?: (bundle: CourtBundleSummary) => void;
}

/** Stage keys under workflows.bundle.stages.* in the locale files. */
const ASSEMBLY_STAGES = [
  "resolveDraft",
  "renderPdf",
  "collectAttachments",
  "normalizePdfs",
  "applyRedactions",
  "tableOfContents",
  "mergeDocuments",
  "pagination",
  "validateSize",
  "splitChunks",
  "persistManifest",
];

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function BundleAssemblyPanel({ workflow, bundle, onBundleUpdated }: Props) {
  const { t } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [chunks, setChunks] = useState<any[]>([]);
  const [chunksLoaded, setChunksLoaded] = useState(false);

  const canAssemble =
    workflow.status === "APPROVED_FOR_ASSEMBLY" ||
    workflow.status === "ASSEMBLY_FAILED";

  const handleAssemble = useCallback(async () => {
    if (!workflow.active_draft_id) return;
    setLoading(true);
    try {
      let b = bundle;
      if (!b) {
        b = await workflowsApi.createBundle(workflow.id, {
          approved_draft_id: workflow.active_draft_id,
          max_chunk_bytes: 25 * 1024 * 1024,
        });
        onBundleUpdated?.(b);
      }
      const updated = await workflowsApi.assembleBundle(b.id);
      onBundleUpdated?.(updated);
    } finally {
      setLoading(false);
    }
  }, [workflow, bundle, onBundleUpdated]);

  // The download endpoint is authorized; fetch it through the shared client
  // instead of linking to the API directly.
  // TODO(backend): /v1/bundles/{id}/download currently returns the artifact's
  // stored `storage_url` (may be long-lived). Switch to a short-lived signed
  // URL like documents' download-url before enabling legal workflows.
  const handleDownload = useCallback(async () => {
    if (!bundle) return;
    setDownloading(true);
    try {
      const { download_url, filename } = await workflowsApi.getBundleDownload(bundle.id);
      const anchor = document.createElement("a");
      anchor.href = download_url;
      anchor.download = filename || `bundle-${bundle.id}.pdf`;
      anchor.rel = "noopener";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("workflows.bundle.downloadFailed")), { type: "error" });
    } finally {
      setDownloading(false);
    }
  }, [bundle, showSnackbar, t]);

  const handleLoadChunks = useCallback(async () => {
    if (!bundle) return;
    try {
      const c = await workflowsApi.getBundleChunks(bundle.id);
      setChunks(c);
      setChunksLoaded(true);
    } catch {
      // ignore
    }
  }, [bundle]);

  const showPanel =
    canAssemble ||
    workflow.status === "ASSEMBLING_BUNDLE" ||
    workflow.status === "READY_FOR_COURT_SUBMISSION" ||
    !!bundle;

  if (!showPanel) return null;

  return (
    <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100 bg-slate-50 flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold text-slate-700 uppercase tracking-wide">
            {t("workflows.bundle.title")}
          </h2>
          {bundle && (
            <p className="text-xs text-slate-600 mt-0.5">
              {t("workflows.bundle.number", { id: bundle.id })} ·{" "}
              <span
                className={
                  bundle.status === "READY"
                    ? "text-emerald-600 font-medium"
                    : bundle.status === "FAILED"
                    ? "text-red-600 font-medium"
                    : bundle.status === "ASSEMBLING"
                    ? "text-blue-600 font-medium"
                    : "text-slate-600"
                }
              >
                {t(`workflows.bundle.status.${bundle.status}`, { defaultValue: bundle.status })}
              </span>{" "}
              · {t("workflows.bundle.maxPerChunk", { size: formatBytes(bundle.max_chunk_bytes) })}
            </p>
          )}
        </div>
        {canAssemble && (
          <button
            id="bundle-assemble-btn"
            type="button"
            onClick={handleAssemble}
            disabled={loading}
            className="px-4 py-2 rounded-lg bg-primary-800 text-white text-sm font-medium hover:bg-primary-900 disabled:opacity-50 transition-colors"
          >
            {loading
              ? t("workflows.starting")
              : bundle?.status === "FAILED"
              ? t("workflows.bundle.retry")
              : t("workflows.bundle.start")}
          </button>
        )}
      </div>

      <div className="p-4 space-y-4">
        {/* Assembly stages checklist */}
        <div>
          <p className="text-xs font-medium text-slate-600 uppercase tracking-wide mb-2">
            {t("workflows.bundle.stagesTitle")}
          </p>
          <ul className="space-y-1.5">
            {ASSEMBLY_STAGES.map((stage, idx) => {
              const isAssembling =
                bundle?.status === "ASSEMBLING" ||
                workflow.status === "ASSEMBLING_BUNDLE";
              const isReady = bundle?.status === "READY";
              const completed = isReady;
              const active =
                isAssembling &&
                !isReady &&
                idx < Math.floor((Date.now() / 800) % ASSEMBLY_STAGES.length);

              return (
                <li
                  key={stage}
                  className={`flex items-center gap-2 text-sm ${
                    completed
                      ? "text-emerald-700"
                      : active
                      ? "text-blue-700"
                      : "text-slate-500"
                  }`}
                >
                  <span className="text-base leading-none" aria-hidden="true">
                    {completed ? "✅" : active ? "⚙️" : "○"}
                  </span>
                  <span>{t(`workflows.bundle.stages.${stage}`)}</span>
                </li>
              );
            })}
          </ul>
        </div>

        {/* Error display */}
        {bundle?.error && (
          <div className="rounded-lg bg-red-50 border border-red-200 p-3">
            <p className="text-sm font-medium text-red-700 mb-1">
              {t("workflows.bundle.failed")}
            </p>
            <pre className="text-xs text-red-600 whitespace-pre-wrap">
              {JSON.stringify(bundle.error, null, 2)}
            </pre>
          </div>
        )}

        {/* Manifest summary */}
        {bundle?.manifest && Object.keys(bundle.manifest).length > 0 && (
          <div className="rounded-lg bg-slate-50 border border-slate-200 p-3">
            <p className="text-sm font-medium text-slate-700 mb-1">{t("workflows.bundle.manifest")}</p>
            <pre className="text-xs text-slate-600 whitespace-pre-wrap overflow-auto max-h-40">
              {JSON.stringify(bundle.manifest, null, 2)}
            </pre>
          </div>
        )}

        {/* Download final bundle */}
        {bundle?.status === "READY" && bundle.final_artifact_id && (
          <div className="flex flex-wrap gap-2">
            <button
              id="download-bundle-link"
              type="button"
              onClick={handleDownload}
              disabled={downloading}
              className="flex items-center gap-2 px-4 py-2 rounded-lg bg-emerald-700 text-white text-sm font-medium hover:bg-emerald-800 disabled:opacity-50 transition-colors"
            >
              <span aria-hidden="true">↓</span> {t("workflows.bundle.download")}
            </button>

            {!chunksLoaded ? (
              <button
                type="button"
                onClick={handleLoadChunks}
                className="px-4 py-2 rounded-lg border border-slate-200 text-slate-600 text-sm font-medium hover:bg-slate-50 transition-colors"
              >
                {t("workflows.bundle.showChunks")}
              </button>
            ) : null}
          </div>
        )}

        {/* Chunks list */}
        {chunksLoaded && chunks.length > 0 && (
          <div>
            <p className="text-xs font-medium text-slate-600 uppercase tracking-wide mb-2">
              {t("workflows.bundle.chunks", { count: chunks.length })}
            </p>
            <div className="space-y-1">
              {chunks.map((chunk) => (
                <div
                  key={chunk.id}
                  className="flex items-center justify-between text-sm py-1.5 px-2 rounded hover:bg-slate-50"
                >
                  <span className="text-slate-700">{chunk.label}</span>
                  <span className="text-slate-600 text-xs">
                    {t("workflows.bundle.pages", { start: chunk.page_start, end: chunk.page_end })}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
