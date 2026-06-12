import { useState } from "react";
import { Link } from "react-router-dom";
import { Shield } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { startOryLogin } from "@/services/oauth";

export default function AdminLogin() {
  const [error, setError] = useState("");

  const handleContinue = () => {
    setError("");
    void startOryLogin("/admin").catch((reason) => {
      setError(reason instanceof Error ? reason.message : "无法启动 Ory 登录");
    });
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-background via-background to-muted/20 p-4">
      <Card className="w-full max-w-md">
        <CardHeader className="space-y-1 text-center">
          <div className="mb-4 flex justify-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-lg bg-primary/10">
              <Shield className="h-6 w-6 text-primary" />
            </div>
          </div>
          <CardTitle className="text-2xl font-bold">确认进入管理后台</CardTitle>
          <CardDescription>
            点击继续后前往 Ory 登录，登录后将按 Market 权限进入。
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error && (
            <Alert variant="destructive" className="mb-4">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <Button className="w-full" onClick={handleContinue}>
            继续登录
          </Button>
          <div className="mt-4 text-center">
            <Link to="/" className="text-sm text-muted-foreground hover:text-foreground">
              返回前台
            </Link>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
