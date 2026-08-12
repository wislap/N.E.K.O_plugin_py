import { copy } from "../i18n/index.js";
import { useEffect, useMemo } from "react";
import { Link, useLocation } from "react-router-dom";
import { CheckCircle2, LogIn } from "lucide-react";
import { Button } from "@/components/ui/button";
import { clearOrySession } from "@/services/oauth";

function safeReturnTo(value: string | null) {
  if (!value) {
    return "/";
  }

  try {
    const url = new URL(value, window.location.origin);
    if (url.origin !== window.location.origin) {
      return "/";
    }
    return `${url.pathname}${url.search}${url.hash}` || "/";
  } catch {
    return "/";
  }
}

export function LogoutComplete() {
  const location = useLocation();
  const returnTo = useMemo(() => {
    const params = new URLSearchParams(location.search);
    return safeReturnTo(params.get("next"));
  }, [location.search]);

  useEffect(() => {
    clearOrySession();
  }, []);

  return (
    <main className="grid min-h-screen place-items-center bg-[#0F0F1A] px-4 py-20">
      <div className="w-full max-w-md rounded-lg border border-slate-800/60 bg-[#1A1A2E] p-6 text-center shadow-xl">
        <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-300">
          <CheckCircle2 className="h-6 w-6" />
        </div>
        <h1 className="text-2xl font-bold text-white">{copy("catalog:auto.logoutComplete.marketAuthorizationCanceled")}</h1>
        <p className="mt-3 text-sm text-slate-400">
          {copy("catalog:auto.logoutComplete.theMarketLocalTokenHasBeenClearedAnd")}
        </p>
        <div className="mt-6 grid gap-3 sm:grid-cols-2">
          <Button asChild>
            <Link to={returnTo}>{copy("catalog:auto.logoutComplete.returnToThePlugInMarket")}</Link>
          </Button>
          <Button variant="outline" asChild>
            <Link to="/login">
              <LogIn className="h-4 w-4" />
              {copy("catalog:auto.logoutComplete.reauthorize")}
            </Link>
          </Button>
        </div>
      </div>
    </main>
  );
}
