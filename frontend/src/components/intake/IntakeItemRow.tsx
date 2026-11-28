/**
 * components/intake/IntakeItemRow.tsx
 * Card with a leading accent bar, status chips, AI insight line, deadline
 * badge, and a quick-approve action.
 */
import { FileText, AlertTriangle, Clock, CheckCircle2, Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '../../lib/utils';
import { formatDateIL } from '../../lib/datetime';
import type { IntakeItem } from '../../services/intakeService';
import { intakeSubtitle, intakeTitle } from './intakeText';

// ── Priority accent colours (leading border) ──────────────────────────────
const PRIORITY_BORDER: Record<string, string> = {
  urgent: 'border-s-red-500',
  high:   'border-s-orange-400',
  medium: 'border-s-amber-400',
  low:    'border-s-slate-300',
};

// ── Priority badge ────────────────────────────────────────────────────────
function PriorityBadge({ priority }: { priority: string }) {
  const { t } = useTranslation();
  const map: Record<string, string> = {
    urgent: 'bg-red-100 text-red-800 border-red-200',
    high:   'bg-orange-100 text-orange-800 border-orange-200',
    medium: 'bg-amber-100 text-amber-800 border-amber-200',
    low:    'bg-slate-100 text-slate-700 border-slate-200',
  };
  return (
    <span className={cn(
      'inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-xs font-bold border uppercase tracking-wide',
      map[priority] ?? map.low,
    )}>
      {priority === 'urgent' && <AlertTriangle className="w-3 h-3" aria-hidden="true" />}
      {t(`intake.priority.${priority}`, { defaultValue: priority })}
    </span>
  );
}

// ── Classification chip ───────────────────────────────────────────────────
function ClassChip({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center text-xs font-medium px-1.5 py-0.5 rounded bg-blue-50 text-blue-800 border border-blue-200" dir="auto">
      {label}
    </span>
  );
}

// ── Deadline chip ─────────────────────────────────────────────────────────
function DeadlineChip({ days }: { days: number }) {
  const { t } = useTranslation();
  const overdue = days <= 0;
  const urgent  = days > 0 && days <= 3;
  return (
    <span className={cn(
      'inline-flex items-center gap-1 text-xs font-semibold',
      overdue ? 'text-red-700' : urgent ? 'text-red-700' : 'text-orange-700',
    )}>
      <Clock className="w-3.5 h-3.5" aria-hidden="true" />
      {overdue
        ? t('intake.overdueDays', { count: Math.abs(days) })
        : t('intake.dueInDays', { count: days })}
    </span>
  );
}

interface Props {
  item: IntakeItem;
  isSelected: boolean;
  onSelect: (id: number) => void;
  onQuickApprove: (item: IntakeItem) => void;
}

export function IntakeItemRow({ item, isSelected, onSelect, onQuickApprove }: Props) {
  const { t, i18n } = useTranslation();
  const isProcessing = item.processing_status === 'processing' || item.processing_status === 'pending';
  const title = intakeTitle(item.subject, item.filename);
  const subtitle = intakeSubtitle(item.subject, item.filename);

  return (
    <div
      className={cn(
        'relative group mx-3 mb-2 rounded-xl border transition-all duration-150',
        'border-s-4',
        PRIORITY_BORDER[item.priority] ?? 'border-s-slate-300',
        isSelected
          ? 'bg-indigo-50/50 border-indigo-100 shadow-sm'
          : 'bg-white border-gray-200 hover:border-gray-300 hover:shadow-sm',
      )}
    >
      {/* The whole card is one real button for keyboard + screen readers. */}
      <button
        type="button"
        onClick={() => onSelect(item.id)}
        aria-current={isSelected ? 'true' : undefined}
        className="block w-full text-start px-4 pt-4 pb-1 rounded-t-xl"
      >
        {/* Row 1 — document name + priority badge */}
        <span className="flex items-start justify-between gap-2 mb-1.5 ps-1">
          <span className="flex items-center gap-2 min-w-0">
            <FileText className="w-4 h-4 text-gray-500 shrink-0" aria-hidden="true" />
            <span className="text-sm font-bold text-gray-900 leading-tight truncate" dir="auto" title={title}>
              {title}
            </span>
          </span>
          <PriorityBadge priority={item.priority} />
        </span>

        {/* Row 2 — the email it came in (subject), then the sender */}
        {subtitle && (
          <span className="block text-xs text-gray-700 mb-0.5 ps-1 truncate" dir="auto" title={subtitle}>
            {subtitle}
          </span>
        )}
        <span className="block text-xs text-gray-600 mb-2 ps-1 truncate">
          <bdi>{item.from_address || '—'}</bdi>
        </span>

        {/* Row 3 — chips */}
        <span className="flex flex-wrap gap-1.5 mb-2 ps-1">
          {item.nearest_deadline_days !== null && (
            <span className={cn(
              'inline-flex items-center text-xs font-medium px-1.5 py-0.5 rounded border',
              item.nearest_deadline_days <= 0
                ? 'bg-amber-50 text-amber-800 border-amber-200'
                : 'bg-orange-50 text-orange-800 border-orange-200',
            )}>
              <AlertTriangle className="w-3 h-3 me-1" aria-hidden="true" />
              {t('intake.requiresAction')}
            </span>
          )}
          {item.classification && item.classification !== 'Pending Analysis' && (
            <ClassChip label={item.classification} />
          )}
        </span>

        {/* Row 4 — AI insight */}
        {!isProcessing && item.ai_insight && (
          <span className="block text-xs text-indigo-700 font-medium ps-1 truncate mb-2" dir="auto">
            {item.ai_insight}
          </span>
        )}
        {isProcessing && (
          <span className="text-xs text-slate-600 italic ps-1 flex items-center gap-1 mb-2">
            <Loader2 className="w-3 h-3 animate-spin" aria-hidden="true" /> {t('status.processing')}…
          </span>
        )}

      </button>

      {/* Footer — deadline, received date and quick approve. In the flow (not overlaid),
          so the approve button never covers the text above it. */}
      <div className="flex items-center justify-between gap-2 mx-4 mb-3 pt-2 border-t border-indigo-100/50 ps-1">
        {item.nearest_deadline_days !== null ? (
          <DeadlineChip days={item.nearest_deadline_days} />
        ) : (
          <span className="text-xs text-gray-600">
            {item.status === 'completed' ? (
              <span className="flex items-center gap-1 text-emerald-700">
                <CheckCircle2 className="w-3 h-3" aria-hidden="true" /> {t('status.completed')}
              </span>
            ) : t('intake.noDeadline')}
          </span>
        )}
        <span className="flex items-center gap-2 shrink-0">
          {item.suggested_case && item.status !== 'completed' && (
            <button
              type="button"
              onClick={() => onQuickApprove(item)}
              aria-label={t('intake.quickApprove', { subject: title })}
              className="px-2.5 py-1 bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-bold rounded-lg shadow-sm lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100 transition-opacity"
            >
              {t('intake.approve')}
            </button>
          )}
          <span className="text-xs text-gray-600 tabular-nums">
            {formatDateIL(item.received_at, i18n.language)}
          </span>
        </span>
      </div>
    </div>
  );
}
