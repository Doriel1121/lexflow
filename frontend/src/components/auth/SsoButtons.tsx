import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { getAuthProviders, ssoLoginUrl, type SsoProvider } from "../../services/auth";
import { queryKeys } from "../../lib/queryClient";

const POST_LOGIN_NEXT_KEY = "lexflow.postLoginNext";

/** Remember where to land after an SSO round-trip (path only, never a token). */
export function rememberPostLoginNext(next: string): void {
  try {
    if (next && next !== "/") sessionStorage.setItem(POST_LOGIN_NEXT_KEY, next);
    else sessionStorage.removeItem(POST_LOGIN_NEXT_KEY);
  } catch {
    /* storage unavailable */
  }
}

/** Cached per page load so a StrictMode double initializer gets the same value. */
let takenNext: string | null | undefined;

export function takePostLoginNext(): string | null {
  if (takenNext !== undefined) return takenNext;
  try {
    takenNext = sessionStorage.getItem(POST_LOGIN_NEXT_KEY);
    sessionStorage.removeItem(POST_LOGIN_NEXT_KEY);
  } catch {
    takenNext = null;
  }
  return takenNext;
}

export function MicrosoftLogo() {
  return (
    <svg viewBox="0 0 21 21" className="h-4 w-4" aria-hidden="true" focusable="false">
      <rect x="1" y="1" width="9" height="9" fill="#f25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
      <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
      <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
    </svg>
  );
}

export function GoogleLogo() {
  return (
    <svg viewBox="0 0 48 48" className="h-4 w-4" aria-hidden="true" focusable="false">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3 0 5.8 1.1 7.9 3l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3 0 5.8 1.1 7.9 3l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}

export const PROVIDER_LOGO: Record<SsoProvider, () => JSX.Element> = {
  microsoft: MicrosoftLogo,
  google: GoogleLogo,
};

/** "Continue with Microsoft / Google" — only for providers the backend has configured. */
export function SsoButtons({ next }: { next: string }) {
  const { t } = useTranslation();
  const { data: providers } = useQuery({
    queryKey: queryKeys.authProviders,
    queryFn: getAuthProviders,
    staleTime: 5 * 60_000,
    retry: false,
  });

  const configured = (["microsoft", "google"] as SsoProvider[]).filter((p) => providers?.[p]);
  if (configured.length === 0) return null;

  return (
    <div className="mt-6">
      <div className="relative flex items-center" aria-hidden="true">
        <div className="flex-grow border-t border-slate-200" />
        <span className="mx-3 text-xs text-slate-500">{t("auth.sso.or")}</span>
        <div className="flex-grow border-t border-slate-200" />
      </div>
      <div className="mt-4 space-y-2">
        {configured.map((provider) => {
          const Logo = PROVIDER_LOGO[provider];
          return (
            <a
              key={provider}
              href={ssoLoginUrl(provider)}
              onClick={() => rememberPostLoginNext(next)}
              className="w-full flex items-center justify-center gap-2 py-2.5 border border-slate-300 rounded-lg text-sm font-medium text-slate-700 bg-white hover:bg-slate-50 transition-colors"
            >
              <Logo />
              {t(`auth.sso.continueWith.${provider}`)}
            </a>
          );
        })}
      </div>
    </div>
  );
}
