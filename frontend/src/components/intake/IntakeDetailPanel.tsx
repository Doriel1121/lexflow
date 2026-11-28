/**
 * components/intake/IntakeDetailPanel.tsx
 * =========================================
 * Shows ALL data returned by GET /v1/intake/{id}:
 *
 * LEFT COLUMN (7/12)
 *   • AI Summary
 *   • Classification + language chips
 *   • ALL deadlines (not just [0]) — sorted by urgency, with overdue/days badge
 *   • ALL extracted dates
 *   • ALL parties & entities — name, role, id_number, contact, firm
 *   • Financial amounts (if any)
 *   • Case numbers (if any)
 *
 * RIGHT COLUMN (5/12)
 *   • Suggested case card
 *   • Manual routing form (case selector + lawyer selector)
 *
 * FOOTER
 *   • Delete · Save Draft · Confirm & Route Document
 */
import { useState, useEffect, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  Loader2,
  CheckCircle2,
  AlertTriangle,
  Paperclip,
  Zap,
  Tag,
  Users,
  Calendar,
  Link2,
  ArrowRight,
  Trash2,
  Clock,
  DollarSign,
  Hash,
  Phone,
  Building2,
  BadgeCheck,
  ChevronDown,
  Sparkles,
  Check,
  X,
  Mail,
} from "lucide-react";
import { cn } from "../../lib/utils";
import {
  intakeService,
  IntakeItemDetail,
  ConfirmIntakeRequest,
  DeadlineDetail,
} from "../../services/intakeService";
import api from "../../services/api";
import { useSnackbar } from "../../context/SnackbarContext";
import { confirmDeadline, dismissDeadline } from "../../services/deadlines";
import { getApiErrorMessage } from "../../lib/apiError";
import { formatDateIL, formatDateTimeIL } from "../../lib/datetime";
import { useNavigate } from "react-router-dom";
import { featureFlags } from "../../lib/featureFlags";
import workflowsApi, { RESPONSE_TYPES, type ResponseType } from "../../services/workflows";
import { intakeSubtitle, intakeTitle } from "./intakeText";

interface Props {
  itemId: number;
  onConfirmed: () => void;
  onDismissed: () => void;
  /** Shows a Close button in the panel header (in the layout, not overlaid on it). */
  onClose?: () => void;
}
interface Case {
  id: number;
  title: string;
  status: string;
}

// ── helpers ───────────────────────────────────────────────────────────────

function SectionHead({
  icon: Icon,
  label,
  count,
}: {
  icon: React.ElementType;
  label: string;
  count?: number;
}) {
  return (
    <h3 className="font-bold text-gray-500 text-xs tracking-wider uppercase mb-3 flex items-center gap-1.5">
      <Icon className="w-4 h-4" aria-hidden="true" />
      {label}
      {count !== undefined && count > 0 && (
        <span className="ms-1 bg-gray-100 text-gray-700 text-xs font-bold px-1.5 py-0.5 rounded-full">
          {count}
        </span>
      )}
    </h3>
  );
}

function Avatar({
  initials,
  variant = 0,
}: {
  initials: string;
  variant?: number;
}) {
  const palettes = [
    "bg-indigo-100 text-indigo-700",
    "bg-emerald-100 text-emerald-700",
    "bg-purple-100 text-purple-700",
    "bg-amber-100 text-amber-700",
  ];
  return (
    <div
      className={cn(
        "w-8 h-8 rounded-full font-bold text-xs flex items-center justify-center flex-shrink-0",
        palettes[variant % palettes.length],
      )}
    >
      {initials}
    </div>
  );
}

function DataAccordion({
  icon: Icon,
  title,
  count,
  open,
  onToggle,
  children,
  hint,
}: {
  icon: React.ElementType;
  title: string;
  count?: number;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
  hint?: string;
}) {
  return (
    <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="w-full px-5 py-4 flex items-center justify-between gap-4 text-start hover:bg-slate-50 transition-colors"
      >
        <div className="min-w-0 flex items-center gap-3">
          <div className="h-9 w-9 rounded-lg bg-indigo-50 text-indigo-600 flex items-center justify-center shrink-0">
            <Icon className="h-4 w-4" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h3 className="font-bold text-gray-900 text-sm">{title}</h3>
              {count !== undefined && (
                <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-bold text-slate-700">
                  {count}
                </span>
              )}
            </div>
            {hint && <p className="mt-0.5 text-xs text-gray-600 truncate">{hint}</p>}
          </div>
        </div>
        <ChevronDown
          aria-hidden="true"
          className={cn(
            "h-4 w-4 text-gray-500 transition-transform shrink-0",
            open && "rotate-180",
          )}
        />
      </button>
      {open && <div className="border-t border-gray-100 px-5 py-4">{children}</div>}
    </div>
  );
}

// ── Deadline row ──────────────────────────────────────────────────────────

