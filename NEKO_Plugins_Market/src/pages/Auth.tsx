import { copy } from "../i18n/index.js";
import { useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Cat, Loader2, LogIn } from "lucide-react";
import { Button } from "@/components/ui/button";
import { authApi } from "@/services/auth";
import {
  getStoredAccessToken,
  isMarketIdentityConflict,
  shouldClearStoredCredentials,
} from "@/services/auth-session";
import {
  authAccountUrl,
  clearOrySession,
  sanitizeAuthNext,
  startOryLogin,
} from "@/services/oauth";

const AUTH_NAVIGATION_TIMEOUT_MS = 15000;

export function Auth() {
  const location = useLocation();
  const navigate = useNavigate();
  const [error, setError] = useState("");
  const [isCheckingSession, setIsCheckingSession] = useState(false);
  const [requiresAccountSwitch, setRequiresAccountSwitch] = useState(false);
  const isStartingLoginRef = useRef(false);
  const searchParams = new URLSearchParams(location.search);
  const nextPath = sanitizeAuthNext(searchParams.get("next"));

  const handleContinue = async () => {
    if (isStartingLoginRef.current) {
      return;
    }
    isStartingLoginRef.current = true;
    setError("");
    setRequiresAccountSwitch(false);
    const token = getStoredAccessToken();
    setIsCheckingSession(true);

    try {
      if (token) {
        try {
          await authApi.getCurrentUser();
          navigate(nextPath, { replace: true });
          return;
        } catch (reason) {
          if (isMarketIdentityConflict(reason)) {
            clearOrySession();
            setError(reason instanceof Error ? reason.message : copy("catalog:auto.auth.theCurrentAccountCannotBeAssociatedWithMarket"));
            setRequiresAccountSwitch(true);
            isStartingLoginRef.current = false;
            setIsCheckingSession(false);
            return;
          }
          if (shouldClearStoredCredentials(reason)) {
            clearOrySession();
          } else {
            throw reason;
          }
        }
      }

      const currentHref = window.location.href;
      await startOryLogin(nextPath);
      window.setTimeout(() => {
        if (window.location.href !== currentHref) {
          return;
        }
        setError(copy("catalog:auto.auth.theAuthorizationJumpTakesTooLongPleaseCheck"));
        isStartingLoginRef.current = false;
        setIsCheckingSession(false);
      }, AUTH_NAVIGATION_TIMEOUT_MS);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : copy("catalog:auto.auth.unableToStartAuthorizedLogin"));
      isStartingLoginRef.current = false;
      setIsCheckingSession(false);
    }
  };

  return (
    <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
      <div className="mx-auto max-w-md px-4 sm:px-6">
        <Link to="/" className="mb-8 flex items-center justify-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-primary to-accent">
            <Cat className="h-6 w-6 text-white" />
          </div>
          <span className="bg-gradient-to-r from-primary to-accent bg-clip-text text-2xl font-bold text-transparent">
            N.E.K.O.
          </span>
        </Link>

        <div className="rounded-lg border border-slate-800/60 bg-[#1A1A2E] p-6 text-center shadow-xl">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-lg bg-primary/10">
            <LogIn className="h-6 w-6 text-primary" />
          </div>
          <h1 className="text-2xl font-bold text-white">{copy("catalog:auto.auth.authorizedNekoMarket")}</h1>
          <p className="mt-2 text-sm text-slate-400">
            {copy("catalog:auto.auth.afterClickingContinueYouWillGoToThe")}
          </p>

          {error && (
            <div className="mt-4 rounded-lg border border-red-500/20 bg-red-500/10 px-4 py-3 text-sm text-red-300">
              {error}
            </div>
          )}

          {requiresAccountSwitch ? (
            <Button className="mt-6 w-full" asChild>
              <a href={authAccountUrl()}>{copy("catalog:auto.auth.goToTheAccountCenterToSwitchAccounts")}</a>
            </Button>
          ) : (
            <Button className="mt-6 w-full" onClick={handleContinue} disabled={isCheckingSession}>
              {isCheckingSession && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {copy("catalog:auto.auth.continueToAuthorize")}
            </Button>
          )}
        </div>
      </div>
    </main>
  );
}
