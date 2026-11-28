import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Compass } from "lucide-react";

const NotFoundPage = () => {
  const { t } = useTranslation();
  return (
    <main className="min-h-screen flex flex-col items-center justify-center bg-slate-50 text-slate-900 p-4 text-center">
      <Compass className="h-12 w-12 text-slate-500 mb-4" aria-hidden="true" />
      <p className="text-6xl font-bold mb-2 text-slate-800">404</p>
      <h1 className="text-xl font-semibold mb-2">{t("notFound.title")}</h1>
      <p className="text-slate-600 mb-8 max-w-sm">{t("notFound.body")}</p>
      <Link
        to="/"
        className="px-6 py-3 bg-slate-900 text-white rounded-lg hover:bg-slate-800 transition-colors"
      >
        {t("errors.goHome")}
      </Link>
    </main>
  );
};

export default NotFoundPage;
