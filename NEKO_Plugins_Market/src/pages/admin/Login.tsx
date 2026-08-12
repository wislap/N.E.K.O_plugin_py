import { copy } from "../../i18n/index.js";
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
      setError(reason instanceof Error ? reason.message : copy("admin:auto.login.unableToStartOryLogin"));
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
          <CardTitle className="text-2xl font-bold">{copy("admin:auto.login.confirmToEnterTheManagementBackground")}</CardTitle>
          <CardDescription>
            {copy("admin:auto.login.clickContinueAndGoToOryToLog")}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error && (
            <Alert variant="destructive" className="mb-4">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <Button className="w-full" onClick={handleContinue}>
            {copy("admin:auto.login.continueToLogIn")}
          </Button>
          <div className="mt-4 text-center">
            <Link to="/" className="text-sm text-muted-foreground hover:text-foreground">
              {copy("admin:auto.adminShell.returnToFrontDesk")}
            </Link>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
