import { copy } from "../../i18n/index.js";
import { useCallback, useEffect, useRef, useState } from "react";
import { FileText, RefreshCw, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { adminApi, type LogStats } from "@/services/adminApi";
import { getErrorMessage, notifySuccess, reportError } from "@/lib/error-reporting";

export default function AdminLogs() {
  const logTypes = [
    { value: "all", label: copy("admin:auto.logs.allLogs") },
    { value: "review", label: copy("admin:auto.logs.auditLog") },
    { value: "permission", label: copy("admin:auto.logs.permissionAuditLog") }
  ];
  const [stats, setStats] = useState<LogStats>({});
  const [retention, setRetention] = useState<Record<string, number>>({});
  const [logType, setLogType] = useState("all");
  const [message, setMessage] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [isCleaning, setIsCleaning] = useState(false);
  const requestVersion = useRef(0);

  const fetchLogs = useCallback(async () => {
    const version = ++requestVersion.current;
    setIsLoading(true);
    setMessage("");
    try {
      const [statsData, retentionData] = await Promise.all([
        adminApi.getLogStats(),
        adminApi.getRetentionSettings().catch(() => ({}))
      ]);
      if (version !== requestVersion.current) return;
      setStats(statsData);
      setRetention(retentionData);
    } catch (error) {
      if (version !== requestVersion.current) return;
      const message = getErrorMessage(error, copy("admin:auto.logs.failedToReadLogInformation"));
      setMessage(message);
      reportError(error, {
        title: copy("admin:auto.logs.failedToReadLogInformation"),
        userMessage: message,
        context: { module: "admin.logs", action: "fetchLogs" }
      });
      setStats({});
    } finally {
      if (version === requestVersion.current) setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchLogs();
  }, [fetchLogs]);

  const handleCleanup = async () => {
    setIsCleaning(true);
    setMessage("");
    try {
      const result = await adminApi.cleanupLogs(logType);
      setMessage(copy("admin:auto.logs.valueDeleteValueRecords", { value1: result.message, value2: result.deleted_count }));
      await fetchLogs();
      notifySuccess(copy("admin:auto.logs.logCleaningCompleted"), copy("admin:auto.logs.deleteValueRecords", { value1: result.deleted_count }));
    } catch (error) {
      const message = getErrorMessage(error, copy("admin:auto.logs.cleanupFailed"));
      setMessage(message);
      reportError(error, {
        title: copy("admin:auto.logs.failedToClearLogs"),
        userMessage: message,
        context: { module: "admin.logs", action: "cleanupLogs", logType }
      });
    } finally {
      setIsCleaning(false);
    }
  };

  const statItems = Object.entries(stats).filter(([, value]) => typeof value === "number");
  const retentionItems = Object.entries(retention);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-bold">{copy("admin:auto.adminModules.logView")}</h2>
          <p className="text-muted-foreground">{copy("admin:auto.logs.viewLogStatisticsAndPerformRetentionCleanup")}</p>
        </div>
        <Button variant="outline" onClick={fetchLogs}>
          <RefreshCw className="h-4 w-4 mr-2" />
          {copy("admin:auto.logs.refresh")}
        </Button>
      </div>

      {message && (
        <Alert>
          <AlertDescription>{message}</AlertDescription>
        </Alert>
      )}

      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        {isLoading ? (
          <Card className="md:col-span-2 lg:col-span-4">
            <CardContent className="py-8 text-center text-muted-foreground">{copy("admin:auto.categories.loading")}</CardContent>
          </Card>
        ) : statItems.length === 0 ? (
          <Card className="md:col-span-2 lg:col-span-4">
            <CardContent className="py-8 text-center text-muted-foreground">{copy("admin:auto.logs.noLogStatisticsYet")}</CardContent>
          </Card>
        ) : (
          statItems.map(([key, value]) => (
            <Card key={key}>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                <CardTitle className="text-sm font-medium">{key}</CardTitle>
                <FileText className="h-4 w-4 text-muted-foreground" />
              </CardHeader>
              <CardContent>
                <div className="text-2xl font-bold">{value}</div>
              </CardContent>
            </Card>
          ))
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>{copy("admin:auto.logs.manualCleanup")}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4 sm:flex-row">
            <Select value={logType} onValueChange={setLogType}>
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {logTypes.map((item) => (
                  <SelectItem key={item.value} value={item.value}>
                    {item.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button variant="destructive" onClick={handleCleanup} disabled={isCleaning}>
              <Trash2 className="h-4 w-4 mr-2" />
              {isCleaning ? copy("admin:auto.logs.cleaningUp") : copy("admin:auto.logs.clearLog")}
            </Button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{copy("admin:auto.logs.retentionPolicy")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {retentionItems.length === 0 ? (
              <div className="text-sm text-muted-foreground">{copy("admin:auto.logs.noRetentionPolicyDataYet")}</div>
            ) : (
              retentionItems.map(([key, value]) => (
                <div key={key} className="flex items-center justify-between text-sm">
                  <span className="text-muted-foreground">{key}</span>
                  <span className="font-medium">{value}</span>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
