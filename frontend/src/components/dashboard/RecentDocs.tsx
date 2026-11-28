import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { FileText } from "lucide-react";
import api from "../../services/api";
import { documentName } from "../intake/intakeText";

interface Document {
  id: number;
  filename: string;
  case_id: number;
  classification: string;
  created_at: string;
}

export function RecentDocs() {
  const { t } = useTranslation();
  const [documents, setDocuments] = useState<Document[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchRecentDocs();
  }, []);

  const fetchRecentDocs = async () => {
    try {
      const response = await api.get("/v1/documents/recent?limit=5");
      setDocuments(response.data);
    } catch (error) {
      console.error("Failed to fetch recent documents:", error);
    } finally {
      setLoading(false);
    }
  };

  const formatDate = (dateStr: string) => {
    if (!dateStr) return "?";
    const utcDateStr = dateStr.endsWith("Z") ? dateStr : `${dateStr}Z`;
    const date = new Date(utcDateStr);
    const now = new Date();
    const diffMs = now.getTime() - date.getTime();
    const diffHours = Math.floor(diffMs / (1000 * 60 * 60));
    const diffDays = Math.floor(diffHours / 24);

    if (diffHours < 1) return t("dashboardPage.justNow");
    if (diffHours < 24) return t("dashboardPage.hoursAgo", { count: diffHours });
    if (diffDays === 1) return t("dashboardPage.daysAgo", { count: 1 });
    return t("dashboardPage.daysAgo", { count: diffDays });
  };
  return (
    <div className="bg-white rounded-2xl overflow-hidden">
      <div className="px-5 py-4 flex justify-between items-center">
        <h3 className="text-sm font-bold text-slate-700 uppercase tracking-wide">
          {t("dashboardPage.recentDocuments")}
        </h3>
        <a
          href="/documents"
          className="text-xs text-slate-500 hover:text-slate-600 font-medium transition-colors"
        >
          {t("dashboardPage.viewAll")}
        </a>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm text-start">
          <thead>
            <tr className="border-t border-b border-slate-50">
              <th className="px-5 py-2.5 text-xs font-semibold text-slate-500 uppercase text-start tracking-wider">
                {t("dashboardPage.document")}
              </th>
              <th className="px-5 py-2.5 text-xs font-semibold text-slate-500 uppercase text-start tracking-wider">
                {t("dashboardPage.case")}
              </th>
              <th className="px-5 py-2.5 text-xs font-semibold text-slate-500 uppercase text-start tracking-wider">
                {t("dashboardPage.uploaded")}
              </th>
              <th className="px-5 py-2.5 text-xs font-semibold text-slate-500 uppercase text-start tracking-wider">
                {t("dashboardPage.status")}
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-50">
            {loading ? (
              <tr>
                <td
                  colSpan={4}
                  className="px-5 py-8 text-center text-slate-500 text-sm"
                >
                  <div className="flex items-center justify-center gap-2">
                    <div className="h-4 w-4 rounded-full border-2 border-slate-200 border-t-slate-400 animate-spin" />
                    {t("common.loading")}
                  </div>
                </td>
              </tr>
            ) : documents.length === 0 ? (
              <tr>
                <td
                  colSpan={4}
                  className="px-5 py-10 text-center text-slate-500 text-sm"
                >
                  {t("documentsPage.noDocumentsUploaded")}
                </td>
              </tr>
            ) : (
              documents.map((doc) => (
                <tr
                  key={doc.id}
                  className="hover:bg-slate-50/60 transition-colors group"
                >
                  <td className="px-5 py-3.5">
                    <div className="flex items-center gap-3">
                      <div className="p-1.5 bg-slate-100 rounded-lg text-slate-500 shrink-0">
                        <FileText className="h-3.5 w-3.5" />
                      </div>
                      <span className="font-medium text-slate-700 truncate max-w-[220px] group-hover:text-primary-800 transition-colors" dir="auto" title={doc.filename}>
                        {documentName(doc.filename) || doc.filename}
                      </span>
                    </div>
                  </td>
                  <td className="px-5 py-3.5 text-slate-500 text-xs">
                    {doc.case_id ? t("dashboardPage.caseNumber", { id: doc.case_id }) : t("documentList.noCase")}
                  </td>
                  <td className="px-5 py-3.5 text-slate-500 text-xs">
                    {formatDate(doc.created_at)}
                  </td>
                  <td className="px-5 py-3.5">
                    <span className="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-semibold bg-emerald-50 text-emerald-600">
                      {doc.classification || t("documents.processed")}
                    </span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
