
import { OverviewCards } from '../../components/dashboard/OverviewCards';
import { OrgAdminOverview } from '../../components/dashboard/OrgAdminOverview';
import { EmployeeTable } from '../../components/dashboard/EmployeeTable';
import { WorkloadChart } from '../../components/dashboard/WorkloadChart';
import { DeadlineHealthWidget } from '../../components/dashboard/DeadlineHealthWidget';
import { AiHealthWidget } from '../../components/dashboard/AiHealthWidget';
import { RecentDocs } from '../../components/dashboard/RecentDocs';
import { AttentionToday } from '../../components/dashboard/AttentionToday';
import { useAuth } from '../../context/AuthContext';
import { usePermissions } from '../../hooks/usePermissions';
import { useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Briefcase, FileText, Mail, Search, ArrowRight, Zap } from 'lucide-react';
import { formatDate } from '../../lib/formatters';
import { israelHour } from '../../lib/datetime';

export default function Dashboard() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const { t, i18n } = useTranslation();

  const hour = israelHour();
  const greetingKey = hour < 12 ? 'dashboard.greeting.morning'
    : hour < 18 ? 'dashboard.greeting.afternoon'
    : 'dashboard.greeting.evening';
  const firstName = user?.name?.split(' ')[0] ?? '';

  const isOrgAdmin = user?.role === 'org_admin' || user?.role === 'admin';

  const { canWrite } = usePermissions();
  // Creating a case and uploading are for people who may write; a viewer gets the rest.
  const quickActions = [
    { id: 'new-case', icon: Briefcase, labelKey: 'dashboard.actions.newCase', descKey: 'dashboard.actions.newCaseDesc', path: '/cases?newCase=true', color: 'text-blue-600 bg-blue-50' },
    { id: 'upload-document', icon: FileText, labelKey: 'dashboard.actions.uploadDocument', descKey: 'dashboard.actions.uploadDocumentDesc', path: '/documents', color: 'text-emerald-600 bg-emerald-50' },
    { id: 'email-intake', icon: Mail, labelKey: 'dashboard.actions.emailIntake', descKey: 'dashboard.actions.emailIntakeDesc', path: '/email', color: 'text-amber-600 bg-amber-50' },
    { id: 'search', icon: Search, labelKey: 'dashboard.actions.search', descKey: 'dashboard.actions.searchDesc', path: '/search', color: 'text-purple-600 bg-purple-50' },
    { id: 'ai-document-search', icon: Zap, labelKey: 'dashboard.actions.aiDocumentSearch', descKey: 'dashboard.actions.aiDocumentSearchDesc', path: '/documents', color: 'text-violet-600 bg-violet-50' },
  ].filter((action) => canWrite || !['new-case', 'upload-document'].includes(action.id));

  return (
    <div className="space-y-6">
      {/* Hero greeting */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-3xl font-serif font-bold text-slate-800 tracking-tight">
            {firstName ? `${t(greetingKey)}, ${firstName}` : t(greetingKey)}
          </h1>
          <p className="text-sm text-slate-600 mt-0.5" dir={i18n.dir()}>
            {formatDate(new Date(), { weekday: 'long', month: 'long', day: 'numeric' })}
          </p>
        </div>
      </div>

      {/* First: what needs the lawyer today */}
      <AttentionToday />

      {/* Stats — org admin gets the enhanced version */}
      {isOrgAdmin ? <OrgAdminOverview /> : <OverviewCards />}

      {/* Two-column content */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Recent Documents - spans 2 cols */}
        <div className="lg:col-span-2">
          <RecentDocs />
        </div>

        {/* Quick Actions */}
        <div>
          <div className="bg-white rounded-2xl p-5">
            <div className="flex items-center gap-2 mb-4">
              <Zap className="h-4 w-4 text-slate-500" aria-hidden="true" />
              <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wide">{t('dashboard.quickActions')}</h3>
            </div>
            <div className="space-y-2">
              {quickActions.map((action) => (
                <button
                  key={action.id}
                  onClick={() => navigate(action.path)}
                  type="button"
                  className="w-full flex items-center gap-3 p-3 rounded-xl hover:bg-slate-50 transition-colors group text-start"
                >
                  <div className={`p-2 rounded-lg shrink-0 ${action.color}`}>
                    <action.icon className="h-4 w-4" aria-hidden="true" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-semibold text-slate-700">{t(action.labelKey)}</p>
                    <p className="text-xs text-slate-600">{t(action.descKey)}</p>
                  </div>
                  <ArrowRight className="h-3.5 w-3.5 text-slate-500 group-hover:text-slate-600 transition-colors shrink-0 rtl:rotate-180" aria-hidden="true" />
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* The firm's management view: team, workload, deadline health, processing */}
      {isOrgAdmin && (
        <>
          <EmployeeTable />
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <WorkloadChart />
            <DeadlineHealthWidget />
          </div>
          <AiHealthWidget />
        </>
      )}
    </div>
  );
}
