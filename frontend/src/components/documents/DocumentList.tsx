import React, { useState, useEffect } from "react";
import {
  useFloating,
  autoUpdate,
  offset,
  flip,
  shift,
  useClick,
  useDismiss,
  useRole,
  useInteractions,
} from "@floating-ui/react";
import {
  Search,
  Filter,
  FileText,
  MoreVertical,
  Tag,
  Calendar,
  Trash2,
  Download,
  Share2,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import api from "../../services/api";
import { useSnackbar } from "../../context/SnackbarContext";
import { useConfirm } from "../../context/ConfirmContext";
import { useDocumentWebSocket } from "../../hooks/useDocumentWebSocket";
import { useDocumentUploads } from "../../hooks/useDocumentUploads";
import { useDialogA11y } from "../../hooks/useDialogA11y";
import { usePermissions } from "../../hooks/usePermissions";
import { UploadProgressList } from "./UploadProgressList";
import { downloadDocument, UPLOAD_ACCEPT_ATTR } from "../../services/documents";
import { getApiErrorMessage } from "../../lib/apiError";
import { formatDate } from "../../lib/formatters";
import { documentName } from "../intake/intakeText";

/** "PDF", "DOCX"… shown as a small badge beside the document name. */
const fileExtension = (filename?: string | null) => (filename?.match(/\.([a-z0-9]{2,5})$/i)?.[1] ?? "").toUpperCase();
import { israelLocalToUtcIso, toDate } from "../../lib/datetime";
import { describeFailureReason, isAiDisabledByPolicy } from "../../lib/documentStatus";

interface Document {
  id: number;
  filename: string;
  case_id: number;
  classification: string;
  created_at: string;
  processing_status?: string | null;
  failure_reason?: string | null;
  processing_progress?: number;
  processing_stage?: string;
  embedding_failed_count?: number;
  ai_health?: { analysis?: string; embedding?: string };
  content?: string;
  tags?: { id: number; name: string }[];
}

const getNormalizedStatus = (status: string | undefined | null) => {
  if (!status) return "completed"; // Legacy documents default to completed
  return status.toLowerCase();
};

const getEffectiveStatus = (doc: Document) => {
  const status = getNormalizedStatus(doc.processing_status);
  const stage = (doc.processing_stage || "").toLowerCase();
  if (status !== "failed" && (doc.processing_progress ?? 0) >= 100) return "completed";
  if (status !== "failed" && stage.startsWith("completed")) return "completed";
  return status;
};

const getProcessingStageLabel = (
  stage: string | undefined,
  t: (key: string, defaultValue: string) => string,
) => {
  const normalizedStage = (stage || "").toLowerCase();
  const labels: Record<string, string> = {
    uploaded: t("documentList.stages.uploaded", "Uploaded"),
    processing_ocr: t("documentList.stages.processingOcr", "Extracting text"),
    ocr_completed: t("documentList.stages.ocrCompleted", "Text extracted"),
    fast_metadata_ready: t("documentList.stages.fastMetadataReady", "Reading document"),
    chunking_completed: t("documentList.stages.chunkingCompleted", "Preparing AI search"),
    ai_analysis: t("documentList.stages.aiAnalysis", "Analyzing document"),
    embedding: t("documentList.stages.embedding", "Preparing AI search"),
    ai_search_limit: t("documentList.stages.aiSearchLimit", "AI search limited"),
    completed_without_ai: t("documentList.stages.completedWithoutAi", "Text extracted"),
    completed_embedding_partial: t("documentList.stages.embeddingPartial", "AI search partial"),
    completed_partial: t("documentList.partial", "Partially analyzed"),
    completed: t("status.processed", "Processed"),
  };
  if (labels[normalizedStage]) return labels[normalizedStage];
  if (normalizedStage.includes("limit") || normalizedStage.includes("quota")) {
    return t("documentList.stages.aiSearchLimit", "AI search limited");
  }
  return t("documentList.stages.analyzing", "Analyzing...");
};
const needsAIAnalysis = (doc: Document) => {
  // Check if document is completed but classification indicates AI is pending
  return (
    getEffectiveStatus(doc) === "completed" &&
    (doc.classification === "Text Extracted (AI Pending)" ||
      doc.classification === "Pending Analysis" ||
      doc.processing_stage === "completed_without_ai")
  );
};

const isPartiallyAnalyzed = (doc: Document) =>
  (doc.processing_stage || "").toLowerCase() === "completed_partial";

const embeddingUnavailable = (doc: Document) =>
  doc.processing_stage === "completed_embedding_partial" ||
  (doc.embedding_failed_count ?? 0) > 0 ||
  doc.ai_health?.embedding === "partial";
const DOCUMENT_LIST_CACHE_TTL_MS = 15_000;

type DocumentListCacheEntry = {
  documents: Document[];
  page: number;
  hasMore: boolean;
  expiresAt: number;
};

const documentListResponseCache = new Map<string, DocumentListCacheEntry>();
const documentListRequestCache = new Map<string, Promise<Document[]>>();

const getFreshDocumentListCache = (key: string) => {
  const cached = documentListResponseCache.get(key);
  if (!cached || cached.expiresAt <= Date.now()) return null;
  return cached;
};

export function DocumentList() {
  const navigate = useNavigate();
  // Case titles for the "Case" column (a lawyer knows cases by name, not by number).
  const [caseTitles, setCaseTitles] = useState<Record<number, string>>({});
  useEffect(() => {
    api
      .get<{ id: number; title: string }[]>("/v1/cases/")
      .then(({ data }) => setCaseTitles(Object.fromEntries(data.map((c) => [c.id, c.title]))))
      .catch(() => setCaseTitles({}));
  }, []);
  const { t } = useTranslation();
  const { canWrite } = usePermissions();
  const { showSnackbar } = useSnackbar();
  const { confirm } = useConfirm();
  const initialDocumentListCache = getFreshDocumentListCache("list:0:");
  const [searchTerm, setSearchTerm] = useState("");
  const [semanticSearchActive, setSemanticSearchActive] = useState(false);
  const [isSearching, setIsSearching] = useState(false);
  const [documents, setDocuments] = useState<Document[]>(() => initialDocumentListCache?.documents ?? []);
  const [loading, setLoading] = useState(() => !initialDocumentListCache);
  const [openDropdownId, setOpenDropdownId] = useState<number | null>(null);
  const [dropdownButtonElement, setDropdownButtonElement] =
    useState<HTMLElement | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [newDocsToast, setNewDocsToast] = useState(false);

  // Floating UI Setup
  const { refs, floatingStyles, context } = useFloating({
    open: openDropdownId !== null,
    onOpenChange: (open) => {
      if (!open) setOpenDropdownId(null);
    },
    elements: { reference: dropdownButtonElement },
    middleware: [offset(8), flip({ padding: 8 }), shift({ padding: 8 })],
    whileElementsMounted: autoUpdate,
  });

  const click = useClick(context);
  const dismiss = useDismiss(context);
  const role = useRole(context);
  const { getFloatingProps } = useInteractions([click, dismiss, role]);

  const dropdownButtonRef = React.useRef<HTMLButtonElement>(null);
  const docCountRef = React.useRef<number>(0);
  // Always hold a reference to the current documents array (fixes stale closure bug in polling)
  const documentsRef = React.useRef<Document[]>([]);

  // Filter State
  const [showFilterModal, setShowFilterModal] = useState(false);
  const filterDialogRef = useDialogA11y<HTMLDivElement>(showFilterModal, () => setShowFilterModal(false));
  const [dragActive, setDragActive] = useState(false);
  const [filterStatus, setFilterStatus] = useState<string>(""); // "completed" | "pending" | "processing" | "failed"
  const [filterClassification, setFilterClassification] = useState<string>("");
  const [filterDateFrom, setFilterDateFrom] = useState<string>("");
  const [filterDateTo, setFilterDateTo] = useState<string>("");

  // Infinite Scroll State
  const [page, setPage] = useState(() => initialDocumentListCache?.page ?? 0);
  const [hasMore, setHasMore] = useState(() => initialDocumentListCache?.hasMore ?? true);
  const [fetchingMore, setFetchingMore] = useState(false);
  const limit = 50;
  const observerTarget = React.useRef<HTMLDivElement>(null);
  const listRefreshTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const inFlightListRequestKeyRef = React.useRef<string | null>(null);
  const latestSearchTermRef = React.useRef(searchTerm);
  const latestSemanticSearchRef = React.useRef(semanticSearchActive);
  const hasInitializedSearchEffectRef = React.useRef(false);

  // Keep documentsRef in sync
  useEffect(() => {
    documentsRef.current = documents;
  }, [documents]);

  useEffect(() => {
    latestSearchTermRef.current = searchTerm;
  }, [searchTerm]);

  useEffect(() => {
    latestSemanticSearchRef.current = semanticSearchActive;
  }, [semanticSearchActive]);

  // WebSocket for real-time document updates (replaces polling)
  const { isConnected: wsConnected } = useDocumentWebSocket();

  // Listen for WebSocket events (consolidated handler for both status updates and completion)
  useEffect(() => {
    const handleDocumentProcessed = (event: Event) => {
      const customEvent = event as CustomEvent;
      const { document_id } = customEvent.detail || {};

      if (document_id) {
        setDocuments((prev) =>
          prev.map((doc) =>
            doc.id === document_id
              ? {
                  ...doc,
                  processing_status: "completed",
                  processing_stage: "completed",
                  processing_progress: 100,
                }
              : doc,
          ),
        );
      }

      scheduleListRefresh();
    };

    const handleStatusUpdate = (event: Event) => {
      const customEvent = event as CustomEvent;
      const detail = customEvent.detail || {};
      const documentId = Number(detail.document_id);
      if (!documentId) return;

      if (
        detail.stage !== undefined ||
        detail.progress !== undefined ||
        detail.status !== undefined
      ) {
        setDocuments((prev) =>
          prev.map((d) =>
            d.id !== documentId
              ? d
              : {
                  ...d,
                  processing_status:
                    detail.status ??
                    ((detail.progress > 0 || detail.stage) &&
                    (d.processing_status === "pending" || !d.processing_status)
                      ? "processing"
                      : d.processing_status),
                  processing_progress: detail.progress ?? d.processing_progress,
                  processing_stage: detail.stage ?? d.processing_stage,
                  failure_reason:
                    detail.failure_reason !== undefined ? detail.failure_reason : d.failure_reason,
                },
          ),
        );
        // Terminal states: one debounced list refresh picks up classification/tags.
        if (detail.status === "failed" || String(detail.stage || "").startsWith("completed")) {
          scheduleListRefresh();
        }
        return;
      }

      scheduleListRefresh();
    };

    window.addEventListener("document_processed", handleDocumentProcessed);
    window.addEventListener("document_status_update", handleStatusUpdate);

    return () => {
      window.removeEventListener("document_processed", handleDocumentProcessed);
      window.removeEventListener("document_status_update", handleStatusUpdate);
    };
  }, []);

  // Close dropdown when clicking outside or scrolling
  useEffect(() => {
    const handleClickOutside = () => setOpenDropdownId(null);
    const handleScroll = () => setOpenDropdownId(null);
    document.addEventListener("click", handleClickOutside);
    document.addEventListener("scroll", handleScroll, true); // Use capture phase for nested scrolls
    return () => {
      document.removeEventListener("click", handleClickOutside);
      document.removeEventListener("scroll", handleScroll, true);
    };
  }, []);

  useEffect(() => {
    fetchDocuments();
  }, []);

  // No per-document polling: progress arrives over the WebSocket. When the
  // socket (re)connects we catch up with ONE batched list refresh; while it
  // is down and documents are still processing, a slow single list refresh
  // acts as a fallback.
  const prevWsConnectedRef = React.useRef(wsConnected);
  useEffect(() => {
    const wasConnected = prevWsConnectedRef.current;
    prevWsConnectedRef.current = wsConnected;
    const hasPending = () =>
      documentsRef.current.some((d) => {
        const st = getEffectiveStatus(d);
        return st === "pending" || st === "processing";
      });
    if (wsConnected) {
      if (!wasConnected && hasPending()) scheduleListRefresh();
      return;
    }
    const fallback = setInterval(() => {
      if (hasPending()) scheduleListRefresh();
    }, 30000);
    return () => clearInterval(fallback);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wsConnected]);

  const scheduleListRefresh = () => {
    if (listRefreshTimerRef.current) {
      clearTimeout(listRefreshTimerRef.current);
    }
    listRefreshTimerRef.current = setTimeout(() => {
      fetchDocuments(
        latestSemanticSearchRef.current ? latestSearchTermRef.current : "",
        0,
      );
      listRefreshTimerRef.current = null;
    }, 500);
  };

  const fetchDocuments = async (query?: string, targetPage: number = 0) => {
    const trimmedQuery = query?.trim() ?? "";
    const searchMode = trimmedQuery.length > 2 && semanticSearchActive ? "concept" : "list";
    const requestKey = `${searchMode}:${targetPage}:${trimmedQuery}`;

    const cached = getFreshDocumentListCache(requestKey);
    if (targetPage === 0 && cached) {
      setDocuments(cached.documents);
      docCountRef.current = cached.documents.length > 0 ? cached.documents[0].id : 0;
      setHasMore(cached.hasMore);
      setPage(cached.page);
      setLoading(false);
      setIsSearching(false);
      return;
    }

    if (inFlightListRequestKeyRef.current === requestKey) {
      return;
    }
    inFlightListRequestKeyRef.current = requestKey;

    try {
      const skip = targetPage * limit;
      if (targetPage === 0) {
        if (documentsRef.current.length === 0) {
          setLoading(true);
        }
        if (searchMode === "concept") {
          setIsSearching(true);
        }
      } else {
        setFetchingMore(true);
      }

      let requestPromise = documentListRequestCache.get(requestKey);
      if (!requestPromise) {
        requestPromise = (async () => {
          if (searchMode === "concept") {
            const response = await api.get("/v1/documents/semantic-search", {
              params: { query: trimmedQuery, limit },
            });
            return response.data as Document[];
          }

          const response = await api.get("/v1/documents/", {
            params: {
              skip,
              limit,
              ...(trimmedQuery.length > 0 ? { search: trimmedQuery } : {}),
            },
          });
          return response.data as Document[];
        })();
        documentListRequestCache.set(requestKey, requestPromise);
      }

      const incomingDocs = await requestPromise;
      const nextHasMore = incomingDocs.length === limit;

      if (targetPage === 0) {
        setDocuments(incomingDocs);
        docCountRef.current = incomingDocs.length > 0 ? incomingDocs[0].id : 0;
        documentListResponseCache.set(requestKey, {
          documents: incomingDocs,
          page: targetPage,
          hasMore: nextHasMore,
          expiresAt: Date.now() + DOCUMENT_LIST_CACHE_TTL_MS,
        });
      } else {
        setDocuments((prev) => [...prev, ...incomingDocs]);
      }

      setHasMore(nextHasMore);
      setPage(targetPage);
    } catch (error: any) {
      console.error("Failed to fetch documents:", error);
      if (error?.response?.status === 503 && semanticSearchActive) {
        showSnackbar(getApiErrorMessage(error, t("documentList.semanticSearchUnavailable")), {
          type: "error",
        });
      }
    } finally {
      documentListRequestCache.delete(requestKey);
      setLoading(false);
      setIsSearching(false);
      setFetchingMore(false);
      if (inFlightListRequestKeyRef.current === requestKey) {
        inFlightListRequestKeyRef.current = null;
      }
    }
  };

  // Intersection Observer for Infinite Scroll
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && hasMore && !loading && !fetchingMore) {
          fetchDocuments(searchTerm, page + 1);
        }
      },
      { threshold: 1.0 },
    );

    if (observerTarget.current) {
      observer.observe(observerTarget.current);
    }

    return () => observer.disconnect();
  }, [hasMore, loading, fetchingMore, page, searchTerm]);

  // Debounced backend search hook for both regular and concept search.
  useEffect(() => {
    if (!hasInitializedSearchEffectRef.current) {
      hasInitializedSearchEffectRef.current = true;
      return;
    }

    const timer = setTimeout(() => {
      fetchDocuments(searchTerm, 0);
    }, 700);
    return () => clearTimeout(timer);
  }, [searchTerm, semanticSearchActive]);

  const { items: uploadItems, uploadFiles, dismiss: dismissUpload, isUploading: uploading } =
    useDocumentUploads<Document>({
      caseId: 0,
      onUploaded: (newDoc) => {
        documentListResponseCache.clear();
        setDocuments((prev) => [newDoc, ...prev.filter((d) => d.id !== newDoc.id)]);
      },
    });

  const handleFileInputChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = event.target.files ? Array.from(event.target.files) : [];
    // Reset so selecting the same file again re-triggers onChange.
    event.target.value = "";
    if (files.length > 0) void uploadFiles(files);
  };

  const handleDrop = (event: React.DragEvent<HTMLElement>) => {
    event.preventDefault();
    setDragActive(false);
    if (event.dataTransfer.files?.length) void uploadFiles(event.dataTransfer.files);
  };

  const handleDownload = async (docId: number) => {
    try {
      await downloadDocument(docId);
    } catch (error) {
      showSnackbar(getApiErrorMessage(error, t("documentViewer.downloadFailed")), { type: "error" });
    }
  };

  const handleDeleteDocument = async (docId: number, e: React.MouseEvent) => {
    e.stopPropagation();
    setOpenDropdownId(null);
    const ok = await confirm(t("documentList.deleteConfirm"), {
      variant: "danger",
      confirmLabel: t("common.delete"),
    });
    if (!ok) return;

    // 🎯 OPTIMISTIC UPDATE: Remove immediately for instant feedback
    const previousDocs = documents;
    setDocuments((prev) => prev.filter((d) => d.id !== docId));
    setDeletingId(docId);

    try {
      await api.delete(`/v1/documents/${docId}`);
      showSnackbar(t("documentList.deleteSuccess"), { type: "success" });
    } catch (error) {
      // ❌ ROLLBACK: Restore previous state on error
      setDocuments(previousDocs);
      console.error("Failed to delete document:", error);
      showSnackbar(t("documentList.deleteFailed"), { type: "error" });
    } finally {
      setDeletingId(null);
    }
  };

  const filteredDocs = React.useMemo(() => {
    return documents.filter((doc) => {
      // Text search is handled by the backend so list responses can stay lightweight.

      // Status filter
      if (filterStatus) {
        const normalizedStatus = getEffectiveStatus(doc);
        if (normalizedStatus !== filterStatus) return false;
      }

      // Classification filter
      if (filterClassification) {
        if (
          !doc.classification ||
          !doc.classification
            .toLowerCase()
            .includes(filterClassification.toLowerCase())
        ) {
          return false;
        }
      }

      // Date range filter
      if (filterDateFrom || filterDateTo) {
        const docDate = toDate(doc.created_at)?.getTime() ?? 0;
        if (filterDateFrom) {
          const from = Date.parse(israelLocalToUtcIso(filterDateFrom, "00:00"));
          if (docDate < from) return false;
        }
        if (filterDateTo) {
          const to = Date.parse(israelLocalToUtcIso(filterDateTo, "23:59")) + 59_999;
          if (docDate > to) return false;
        }
      }

      return true;
    });
  }, [
    documents,
    searchTerm,
    semanticSearchActive,
    filterStatus,
    filterClassification,
    filterDateFrom,
    filterDateTo,
  ]);

  const handleRetryAI = async (docId: number, e: React.MouseEvent) => {
    e.stopPropagation();
    const ok = await confirm(t("documentList.retryAIConfirm"), {
      variant: "warning",
      confirmLabel: t("documentList.retryAI"),
    });
    if (!ok) return;

    // 🎯 OPTIMISTIC UPDATE: Set status to processing immediately
    setDocuments((prev) =>
      prev.map((d) =>
        d.id === docId
          ? { ...d, processing_status: "processing", processing_progress: 0 }
          : d,
      ),
    );

    try {
      await api.post(`/v1/documents/retry-ai-analysis/${docId}`);
      showSnackbar(t("documentList.retryAISuccess"), { type: "success" });
      // Document will update via polling status endpoint
    } catch (error: any) {
      // ❌ ROLLBACK: Fetch correct status on error
      console.error("Failed to retry AI analysis:", error);
      showSnackbar(getApiErrorMessage(error, t("documentList.retryAIFailed")), {
        type: "error",
      });

      // Refresh this document's status on error
      try {
        const statusRes = await api.get(`/v1/documents/${docId}/status`);
        setDocuments((prev) =>
          prev.map((d) => (d.id === docId ? { ...d, ...statusRes.data } : d)),
        );
      } catch (statusErr) {
        console.error("Failed to refresh status:", statusErr);
      }
    }
  };

  return (
    <div className="relative">
      {/* New documents toast */}
      {newDocsToast && (
        <div role="status" className="fixed top-6 end-6 z-50 flex items-center gap-3 bg-slate-900 text-white text-sm font-medium px-4 py-3 rounded-xl shadow-xl animate-fade-in">
          <span className="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" />
          {t("documentList.newDocsReceived")}
          <button
            type="button"
            onClick={() => setNewDocsToast(false)}
            aria-label={t("common.close")}
            className="ms-2 text-slate-400 hover:text-white"
          >
            <span aria-hidden="true">&times;</span>
          </button>
        </div>
      )}
      <div className="bg-card border border-border-light rounded-lg shadow-legal flex flex-col flex-1 min-h-0">
        <div className="p-4 border-b border-border-light bg-background-secondary flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="relative flex-1 max-w-md">
            <div className="relative">
              <Search
                aria-hidden="true"
                className={`absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 ${isSearching ? "text-primary-500 animate-pulse" : "text-neutral-500"}`}
              />
              <label htmlFor="document-search" className="sr-only">
                {semanticSearchActive
                  ? t("documentsPage.searchConcepts")
                  : t("documentsPage.searchDocuments")}
              </label>
              <input
                id="document-search"
                type="search"
                placeholder={
                  semanticSearchActive
                    ? t("documentsPage.searchConcepts")
                    : t("documentsPage.searchDocuments")
                }
                value={searchTerm}
                onChange={(e) => {
                  setSearchTerm(e.target.value);
                }}
                className="w-full ps-10 pe-4 py-2.5 bg-white border border-border-light focus:bg-white focus:border-primary-500 focus:ring-2 focus:ring-primary-100 rounded-lg text-sm outline-none transition-all duration-200"
              />
            </div>
            {semanticSearchActive && (
              <p className="mt-1 text-xs text-neutral-500">
                {t("documentsPage.conceptSearchHint")}
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              aria-pressed={semanticSearchActive}
              onClick={() => {
                setSemanticSearchActive(!semanticSearchActive);
                if (semanticSearchActive && searchTerm.length > 0) {
                  fetchDocuments("", 0);
                }
              }}
              className={`flex items-center gap-2 px-3 py-2.5 rounded-lg text-sm font-medium transition-all ${semanticSearchActive ? "bg-primary-50 text-primary-700 border border-primary-200 shadow-sm" : "bg-white text-neutral-600 border border-border-light hover:bg-neutral-50"}`}
            >
              <span className="relative flex h-2 w-2 me-1">
                <span
                  className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-75 ${semanticSearchActive ? "bg-primary-500" : "hidden"}`}
                ></span>
                <span
                  className={`relative inline-flex rounded-full h-2 w-2 ${semanticSearchActive ? "bg-primary-600" : "bg-neutral-400"}`}
                ></span>
              </span>
              <span>{t("documentsPage.conceptSearch")}</span>
            </button>
            <button
              type="button"
              onClick={() => setShowFilterModal(true)}
              className={`flex items-center gap-2 px-3 py-2.5 rounded-lg text-sm font-medium transition-all ${
                filterStatus ||
                filterClassification ||
                filterDateFrom ||
                filterDateTo
                  ? "bg-primary-50 text-primary-700 border border-primary-200"
                  : "bg-white text-neutral-600 border border-border-light hover:bg-neutral-50"
              }`}
            >
              <Filter className="h-4 w-4" aria-hidden="true" />
              <span>{t("common.filter")}</span>
              {(filterStatus ||
                filterClassification ||
                filterDateFrom ||
                filterDateTo) && (
                <span aria-hidden="true" className="ms-1 inline-flex items-center justify-center h-5 w-5 rounded-full bg-primary-600 text-white text-xs font-bold">
                  {(filterStatus ? 1 : 0) +
                    (filterClassification ? 1 : 0) +
                    (filterDateFrom || filterDateTo ? 1 : 0)}
                </span>
              )}
            </button>
            {canWrite && (
            <label
              htmlFor="document-upload-input"
              className="bg-primary text-white px-4 py-2.5 rounded-lg text-sm font-semibold hover:bg-primary-800 transition-all shadow-sm cursor-pointer focus-within:ring-2 focus-within:ring-offset-2 focus-within:ring-primary-500"
            >
              {uploading
                ? t("documentsPage.uploading")
                : t("documentsPage.upload")}
              <input
                id="document-upload-input"
                type="file"
                multiple
                accept={UPLOAD_ACCEPT_ATTR}
                className="sr-only"
                onChange={handleFileInputChange}
              />
            </label>
            )}
          </div>
        </div>

        {canWrite && (
        <label
          htmlFor="document-upload-input"
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={handleDrop}
          className={`mx-4 mt-3 p-4 border-2 border-dashed rounded-lg flex items-center justify-center text-center transition-all cursor-pointer group ${dragActive ? "border-primary-500 bg-primary-50" : "border-neutral-300 bg-neutral-50/50 hover:bg-neutral-50 hover:border-primary-300"}`}
        >
          <div className="flex items-center gap-3">
            <div className="p-2 bg-white rounded-lg shadow-sm group-hover:scale-105 transition-transform">
              <FileText className="h-5 w-5 text-primary-600" aria-hidden="true" />
            </div>
            <div className="text-start">
              <p className="text-sm font-semibold text-neutral-800">
                {dragActive ? t("documentList.dropActive") : t("documentList.dropArea")}
              </p>
              <p className="text-xs text-neutral-600 mt-0.5">
                {t("documentList.dropAreaHint")}
              </p>
            </div>
          </div>
        </label>
        )}

        {uploadItems.length > 0 && (
          <div className="mx-4 mt-3">
            <UploadProgressList items={uploadItems} onDismiss={dismissUpload} />
          </div>
        )}

        {/* Applied Filters Display */}
        {(filterStatus ||
          filterClassification ||
          filterDateFrom ||
          filterDateTo) && (
          <div className="mx-4 mt-4 p-3 bg-primary-50 border border-primary-200 rounded-lg">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-semibold text-primary-700 uppercase">
                {t("documentList.appliedFilters", "Applied Filters")}:
              </span>
              {filterStatus && (
                <div className="inline-flex items-center gap-1 px-2.5 py-1 bg-white border border-primary-300 rounded-full text-xs text-neutral-700">
                  <span className="font-medium">
                    {t("documentList.status", "Status")}:
                  </span>
                  <span className="text-primary-600">{filterStatus}</span>
                  <button
                    onClick={() => setFilterStatus("")}
                    aria-label={t("documentList.removeFilter")}
                    className="ms-1 text-neutral-500 hover:text-neutral-700 transition-colors"
                  >
                    <span aria-hidden="true">✕</span>
                  </button>
                </div>
              )}
              {filterClassification && (
                <div className="inline-flex items-center gap-1 px-2.5 py-1 bg-white border border-primary-300 rounded-full text-xs text-neutral-700">
                  <span className="font-medium">
                    {t("documentList.classification", "Classification")}:
                  </span>
                  <span className="text-primary-600">
                    {filterClassification}
                  </span>
                  <button
                    onClick={() => setFilterClassification("")}
                    aria-label={t("documentList.removeFilter")}
                    className="ms-1 text-neutral-500 hover:text-neutral-700 transition-colors"
                  >
                    <span aria-hidden="true">✕</span>
                  </button>
                </div>
              )}
              {(filterDateFrom || filterDateTo) && (
                <div className="inline-flex items-center gap-1 px-2.5 py-1 bg-white border border-primary-300 rounded-full text-xs text-neutral-700">
                  <span className="font-medium">
                    {t("documentList.dateRange", "Date Range")}:
                  </span>
                  <span className="text-primary-600">
                    {filterDateFrom && formatDate(filterDateFrom)}
                    {filterDateFrom && filterDateTo && " – "}
                    {filterDateTo && formatDate(filterDateTo)}
                  </span>
                  <button
                    onClick={() => {
                      setFilterDateFrom("");
                      setFilterDateTo("");
                    }}
                    aria-label={t("documentList.removeFilter")}
                    className="ms-1 text-neutral-500 hover:text-neutral-700 transition-colors"
                  >
                    <span aria-hidden="true">✕</span>
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        <div className="flex-1 overflow-auto">
          {loading ? (
            <div className="p-8 text-center text-neutral-500">
              {t("documentList.loading")}
            </div>
          ) : (
            <table className="w-full text-sm text-start">
              <thead className="bg-neutral-50 text-neutral-700 font-semibold border-b border-border-light">
                <tr>
                  <th className="px-6 py-3.5 text-xs uppercase text-start tracking-wider">
                    {t("documentList.table.filename")}
                  </th>
                  <th className="px-6 py-3.5 text-xs uppercase text-start tracking-wider">
                    {t("documentList.table.case")}
                  </th>
                  <th className="px-6 py-3.5 text-xs uppercase text-start tracking-wider">
                    {t("documentList.table.tags")}
                  </th>
                  <th className="px-6 py-3.5 text-xs uppercase text-start tracking-wider">
                    {t("casesPage.date")}
                  </th>
                  <th className="px-6 py-3.5 text-xs uppercase text-start tracking-wider">
                    {t("documentList.table.status")}
                  </th>
                  <th className="px-6 py-3.5 text-xs uppercase text-end tracking-wider">
                    <span className="sr-only">{t("Users.table.actions")}</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-light bg-white">
                {filteredDocs.length === 0 ? (
                  <tr>
                    <td
                      colSpan={6}
                      className="px-6 py-12 text-center text-neutral-500"
                    >
                      <div className="flex flex-col items-center gap-2">
                        <FileText className="h-12 w-12 text-neutral-500" aria-hidden="true" />
                        <p className="font-medium">
                          {t("documentList.noDocuments")}
                        </p>
                        <p className="text-xs text-neutral-600">
                          {t("documentList.uploadFirst")}
                        </p>
                      </div>
                    </td>
                  </tr>
                ) : (
                  filteredDocs.map((doc) => {
                    const status = getEffectiveStatus(doc);
                    const isViewable =
                      status === "completed" ||
                      doc.processing_stage === "ocr_completed" ||
                      doc.processing_stage === "ai_analysis" ||
                      doc.processing_stage === "embedding";

                    return (
                      <tr
                        key={doc.id}
                        className={`transition-all ${isViewable ? "hover:bg-neutral-50 cursor-pointer" : "opacity-75 cursor-not-allowed bg-neutral-25"}`}
                        onClick={() =>
                          isViewable && navigate(`/documents/${doc.id}`)
                        }
                      >
                        <td className="px-6 py-4">
                          <div className="flex items-center gap-3">
                            <div className="p-2 bg-primary-50 rounded-lg text-primary-600">
                              <FileText className="h-4 w-4" aria-hidden="true" />
                            </div>
                            {isViewable ? (
                              <a
                                href={`/documents/${doc.id}`}
                                onClick={(e) => {
                                  e.preventDefault();
                                  e.stopPropagation();
                                  navigate(`/documents/${doc.id}`);
                                }}
                                className="font-medium text-neutral-800 hover:underline min-w-[12rem]"
                                dir="auto"
                                title={doc.filename}
                              >
                                {documentName(doc.filename) || doc.filename}
                              </a>
                            ) : (
                              <span className="font-medium text-neutral-800 min-w-[12rem]" dir="auto" title={doc.filename}>
                                {documentName(doc.filename) || doc.filename}
                              </span>
                            )}
                            {fileExtension(doc.filename) && (
                              <span className="shrink-0 rounded border border-neutral-200 bg-neutral-50 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-neutral-500">
                                {fileExtension(doc.filename)}
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-6 py-4 text-neutral-600 max-w-[14rem]">
                          {doc.case_id ? (
                            <span className="line-clamp-2" dir="auto" title={caseTitles[doc.case_id]}>
                              {caseTitles[doc.case_id] || t("documentList.caseNumber", { id: doc.case_id })}
                            </span>
                          ) : (
                            <span className="text-neutral-400">{t("documentList.noCase")}</span>
                          )}
                        </td>
                        <td className="px-6 py-4">
                          <div className="flex gap-1.5 flex-wrap">
                            {doc.tags && doc.tags.length > 0 ? (
                              doc.tags.slice(0, 2).map((tag) => (
                                <span
                                  key={tag.id}
                                  className="inline-flex items-center whitespace-nowrap px-2 py-1 rounded-md text-xs font-medium bg-neutral-50 text-neutral-700 border border-neutral-200"
                                >
                                  <Tag className="h-3 w-3 me-1 opacity-60" aria-hidden="true" />
                                  {tag.name}
                                </span>
                              ))
                            ) : (
                              <span className="inline-flex items-center px-2 py-1 rounded-md text-xs font-medium bg-neutral-100 text-neutral-600 border border-neutral-200">
                                <Tag className="h-3 w-3 me-1 opacity-60" aria-hidden="true" />
                                {doc.classification || t("searchPage.unclassified")}
                              </span>
                            )}
                            {doc.tags && doc.tags.length > 2 && (
                              <span
                                className="inline-flex items-center px-2 py-1 rounded-md text-xs font-medium text-neutral-500"
                                title={doc.tags.slice(2).map((tag) => tag.name).join(", ")}
                              >
                                +{doc.tags.length - 2}
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-6 py-4 text-neutral-500 whitespace-nowrap">
                          <div className="flex items-center">
                            <Calendar className="h-3.5 w-3.5 me-1.5 opacity-70" aria-hidden="true" />
                            {formatDate(doc.created_at)}
                          </div>
                        </td>
                        <td className="px-6 py-4 align-top">
                          {getEffectiveStatus(doc) ===
                            "processing" ||
                          getEffectiveStatus(doc) ===
                            "pending" ? (
                            <div className="flex flex-col gap-2 max-w-[160px]">
                              <span className="inline-flex w-fit items-center px-2.5 py-1.5 rounded-md text-xs font-semibold bg-warning-light text-warning-dark shadow-sm border border-warning/20">
                                <svg
                                  aria-hidden="true"
                                  className="animate-spin -ms-0.5 me-2 h-3.5 w-3.5"
                                  xmlns="http://www.w3.org/2000/svg"
                                  fill="none"
                                  viewBox="0 0 24 24"
                                >
                                  <circle
                                    className="opacity-25"
                                    cx="12"
                                    cy="12"
                                    r="10"
                                    stroke="currentColor"
                                    strokeWidth="4"
                                  ></circle>
                                  <path
                                    className="opacity-75"
                                    fill="currentColor"
                                    d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                                  ></path>
                                </svg>
                                {getProcessingStageLabel(doc.processing_stage, t)}
                              </span>
                              {doc.processing_progress !== undefined &&
                                doc.processing_progress > 0 && (
                                  <div className="w-full bg-neutral-200 rounded-full h-2 overflow-hidden">
                                    <div
                                      className="bg-warning h-2 rounded-full transition-all duration-500 ease-out"
                                      style={{
                                        width: `${Math.min(doc.processing_progress, 100)}%`,
                                      }}
                                    ></div>
                                  </div>
                                )}
                            </div>
                          ) : getEffectiveStatus(doc) ===
                            "failed" ? (
                            <div className="flex flex-col gap-1.5 max-w-[220px]">
                              <span className="inline-flex w-fit items-center px-2.5 py-1.5 rounded-md text-xs font-semibold bg-error-light text-error-dark shadow-sm border border-error/20">
                                {t("documentList.failed")}
                              </span>
                              {doc.failure_reason && (
                                <span className="text-xs text-red-700 line-clamp-2" title={describeFailureReason(doc.failure_reason, t) ?? undefined} dir="auto">
                                  {describeFailureReason(doc.failure_reason, t)}
                                </span>
                              )}
                              <button
                                type="button"
                                onClick={(e) => handleRetryAI(doc.id, e)}
                                className="text-xs text-primary-700 hover:text-primary-800 font-medium underline text-start"
                              >
                                {t("documentList.retryAI")}
                              </button>
                            </div>
                          ) : isAiDisabledByPolicy(doc.failure_reason) ? (
                            <div className="flex flex-col gap-1.5 max-w-[240px]">
                              <span
                                className="inline-flex w-fit items-center px-2.5 py-1.5 rounded-md text-xs font-semibold bg-slate-100 text-slate-700 shadow-sm border border-slate-200"
                                title={describeFailureReason(doc.failure_reason, t) ?? undefined}
                              >
                                {t("documentStatus.aiDisabledBadge")}
                              </span>
                              <span className="text-xs text-slate-600 line-clamp-3">
                                {describeFailureReason(doc.failure_reason, t)}
                              </span>
                            </div>
                          ) : isPartiallyAnalyzed(doc) ? (
                            <div className="flex flex-col gap-1.5">
                              <span
                                className="inline-flex w-fit items-center px-2.5 py-1.5 rounded-md text-xs font-semibold bg-amber-50 text-amber-800 shadow-sm border border-amber-200/60"
                                title={t("documentList.partialHint")}
                              >
                                {t("documentList.partial")}
                              </span>
                              <button
                                type="button"
                                onClick={(e) => handleRetryAI(doc.id, e)}
                                className="text-xs text-primary-700 hover:text-primary-800 font-medium underline text-start"
                              >
                                {t("documentList.retryAI")}
                              </button>
                            </div>
                          ) : embeddingUnavailable(doc) ? (
                            <div className="flex flex-col gap-1.5">
                              <span className="inline-flex w-fit items-center px-2.5 py-1.5 rounded-md text-xs font-semibold bg-amber-50 text-amber-800 shadow-sm border border-amber-200/60">
                                {t("documentList.embeddingPartial")}
                              </span>
                              <button
                                type="button"
                                onClick={(e) => handleRetryAI(doc.id, e)}
                                className="text-xs text-primary-700 hover:text-primary-800 font-medium underline text-start"
                              >
                                {t("documentList.retryAI")}
                              </button>
                            </div>
                          ) : needsAIAnalysis(doc) ? (
                            <div className="flex flex-col gap-1.5">
                              <span className="inline-flex w-fit items-center px-2.5 py-1.5 rounded-md text-xs font-semibold bg-info-light text-info-dark shadow-sm border border-info/20">
                                {t("documentList.textOnly")}
                              </span>
                              <button
                                type="button"
                                onClick={(e) => handleRetryAI(doc.id, e)}
                                className="text-xs text-primary-700 hover:text-primary-800 font-medium underline text-start"
                              >
                                {t("documentList.retryAI")}
                              </button>
                            </div>
                          ) : (
                            <span className="inline-flex w-fit items-center px-2.5 py-1.5 rounded-md text-xs font-semibold bg-success-light text-success-dark shadow-sm border border-success/20">
                              {t("status.processed")}
                            </span>
                          )}
                        </td>
                        <td className="px-6 py-4 text-end relative">
                          <button
                            ref={dropdownButtonRef}
                            type="button"
                            aria-label={t("documentList.actionsFor", { filename: doc.filename })}
                            aria-haspopup="menu"
                            aria-expanded={openDropdownId === doc.id}
                            className="p-2 hover:bg-neutral-100 rounded-lg text-neutral-600 hover:text-neutral-800 transition-all disabled:opacity-50"
                            onClick={(e) => {
                              e.stopPropagation();
                              setDropdownButtonElement(
                                openDropdownId === doc.id
                                  ? null
                                  : (e.currentTarget as HTMLElement),
                              );
                              setOpenDropdownId(
                                openDropdownId === doc.id ? null : doc.id,
                              );
                            }}
                          >
                            <MoreVertical className="h-4 w-4" aria-hidden="true" />
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          )}
          {/* Infinite Scroll Sentinel */}
          {!loading && (
            <div ref={observerTarget} className="py-4 text-center">
              {fetchingMore && (
                <span className="text-sm text-slate-600 animate-pulse">
                  {t("documentList.loadingMore")}
                </span>
              )}
              {!hasMore && documents.length > 0 && (
                <span className="text-xs text-slate-600">
                  {t("documentList.endOfRecords")}
                </span>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Dropdown Menu - Rendered at root level to avoid clipping */}
      {openDropdownId !== null && (
        <div
          ref={refs.setFloating}
          style={floatingStyles}
          className="w-48 bg-white border border-border-light rounded-lg shadow-legal-lg z-50 overflow-hidden"
          {...getFloatingProps({
            onClick: (e) => e.stopPropagation(),
          })}
        >
          <div className="py-1">
            {documents.find((d) => d.id === openDropdownId) &&
              getNormalizedStatus(
                documents.find((d) => d.id === openDropdownId)
                  ?.processing_status,
              ) === "completed" && (
                <button
                  className="w-full text-start px-4 py-2.5 text-sm text-neutral-700 hover:bg-neutral-50 flex items-center gap-3 transition-colors"
                  onClick={() => {
                    navigate(`/documents/${openDropdownId}`);
                    setOpenDropdownId(null);
                  }}
                >
                  <FileText className="h-4 w-4 text-neutral-500" aria-hidden="true" />
                  {t("documentList.preview")}
                </button>
              )}
            {documents.find((d) => d.id === openDropdownId) &&
              getNormalizedStatus(
                documents.find((d) => d.id === openDropdownId)
                  ?.processing_status,
              ) === "completed" && (
                <>
                  <button
                    className="w-full text-start px-4 py-2.5 text-sm text-neutral-700 hover:bg-neutral-50 flex items-center gap-3 transition-colors"
                    onClick={() => {
                      const docId = openDropdownId;
                      setOpenDropdownId(null);
                      void handleDownload(docId);
                    }}
                  >
                    <Download className="h-4 w-4 text-neutral-500" aria-hidden="true" />
                    {t("documentList.download")}
                  </button>
                  <button
                    className="w-full text-start px-4 py-2.5 text-sm text-neutral-700 hover:bg-neutral-50 flex items-center gap-3 transition-colors"
                    onClick={() => {
                      setOpenDropdownId(null);
                      showSnackbar(t("documentList.shareNotImplemented"), {
                        type: "info",
                      });
                    }}
                  >
                    <Share2 className="h-4 w-4 text-neutral-500" aria-hidden="true" />
                    {t("documentList.share")}
                  </button>
                  <hr className="my-1 border-neutral-100" />
                </>
              )}
            {canWrite && (
            <button
              className="w-full text-start px-4 py-2.5 text-sm text-error hover:bg-error-light flex items-center gap-3 disabled:opacity-50 transition-colors"
              onClick={(e) => handleDeleteDocument(openDropdownId, e)}
              disabled={deletingId === openDropdownId}
            >
              <Trash2 className="h-4 w-4" aria-hidden="true" />
              {deletingId === openDropdownId
                ? t("common.loading")
                : t("common.delete")}
            </button>
            )}
          </div>
        </div>
      )}

      {/* Filter Modal */}
      {showFilterModal && (
        <div
          className="fixed inset-0 bg-black/50 z-40 flex items-center justify-center"
          onClick={() => setShowFilterModal(false)}
        >
          <div
            ref={filterDialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="document-filter-title"
            tabIndex={-1}
            onClick={(e) => e.stopPropagation()}
            className="bg-white rounded-lg shadow-xl w-full max-w-md mx-4 max-h-[90vh] overflow-y-auto focus:outline-none"
          >
            <div className="sticky top-0 bg-white border-b border-border-light px-6 py-4 flex items-center justify-between">
              <h2 id="document-filter-title" className="text-lg font-semibold text-slate-900">
                {t("common.filter")}
              </h2>
              <button
                type="button"
                onClick={() => setShowFilterModal(false)}
                aria-label={t("common.close")}
                className="text-slate-600 hover:text-slate-800"
              >
                <span aria-hidden="true">✕</span>
              </button>
            </div>

            <div className="p-6 space-y-4">
              {/* Status Filter */}
              <div>
                <label htmlFor="filter-status" className="block text-sm font-medium text-slate-700 mb-2">
                  {t("documentList.table.status")}
                </label>
                <select
                  id="filter-status"
                  value={filterStatus}
                  onChange={(e) => setFilterStatus(e.target.value)}
                  className="w-full ps-3 pe-10 py-2 border border-slate-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary"
                >
                  <option value="">{t("documentList.allStatus")}</option>
                  <option value="pending">{t("status.pending")}</option>
                  <option value="processing">{t("documentList.processing")}</option>
                  <option value="completed">{t("documentList.completed")}</option>
                  <option value="failed">{t("documentList.failed")}</option>
                </select>
              </div>

              {/* Classification Filter */}
              <div>
                <label htmlFor="filter-classification" className="block text-sm font-medium text-slate-700 mb-2">
                  {t("documentList.classification")}
                </label>
                <input
                  id="filter-classification"
                  type="text"
                  value={filterClassification}
                  onChange={(e) => setFilterClassification(e.target.value)}
                  placeholder={t("documentsPage.classificationPlaceholder")}
                  className="w-full ps-3 pe-3 py-2 border border-slate-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary"
                />
              </div>

              {/* Date Range Filter */}
              <div className="space-y-3">
                <p className="block text-sm font-medium text-slate-700">
                  {t("documentList.dateRange")}
                </p>
                <div>
                  <label htmlFor="filter-date-from" className="block text-xs text-slate-600 mb-1">
                    {t("documentList.from")}
                  </label>
                  <input
                    id="filter-date-from"
                    type="date"
                    value={filterDateFrom}
                    onChange={(e) => setFilterDateFrom(e.target.value)}
                    className="w-full ps-3 pe-3 py-2 border border-slate-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary"
                  />
                </div>
                <div>
                  <label htmlFor="filter-date-to" className="block text-xs text-slate-600 mb-1">
                    {t("documentList.to")}
                  </label>
                  <input
                    id="filter-date-to"
                    type="date"
                    value={filterDateTo}
                    onChange={(e) => setFilterDateTo(e.target.value)}
                    className="w-full ps-3 pe-3 py-2 border border-slate-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary"
                  />
                </div>
              </div>
            </div>

            <div className="sticky bottom-0 bg-white border-t border-border-light px-6 py-4 flex gap-3">
              <button
                onClick={() => {
                  setFilterStatus("");
                  setFilterClassification("");
                  setFilterDateFrom("");
                  setFilterDateTo("");
                }}
                className="flex-1 px-4 py-2 bg-slate-100 text-slate-700 rounded-lg hover:bg-slate-200 font-medium transition-colors"
              >
                {t("common.cancel")}
              </button>
              <button
                onClick={() => setShowFilterModal(false)}
                className="flex-1 px-4 py-2 bg-primary text-white rounded-lg hover:bg-primary-800 font-medium transition-colors"
              >
                {t("common.filter")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
