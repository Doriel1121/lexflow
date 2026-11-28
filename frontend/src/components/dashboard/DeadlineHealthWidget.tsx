import { useState, useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { AlertTriangle, Clock, CheckCircle2, Shield, Sparkles, Check, X } from 'lucide-react';
import api from '../../services/api';
import type { Deadline, DeadlineHealth } from '../../types';
import { confirmDeadline, dismissDeadline, getDeadlineSummary, listDeadlines } from '../../services/deadlines';
import { useSnackbar } from '../../context/SnackbarContext';
import { getApiErrorMessage } from '../../lib/apiError';
import { formatDateTimeIL } from '../../lib/datetime';
import { queryKeys } from '../../lib/queryClient';

/** How many AI suggestions to list inline; the rest are summarized. */
const REVIEW_LIST_LIMIT = 3;
const SUGGESTED_PARAMS = { status: 'suggested', limit: REVIEW_LIST_LIMIT } as const;

export function DeadlineHealthWidget() {
  const { t, i18n } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const queryClient = useQueryClient();
  const [health, setHealth] = useState<DeadlineHealth | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => { fetchHealth(); }, []);

  // AI/NER suggestions awaiting review (optional section — errors stay silent).
  const summaryQuery = useQuery({ queryKey: queryKeys.deadlineSummary, queryFn: getDeadlineSummary });
  const suggestedQuery = useQuery({
    queryKey: queryKeys.deadlineList(SUGGESTED_PARAMS),
    queryFn: () => listDeadlines(SUGGESTED_PARAMS),
  });
  const suggestedCount = summaryQuery.data?.suggested ?? 0;
  const suggested: Deadline[] = suggestedQuery.data ?? [];

  const fetchHealth = async () => {
    try {
      const res = await api.get('/v1/org/analytics/deadlines');
      setHealth(res.data);
    } catch { /* silent */ } finally { setLoading(false); }
  };

  const decideMutation = useMutation({
    mutationFn: ({ deadline, decision }: { deadline: Deadline; decision: 'confirm' | 'dismiss' }) =>
      decision === 'confirm' ? confirmDeadline(deadline.id) : dismissDeadline(deadline.id),
    onSuccess: (_data, { decision }) => {
      showSnackbar(decision === 'confirm' ? t('deadlines.confirmed') : t('deadlines.dismissed'), {
        type: decision === 'confirm' ? 'success' : 'info',
      });
      // Refill the short list from the server so the next suggestion appears.
      void queryClient.invalidateQueries({ queryKey: ['deadlines'] });
      if (decision === 'confirm') fetchHealth();
    },
    onError: (err) => {
      showSnackbar(getApiErrorMessage(err, t('caseDetail.deadlineUpdateFailed')), { type: 'error' });
    },
  });
  const decidingId = decideMutation.isPending ? decideMutation.variables?.deadline.id ?? null : null;
  const decide = (deadline: Deadline, decision: 'confirm' | 'dismiss') => decideMutation.mutate({ deadline, decision });

  if (loading || !health) {
    return (
      <div className="bg-white rounded-2xl p-5 animate-pulse">
        <div className="h-5 bg-slate-100 rounded w-1/2 mb-4" />
        <div className="grid grid-cols-3 gap-3">
          {[1, 2, 3].map(i => <div key={i} className="h-16 bg-slate-50 rounded-xl" />)}
        </div>
      </div>
    );
  }

  const cards = [
    {
      label: t('dashboardPage.deadlineOverdue'),
      value: health.overdue,
      icon: AlertTriangle,
      bg: 'bg-red-50',
      text: 'text-red-600',
      ring: health.overdue > 0 ? 'ring-2 ring-red-200' : '',
    },
    {
      label: t('dashboardPage.deadlineDueIn7d'),
      value: health.approaching,
      icon: Clock,
      bg: 'bg-amber-50',
      text: 'text-amber-600',
      ring: '',
    },
    {
      label: t('dashboardPage.deadlineOnTrack'),
      value: health.on_track,
      icon: CheckCircle2,
      bg: 'bg-emerald-50',
      text: 'text-emerald-600',
      ring: '',
    },
  ];

  return (
    <div className="bg-white rounded-2xl p-5">
      <div className="flex items-center gap-2 mb-4">
        <Shield className="h-4 w-4 text-slate-500" aria-hidden="true" />
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wide">{t('dashboardPage.deadlineHealth')}</h3>
      </div>

      <div className="grid grid-cols-3 gap-3 mb-4">
        {cards.map(card => (
          <div key={card.label} className={`rounded-xl p-3 text-center ${card.bg} ${card.ring} transition-shadow`}>
            <card.icon className={`h-4 w-4 mx-auto mb-1 ${card.text}`} aria-hidden="true" />
            <p className={`text-2xl font-bold ${card.text}`}>{card.value}</p>
            <p className="text-xs text-slate-600 mt-0.5">{card.label}</p>
          </div>
        ))}
      </div>

      {/* AI/NER-suggested deadlines awaiting confirmation */}
      {suggestedCount > 0 && (
        <section aria-labelledby="deadline-review-title" className="mb-4 rounded-xl border border-dashed border-violet-300 bg-violet-50/60 p-3">
          <h4 id="deadline-review-title" className="flex items-center gap-1.5 text-xs font-bold text-violet-900">
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            {t('deadlines.reviewCount', { count: suggestedCount })}
          </h4>
          <ul className="mt-2 space-y-2">
            {suggested.map((d) => (
              <li key={d.id} className="rounded-lg bg-white border border-violet-100 px-2.5 py-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-xs font-semibold text-slate-800 truncate" dir="auto">
                      {d.title || d.description || t(`deadlines.types.${(d.deadline_type || 'other').toLowerCase()}`, { defaultValue: d.deadline_type || '' })}
                    </p>
                    <p className="text-xs text-slate-600">
                      <time dateTime={d.deadline_date}>{formatDateTimeIL(d.deadline_date, i18n.language)}</time>
                      {d.case_id != null && (
                        <>
                          {' · '}
                          <Link to={`/cases/${d.case_id}`} className="underline hover:text-slate-900">
                            {t('documentList.caseNumber', { id: d.case_id })}
                          </Link>
                        </>
                      )}
                    </p>
                  </div>
                  <div className="flex shrink-0 gap-1">
                    <button
                      type="button"
                      disabled={decidingId === d.id}
                      onClick={() => decide(d, 'confirm')}
                      aria-label={`${t('deadlines.confirm')}: ${d.title ?? ''}`}
                      title={t('deadlines.confirm')}
                      className="p-1.5 rounded-md bg-violet-700 text-white hover:bg-violet-800 disabled:opacity-50"
                    >
                      <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      disabled={decidingId === d.id}
                      onClick={() => decide(d, 'dismiss')}
                      aria-label={`${t('deadlines.dismiss')}: ${d.title ?? ''}`}
                      title={t('deadlines.dismiss')}
                      className="p-1.5 rounded-md border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
          {suggestedCount > suggested.length && (
            <p className="mt-2 text-xs text-violet-900">
              {t('deadlines.reviewMore', { count: suggestedCount - suggested.length })}
            </p>
          )}
        </section>
      )}

      {/* Compliance trend sparkline */}
      {health.compliance_trend.length > 0 && (
        <div>
          <p className="text-xs text-slate-500 mb-2">{t('dashboardPage.weeklyComplianceTrend')}</p>
          <div className="flex items-end gap-1 h-10">
            {health.compliance_trend.map((week, i) => (
              <div
                key={i}
                className="flex-1 rounded-t transition-all duration-300 hover:opacity-80"
                style={{
                  height: `${Math.max(week.rate, 5)}%`,
                  backgroundColor: week.rate >= 80 ? '#10b981' : week.rate >= 50 ? '#f59e0b' : '#ef4444',
                }}
                title={t('dashboardPage.weekComplianceTooltip', { date: week.week_start, rate: week.rate })}
              />
            ))}
          </div>
          <div className="flex justify-between mt-1">
            <span className="text-xs text-slate-600">{t('dashboardPage.fourWeeksAgo')}</span>
            <span className="text-xs text-slate-600">{t('dashboardPage.thisWeek')}</span>
          </div>
        </div>
      )}
    </div>
  );
}
