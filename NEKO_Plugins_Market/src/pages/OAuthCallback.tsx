import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { CheckCircle2, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { completeOryCallback, startOryLogin } from "@/services/oauth";

export function OAuthCallback() {
  const location = useLocation();
  const navigate = useNavigate();
  const completedRef = useRef(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (completedRef.current) {
      return;
    }
    completedRef.current = true;
    void completeOryCallback(location.search)
      .then((nextPath) => {
        navigate(nextPath, { replace: true });
      })
      .catch((reason) => {
        setError(reason instanceof Error ? reason.message : "Ory 登录回调失败");
      });
  }, [location.search, navigate]);

  return (
    <main className="grid min-h-screen place-items-center bg-[#0F0F1A] px-4 py-20">
      <div className="w-full max-w-md rounded-lg border border-slate-800/60 bg-[#1A1A2E] p-6 text-center shadow-xl">
        {error ? (
          <>
            <h1 className="text-2xl font-bold text-white">登录没有完成</h1>
            <p className="mt-3 break-words text-sm text-red-300">{error}</p>
            <div className="mt-6 grid gap-3 sm:grid-cols-2">
              <Button onClick={() => void startOryLogin("/")}>重新登录</Button>
              <Button variant="outline" asChild>
                <Link to="/">返回首页</Link>
              </Button>
            </div>
          </>
        ) : (
          <>
            <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
            <h1 className="text-2xl font-bold text-white">正在完成登录</h1>
            <p className="mt-2 flex items-center justify-center gap-2 text-sm text-slate-400">
              <CheckCircle2 className="h-4 w-4" />
              正在向 Hydra 换取访问令牌
            </p>
          </>
        )}
      </div>
    </main>
  );
}