function DeadlineRow({
  d,
  first,
  onDecision,
  deciding,
}: {
  d: DeadlineDetail;
  first?: boolean;
  onDecision?: (d: DeadlineDetail, decision: "confirm" | "dismiss") => void;
  deciding?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const suggested = d.status === "suggested";
  // Already long past when the document arrived (an old contract or letter date): history.
  const past = !!d.historical;
  const overdue = !past && d.days_until <= 0;
  const critical = !past && d.days_until <= 3;
  const warning = !past && d.days_until <= 7;

  return (
    <div
      className={cn(
        "rounded-lg border p-3 relative overflow-hidden",
        suggested && "border-dashed",
        overdue
          ? "bg-red-50 border-red-200"
          : critical
            ? "bg-orange-50 border-orange-200"
            : warning
              ? "bg-amber-50 border-amber-100"
              : "bg-gray-50 border-gray-200",
      )}
    >
      {first && overdue && (
        <div className="absolute end-0 top-0 w-12 h-12 bg-red-100 ltr:rounded-bl-full rtl:rounded-br-full -z-0" aria-hidden="true" />
      )}
      <div className="relative z-10 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 mb-0.5">
            <span
              className={cn(
                "text-sm font-bold",
                overdue
                  ? "text-red-900"
                  : critical
                    ? "text-orange-900"
                    : "text-gray-900",
              )}
            >
              {formatDateIL(d.date, i18n.language)}
            </span>
            {overdue && (
              <span className="bg-red-700 text-white text-xs font-bold px-1.5 py-0.5 rounded uppercase tracking-wider">
                {t("deadlines.overdue")}
              </span>
            )}
          </div>
          {suggested && (
            <p className="mb-1 inline-flex items-center gap-1 text-xs font-semibold text-violet-800">
              <Sparkles className="h-3 w-3" aria-hidden="true" />
              {t("deadlines.suggestedBadge")}
            </p>
          )}
          <p
            className={cn(
              "text-xs",
              overdue
                ? "text-red-700"
                : critical
                  ? "text-orange-700"
                  : "text-gray-700",
            )}
            dir="auto"
          >
            {d.description || (d.type ? t(`deadlines.types.${d.type.toLowerCase()}`, { defaultValue: d.type }) : t("deadlines.deadline"))}
          </p>
        </div>
        <div className="shrink-0 text-end">
          <span
            className={cn(
              "text-xs font-bold tabular-nums",
              overdue
                ? "text-red-600"
                : critical
                  ? "text-orange-600"
                  : warning
                    ? "text-amber-600"
                    : "text-gray-600",
            )}
          >
            {past
              ? t("intake.pastDate")
              : overdue
                ? t("deadlines.daysOverdue", { count: Math.abs(d.days_until) })
                : t("deadlines.daysLeft", { count: d.days_until })}
          </span>
          {d.confidence != null && (
            <div className="mt-1 flex items-center gap-1 justify-end">
              <div className="w-12 h-1 bg-gray-200 rounded-full overflow-hidden">
                <div
                  className={cn(
                    "h-full rounded-full",
                    overdue ? "bg-red-400" : "bg-indigo-400",
                  )}
                  style={{ width: `${Math.round(d.confidence * 100)}%` }}
                />
              </div>
              <span className="text-xs text-gray-600">
                {Math.round(d.confidence * 100)}%
              </span>
            </div>
          )}
        </div>
      </div>
      {suggested && onDecision && (
        <div className="relative z-10 mt-2 flex gap-2">
          <button
            type="button"
            disabled={deciding}
            onClick={() => onDecision(d, "confirm")}
            className="inline-flex items-center gap-1 rounded-md bg-violet-700 px-2 py-1 text-xs font-semibold text-white hover:bg-violet-800 disabled:opacity-50"
          >
            <Check className="h-3 w-3" aria-hidden="true" />
            {t("deadlines.confirm")}
          </button>
          <button
            type="button"
            disabled={deciding}
            onClick={() => onDecision(d, "dismiss")}
            className="inline-flex items-center gap-1 rounded-md border border-gray-300 bg-white px-2 py-1 text-xs font-semibold text-gray-700 hover:bg-gray-50 disabled:opacity-50"
          >
            <X className="h-3 w-3" aria-hidden="true" />
            {t("deadlines.dismiss")}
          </button>
        </div>
      )}
    </div>
  );
}

// ── Main ─────────────────────────────────────────────────────────────────

export function IntakeDetailPanel({ itemId, onConfirmed, onDismissed, onClose }: Props) {
  const { showSnackbar } = useSnackbar();
  const { t, i18n } = useTranslation();
  const [detail, setDetail] = useState<IntakeItemDetail | null>(null);
  const [cases, setCases] = useState<Case[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [activeTab, setActiveTab] = useState<"ai" | "email">("ai");
  const [showAllDates, setShowAllDates] = useState(false);
  const [showAllEntities, setShowAllEntities] = useState(false);
  const [expandedDataSections, setExpandedDataSections] = useState({
    overview: true,
    deadlines: true,
    dates: false,
    entities: true,
    amounts: false,
  });

  const [decidingDeadlineId, setDecidingDeadlineId] = useState<number | null>(null);
  const [selectedCaseId, setSelectedCaseId] = useState<number | "">("");
  const [selectedLawyerId, setSelectedLawyerId] = useState<number | "">("");
  const [confirmDeadlines, setConfirmDeadlines] = useState(true);
  const navigate = useNavigate();
  const [prepareOpen, setPrepareOpen] = useState(false);
  const [responseType, setResponseType] = useState<ResponseType>("notice_to_court");
  const [responseInstructions, setResponseInstructions] = useState("");

  // "Prepare response": the court document becomes a filing workflow on the chosen case
  // (Hebrew court-format draft → exhibits → נט המשפט package).
  const handlePrepareResponse = async () => {
    if (!selectedCaseId) {
      showSnackbar(t("intake.selectCaseFirst"), { type: "warning" });
      return;
    }
    setSubmitting(true);
    try {
      const workflow = await workflowsApi.startFromDocument({
        document_id: itemId,
        response_type: responseType,
        case_id: Number(selectedCaseId),
        instructions: responseInstructions.trim() || undefined,
      });
      // Choosing the case here is the routing decision too: file the item and keep the
      // court's deadlines on the case, so marking the response as filed can close them.
      try {
        await intakeService.confirm(itemId, {
          case_id: Number(selectedCaseId),
          lawyer_id: selectedLawyerId ? Number(selectedLawyerId) : undefined,
          confirm_deadlines: confirmDeadlines,
        } as ConfirmIntakeRequest);
      } catch (err) {
        showSnackbar(getApiErrorMessage(err, t("intake.confirmFailed")), { type: "warning" });
      }
      showSnackbar(t("intake.responseStarted"), { type: "success" });
      navigate(`/cases/${workflow.case_id}/workflows/${workflow.id}`);
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("intake.responseFailed")), { type: "error" });
    } finally {
      setSubmitting(false);
    }
  };

  useEffect(() => {
    setLoading(true);
    setPrepareOpen(false);
    setDetail(null);
    setShowAllDates(false);
    setShowAllEntities(false);
    setExpandedDataSections({
      overview: true,
      deadlines: true,
      dates: false,
      entities: true,
      amounts: false,
    });
    Promise.all([
      intakeService.getDetail(itemId),
      api.get("/v1/cases").then((r) => r.data as Case[]),
    ])
      .then(([d, c]) => {
        setDetail(d);
        setCases(c);
        if (d.suggested_case) setSelectedCaseId(d.suggested_case.case_id);
      })
      .catch((err) => {
        showSnackbar(getApiErrorMessage(err, t("intake.loadFailed")), { type: "error" });
      })
      .finally(() => setLoading(false));
  }, [itemId]);

  const handleConfirm = async () => {
    if (!selectedCaseId) {
      showSnackbar(t("intake.selectCaseFirst"), { type: "warning" });
      return;
    }
    setSubmitting(true);
    try {
      await intakeService.confirm(itemId, {
        case_id: Number(selectedCaseId),
        lawyer_id: selectedLawyerId ? Number(selectedLawyerId) : undefined,
        confirm_deadlines: confirmDeadlines,
      } as ConfirmIntakeRequest);
      showSnackbar(t("intake.confirmed"), {
        type: "success",
      });
      onConfirmed();
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("intake.confirmFailed")), { type: "error" });
    } finally {
      setSubmitting(false);
    }
  };

  const toggleDataSection = (section: keyof typeof expandedDataSections) => {
    setExpandedDataSections((current) => ({
      ...current,
      [section]: !current[section],
    }));
  };

  const handleDismiss = async () => {
    setSubmitting(true);
    try {
      await intakeService.dismiss(itemId);
      showSnackbar(t("intake.dismissed"), { type: "success" });
      onDismissed();
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("intake.dismissFailed")), { type: "error" });
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeadlineDecision = async (d: DeadlineDetail, decision: "confirm" | "dismiss") => {
    setDecidingDeadlineId(d.id);
    try {
      const nextStatus = decision === "confirm" ? "confirmed" : "dismissed";
      if (decision === "confirm") await confirmDeadline(d.id);
      else await dismissDeadline(d.id);
      setDetail((prev) =>
        prev
          ? {
              ...prev,
              ai: {
                ...prev.ai,
                deadlines: (prev.ai.deadlines ?? [])
                  .map((x) => (x.id === d.id ? { ...x, status: nextStatus as DeadlineDetail["status"] } : x))
                  .filter((x) => x.status !== "dismissed"),
              },
            }
          : prev,
      );
      showSnackbar(decision === "confirm" ? t("deadlines.confirmed") : t("deadlines.dismissed"), {
        type: decision === "confirm" ? "success" : "info",
      });
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("caseDetail.deadlineUpdateFailed")), { type: "error" });
    } finally {
      setDecidingDeadlineId(null);
    }
  };

  if (loading)
    return (
      <div className="flex-1 flex items-center justify-center" role="status">
        <Loader2 className="h-8 w-8 text-indigo-500 animate-spin" aria-label={t("common.loading")} />
      </div>
    );
  if (!detail) return null;

  const isCompleted = detail.status === "completed";
  const ai = detail.ai;

  // sort deadlines: overdue first, then by days_until asc
  const sortedDeadlines = [...(ai.deadlines ?? [])].filter((d) => d.status !== "dismissed").sort(
    (a, b) => Number(!!a.historical) - Number(!!b.historical) || a.days_until - b.days_until,
  );
  const hasOverdue = sortedDeadlines.some((d) => !d.historical && d.days_until <= 0);

  // dates — cap at 4 unless expanded
  const allDates = ai.dates ?? [];
  const visibleDates = showAllDates ? allDates : allDates.slice(0, 4);

  // entities
  const allEntities = ai.entities ?? [];
  const visibleEntities = showAllEntities
    ? allEntities
    : allEntities.slice(0, 4);

  // financial amounts
  const amounts = ai.amounts ?? [];

  // case numbers
  const caseNumbers = ai.case_numbers ?? [];

  const priorityMap: Record<string, string> = {
    urgent: "bg-red-100 text-red-700 border-red-200",
    high: "bg-orange-100 text-orange-700 border-orange-200",
    medium: "bg-amber-100 text-amber-700 border-amber-200",
    low: "bg-slate-100 text-slate-500 border-slate-200",
  };

  return (
    <div className="flex flex-col h-full bg-slate-50">
      {/* ── Sticky header ───────────────────────────────────────────── */}
      <div className="bg-white px-4 sm:px-8 py-5 border-b border-gray-200 shadow-sm shrink-0 z-10">
        <div className="flex items-start gap-3 mb-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-xl font-bold text-gray-900 mb-1 leading-tight break-words" dir="auto">
              {intakeTitle(detail.subject, detail.filename)}
            </h2>
            {intakeSubtitle(detail.subject, detail.filename) && (
              <p className="mb-1 flex items-center gap-1.5 text-sm text-gray-700">
                <Mail className="w-3.5 h-3.5 shrink-0 text-gray-500" aria-hidden="true" />
                <span className="min-w-0 truncate" dir="auto">
                  {intakeSubtitle(detail.subject, detail.filename)}
                </span>
              </p>
            )}
            <div className="flex items-center flex-wrap gap-x-2 gap-y-1 text-sm text-gray-600">
              <bdi>{detail.from_address}</bdi>
              <span aria-hidden="true">·</span>
              <span>{formatDateTimeIL(detail.received_at, i18n.language)}</span>
              {/* deadline summary in header */}
              {sortedDeadlines.length > 0 && (
                <>
                  <span aria-hidden="true">·</span>
                  <span
                    className={cn(
                      "flex items-center gap-1 font-medium",
                      hasOverdue ? "text-red-700" : "text-orange-700",
                    )}
                  >
                    <Clock className="w-3.5 h-3.5" aria-hidden="true" />
                    {t("intake.deadlineCount", { count: sortedDeadlines.length })}
                    {hasOverdue && ` — ${t("deadlines.overdue")}`}
                  </span>
                </>
              )}
            </div>
          </div>
          <span
            className={cn(
              "inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-bold border shadow-sm shrink-0",
              priorityMap[detail.priority] ?? priorityMap.low,
            )}
          >
            {detail.priority === "urgent" && (
              <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
            )}
            {t(`intake.priority.${detail.priority}`, {
              defaultValue: detail.priority.charAt(0).toUpperCase() + detail.priority.slice(1),
            })}
          </span>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="shrink-0 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition-colors"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              {t("common.close")}
            </button>
          )}
        </div>

        <div className="flex gap-2" role="tablist">
          {(["ai", "email"] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={activeTab === tab}
              onClick={() => setActiveTab(tab)}
              className={cn(
                "px-4 py-1.5 rounded-md text-sm font-semibold flex items-center gap-2 transition-colors",
                activeTab === tab
                  ? "bg-indigo-50 border border-indigo-200 text-indigo-700"
                  : "bg-white border border-gray-200 text-gray-600 hover:bg-gray-50",
              )}
            >
              {tab === "ai" ? (
                <>
                  <Zap className="w-4 h-4" aria-hidden="true" /> {t("intake.tabs.ai")}
                </>
              ) : (
                <>
                  <Paperclip className="w-4 h-4" aria-hidden="true" /> {t("intake.tabs.email")}
                </>
              )}
            </button>
          ))}
        </div>
      </div>

      {/* ── Scrollable body ─────────────────────────────────────────── */}
      <div className="flex-1 overflow-y-auto px-4 sm:px-8 py-6 pb-32 sm:pb-24">
        {activeTab === "email" ? (
          <div className="bg-white rounded-xl border border-gray-200 shadow-sm p-6">
            <div className="text-xs text-gray-600 uppercase tracking-wider font-medium mb-4">
              {t("intake.originalEmailContent")}
            </div>
            <div className="text-sm text-gray-700 leading-relaxed whitespace-pre-wrap" dir="auto">
              {detail.body_preview || t("documentViewer.noContentAvailable")}
            </div>
            {detail.filename && (
              <div className="mt-5 pt-4 border-t border-gray-100">
                <div className="flex items-center gap-2 p-3 bg-gray-50 rounded-lg border border-gray-200 w-fit">
                  <Paperclip className="w-4 h-4 text-gray-500" aria-hidden="true" />
                  <span className="text-sm text-gray-700 font-medium" dir="auto">
                    {detail.filename}
                  </span>
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
            {/* ── PRIMARY COL: extracted document data ─────────────── */}
            <div className="xl:col-span-8 2xl:col-span-9 space-y-5">
              {/* Document Data */}
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-3 px-1">
                  <div>
                    <h3 className="text-base font-bold text-gray-900">{t("intake.documentData")}</h3>
                    <p className="text-xs text-gray-600">{t("intake.documentDataHint")}</p>
                  </div>
                  <div className="hidden sm:flex items-center gap-2 text-xs font-semibold text-gray-600">
                    <span className="rounded-full bg-white border border-gray-200 px-2 py-1">
                      {t("intake.entityCount", { count: allEntities.length })}
                    </span>
                    <span className="rounded-full bg-white border border-gray-200 px-2 py-1">
                      {t("intake.dateCount", { count: allDates.length })}
                    </span>
                  </div>
                </div>

                <DataAccordion
                  icon={Tag}
                  title={t("intake.overview")}
                  open={expandedDataSections.overview}
                  onToggle={() => toggleDataSection("overview")}
                  hint={detail.classification || t("intake.overviewHint")}
                >
                  <div className="flex flex-wrap gap-2">
                    {detail.classification &&
                    detail.classification !== "Pending Analysis" ? (
                      <span className="px-3 py-1.5 bg-blue-50 text-blue-700 border border-blue-200 rounded-full text-sm font-semibold">
                        {detail.classification}
                      </span>
                    ) : (
                      <span className="px-3 py-1.5 bg-gray-100 text-gray-600 border border-gray-200 rounded-full text-sm font-medium">
                        {t("intake.pendingAnalysis")}
                      </span>
                    )}
                    {detail.language && (
                      <span className="px-3 py-1.5 bg-gray-100 text-gray-700 border border-gray-200 rounded-full text-sm font-semibold uppercase">
                        {detail.language}
                      </span>
                    )}
                    {caseNumbers.map((caseNo, i) => (
                      <span
                        key={i}
                        className="px-3 py-1.5 bg-purple-50 text-purple-700 border border-purple-200 rounded-full text-sm font-semibold flex items-center gap-1.5"
                      >
                        <Hash className="w-3.5 h-3.5" aria-hidden="true" />
                        {caseNo}
                      </span>
                    ))}
                  </div>
                </DataAccordion>

                {sortedDeadlines.length > 0 && (
                  <DataAccordion
                    icon={Calendar}
                    title={t("intake.deadlines")}
                    count={sortedDeadlines.length}
                    open={expandedDataSections.deadlines}
                    onToggle={() => toggleDataSection("deadlines")}
                    hint={hasOverdue ? t("intake.deadlinesOverdueHint") : t("intake.deadlinesHint")}
                  >
                    <div className="flex items-center justify-between gap-3 mb-3 rounded-lg bg-slate-50 border border-slate-200 px-3 py-2">
                      <span className="text-xs font-medium text-gray-700" id="intake-confirm-deadlines-desc">
                        {t("intake.confirmDeadlinesHint")}
                      </span>
                      <label className="flex items-center gap-2 text-xs text-gray-700 font-semibold cursor-pointer shrink-0">
                        <input
                          type="checkbox"
                          aria-describedby="intake-confirm-deadlines-desc"
                          checked={confirmDeadlines}
                          onChange={(e) => setConfirmDeadlines(e.target.checked)}
                          className="w-3.5 h-3.5 text-indigo-600 rounded border-gray-300 focus:ring-indigo-500"
                        />
                        {t("deadlines.confirm")}
                      </label>
                    </div>
                    <div className="space-y-2">
                      {sortedDeadlines.map((d, i) => (
                        <DeadlineRow
                          key={d.id}
                          d={d}
                          first={i === 0}
                          onDecision={handleDeadlineDecision}
                          deciding={decidingDeadlineId === d.id}
                        />
                      ))}
                    </div>
                  </DataAccordion>
                )}

                {allEntities.length > 0 && (
                  <DataAccordion
                    icon={Users}
                    title={t("intake.parties")}
                    count={allEntities.length}
                    open={expandedDataSections.entities}
                    onToggle={() => toggleDataSection("entities")}
                    hint={t("intake.partiesHint")}
                  >
                    <div className="space-y-2">
                      {visibleEntities.map((e, i) => {
                        const initials = (e.name || "??")
                          .split(" ")
                          .map((n: string) => n[0])
                          .join("")
                          .toUpperCase()
                          .slice(0, 2);
                        return (
                          <div
                            key={i}
                            className="flex items-start gap-3 p-3 rounded-lg border border-gray-100 bg-gray-50/70 hover:bg-gray-50 transition-colors"
                          >
                            <Avatar initials={initials} variant={i} />
                            <div className="flex-1 min-w-0">
                              <div className="flex items-start justify-between gap-2">
                                <p className="text-sm font-bold text-gray-900 truncate" dir="auto">
                                  {e.name}
                                </p>
                                {e.role && (
                                  <span className="px-2 py-0.5 bg-white border border-gray-200 text-gray-700 rounded-full text-xs font-semibold uppercase tracking-wide shrink-0">
                                    {e.role}
                                  </span>
                                )}
                              </div>
                              <div className="mt-1 grid grid-cols-1 sm:grid-cols-2 gap-x-3 gap-y-1">
                                {e.id_number && (
                                  <span className="text-xs text-gray-600 flex items-center gap-1 min-w-0">
                                    <Hash className="w-3 h-3 shrink-0" aria-hidden="true" />
                                    <span className="truncate">{e.id_number}</span>
                                  </span>
                                )}
                                {e.contact && (
                                  <span className="text-xs text-gray-600 flex items-center gap-1 min-w-0">
                                    <Phone className="w-3 h-3 shrink-0" aria-hidden="true" />
                                    <span className="truncate">{e.contact}</span>
                                  </span>
                                )}
                                {e.firm && (
                                  <span className="text-xs text-gray-600 flex items-center gap-1 min-w-0 sm:col-span-2">
                                    <Building2 className="w-3 h-3 shrink-0" aria-hidden="true" />
                                    <span className="truncate">{e.firm}</span>
                                  </span>
                                )}
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                    {allEntities.length > 4 && (
                      <button
                        type="button"
                        onClick={() => setShowAllEntities((v) => !v)}
                        className="mt-3 w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-indigo-700 font-semibold hover:bg-indigo-50 transition-colors"
                      >
                        {showAllEntities
                          ? t("intake.showFewerParties")
                          : t("intake.showMoreParties", { count: allEntities.length - 4 })}
                      </button>
                    )}
                  </DataAccordion>
                )}

                {allDates.length > 0 && (
                  <DataAccordion
                    icon={Clock}
                    title={t("intake.extractedDates")}
                    count={allDates.length}
                    open={expandedDataSections.dates}
                    onToggle={() => toggleDataSection("dates")}
                    hint={t("intake.extractedDatesHint")}
                  >
                    <div className="rounded-lg border border-gray-100 overflow-hidden">
                      {visibleDates.map((d: any, i: number) => (
                        <div
                          key={i}
                          className="flex justify-between items-center gap-3 px-3 py-2.5 text-sm border-b border-gray-100 last:border-b-0 bg-gray-50/50"
                        >
                          <span className="text-gray-700 truncate pe-3" dir="auto">
                            {d.description || d.type || t("forms.date")}
                          </span>
                          <div className="shrink-0 flex items-center gap-2">
                            {d.is_critical_deadline && (
                              <span title={t("common.criticalDeadline")}>
                                <BadgeCheck className="w-3.5 h-3.5 text-red-600" aria-label={t("common.criticalDeadline")} />
                              </span>
                            )}
                            <span className="font-semibold text-gray-900 tabular-nums">
                              {d.date}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                    {allDates.length > 4 && (
                      <button
                        type="button"
                        onClick={() => setShowAllDates((v) => !v)}
                        className="mt-3 w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-indigo-700 font-semibold hover:bg-indigo-50 transition-colors"
                      >
                        {showAllDates
                          ? t("intake.showFewerDates")
                          : t("intake.showMoreDates", { count: allDates.length - 4 })}
                      </button>
                    )}
                  </DataAccordion>
                )}

                {amounts.length > 0 && (
                  <DataAccordion
                    icon={DollarSign}
                    title={t("intake.financialTerms")}
                    count={amounts.length}
                    open={expandedDataSections.amounts}
                    onToggle={() => toggleDataSection("amounts")}
                    hint={t("intake.financialTermsHint")}
                  >
                    <div className="rounded-lg border border-gray-100 overflow-hidden">
                      {amounts.map((a: any, i: number) => (
                        <div
                          key={i}
                          className="flex items-start justify-between px-3 py-3 gap-3 border-b border-gray-100 last:border-b-0 bg-gray-50/50"
                        >
                          <div className="min-w-0">
                            <p className="text-sm font-medium text-gray-800 truncate" dir="auto">
                              {a.description || t("documentViewer.amount")}
                            </p>
                            {(a.payer || a.payee) && (
                              <p className="text-xs text-gray-600 mt-1 truncate" dir="auto">
                                {a.payer && t("intake.from", { name: a.payer })}
                                {a.payer && a.payee && " · "}
                                {a.payee && t("intake.to", { name: a.payee })}
                              </p>
                            )}
                          </div>
                          <span className="font-bold text-gray-900 shrink-0 tabular-nums rounded-lg bg-white border border-gray-200 px-2.5 py-1">
                            {a.amount} {a.currency}
                          </span>
                        </div>
                      ))}
                    </div>
                  </DataAccordion>
                )}
              </div>
            </div>

            {/* ── SIDE RAIL: summary and routing ───────────────────── */}
            <div className="xl:col-span-4 2xl:col-span-3 space-y-4">
              {/* AI Summary */}
              <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
                <div className="bg-indigo-50/50 px-4 py-3 border-b border-gray-100 flex items-center gap-2">
                  <Zap className="w-4 h-4 text-indigo-600" aria-hidden="true" />
                  <h3 className="font-bold text-gray-800 text-xs tracking-wide uppercase">
                    {t("documentViewer.aiSummary")}
                  </h3>
                </div>
                <div className="p-4">
                  {ai.summary ? (
                    <p className="text-gray-700 text-sm leading-relaxed line-clamp-[10] whitespace-pre-wrap" dir="auto">
                      {ai.summary}
                    </p>
                  ) : (
                    <p className="text-gray-600 italic text-sm">{t("intake.summaryUnavailable")}</p>
                  )}
                </div>
              </div>

              {/* Suggested Case */}
              {detail.suggested_case ? (
                <div className="bg-emerald-50 rounded-xl border border-emerald-200 shadow-sm p-5">
                  <div className="flex justify-between items-start mb-3">
                    <h3 className="font-bold text-emerald-800 text-sm tracking-wide uppercase flex items-center gap-1.5">
                      <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
                      {t("intake.suggestedCase")}
                    </h3>
                    <span className="bg-emerald-200 text-emerald-900 text-xs font-bold px-2 py-0.5 rounded uppercase tracking-wider">
                      {t("intake.matchConfidence", {
                        level: t(`intake.confidence.${detail.suggested_case.confidence}`, {
                          defaultValue: detail.suggested_case.confidence,
                        }),
                      })}
                    </span>
                  </div>
                  <div className="bg-white rounded-lg border border-emerald-100 p-3 mb-3">
                    <h4 className="font-bold text-gray-900" dir="auto">
                      #{detail.suggested_case.case_id} —{" "}
                      {detail.suggested_case.case_title}
                    </h4>
                    <p className="text-xs text-gray-600 mt-1" dir="auto">
                      {detail.suggested_case.reason}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      setSelectedCaseId(detail.suggested_case!.case_id)
                    }
                    className="w-full py-2.5 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-sm font-semibold transition-colors shadow-sm flex justify-center items-center gap-2"
                  >
                    <Link2 className="w-4 h-4" aria-hidden="true" />
                    {t("intake.useSuggestion")}
                  </button>
                </div>
              ) : (
                <div className="bg-white rounded-xl border border-gray-200 shadow-sm p-5">
                  <SectionHead icon={Link2} label={t("intake.suggestedCase")} />
                  <p className="text-sm text-gray-600 italic">{t("intake.noSuggestedCase")}</p>
                </div>
              )}

              {/* Routing form */}
              {!isCompleted && (
                <div className="bg-white rounded-xl border border-gray-200 shadow-sm p-5">
                  <SectionHead icon={ArrowRight} label={t("intake.routing")} />
                  <div className="space-y-4">
                    <div>
                      <label htmlFor="intake-case-select" className="block text-xs font-semibold text-gray-700 mb-1.5">
                        {t("intake.linkToCase")} <span className="text-red-600" aria-hidden="true">*</span>
                      </label>
                      <select
                        id="intake-case-select"
                        required
                        value={selectedCaseId}
                        onChange={(e) =>
                          setSelectedCaseId(
                            e.target.value ? Number(e.target.value) : "",
                          )
                        }
                        className="w-full bg-gray-50 border border-gray-300 text-gray-900 text-sm rounded-lg focus:ring-indigo-500 focus:border-indigo-500 p-2.5"
                      >
                        <option value="">{t("intake.selectCase")}</option>
                        {cases.map((c) => (
                          <option key={c.id} value={c.id}>
                            #{c.id} — {c.title}
                          </option>
                        ))}
                      </select>
                    </div>
                    {detail.available_lawyers.length > 0 && (
                      <div>
                        <label htmlFor="intake-lawyer-select" className="block text-xs font-semibold text-gray-700 mb-1.5">
                          {t("casesPage.assignLawyer")}
                        </label>
                        <select
                          id="intake-lawyer-select"
                          value={selectedLawyerId}
                          onChange={(e) =>
                            setSelectedLawyerId(
                              e.target.value ? Number(e.target.value) : "",
                            )
                          }
                          className="w-full bg-gray-50 border border-gray-300 text-gray-900 text-sm rounded-lg focus:ring-indigo-500 focus:border-indigo-500 p-2.5"
                        >
                          <option value="">{t("casesPage.unassigned")}</option>
                          {detail.available_lawyers.map((l) => (
                            <option key={l.id} value={l.id}>
                              {l.name}
                            </option>
                          ))}
                        </select>
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* Completed state */}
              {isCompleted && (
                <div className="bg-emerald-50 rounded-xl border border-emerald-200 p-5">
                  <div className="flex items-center gap-2 text-emerald-700">
                    <CheckCircle2 className="h-5 w-5" aria-hidden="true" />
                    <div>
                      <p className="font-semibold">
                        {t("intake.linkedToCase", { id: detail.case_id })}
                      </p>
                      <p className="text-xs text-emerald-700 mt-0.5">{t("intake.processed")}</p>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* ── Sticky footer ───────────────────────────────────────────── */}
      {!isCompleted && (
        <div className="absolute bottom-0 inset-x-0 bg-white/95 backdrop-blur border-t border-gray-200 px-4 sm:px-8 py-3 shadow-[0_-8px_24px_-18px_rgba(15,23,42,0.45)] z-20">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <button
              type="button"
              onClick={handleDismiss}
              disabled={submitting}
              className="h-10 px-3.5 rounded-lg text-red-600 hover:bg-red-50 font-semibold text-sm transition-colors inline-flex items-center justify-center gap-2 disabled:opacity-50 sm:w-auto w-full order-2 sm:order-1"
            >
              <Trash2 className="w-4 h-4" aria-hidden="true" />
              {t("intake.delete")}
            </button>
            <div className="grid grid-cols-1 sm:grid-cols-[140px_minmax(220px,1fr)] gap-2 sm:gap-3 sm:w-auto w-full order-1 sm:order-2">
              {featureFlags.legalWorkflows ? (
                <div className="relative">
                  <button
                    type="button"
                    onClick={() => setPrepareOpen((open) => !open)}
                    disabled={submitting || !selectedCaseId}
                    title={!selectedCaseId ? t("intake.prepareNeedsCase") : undefined}
                    aria-expanded={prepareOpen}
                    className="h-10 w-full px-4 bg-white border border-indigo-300 text-indigo-800 rounded-lg text-sm font-semibold hover:bg-indigo-50 transition-colors shadow-sm disabled:opacity-50"
                  >
                    {t("intake.prepareResponse")}
                  </button>
                  {prepareOpen && (
                    <div className="absolute bottom-12 end-0 z-30 w-80 rounded-xl border border-gray-200 bg-white p-4 shadow-xl">
                      <label className="block text-sm font-medium text-gray-800">
                        {t("intake.responseType")}
                        <select
                          value={responseType}
                          onChange={(e) => setResponseType(e.target.value as ResponseType)}
                          className="mt-1 block w-full rounded-md border border-gray-300 px-2 py-1.5 text-sm"
                        >
                          {RESPONSE_TYPES.map((type) => (
                            <option key={type} value={type}>
                              {t(`workflows.responseTypes.${type}`)}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="mt-3 block text-sm font-medium text-gray-800">
                        {t("intake.responseInstructions")}
                        <textarea
                          value={responseInstructions}
                          onChange={(e) => setResponseInstructions(e.target.value)}
                          rows={3}
                          dir="auto"
                          placeholder={t("intake.responseInstructionsPlaceholder")}
                          className="mt-1 block w-full rounded-md border border-gray-300 px-2 py-1.5 text-sm"
                        />
                      </label>
                      <button
                        type="button"
                        onClick={handlePrepareResponse}
                        disabled={submitting}
                        className="mt-3 h-9 w-full rounded-lg bg-indigo-600 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                      >
                        {t("intake.startDrafting")}
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                <button
                  type="button"
                  disabled
                  title={t("intake.saveDraftSoon")}
                  className="h-10 px-4 bg-white border border-gray-300 text-gray-700 rounded-lg text-sm font-semibold hover:bg-gray-50 transition-colors shadow-sm disabled:opacity-50"
                >
                  {t("intake.saveDraft")}
                </button>
              )}
              <button
                type="button"
                onClick={handleConfirm}
                disabled={submitting || !selectedCaseId}
                className="h-10 px-5 bg-indigo-600 text-white rounded-lg text-sm font-semibold hover:bg-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors shadow-sm inline-flex items-center justify-center gap-2 whitespace-nowrap"
              >
                {submitting ? (
                  <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
                ) : (
                  <ArrowRight className="w-4 h-4 rtl:rotate-180" aria-hidden="true" />
                )}
                {t("intake.confirmAndRoute")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
