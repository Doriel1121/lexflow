/**
 * "What needs attention" — the first thing a lawyer sees: the court deadlines coming up,
 * mail waiting to be routed, drafts waiting for approval and packages ready to file in
 * נט המשפט. Every row opens the place where the work is done.
 */
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { AlertTriangle, CalendarClock, ChevronLeft, FilePen, Inbox, Send } from "lucide-react";
import api from "../../services/api";
import { featureFlags } from "../../lib/featureFlags";
import { formatDateIL } from "../../lib/datetime";
import { cn } from "../../lib/utils";
import type { Deadline } from "../../types";

interface AttentionWorkflow {
  id: number;
  case_id: number;
  case_title: string;
  status: string;
  action: "review" | "file" | "failed";
  response_type: string | null;
  case_number: string | null;
}

const DAY = 86_400_000;
const daysUntil = (iso: string) => Math.ceil((new Date(iso).getTime() - Date.now()) / DAY);

export function AttentionToday() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();

  const deadlines = useQuery({
    queryKey: ["dashboard", "attention", "deadlines"],
    queryFn: async () => (await api.get<Deadline[]>("/v1/deadlines/", { params: { limit: 100 } })).data,
  });
  const cases = useQuery({
    queryKey: ["dashboard", "attention", "cases"],
    queryFn: async () => (await api.get<{ id: number; title: string }[]>("/v1/cases/")).data,
  });
  const intake = useQuery({
    queryKey: ["dashboard", "attention", "intake"],
    queryFn: async () =>
      (await api.get<{ summary: { requires_action: number; needs_review: number } }>("/v1/intake", { params: { limit: 1 } }))
        .data.summary,
  });
  const workflows = useQuery({
    queryKey: ["dashboard", "attention", "workflows"],
    queryFn: async () => (await api.get<AttentionWorkflow[]>("/v1/attention/workflows")).data,
    enabled: featureFlags.legalWorkflows,
  });

  const caseTitle = (id?: number) => (id ? cases.data?.find((c) => c.id === id)?.title : undefined);
  // Overdue (up to a week back — older ones are history) and the next two weeks.
  // The agenda holds what a person confirmed or the court set; AI suggestions wait in one row.
  const open = (deadlines.data ?? []).filter((d) => !d.is_completed && d.status !== "dismissed");
  const upcoming = open
    .filter((d) => d.status !== "suggested")
    .filter((d) => daysUntil(d.deadline_date) >= -7 && daysUntil(d.deadline_date) <= 14)
    .slice(0, 6);
  const toConfirm = open.filter((d) => d.status === "suggested" && daysUntil(d.deadline_date) >= -7).length;
  const waitingMail = (intake.data?.requires_action ?? 0) + (intake.data?.needs_review ?? 0);
  const toReview = (workflows.data ?? []).filter((w) => w.action === "review");
  const toFile = (workflows.data ?? []).filter((w) => w.action === "file");
  const failed = (workflows.data ?? []).filter((w) => w.action === "failed");

  const workflowLabel = (w: AttentionWorkflow) =>
    [
      w.response_type ? t(`workflows.responseTypes.${w.response_type}`, { defaultValue: w.response_type }) : null,
      w.case_number,
    ]
      .filter(Boolean)
      .join(" · ") || w.case_title;

  const actionRows = [
    ...toFile.map((w) => ({
      key: `file-${w.id}`, icon: Send, tone: "text-emerald-700 bg-emerald-50",
      title: t("attention.readyToFile"), detail: workflowLabel(w), sub: w.case_title,
      onClick: () => navigate(`/cases/${w.case_id}/workflows/${w.id}`),
    })),
    ...toReview.map((w) => ({
      key: `review-${w.id}`, icon: FilePen, tone: "text-primary-800 bg-primary-50",
      title: t("attention.draftToApprove"), detail: workflowLabel(w), sub: w.case_title,
      onClick: () => navigate(`/cases/${w.case_id}/workflows/${w.id}`),
    })),
    ...failed.map((w) => ({
      key: `failed-${w.id}`, icon: AlertTriangle, tone: "text-red-700 bg-red-50",
      title: t("attention.needsRetry"), detail: workflowLabel(w), sub: w.case_title,
      onClick: () => navigate(`/cases/${w.case_id}/workflows/${w.id}`),
    })),
    ...(toConfirm > 0
      ? [{
          key: "confirm", icon: CalendarClock, tone: "text-violet-800 bg-violet-50",
          title: t("attention.datesToConfirm", { count: toConfirm }), detail: t("attention.datesToConfirmHint"), sub: "",
          onClick: () => navigate("/email"),
        }]
      : []),
    ...(waitingMail > 0
      ? [{
          key: "mail", icon: Inbox, tone: "text-amber-800 bg-amber-50",
          title: t("attention.mailWaiting", { count: waitingMail }), detail: t("attention.mailWaitingHint"), sub: "",
          onClick: () => navigate("/email"),
        }]
      : []),
  ];

  const loading = deadlines.isLoading || intake.isLoading;

  return (
    <section className="bg-white rounded-2xl border border-slate-200 p-5" aria-labelledby="attention-title">
      <h2 id="attention-title" className="text-lg font-serif font-bold text-slate-900">{t("attention.title")}</h2>
      <div className="mt-4 grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Court deadlines */}
        <div>
          <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
            <CalendarClock className="h-3.5 w-3.5" aria-hidden="true" />
            {t("attention.deadlines")}
          </h3>
          {loading ? (
            <p className="mt-3 text-sm text-slate-500">{t("common.loading")}</p>
          ) : upcoming.length === 0 ? (
            <p className="mt-3 text-sm text-slate-500">{t("attention.noDeadlines")}</p>
          ) : (
            <ul className="mt-2 divide-y divide-slate-100">
              {upcoming.map((d) => {
                const days = daysUntil(d.deadline_date);
                return (
                  <li key={d.id}>
                    <button
                      type="button"
                      onClick={() => d.case_id && navigate(`/cases/${d.case_id}`)}
                      className="w-full flex items-center gap-3 py-2.5 text-start hover:bg-slate-50 rounded-lg px-2 -mx-2"
                    >
                      <span
                        className={cn(
                          "w-16 shrink-0 rounded-md px-1.5 py-1 text-center text-xs font-bold tabular-nums",
                          days < 0 ? "bg-red-50 text-red-700" : days <= 3 ? "bg-orange-50 text-orange-700" : "bg-slate-100 text-slate-700",
                        )}
                      >
                        {days < 0 ? t("attention.overdue") : days === 0 ? t("attention.today") : t("attention.inDays", { count: days })}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-slate-900" dir="auto">
                          {d.title || d.description || t(`deadlines.types.${d.deadline_type ?? "other"}`, { defaultValue: d.deadline_type })}
                        </span>
                        <span className="block truncate text-xs text-slate-500" dir="auto">
                          {formatDateIL(d.deadline_date, i18n.language)}
                          {caseTitle(d.case_id) ? ` · ${caseTitle(d.case_id)}` : ""}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {/* Work waiting for the lawyer */}
        <div>
          <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
            <FilePen className="h-3.5 w-3.5" aria-hidden="true" />
            {t("attention.waiting")}
          </h3>
          {actionRows.length === 0 ? (
            <p className="mt-3 text-sm text-slate-500">{loading ? t("common.loading") : t("attention.nothingWaiting")}</p>
          ) : (
            <ul className="mt-2 divide-y divide-slate-100">
              {actionRows.slice(0, 6).map((row) => (
                <li key={row.key}>
                  <button
                    type="button"
                    onClick={row.onClick}
                    className="w-full flex items-center gap-3 py-2.5 text-start hover:bg-slate-50 rounded-lg px-2 -mx-2 group"
                  >
                    <span className={cn("rounded-lg p-2 shrink-0", row.tone)}>
                      <row.icon className="h-4 w-4" aria-hidden="true" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-semibold text-slate-900">{row.title}</span>
                      <span className="block truncate text-xs text-slate-600" dir="auto">
                        {row.detail}
                        {row.sub && row.sub !== row.detail ? ` · ${row.sub}` : ""}
                      </span>
                    </span>
                    <ChevronLeft className="h-4 w-4 shrink-0 text-slate-400 group-hover:text-slate-700 ltr:rotate-180" aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
