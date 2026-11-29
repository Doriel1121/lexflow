import React, { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import {
  ArrowLeft,
  Upload,
  FileText,
  Calendar,
  User,
  Plus,
  Loader2,
  X,
  AlertCircle,
  Clock,
  CheckCircle2,
  Scale,
  FileSignature,
  Reply,
  Gavel,
  ShieldAlert,
  Edit2,
  CheckCircle,
  Sparkles,
  Check,
  Trash2 as TrashIcon,
} from "lucide-react";
import api from "../services/api";
import { Case, Deadline as DeadlineModel } from "../types";
import AskAI from "../components/ai/AskAI";
import { useSnackbar } from "../context/SnackbarContext";
import { useConfirm } from "../context/ConfirmContext";
import { useDocumentWebSocket } from "../hooks/useDocumentWebSocket";
import { useDocumentUploads } from "../hooks/useDocumentUploads";
import { useDialogA11y } from "../hooks/useDialogA11y";
import { usePermissions } from "../hooks/usePermissions";
import { UploadProgressList } from "../components/documents/UploadProgressList";
import { UPLOAD_ACCEPT_ATTR } from "../services/documents";
import { confirmDeadline, dismissDeadline, isDismissedDeadline, isSuggestedDeadline } from "../services/deadlines";
import { featureFlags } from "../lib/featureFlags";
import { getApiErrorMessage } from "../lib/apiError";
import {
  formatDateIL,
  formatDateTimeIL,
  formatTimeIL,
  israelLocalToUtcIso,
  toDate,
  utcToIsraelParts,
} from "../lib/datetime";
import workflowsApi, { Workflow } from "../services/workflows";

type Deadline = Pick<
  DeadlineModel,
  "id" | "deadline_date" | "title" | "is_completed" | "assignee_id" | "status" | "source" | "document_name"
> & {
  deadline_type: string;
  description: string;
  confidence_score: number;
};

type CaseWithDeadlines = Case & { deadlines?: Deadline[] };

const DEADLINE_TYPES = ["hearing", "filing", "response", "appeal", "statute_of_limitations", "other"] as const;

const EMPTY_DEADLINE_FORM = {
  title: "",
  deadline_date: "",
  deadline_time: "09:00",
  deadline_type: "other",
  description: "",
  assignee_id: "",
};

const time = (value: string) => toDate(value)?.getTime() ?? 0;

const CaseDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { t, i18n } = useTranslation();
  const { canWrite, canAssignCases } = usePermissions();
  const lang = i18n.language;
  const { showSnackbar } = useSnackbar();
  const { confirm } = useConfirm();
  const [caseData, setCaseData] = useState<CaseWithDeadlines | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [processingAfterUpload, setProcessingAfterUpload] = useState(false);
  const [showNoteModal, setShowNoteModal] = useState(false);
  const [noteContent, setNoteContent] = useState("");
  const [addingNote, setAddingNote] = useState(false);

  // Deadline state
  const [showDeadlineModal, setShowDeadlineModal] = useState(false);
  const [editingDeadline, setEditingDeadline] = useState<Deadline | null>(null);
  const [deadlineForm, setDeadlineForm] = useState(EMPTY_DEADLINE_FORM);
  const [savingDeadline, setSavingDeadline] = useState(false);
  const [decidingDeadlineId, setDecidingDeadlineId] = useState<number | null>(null);
  const [teamMembers, setTeamMembers] = useState<any[]>([]);

  // Assign Lawyer state
  const [showAssignLawyerModal, setShowAssignLawyerModal] = useState(false);
  const [selectedLawyerId, setSelectedLawyerId] = useState<number | null>(null);
  const [assigning, setAssigning] = useState(false);

  // Workflow state
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [workflowsLoading, setWorkflowsLoading] = useState(false);
  const [startingWorkflow, setStartingWorkflow] = useState(false);

  const closeDeadlineModal = useCallback(() => {
    setShowDeadlineModal(false);
    setEditingDeadline(null);
  }, []);
  const deadlineDialogRef = useDialogA11y<HTMLDivElement>(showDeadlineModal, closeDeadlineModal);
  const noteDialogRef = useDialogA11y<HTMLDivElement>(showNoteModal, () => setShowNoteModal(false));
  const assignDialogRef = useDialogA11y<HTMLDivElement>(showAssignLawyerModal, () => {
    setShowAssignLawyerModal(false);
    setSelectedLawyerId(null);
  });

  const fetchCase = useCallback(async () => {
    setLoading(true);
    try {
      const response = await api.get(`/v1/cases/${id}`);
      setCaseData(response.data);
      setError(null);
    } catch (e) {
      setError(getApiErrorMessage(e, t("caseDetail.loadFailed")));
    } finally {
      setLoading(false);
    }
  }, [id, t]);

  const fetchCaseSilent = useCallback(async () => {
    try {
      const response = await api.get(`/v1/cases/${id}`);
      const newData: CaseWithDeadlines = response.data;
      setCaseData(newData);
      const stillProcessing = newData.documents?.some(
        (d) => d.processing_status === "pending" || d.processing_status === "processing",
      );
      if (!stillProcessing) setProcessingAfterUpload(false);
    } catch (e) {
      console.error("Silent refresh failed", e);
    }
  }, [id]);

  // New court documents, synced hearings and filings land on the case in the background
  // (email, the Connector): keep the page current without a manual refresh.
  useEffect(() => {
    const refreshIfVisible = () => {
      if (document.visibilityState === "visible") void fetchCaseSilent();
    };
    const timer = window.setInterval(refreshIfVisible, 30_000);
    document.addEventListener("visibilitychange", refreshIfVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshIfVisible);
    };
  }, [fetchCaseSilent]);

  const daysUntil = (iso: string) => Math.ceil((new Date(iso).getTime() - Date.now()) / 86_400_000);
  const nextDeadline = (caseData?.deadlines ?? [])
    .filter((d) => !d.is_completed && d.status !== "dismissed" && new Date(d.deadline_date).getTime() >= Date.now() - 86_400_000)
    .sort((a, b) => new Date(a.deadline_date).getTime() - new Date(b.deadline_date).getTime())[0];

  const fetchTeamMembers = async () => {
    try {
      const meRes = await api.get("/v1/users/me");
      const orgId = meRes.data.organization_id;
      const membersRes = await api.get(`/v1/organizations/${orgId}/members`);
      setTeamMembers(membersRes.data);
    } catch (e) {
      console.error("Failed to fetch team members", e);
    }
  };

  const fetchWorkflows = async () => {
    if (!id) return;
    setWorkflowsLoading(true);
    try {
      const data = await workflowsApi.listCaseWorkflows(parseInt(id));
      setWorkflows(data);
    } catch (e) {
      console.error("Failed to fetch workflows", e);
    } finally {
      setWorkflowsLoading(false);
    }
  };

  useEffect(() => {
    if (!id) return;
    fetchCase();
    fetchTeamMembers();
    if (featureFlags.legalWorkflows) {
      fetchWorkflows();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Document events are broadcast org-wide. Only refetch when the event is
  // about THIS case: `case_id` decides when the key is present (null means
  // the document is unassigned); for older payloads without the key, fall
  // back to matching a document that belongs to the case. Bursts collapse
  // into one refetch.
  const caseDocIdsRef = useRef<Set<number>>(new Set());
  caseDocIdsRef.current = new Set((caseData?.documents ?? []).map((d) => d.id));
  const refetchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (refetchTimerRef.current) clearTimeout(refetchTimerRef.current);
  }, []);

  useDocumentWebSocket((data) => {
    if (data.type !== "DOCUMENT_PROCESSED" && data.type !== "DOCUMENT_STATUS_UPDATE") return;
    const relevant =
      "case_id" in data
        ? data.case_id != null && Number(data.case_id) === Number(id)
        : data.document_id != null && caseDocIdsRef.current.has(Number(data.document_id));
    if (!relevant) return;
    const terminal =
      data.type === "DOCUMENT_PROCESSED" ||
      data.status === "failed" ||
      String(data.stage ?? "").startsWith("completed");
    if (!terminal) return;
    if (refetchTimerRef.current) clearTimeout(refetchTimerRef.current);
    refetchTimerRef.current = setTimeout(() => {
      refetchTimerRef.current = null;
      fetchCaseSilent();
    }, 500);
  });

  const { items: uploadItems, uploadFiles, dismiss: dismissUpload, isUploading } = useDocumentUploads({
    caseId: id ?? 0,
    onUploaded: () => {
      setProcessingAfterUpload(true);
      fetchCaseSilent();
    },
  });

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files ? Array.from(e.target.files) : [];
    e.target.value = "";
    if (files.length > 0 && id) void uploadFiles(files);
  };

  const handleStartWorkflow = async () => {
    if (!id || !caseData) return;
    // Use the most recently uploaded completed document as source
    const completedDoc = caseData.documents
      ?.filter((d) => d.processing_status === "completed")
      .sort((a, b) => time(b.created_at) - time(a.created_at))[0];
    setStartingWorkflow(true);
    try {
      const wf = await workflowsApi.createWorkflow({
        case_id: parseInt(id),
        source_document_id: completedDoc?.id ?? null,
        workflow_type: "COURT_RESPONSE",
      });
      navigate(`/cases/${id}/workflows/${wf.id}`);
    } catch (e) {
      showSnackbar(getApiErrorMessage(e, t("workflows.createFailed")), { type: "error" });
    } finally {
      setStartingWorkflow(false);
    }
  };

  const openAssignLawyerModal = () => {
    setSelectedLawyerId(caseData?.assigned_lawyer_id || null);
    setShowAssignLawyerModal(true);
  };

  const handleAssignLawyerSubmit = async () => {
    if (!id) return;
    setAssigning(true);
    try {
      await api.patch(`/v1/cases/${id}/assign-lawyer`, {
        lawyer_id: selectedLawyerId,
      });
      showSnackbar(t("casesPage.lawyerAssigned"), { type: "success" });
      setShowAssignLawyerModal(false);
      fetchCaseSilent();
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("casesPage.assignLawyerFailed")), {
        type: "error",
      });
    } finally {
      setAssigning(false);
    }
  };

  const handleSaveDeadline = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!id) return;
    setSavingDeadline(true);
    try {
      const payload = {
        title: deadlineForm.title,
        deadline_type: deadlineForm.deadline_type,
        description: deadlineForm.description,
        case_id: parseInt(id),
        // Entered in Israel time → full ISO-8601 instant (UTC, "Z").
        deadline_date: israelLocalToUtcIso(deadlineForm.deadline_date, deadlineForm.deadline_time),
        assignee_id: deadlineForm.assignee_id ? parseInt(deadlineForm.assignee_id) : null,
      };
      if (editingDeadline) {
        await api.patch(`/v1/deadlines/${editingDeadline.id}`, payload);
        showSnackbar(t("caseDetail.deadlineUpdated"), { type: "success" });
      } else {
        await api.post("/v1/deadlines/", payload);
        showSnackbar(t("caseDetail.deadlineCreated"), { type: "success" });
      }
      closeDeadlineModal();
      setDeadlineForm(EMPTY_DEADLINE_FORM);
      fetchCaseSilent();
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("caseDetail.deadlineSaveFailed")), {
        type: "error",
      });
    } finally {
      setSavingDeadline(false);
    }
  };

  const toggleDeadlineComplete = async (deadline: Deadline) => {
    try {
      await api.patch(`/v1/deadlines/${deadline.id}`, {
        is_completed: !deadline.is_completed,
      });
      fetchCaseSilent();
      showSnackbar(
        deadline.is_completed ? t("caseDetail.deadlineReopened") : t("caseDetail.deadlineCompleted"),
        { type: "info" },
      );
    } catch (e) {
      showSnackbar(getApiErrorMessage(e, t("caseDetail.deadlineUpdateFailed")), { type: "error" });
    }
  };

  const handleDeadlineDecision = async (deadline: Deadline, decision: "confirm" | "dismiss") => {
    setDecidingDeadlineId(deadline.id);
    try {
      if (decision === "confirm") {
        await confirmDeadline(deadline.id);
        showSnackbar(t("deadlines.confirmed"), { type: "success" });
      } else {
        await dismissDeadline(deadline.id);
        showSnackbar(t("deadlines.dismissed"), { type: "info" });
      }
      fetchCaseSilent();
    } catch (e) {
      showSnackbar(getApiErrorMessage(e, t("caseDetail.deadlineUpdateFailed")), { type: "error" });
    } finally {
      setDecidingDeadlineId(null);
    }
  };

  const handleDeleteDeadline = async (deadlineId: number) => {
    const ok = await confirm(t("confirm.deleteDeadline"), {
      variant: "danger",
      confirmLabel: t("common.delete"),
    });
    if (!ok) return;
    try {
      await api.delete(`/v1/deadlines/${deadlineId}`);
      fetchCaseSilent();
      showSnackbar(t("caseDetail.deadlineDeleted"), { type: "success" });
    } catch (e) {
      showSnackbar(getApiErrorMessage(e, t("caseDetail.deleteFailed")), { type: "error" });
    }
  };

  const handleAddNote = async () => {
    if (!noteContent.trim() || !id) return;
    setAddingNote(true);
    try {
      await api.post(`/v1/cases/${id}/notes`, { content: noteContent });
      setNoteContent("");
      setShowNoteModal(false);
      fetchCaseSilent();
      showSnackbar(t("caseDetail.noteAdded"), { type: "success" });
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("caseDetail.noteAddFailed")), {
        type: "error",
      });
    } finally {
      setAddingNote(false);
    }
  };

  const openEditDeadline = (d: Deadline) => {
    // Both parts come from the same Israel-time wall clock (fixes the old
    // UTC-date + local-time mix that could shift a deadline by a day).
    const { date, time: hhmm } = utcToIsraelParts(d.deadline_date);
    setEditingDeadline(d);
    setDeadlineForm({
      title: d.title || "",
      deadline_date: date,
      deadline_time: hhmm || "09:00",
      deadline_type: d.deadline_type,
      description: d.description || "",
      assignee_id: d.assignee_id?.toString() || "",
    });
    setShowDeadlineModal(true);
  };

  const openNewDeadline = () => {
    setEditingDeadline(null);
    setDeadlineForm(EMPTY_DEADLINE_FORM);
    setShowDeadlineModal(true);
  };

  const getDeadlineIcon = (type: string) => {
    switch (type.toLowerCase()) {
      case "hearing":
        return <Gavel className="h-4 w-4" aria-hidden="true" />;
      case "filing":
        return <FileSignature className="h-4 w-4" aria-hidden="true" />;
      case "response":
        return <Reply className="h-4 w-4" aria-hidden="true" />;
      case "appeal":
        return <Scale className="h-4 w-4" aria-hidden="true" />;
      case "statute_of_limitations":
        return <ShieldAlert className="h-4 w-4" aria-hidden="true" />;
      default:
        return <Clock className="h-4 w-4" aria-hidden="true" />;
    }
  };

  const getDeadlineColor = (type: string) => {
    switch (type.toLowerCase()) {
      case "hearing":
        return "bg-amber-100 text-amber-800 border-amber-200";
      case "filing":
        return "bg-blue-100 text-blue-800 border-blue-200";
      case "response":
        return "bg-indigo-100 text-indigo-800 border-indigo-200";
      case "appeal":
        return "bg-purple-100 text-purple-800 border-purple-200";
      case "statute_of_limitations":
        return "bg-red-100 text-red-800 border-red-200";
      default:
        return "bg-slate-100 text-slate-700 border-slate-200";
    }
  };

  const deadlineTypeLabel = (type: string) =>
    t(`deadlines.types.${type.toLowerCase()}`, { defaultValue: type.replace(/_/g, " ") });

  if (loading)
    return (
      <div className="flex items-center justify-center h-64 gap-3 text-slate-600" role="status">
        <Loader2 className="h-6 w-6 animate-spin" aria-hidden="true" />
        <span>{t("caseDetail.loading")}</span>
      </div>
    );
  if (error || !caseData)
    return (
      <div role="alert" className="p-8 text-center bg-red-50 text-red-700 rounded-xl border border-red-100">
        <AlertCircle className="h-12 w-12 mx-auto mb-4 opacity-50" aria-hidden="true" />
        <h1 className="text-lg font-bold">{t("caseDetail.errorLoading")}</h1>
        <p className="mt-2">{error}</p>
        <button
          type="button"
          onClick={() => navigate("/cases")}
          className="mt-6 px-4 py-2 bg-red-600 text-white rounded-lg"
        >
          {t("caseDetail.backToCases")}
        </button>
      </div>
    );

  const deadlines = (caseData.deadlines ?? []).filter((d) => !isDismissedDeadline(d));
  const pendingDeadlines = deadlines
    .filter((d) => !d.is_completed)
    .sort((a, b) => time(a.deadline_date) - time(b.deadline_date));
  const completedDeadlines = deadlines
    .filter((d) => d.is_completed)
    .sort((a, b) => time(b.deadline_date) - time(a.deadline_date));
  const suggestedCount = pendingDeadlines.filter(isSuggestedDeadline).length;
  const hasCompletedDoc = !!caseData.documents?.some((d) => d.processing_status === "completed");
  const now = Date.now();

  return (
    <div className="space-y-6 flex flex-col min-h-full">
      <div className="flex items-center justify-between">
        <button
          type="button"
          onClick={() => navigate("/cases")}
          className="flex items-center gap-2 text-slate-600 hover:text-slate-800 transition-colors group"
        >
          <ArrowLeft className="h-4 w-4 rtl:rotate-180 ltr:group-hover:-translate-x-1 rtl:group-hover:translate-x-1 transition-transform" aria-hidden="true" />
          <span>{t("caseDetail.backToCases")}</span>
        </button>
      </div>

      <div className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm">
        <div className="flex flex-col lg:flex-row lg:items-start justify-between gap-5">
          <div className="min-w-0">
            <div className="flex items-center gap-3 mb-1.5">
              <span
                className={`px-2 py-0.5 rounded-full text-xs font-bold tracking-wide border ${caseData.status.toLowerCase() === "open" ? "bg-emerald-50 text-emerald-800 border-emerald-200" : "bg-slate-100 text-slate-700 border-slate-200"}`}
              >
                {t(`casesPage.${caseData.status.toLowerCase()}`, { defaultValue: caseData.status })}
              </span>
            </div>
            <h1 className="text-3xl font-serif font-bold text-slate-900 tracking-tight" dir="auto">
              {caseData.title}
            </h1>
            {/* The court case(s): number, court, judge — what a lawyer looks for first */}
            {(caseData.court_cases ?? []).map((court) => (
              <p key={court.id} className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-700">
                <Scale className="h-4 w-4 shrink-0 text-primary-700" aria-hidden="true" />
                <bdi className="font-semibold text-slate-900">{court.case_number}</bdi>
                {court.court && (
                  <>
                    <span aria-hidden="true" className="text-slate-400">·</span>
                    <span dir="auto">{court.court}</span>
                  </>
                )}
                {court.judge && (
                  <>
                    <span aria-hidden="true" className="text-slate-400">·</span>
                    <span dir="auto">{t("caseDetail.judge", { name: court.judge })}</span>
                  </>
                )}
                {court.last_synced_at && (
                  <span className="text-xs text-slate-500">
                    ({t("caseDetail.syncedAt", { time: formatDateTimeIL(court.last_synced_at, lang) })})
                  </span>
                )}
              </p>
            ))}
            {caseData.description && (
              <p className="text-slate-600 text-sm mt-2 max-w-3xl line-clamp-1 hover:line-clamp-none transition-all cursor-default" dir="auto">
                {caseData.description}
              </p>
            )}
          </div>

          <dl className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-2 xl:grid-cols-4 gap-x-6 gap-y-3 text-xs shrink-0">
            <div>
              <dt className="text-slate-500 font-medium">{t("casesPage.client")}</dt>
              <dd className="mt-0.5 font-semibold text-slate-800" dir="auto">
                {caseData.client_name ||
                  (caseData.client_id
                    ? t("casesPage.clientFallback", { id: caseData.client_id })
                    : t("caseDetail.notAvailable"))}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500 font-medium">{t("caseDetail.assignedTo")}</dt>
              <dd className="mt-0.5">
                {canAssignCases ? (
                  <button
                    type="button"
                    onClick={openAssignLawyerModal}
                    className="font-semibold text-slate-800 hover:text-primary-800 transition-colors text-start underline-offset-2 hover:underline"
                  >
                    {caseData.assigned_lawyer_name || t("casesPage.unassigned")}
                  </button>
                ) : (
                  <span className="font-semibold text-slate-800">{caseData.assigned_lawyer_name || t("casesPage.unassigned")}</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500 font-medium">{t("caseDetail.nextDeadline")}</dt>
              <dd className={`mt-0.5 font-semibold ${nextDeadline && daysUntil(nextDeadline.deadline_date) <= 7 ? "text-red-700" : "text-slate-800"}`}>
                {nextDeadline ? (
                  <span title={nextDeadline.title || nextDeadline.description || undefined}>
                    {formatDateIL(nextDeadline.deadline_date, lang)}
                  </span>
                ) : (
                  <span className="font-normal text-slate-500">{t("caseDetail.noUpcoming")}</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500 font-medium">{t("casesPage.docs")}</dt>
              <dd className="mt-0.5 font-semibold text-slate-800 tabular-nums">{caseData.documents?.length || 0}</dd>
            </div>
          </dl>
        </div>
      </div>

      <div className="w-full max-w-4xl mx-auto">
        <AskAI caseId={parseInt(id || "0")} />
      </div>

      {/* Workflows Section */}
      {featureFlags.legalWorkflows && (
        <section className="bg-white border border-slate-200 rounded-2xl p-5" aria-labelledby="case-workflows-title">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <h2 id="case-workflows-title" className="text-lg font-semibold text-slate-800">
                {t("workflows.sectionTitle")}
              </h2>
              {workflowsLoading && <Loader2 className="h-4 w-4 animate-spin text-slate-500" aria-label={t("common.loading")} />}
            </div>
            <button
              id="start-workflow-btn"
              type="button"
              onClick={handleStartWorkflow}
              disabled={startingWorkflow || !hasCompletedDoc}
              className="flex items-center gap-2 px-3 py-1.5 bg-primary-800 text-white rounded-xl text-sm font-medium hover:bg-primary-900 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
              title={!hasCompletedDoc ? t("workflows.needsDocument") : t("workflows.startHint")}
            >
              <Plus className="h-4 w-4" aria-hidden="true" />
              {startingWorkflow ? t("workflows.starting") : t("workflows.newWorkflow")}
            </button>
          </div>

          {workflows.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-8 text-center text-slate-600">
              <Scale className="h-8 w-8 mb-2 text-slate-500" aria-hidden="true" />
              <p className="text-sm font-medium text-slate-700">{t("workflows.empty")}</p>
              <p className="text-xs mt-1 max-w-xs">{t("workflows.emptyHint")}</p>
            </div>
          ) : (
            <ul className="space-y-2">
              {workflows.map((wf) => (
                <li key={wf.id}>
                  <button
                    id={`workflow-row-${wf.id}`}
                    type="button"
                    onClick={() => navigate(`/cases/${id}/workflows/${wf.id}`)}
                    className="w-full text-start flex items-center justify-between p-3 rounded-xl border border-slate-100 hover:border-primary-200 hover:bg-primary-50 transition-all group"
                  >
                    <div>
                      <p className="text-sm font-medium text-slate-800" dir="auto">
                        {wf.metadata?.response_type
                          ? [
                              t(`workflows.responseTypes.${wf.metadata.response_type}`, {
                                defaultValue: String(wf.metadata.response_type),
                              }),
                              wf.metadata.case_number,
                            ]
                              .filter(Boolean)
                              .join(" · ")
                          : t("workflows.rowTitle", {
                              id: wf.id,
                              type: t(`workflows.types.${wf.workflow_type}`, { defaultValue: wf.workflow_type.replace(/_/g, " ") }),
                            })}
                      </p>
                      <p className="text-xs text-slate-600 mt-0.5">
                        {wf.metadata?.response_type ? `#${wf.id} · ` : ""}
                        {t(`workflows.status.${wf.status}`, { defaultValue: wf.status.replace(/_/g, " ") })} ·{" "}
                        {formatDateIL(wf.created_at, lang)}
                      </p>
                    </div>
                    <span className="text-slate-500 group-hover:text-primary-800 transition-colors rtl:rotate-180" aria-hidden="true">→</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6 flex-1">
        <section className="bg-card border border-border rounded-xl p-6" aria-labelledby="case-docs-title">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
            <h2 id="case-docs-title" className="text-xl font-semibold text-slate-800">
              {t("caseDetail.documents")}
            </h2>
            {canWrite && (
            <label
              htmlFor="case-upload-input"
              className="flex items-center gap-2 px-3 py-1.5 bg-primary text-primary-foreground rounded-xl text-sm font-medium hover:bg-primary/90 transition-colors cursor-pointer focus-within:ring-2 focus-within:ring-offset-2 focus-within:ring-primary"
            >
              <Upload className="h-4 w-4" aria-hidden="true" />
              <span>{isUploading ? t("documentsPage.uploading") : t("documentsPage.upload")}</span>
              <input
                id="case-upload-input"
                type="file"
                multiple
                onChange={handleFileSelect}
                className="sr-only"
                accept={UPLOAD_ACCEPT_ATTR}
              />
            </label>
            )}
          </div>
          {uploadItems.length > 0 && (
            <div className="mb-4">
              <UploadProgressList items={uploadItems} onDismiss={dismissUpload} />
            </div>
          )}
          {processingAfterUpload && (
            <div className="mb-4 p-3 bg-blue-50 border border-blue-200 rounded-xl flex items-center gap-3" role="status">
              <Loader2 className="h-4 w-4 animate-spin text-blue-700" aria-hidden="true" />
              <span className="text-xs text-blue-800 font-medium">{t("caseDetail.processingWithAI")}</span>
            </div>
          )}
          {caseData.documents && caseData.documents.length > 0 ? (
            <ul className="space-y-3 max-h-[500px] overflow-y-auto pe-2">
              {caseData.documents.map((doc) => (
                <li key={doc.id}>
                  <button
                    type="button"
                    className="w-full text-start p-3 bg-slate-50 border border-slate-200 rounded-xl hover:border-primary/30 transition-all group"
                    onClick={() => navigate(`/documents/${doc.id}`)}
                  >
                    <div className="flex items-start gap-3">
                      <div className="p-2 bg-white border border-slate-200 rounded-lg group-hover:border-primary/20 transition-colors">
                        <FileText className="h-4 w-4 text-primary" aria-hidden="true" />
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="font-semibold text-slate-800 text-sm truncate" dir="auto">
                          {doc.filename}
                        </p>
                        <div className="flex flex-wrap items-center gap-2 mt-1">
                          <span className="text-xs bg-slate-200 text-slate-700 px-1.5 py-0.5 rounded font-medium">
                            {doc.classification || t("searchPage.unclassified")}
                          </span>
                          {doc.language && (
                            <span className="text-xs text-slate-600">{doc.language.toUpperCase()}</span>
                          )}
                          {doc.processing_status === "failed" && (
                            <span className="text-xs font-semibold text-red-700" title={doc.failure_reason ?? undefined}>
                              {t("documentList.failed")}
                            </span>
                          )}
                          {doc.processing_stage === "completed_partial" && doc.processing_status !== "failed" && (
                            <span className="text-xs font-semibold text-amber-800">{t("documentList.partial")}</span>
                          )}
                        </div>
                      </div>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <div className="flex flex-col items-center justify-center py-12 text-center text-slate-600">
              <FileText className="h-8 w-8 mb-2 opacity-30" aria-hidden="true" />
              <p className="text-xs">{t("caseDetail.noDocuments")}</p>
            </div>
          )}
        </section>

        <section className="bg-card border border-border rounded-xl p-6" aria-labelledby="case-timeline-title">
          <div className="flex items-center justify-between mb-4">
            <h2 id="case-timeline-title" className="text-xl font-semibold text-slate-800 flex items-center gap-2">
              {t("caseDetail.timeline")}{" "}
              <span className="text-xs bg-primary/10 text-primary px-2 py-0.5 rounded-full font-bold">
                {pendingDeadlines.length}
              </span>
            </h2>
            {canWrite && (
              <button
                type="button"
                onClick={openNewDeadline}
                aria-label={t("caseDetail.addNewDeadline")}
                title={t("caseDetail.addNewDeadline")}
                className="p-1.5 bg-primary/10 text-primary rounded-lg hover:bg-primary/20 transition-colors"
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </div>
          {suggestedCount > 0 && (
            <p className="mb-3 flex items-center gap-2 rounded-lg border border-violet-200 bg-violet-50 px-3 py-2 text-xs font-medium text-violet-900">
              <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              {t("deadlines.suggestedBanner", { count: suggestedCount })}
            </p>
          )}
          <div className="space-y-0 relative max-h-[500px] overflow-y-auto pe-2">
            {pendingDeadlines.length > 0 ? (
              <ol className="relative ps-8">
                <div className="absolute start-3 top-2 bottom-2 w-0.5 bg-slate-100" aria-hidden="true" />
                {pendingDeadlines.map((deadline) => {
                  const suggested = isSuggestedDeadline(deadline);
                  const overdue = time(deadline.deadline_date) < now;
                  const deciding = decidingDeadlineId === deadline.id;
                  return (
                    <li key={deadline.id} className="relative pb-6 group">
                      <div
                        aria-hidden="true"
                        className={`absolute -start-[26px] top-1 h-3.5 w-3.5 rounded-full border-2 border-white shadow-sm z-10 transition-transform group-hover:scale-125 ${suggested ? "bg-violet-500" : overdue ? "bg-red-500" : "bg-primary"}`}
                      />
                      <div
                        className={`p-3 border rounded-xl hover:shadow-sm transition-all ${suggested ? "bg-violet-50/60 border-dashed border-violet-300" : "bg-white border-slate-100 hover:border-primary/20"}`}
                      >
                        <div className="flex items-center justify-between gap-2 mb-2">
                          <span
                            className={`px-2 py-0.5 rounded-md text-xs font-bold uppercase tracking-wider flex items-center gap-1 border ${getDeadlineColor(deadline.deadline_type)}`}
                          >
                            {getDeadlineIcon(deadline.deadline_type)}
                            {deadlineTypeLabel(deadline.deadline_type)}
                          </span>
                          {!suggested && canWrite && (
                            <div className="flex items-center gap-1 opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100 transition-opacity">
                              <button
                                type="button"
                                onClick={() => openEditDeadline(deadline)}
                                aria-label={t("caseDetail.editDeadline")}
                                className="p-1 text-slate-500 hover:text-primary"
                              >
                                <Edit2 className="h-3.5 w-3.5" aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                onClick={() => toggleDeadlineComplete(deadline)}
                                aria-label={t("caseDetail.markComplete")}
                                className="p-1 text-slate-500 hover:text-green-700"
                              >
                                <CheckCircle className="h-3.5 w-3.5" aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                onClick={() => handleDeleteDeadline(deadline.id)}
                                aria-label={t("caseDetail.deleteDeadline")}
                                className="p-1 text-slate-500 hover:text-red-700"
                              >
                                <TrashIcon className="h-3.5 w-3.5" aria-hidden="true" />
                              </button>
                            </div>
                          )}
                        </div>
                        {suggested && (
                          <p className="mb-1.5 inline-flex items-center gap-1 text-xs font-semibold text-violet-800">
                            <Sparkles className="h-3 w-3" aria-hidden="true" />
                            {t("deadlines.suggestedBadge")}
                            {typeof deadline.confidence_score === "number" && deadline.confidence_score > 0 && (
                              <span className="font-normal text-violet-700">
                                ({t("deadlines.confidence", { percent: Math.round(deadline.confidence_score * 100) })})
                              </span>
                            )}
                          </p>
                        )}
                        <p className="text-sm font-bold text-slate-800" dir="auto">
                          {deadline.title || formatDateIL(deadline.deadline_date, lang)}
                        </p>
                        {deadline.description && (
                          <p className="text-xs text-slate-600 mt-1 line-clamp-2" dir="auto">
                            {deadline.description}
                          </p>
                        )}
                        <div className="flex items-center justify-between gap-2 mt-2 pt-2 border-t border-slate-100">
                          <span className={`text-xs font-mono ${overdue ? "text-red-700 font-semibold" : "text-slate-600"}`}>
                            <time dateTime={deadline.deadline_date}>{formatDateTimeIL(deadline.deadline_date, lang)}</time>
                            {overdue && <span className="ms-1">· {t("deadlines.overdue")}</span>}
                          </span>
                          {deadline.document_name && (
                            <span className="flex items-center gap-1 text-xs text-slate-600 truncate max-w-[120px]" dir="auto">
                              <FileText className="h-3 w-3 shrink-0" aria-hidden="true" />
                              {deadline.document_name}
                            </span>
                          )}
                        </div>
                        {suggested && canWrite && (
                          <div className="mt-3 flex gap-2">
                            <button
                              type="button"
                              disabled={deciding}
                              onClick={() => handleDeadlineDecision(deadline, "confirm")}
                              className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg bg-violet-700 px-2 py-1.5 text-xs font-semibold text-white hover:bg-violet-800 disabled:opacity-50"
                            >
                              <Check className="h-3.5 w-3.5" aria-hidden="true" />
                              {t("deadlines.confirm")}
                            </button>
                            <button
                              type="button"
                              disabled={deciding}
                              onClick={() => handleDeadlineDecision(deadline, "dismiss")}
                              className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                            >
                              <X className="h-3.5 w-3.5" aria-hidden="true" />
                              {t("deadlines.dismiss")}
                            </button>
                            <button
                              type="button"
                              disabled={deciding}
                              onClick={() => openEditDeadline(deadline)}
                              aria-label={t("caseDetail.editDeadline")}
                              className="inline-flex items-center justify-center rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                            >
                              <Edit2 className="h-3.5 w-3.5" aria-hidden="true" />
                            </button>
                          </div>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ol>
            ) : (
              <div className="text-center py-8 text-slate-600 text-xs">
                <Calendar className="h-8 w-8 mx-auto mb-2 opacity-30" aria-hidden="true" />
                {t("caseDetail.noUpcomingDeadlines")}
              </div>
            )}

            {completedDeadlines.length > 0 && (
              <div className="mt-4 pt-4 border-t border-slate-100">
                <h3 className="text-xs font-bold text-slate-600 uppercase tracking-widest mb-3">
                  {t("status.completed")}
                </h3>
                <ul className="space-y-2">
                  {completedDeadlines.map((d) => (
                    <li
                      key={d.id}
                      className="p-2 bg-slate-50 rounded-lg border border-slate-100 flex items-center justify-between"
                    >
                      <div className="flex items-center gap-3">
                        <CheckCircle2 className="h-4 w-4 text-green-600" aria-hidden="true" />
                        <div>
                          <p className="text-xs font-semibold text-slate-700 line-through" dir="auto">
                            {d.title || deadlineTypeLabel(d.deadline_type)}
                          </p>
                          <p className="text-xs text-slate-600">{formatDateIL(d.deadline_date, lang)}</p>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => toggleDeadlineComplete(d)}
                        className="text-xs text-primary hover:underline"
                      >
                        {t("caseDetail.undo")}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </section>

        <section className="bg-card border border-border rounded-xl p-6" aria-labelledby="case-notes-title">
          <div className="flex items-center justify-between mb-4">
            <h2 id="case-notes-title" className="text-xl font-semibold text-slate-800">
              {t("caseDetail.notes")}
            </h2>
            {canWrite && (
              <button
                type="button"
                onClick={() => setShowNoteModal(true)}
                className="flex items-center gap-2 px-3 py-1.5 bg-slate-100 text-slate-700 rounded-lg text-sm font-medium hover:bg-slate-200 transition-colors"
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
                {t("common.add")}
              </button>
            )}
          </div>
          {caseData.notes && caseData.notes.length > 0 ? (
            <ul className="space-y-3 max-h-[500px] overflow-y-auto pe-2">
              {[...caseData.notes]
                .sort((a, b) => time(b.created_at) - time(a.created_at))
                .map((note) => (
                  <li key={note.id} className="p-3 bg-white border border-slate-100 rounded-xl shadow-sm">
                    <p className="text-sm text-slate-700 whitespace-pre-wrap" dir="auto">
                      {note.content}
                    </p>
                    <div className="flex items-center gap-2 mt-2 pt-2 border-t border-slate-100">
                      <User className="h-3 w-3 text-slate-500" aria-hidden="true" />
                      <span className="text-xs text-slate-600 font-medium">
                        {t("caseDetail.noteTimestamp", {
                          date: formatDateIL(note.created_at, lang),
                          time: formatTimeIL(note.created_at, lang),
                        })}
                      </span>
                    </div>
                  </li>
                ))}
            </ul>
          ) : (
            <div className="flex flex-col items-center justify-center py-12 text-center text-slate-600">
              <Plus className="h-8 w-8 mb-2 opacity-30" aria-hidden="true" />
              <p className="text-xs">{t("caseDetail.noCaseNotes")}</p>
            </div>
          )}
        </section>
      </div>

      {/* Deadline Modal */}
      {showDeadlineModal && (
        <div className="fixed inset-0 bg-slate-900/50 backdrop-blur-sm flex items-center justify-center z-50 p-4" onClick={closeDeadlineModal}>
          <div
            ref={deadlineDialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="deadline-dialog-title"
            tabIndex={-1}
            onClick={(e) => e.stopPropagation()}
            className="bg-white rounded-2xl shadow-xl w-full max-w-lg max-h-[90vh] overflow-y-auto animate-in zoom-in duration-200 focus:outline-none"
          >
            <div className="p-6 border-b border-slate-100 flex items-center justify-between">
              <h2 id="deadline-dialog-title" className="text-xl font-bold text-slate-800">
                {editingDeadline ? t("caseDetail.editDeadline") : t("caseDetail.addNewDeadline")}
              </h2>
              <button
                type="button"
                onClick={closeDeadlineModal}
                aria-label={t("common.close")}
                className="text-slate-500 hover:text-slate-700"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
            <form onSubmit={handleSaveDeadline} className="p-6 space-y-4">
              <div>
                <label htmlFor="deadline-title" className="block text-xs font-bold text-slate-600 uppercase mb-1">
                  {t("forms.title")}
                </label>
                <input
                  id="deadline-title"
                  type="text"
                  required
                  value={deadlineForm.title}
                  onChange={(e) => setDeadlineForm({ ...deadlineForm, title: e.target.value })}
                  className="w-full px-4 py-2 bg-slate-50 border border-slate-300 rounded-xl focus:ring-2 focus:ring-primary/30 outline-none transition-all"
                  placeholder={t("caseDetail.deadlinePlaceholder")}
                />
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label htmlFor="deadline-date" className="block text-xs font-bold text-slate-600 uppercase mb-1">
                    {t("forms.date")}
                  </label>
                  <input
                    id="deadline-date"
                    type="date"
                    required
                    value={deadlineForm.deadline_date}
                    onChange={(e) => setDeadlineForm({ ...deadlineForm, deadline_date: e.target.value })}
                    className="w-full px-4 py-2 bg-slate-50 border border-slate-300 rounded-xl outline-none focus:ring-2 focus:ring-primary/30"
                  />
                </div>
                <div>
                  <label htmlFor="deadline-time" className="block text-xs font-bold text-slate-600 uppercase mb-1">
                    {t("forms.time")} <span className="normal-case font-normal">({t("caseDetail.israelTime")})</span>
                  </label>
                  <input
                    id="deadline-time"
                    type="time"
                    required
                    value={deadlineForm.deadline_time}
                    onChange={(e) => setDeadlineForm({ ...deadlineForm, deadline_time: e.target.value })}
                    className="w-full px-4 py-2 bg-slate-50 border border-slate-300 rounded-xl outline-none focus:ring-2 focus:ring-primary/30"
                  />
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label htmlFor="deadline-type" className="block text-xs font-bold text-slate-600 uppercase mb-1">
                    {t("forms.type")}
                  </label>
                  <select
                    id="deadline-type"
                    value={deadlineForm.deadline_type}
                    onChange={(e) => setDeadlineForm({ ...deadlineForm, deadline_type: e.target.value })}
                    className="w-full px-4 py-2 bg-slate-50 border border-slate-300 rounded-xl outline-none focus:ring-2 focus:ring-primary/30"
                  >
                    {DEADLINE_TYPES.map((type) => (
                      <option key={type} value={type}>
                        {deadlineTypeLabel(type)}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="deadline-assignee" className="block text-xs font-bold text-slate-600 uppercase mb-1">
                    {t("forms.assignee")}
                  </label>
                  <select
                    id="deadline-assignee"
                    value={deadlineForm.assignee_id}
                    onChange={(e) => setDeadlineForm({ ...deadlineForm, assignee_id: e.target.value })}
                    className="w-full px-4 py-2 bg-slate-50 border border-slate-300 rounded-xl outline-none focus:ring-2 focus:ring-primary/30"
                  >
                    <option value="">{t("casesPage.unassigned")}</option>
                    {teamMembers.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.full_name || m.email}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div>
                <label htmlFor="deadline-description" className="block text-xs font-bold text-slate-600 uppercase mb-1">
                  {t("forms.description")}
                </label>
                <textarea
                  id="deadline-description"
                  rows={3}
                  value={deadlineForm.description}
                  onChange={(e) => setDeadlineForm({ ...deadlineForm, description: e.target.value })}
                  className="w-full px-4 py-2 bg-slate-50 border border-slate-300 rounded-xl outline-none resize-none focus:ring-2 focus:ring-primary/30"
                  placeholder={t("caseDetail.additionalDetails")}
                  dir="auto"
                />
              </div>
              <div className="pt-4 flex gap-3">
                <button
                  type="button"
                  onClick={closeDeadlineModal}
                  className="flex-1 px-4 py-3 bg-slate-100 text-slate-700 rounded-xl font-bold hover:bg-slate-200 transition-colors"
                >
                  {t("common.cancel")}
                </button>
                <button
                  type="submit"
                  disabled={savingDeadline}
                  className="flex-1 px-4 py-3 bg-primary text-white rounded-xl font-bold hover:bg-primary/90 transition-all flex items-center justify-center gap-2 disabled:opacity-50"
                >
                  {savingDeadline && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                  {editingDeadline ? t("caseDetail.updateDeadline") : t("caseDetail.createDeadline")}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Note Modal */}
      {showNoteModal && (
        <div className="fixed inset-0 bg-slate-900/50 backdrop-blur-sm flex items-center justify-center z-50 p-4" onClick={() => setShowNoteModal(false)}>
          <div
            ref={noteDialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="note-dialog-title"
            tabIndex={-1}
            onClick={(e) => e.stopPropagation()}
            className="bg-white rounded-2xl shadow-xl w-full max-w-md overflow-hidden animate-in zoom-in duration-200 focus:outline-none"
          >
            <div className="p-6 border-b border-slate-100 flex items-center justify-between">
              <h2 id="note-dialog-title" className="text-xl font-bold text-slate-800">
                {t("caseDetail.addCaseNote")}
              </h2>
              <button
                type="button"
                onClick={() => setShowNoteModal(false)}
                aria-label={t("common.close")}
                className="text-slate-500 hover:text-slate-700"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
            <div className="p-6">
              <label htmlFor="note-content" className="sr-only">
                {t("caseDetail.addCaseNote")}
              </label>
              <textarea
                id="note-content"
                rows={5}
                value={noteContent}
                onChange={(e) => setNoteContent(e.target.value)}
                className="w-full px-4 py-3 bg-slate-50 border border-slate-300 rounded-xl focus:ring-2 focus:ring-primary/30 outline-none transition-all resize-none mb-4"
                placeholder={t("caseDetail.noteContentPlaceholder")}
                dir="auto"
              />
              <div className="flex gap-3">
                <button
                  type="button"
                  onClick={() => setShowNoteModal(false)}
                  className="flex-1 px-4 py-2 bg-slate-100 text-slate-700 rounded-xl font-bold hover:bg-slate-200 transition-colors"
                >
                  {t("common.cancel")}
                </button>
                <button
                  type="button"
                  onClick={handleAddNote}
                  disabled={addingNote}
                  className="flex-1 px-4 py-2 bg-primary text-white rounded-xl font-bold hover:bg-primary/90 transition-all flex items-center justify-center gap-2 disabled:opacity-50"
                >
                  {addingNote && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                  {t("caseDetail.addNote")}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Assign Lawyer Modal */}
      {showAssignLawyerModal && (
        <div
          className="fixed inset-0 bg-black/40 backdrop-blur-sm flex items-center justify-center z-50 p-4"
          onClick={() => {
            setShowAssignLawyerModal(false);
            setSelectedLawyerId(null);
          }}
        >
          <div
            ref={assignDialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="assign-dialog-title"
            tabIndex={-1}
            onClick={(e) => e.stopPropagation()}
            className="bg-white rounded-2xl shadow-2xl p-6 w-full max-w-md focus:outline-none"
          >
            <div className="flex items-center justify-between mb-6">
              <h2 id="assign-dialog-title" className="text-xl font-bold text-slate-800">
                {t("casesPage.assignLawyerModalTitle")}
              </h2>
              <button
                type="button"
                onClick={() => {
                  setShowAssignLawyerModal(false);
                  setSelectedLawyerId(null);
                }}
                aria-label={t("common.close")}
                className="p-1.5 hover:bg-slate-100 rounded-lg transition-colors"
              >
                <X className="h-5 w-5 text-slate-500" aria-hidden="true" />
              </button>
            </div>
            <div className="space-y-4">
              <div>
                <label htmlFor="assign-lawyer-select" className="block text-sm font-semibold text-slate-700 mb-2">
                  {t("casesPage.selectLawyer")}
                </label>
                <select
                  id="assign-lawyer-select"
                  value={selectedLawyerId || ""}
                  onChange={(e) => setSelectedLawyerId(Number(e.target.value) || null)}
                  className="w-full px-3 py-2.5 border border-slate-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-primary/50 focus:border-primary text-sm"
                >
                  <option value="">{t("casesPage.unassigned")}</option>
                  {teamMembers.map((member: any) => (
                    <option key={member.id} value={member.id}>
                      {member.full_name || member.email}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex gap-3 pt-2">
                <button
                  type="button"
                  onClick={() => {
                    setShowAssignLawyerModal(false);
                    setSelectedLawyerId(null);
                  }}
                  className="flex-1 px-4 py-2.5 border border-slate-300 rounded-xl text-sm font-medium hover:bg-slate-50 transition-colors"
                >
                  {t("casesPage.cancel")}
                </button>
                <button
                  type="button"
                  onClick={handleAssignLawyerSubmit}
                  disabled={assigning}
                  className="flex-1 px-4 py-2.5 bg-primary text-white rounded-xl text-sm font-bold hover:bg-primary/90 transition-all flex items-center justify-center gap-2 disabled:opacity-50"
                >
                  {assigning && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                  {t("casesPage.assign")}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default CaseDetailPage;
