import { copy } from "../i18n/index.js";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { AlertCircle, CheckCircle2, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cleanOAuthCallbackUrl } from "@/lib/initial-route";
import {
  authRoute,
  cancelOryAuthorization,
  completeOryCallback,
  oauthCallbackErrorDetail,
} from "@/services/oauth";

type CallbackError = {
  kind: "cancelled" | "failed";
  retryPath: string;
  detail?: string;
};

export function OAuthCallback() {
  const location = useLocation();
  const navigate = useNavigate();
  const completedRef = useRef(false);
  const [error, setError] = useState<CallbackError | null>(null);

  useEffect(() => {
    if (completedRef.current) {
      return;
    }
    completedRef.current = true;

    const callbackSearch = location.search;
    window.history.replaceState(
      window.history.state,
      "",
      cleanOAuthCallbackUrl(window.location),
    );
    const params = new URLSearchParams(callbackSearch);
    if (params.get("error") === "access_denied") {
      const nextPath = cancelOryAuthorization(callbackSearch);
      queueMicrotask(() => {
        setError({ kind: "cancelled", retryPath: authRoute("login", nextPath) });
      });
      return;
    }

    void completeOryCallback(callbackSearch)
      .then((nextPath) => {
        navigate(nextPath, { replace: true });
      })
      .catch((reason) => {
        let nextPath = "/";
        try {
          nextPath = cancelOryAuthorization(callbackSearch);
        } catch {
          // Invalid or expired transactions must fall back to the public home.
        }
        setError({
          kind: "failed",
          retryPath: authRoute("login", nextPath),
          detail: oauthCallbackErrorDetail(reason),
        });
      });
  }, [location.search, navigate]);

  return (
    <main className="grid min-h-screen place-items-center bg-[#0F0F1A] px-4 py-20">
      <div className="w-full max-w-md rounded-lg border border-slate-800/60 bg-[#1A1A2E] p-6 text-center shadow-xl">
        {error ? (
          <>
            <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <AlertCircle className="h-6 w-6" />
            </div>
            <h1 className="text-2xl font-bold text-white">
              {error.kind === "cancelled" ? copy("catalog:auto.oAuthCallback.authorizationCanceled") : copy("catalog:auto.oAuthCallback.authorizationFailed")}
            </h1>
            <p className="mt-3 text-sm text-slate-400">
              {error.kind === "cancelled" ? copy("catalog:auto.oAuthCallback.marketIsNotAuthorizedToLogIn") : copy("catalog:auto.oAuthCallback.loginAuthorizationIsNotCompletedPleaseAuthorizeAgain")}
            </p>
            {error.kind === "failed" && error.detail && (
              <details className="mt-4 rounded-lg border border-slate-800 bg-[#0F0F1A] px-4 py-3 text-left text-xs text-slate-400">
                <summary className="cursor-pointer text-slate-300">{copy("catalog:auto.oAuthCallback.errorDetails")}</summary>
                <p className="mt-2 break-words">{error.detail}</p>
              </details>
            )}
            <div className="mt-6 grid gap-3 sm:grid-cols-2">
              <Button asChild>
                <Link to={error.retryPath}>{copy("catalog:auto.logoutComplete.reauthorize")}</Link>
              </Button>
              <Button variant="outline" asChild>
                <Link to="/">{copy("catalog:auto.oAuthCallback.returnToHomepage")}</Link>
              </Button>
            </div>
          </>
        ) : (
          <>
            <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
            <h1 className="text-2xl font-bold text-white">{copy("catalog:auto.oAuthCallback.authorizationIsBeingCompleted")}</h1>
            <p className="mt-2 flex items-center justify-center gap-2 text-sm text-slate-400">
              <CheckCircle2 className="h-4 w-4" />
              {copy("catalog:auto.oAuthCallback.returningToMarket")}
            </p>
          </>
        )}
      </div>
    </main>
  );
}
