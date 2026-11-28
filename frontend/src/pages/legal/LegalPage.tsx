import { useEffect } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { AlertTriangle, ArrowLeft, Scale } from "lucide-react";
import { LegalFooterLinks } from "../../components/LegalFooterLinks";
import { LanguageSwitcher } from "../../components/LanguageSwitcher";

export type LegalDoc = "terms" | "privacy" | "accessibility";

/** Section ids per document; text lives in locales under legal.<doc>Page.sections.<id>. */
const SECTIONS: Record<LegalDoc, string[]> = {
  terms: [
    "acceptance",
    "service",
    "accounts",
    "customerData",
    "aiOutput",
    "acceptableUse",
    "confidentiality",
    "fees",
    "liability",
    "termination",
    "law",
    "contact",
  ],
  privacy: [
    "roles",
    "dataCategories",
    "purposes",
    "subProcessors",
    "transfers",
    "retention",
    "security",
    "rights",
    "cookies",
    "contact",
  ],
  accessibility: [
    "commitment",
    "standard",
    "measures",
    "limitations",
    "coordinator",
  ],
};

/**
 * Public legal page. Content is DRAFT placeholder text, clearly marked, to be
 * replaced by counsel-approved wording in both languages.
 */
export default function LegalPage({ doc }: { doc: LegalDoc }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const base = `legal.${doc}Page`;

  useEffect(() => {
    document.title = `${t(`${base}.title`)} · LexFlow`;
    return () => {
      document.title = "LexFlow";
    };
  }, [t, base]);

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="bg-white border-b border-slate-200">
        <div className="max-w-3xl mx-auto px-4 py-4 flex items-center justify-between gap-4">
          <Link to="/" className="flex items-center gap-2 text-slate-900">
            <span className="bg-primary p-1.5 rounded-lg">
              <Scale className="h-5 w-5 text-primary-foreground" aria-hidden="true" />
            </span>
            <span className="font-serif text-lg font-bold">LexFlow</span>
          </Link>
          <LanguageSwitcher />
        </div>
      </header>

      <main className="max-w-3xl mx-auto px-4 py-8">
        <button
          type="button"
          onClick={() => (window.history.length > 1 ? navigate(-1) : navigate("/"))}
          className="inline-flex items-center gap-1.5 text-sm text-slate-600 hover:text-slate-900 mb-6"
        >
          <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
          {t("legal.back")}
        </button>

        <div
          role="note"
          className="mb-6 flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm font-medium text-amber-900"
        >
          <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" aria-hidden="true" />
          <span>{t("legal.draftNotice")}</span>
        </div>

        <article className="bg-white rounded-2xl border border-slate-200 p-6 sm:p-8">
          <h1 className="text-3xl font-serif font-bold text-slate-900">{t(`${base}.title`)}</h1>
          <p className="mt-1 text-xs text-slate-600">{t("legal.lastUpdated", { date: t("legal.lastUpdatedPlaceholder") })}</p>
          <p className="mt-4 text-slate-700 leading-relaxed whitespace-pre-line">{t(`${base}.intro`)}</p>

          {SECTIONS[doc].map((id, index) => (
            <section key={id} aria-labelledby={`${doc}-${id}`} className="mt-8">
              <h2 id={`${doc}-${id}`} className="text-lg font-bold text-slate-900">
                {index + 1}. {t(`${base}.sections.${id}.title`)}
              </h2>
              <p className="mt-2 text-slate-700 leading-relaxed whitespace-pre-line">
                {t(`${base}.sections.${id}.body`)}
              </p>
            </section>
          ))}
        </article>

        <LegalFooterLinks className="mt-8" />
      </main>
    </div>
  );
}
