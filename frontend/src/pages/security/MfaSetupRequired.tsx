import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { LogOut, Scale, ShieldCheck } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { safeNextPath } from "../../lib/redirect";
import { MfaSetupWizard } from "../../components/security/MfaSetupWizard";
import { LegalFooterLinks } from "../../components/LegalFooterLinks";

/**
 * Full-page screen shown when the firm requires two-factor authentication
 * and the user hasn't enabled it (403 MFA_SETUP_REQUIRED). Lives outside the
 * app shell; after enabling, returns to `?next=`.
 */
export default function MfaSetupRequired() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { refreshUser, logout, user } = useAuth();
  const queryClient = useQueryClient();
  const [finishing, setFinishing] = useState(false);
  const next = safeNextPath(searchParams.get("next"));

  const handleComplete = async () => {
    setFinishing(true);
    await refreshUser();
    // Anything that failed with MFA_SETUP_REQUIRED can be fetched again now.
    await queryClient.invalidateQueries();
    navigate(next, { replace: true });
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-4">
      <div className="mb-6 flex items-center gap-2">
        <div className="bg-primary p-2 rounded-lg">
          <Scale className="h-6 w-6 text-primary-foreground" aria-hidden="true" />
        </div>
        <span className="text-2xl font-serif font-bold text-slate-900">LexFlow</span>
      </div>

      <main className="w-full max-w-xl bg-white rounded-2xl shadow-xl border border-slate-100 p-6 sm:p-8">
        <div className="flex items-start gap-3 mb-6">
          <div className="p-2 rounded-lg bg-indigo-50 text-indigo-700 shrink-0">
            <ShieldCheck className="h-6 w-6" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-2xl font-bold text-slate-800">{t("mfa.required.title")}</h1>
            <p className="mt-1 text-sm text-slate-600">{t("mfa.required.description")}</p>
            {user?.email && (
              <p className="mt-1 text-xs text-slate-500" dir="ltr">
                {user.email}
              </p>
            )}
          </div>
        </div>

        {finishing ? (
          <p role="status" className="text-sm text-slate-600">
            {t("auth.completingSignIn")}
          </p>
        ) : (
          <MfaSetupWizard onComplete={() => void handleComplete()} />
        )}

        <div className="mt-8 border-t border-slate-100 pt-4">
          <button
            type="button"
            onClick={() => void logout()}
            className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-600 hover:text-red-600"
          >
            <LogOut className="h-4 w-4" aria-hidden="true" />
            {t("settingsPage.signOut")}
          </button>
        </div>
      </main>
      <LegalFooterLinks className="mt-6" />
    </div>
  );
}
