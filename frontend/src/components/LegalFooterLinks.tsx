import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { cn } from "../lib/utils";

/** Links to the public legal pages (Terms, Privacy, Accessibility). */
export function LegalFooterLinks({ className, tone = "light" }: { className?: string; tone?: "light" | "dark" }) {
  const { t } = useTranslation();
  const linkClass =
    tone === "dark"
      ? "text-slate-300 hover:text-white"
      : "text-slate-600 hover:text-slate-900";
  return (
    <nav aria-label={t("legal.footerNav")} className={cn("text-xs", className)}>
      <ul className="flex flex-wrap items-center justify-center gap-x-4 gap-y-1">
        <li>
          <Link to="/terms" className={cn("hover:underline", linkClass)}>
            {t("legal.terms")}
          </Link>
        </li>
        <li>
          <Link to="/privacy" className={cn("hover:underline", linkClass)}>
            {t("legal.privacy")}
          </Link>
        </li>
        <li>
          <Link to="/accessibility" className={cn("hover:underline", linkClass)}>
            {t("legal.accessibility")}
          </Link>
        </li>
      </ul>
    </nav>
  );
}
