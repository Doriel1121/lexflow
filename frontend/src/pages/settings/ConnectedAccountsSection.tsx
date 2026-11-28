import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link2, Loader2 } from "lucide-react";
import { useSnackbar } from "../../context/SnackbarContext";
import { useConfirm } from "../../context/ConfirmContext";
import {
  getAuthProviders,
  getLinkedIdentities,
  SSO_PROVIDERS,
  startProviderLink,
  unlinkProvider,
  type SsoProvider,
} from "../../services/auth";
import { PROVIDER_LOGO } from "../../components/auth/SsoButtons";
import { queryKeys } from "../../lib/queryClient";
import { getApiErrorMessage } from "../../lib/apiError";

/** Settings → "Connected accounts": link / unlink Microsoft and Google sign-in. */
export function ConnectedAccountsSection() {
  const { t } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const { confirm } = useConfirm();
  const queryClient = useQueryClient();
  const [redirecting, setRedirecting] = useState<SsoProvider | null>(null);

  const providersQuery = useQuery({
    queryKey: queryKeys.authProviders,
    queryFn: getAuthProviders,
    staleTime: 5 * 60_000,
  });
  const identitiesQuery = useQuery({ queryKey: queryKeys.identities, queryFn: getLinkedIdentities });

  const linkMutation = useMutation({
    mutationFn: startProviderLink,
    onMutate: (provider) => setRedirecting(provider),
    onSuccess: (authorizeUrl) => {
      // Full-page navigation to the provider; it redirects back to /settings.
      window.location.assign(authorizeUrl);
    },
    onError: (err) => {
      setRedirecting(null);
      showSnackbar(getApiErrorMessage(err, t("connectedAccounts.errors.oauth_failed")), { type: "error" });
    },
  });

  const unlinkMutation = useMutation({
    mutationFn: unlinkProvider,
    onSuccess: (_data, provider) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.identities });
      showSnackbar(t("connectedAccounts.unlinked", { provider: t(`connectedAccounts.providers.${provider}`) }), {
        type: "success",
      });
    },
    onError: (err) => {
      // 400 when it would leave no way to sign in — the backend explains why.
      showSnackbar(getApiErrorMessage(err, t("connectedAccounts.unlinkFailed")), { type: "error" });
    },
  });

  const linked = identitiesQuery.data ?? [];
  const rows = SSO_PROVIDERS.filter((p) => providersQuery.data?.[p] || linked.includes(p));

  if (providersQuery.isLoading || identitiesQuery.isLoading) return null;
  if (rows.length === 0) return null;

  const handleUnlink = async (provider: SsoProvider) => {
    const name = t(`connectedAccounts.providers.${provider}`);
    const ok = await confirm(t("connectedAccounts.unlinkConfirm", { provider: name }), {
      variant: "warning",
      confirmLabel: t("connectedAccounts.unlink"),
    });
    if (ok) unlinkMutation.mutate(provider);
  };

  return (
    <div className="bg-white rounded-2xl p-6">
      <div className="flex items-center gap-3 mb-2">
        <Link2 className="h-5 w-5 text-slate-500" aria-hidden="true" />
        <h2 className="font-semibold text-slate-700">{t("connectedAccounts.title")}</h2>
      </div>
      <p className="text-sm text-slate-600 mb-4">{t("connectedAccounts.description")}</p>

      <ul className="divide-y divide-slate-100 rounded-xl border border-slate-100">
        {rows.map((provider) => {
          const Logo = PROVIDER_LOGO[provider];
          const isLinked = linked.includes(provider);
          const configured = !!providersQuery.data?.[provider];
          const busy =
            redirecting === provider || (unlinkMutation.isPending && unlinkMutation.variables === provider);
          return (
            <li key={provider} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <div className="flex items-center gap-3">
                <Logo />
                <div>
                  <p className="text-sm font-medium text-slate-800">{t(`connectedAccounts.providers.${provider}`)}</p>
                  <p className={`text-xs ${isLinked ? "text-emerald-700" : "text-slate-500"}`}>
                    {isLinked ? t("connectedAccounts.linked") : t("connectedAccounts.notLinked")}
                  </p>
                </div>
              </div>
              {isLinked ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleUnlink(provider)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  {busy && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                  {t("connectedAccounts.unlink")}
                </button>
              ) : configured ? (
                <button
                  type="button"
                  disabled={busy || linkMutation.isPending}
                  onClick={() => linkMutation.mutate(provider)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-900 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {busy && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                  {t("connectedAccounts.link")}
                </button>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
