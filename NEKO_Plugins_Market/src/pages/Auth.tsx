import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Cat, LogIn } from "lucide-react";
import { Button } from "@/components/ui/button";
import { startOryLogin } from "@/services/oauth";

type AuthProps = {
  screen?: "login" | "registration";
};

export function Auth({ screen = "login" }: AuthProps) {
  const location = useLocation();
  const [error, setError] = useState("");
  const isRegistration = screen === "registration";
  const searchParams = new URLSearchParams(location.search);
  const requestedNext = searchParams.get("next") || "/upload";
  const nextPath = requestedNext.startsWith("/") && !requestedNext.startsWith("//")
    ? requestedNext
    : "/upload";

  const handleContinue = () => {
    setError("");
    void startOryLogin(nextPath, { screen: isRegistration ? "registration" : "login" }).catch((reason) => {
      setError(reason instanceof Error ? reason.message : "无法启动 Ory 登录");
    });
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
          <h1 className="text-2xl font-bold text-white">{isRegistration ? "确认注册" : "确认登录"}</h1>
          <p className="mt-2 text-sm text-slate-400">
            点击继续后才会前往 Ory 账号系统，完成后回到当前 Market 页面。
          </p>

          {error && (
            <div className="mt-4 rounded-lg border border-red-500/20 bg-red-500/10 px-4 py-3 text-sm text-red-300">
              {error}
            </div>
          )}

          <Button className="mt-6 w-full" onClick={handleContinue}>
            {isRegistration ? "继续注册" : "继续登录"}
          </Button>
        </div>
      </div>
    </main>
  );
}
