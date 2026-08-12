import { copy, currentLocale } from "../../i18n/index.js";
import { formatDateTime } from "../../i18n/format.js";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  EyeOff,
  RefreshCw,
  Save,
  Settings as SettingsIcon,
  Shield
} from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { adminApi, type SystemSetting } from "@/services/adminApi";
import { getErrorMessage, notifySuccess, reportError } from "@/lib/error-reporting";

type EditableValue = string | number | boolean | null;

function normalizeValue(setting: SystemSetting): EditableValue {
  if (setting.value === "true") return true;
  if (setting.value === "false") return false;
  if (setting.key.endsWith("_port")) {
    return Number(setting.value || 0);
  }
  return setting.value ?? "";
}

function isBooleanSetting(setting: SystemSetting) {
  return setting.value === true || setting.value === false || setting.value === "true" || setting.value === "false";
}

function formatUpdatedAt(value?: string) {
  return value ? formatDateTime(value, currentLocale()) : "-";
}

export default function AdminSettings() {
  const groupLabels: Record<string, string> = {
    general: copy("admin:auto.settings.generalSettings"),
    security: copy("admin:auto.settings.securitySettings"),
    review: copy("admin:auto.settings.auditSettings")
  };
  const [settings, setSettings] = useState<SystemSetting[]>([]);
  const [drafts, setDrafts] = useState<Record<string, EditableValue>>({});
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [savingKey, setSavingKey] = useState<string | null>(null);

  const fetchSettings = useCallback(async () => {
    setIsLoading(true);
    setMessage("");
    setError("");
    try {
      const data = await adminApi.getSettings();
      const nextSettings = data.settings;
      setSettings(nextSettings);
      setDrafts(
        Object.fromEntries(
          nextSettings.map((setting) => [setting.key, normalizeValue(setting)])
        )
      );
    } catch (err) {
      const message = getErrorMessage(err, copy("admin:auto.settings.failedToReadSystemSettings"));
      setError(message);
      reportError(err, {
        title: copy("admin:auto.settings.failedToReadSystemSettings"),
        userMessage: message,
        context: { module: "admin.settings", action: "fetchSettings" }
      });
      setSettings([]);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchSettings();
  }, [fetchSettings]);

  const groupedSettings = useMemo(() => {
    return settings.reduce<Record<string, SystemSetting[]>>((groups, setting) => {
      const group = setting.group || "general";
      groups[group] = [...(groups[group] || []), setting];
      return groups;
    }, {});
  }, [settings]);

  const hasSettings = settings.length > 0;
  const encryptedCount = settings.filter((setting) => setting.is_encrypted).length;

  const saveSetting = async (setting: SystemSetting) => {
    setMessage("");
    setError("");
    setSavingKey(setting.key);
    try {
      await adminApi.updateSetting(setting.key, drafts[setting.key]);
      setMessage(copy("admin:auto.settings.valueSaved", { value1: setting.key }));
      await fetchSettings();
      notifySuccess(copy("admin:auto.settings.settingsSaved"), setting.key);
    } catch (err) {
      const message = getErrorMessage(err, copy("admin:auto.settings.saveFailed"));
      setError(message);
      reportError(err, {
        title: copy("admin:auto.settings.failedToSaveSystemSettings"),
        userMessage: message,
        context: { module: "admin.settings", action: "updateSetting", key: setting.key }
      });
    } finally {
      setSavingKey(null);
    }
  };

  const setDraft = (key: string, value: EditableValue) => {
    setDrafts((current) => ({ ...current, [key]: value }));
  };

  const isDirty = (setting: SystemSetting) => {
    return drafts[setting.key] !== normalizeValue(setting);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <div className="mb-2 inline-flex items-center gap-2 rounded-full border border-primary/20 bg-primary/10 px-3 py-1 text-sm text-primary">
            <SettingsIcon className="h-4 w-4" />
            {copy("admin:auto.dashboard.systemConfiguration")}
          </div>
          <h2 className="text-2xl font-bold">{copy("admin:auto.adminModules.systemSettings")}</h2>
          <p className="text-muted-foreground">{copy("admin:auto.settings.viewAndEditBackendRunConfigurations")}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={fetchSettings} disabled={isLoading}>
            <RefreshCw className="h-4 w-4 mr-2" />
            {copy("admin:auto.logs.refresh")}
          </Button>
        </div>
      </div>

      {message && (
        <Alert>
          <Check className="h-4 w-4" />
          <AlertDescription>{message}</AlertDescription>
        </Alert>
      )}

      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>{copy("admin:auto.settings.configurationItems")}</CardDescription>
            <CardTitle>{settings.length}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>{copy("admin:auto.settings.group")}</CardDescription>
            <CardTitle>{Object.keys(groupedSettings).length}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>{copy("admin:auto.settings.sensitiveItems")}</CardDescription>
            <CardTitle className="flex items-center gap-2">
              {encryptedCount}
              <Shield className="h-5 w-5 text-muted-foreground" />
            </CardTitle>
          </CardHeader>
        </Card>
      </div>

      {isLoading ? (
        <Card>
          <CardContent className="py-10 text-center text-muted-foreground">{copy("admin:auto.categories.loading")}</CardContent>
        </Card>
      ) : !hasSettings ? (
        <Card>
          <CardContent className="py-10 text-center">
            <p className="text-muted-foreground">{copy("admin:auto.settings.noConfigurationItemsYet")}</p>
          </CardContent>
        </Card>
      ) : (
        Object.entries(groupedSettings).map(([group, items]) => (
          <Card key={group}>
            <CardHeader>
              <CardTitle>{groupLabels[group] || group}</CardTitle>
              <CardDescription>{items.length} {copy("admin:auto.settings.configurationItems2")}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {items.map((setting) => {
                const draft = drafts[setting.key];
                const dirty = isDirty(setting);
                const isSaving = savingKey === setting.key;

                return (
                  <div
                    key={setting.key}
                    className="grid gap-3 rounded-lg border p-4 lg:grid-cols-[minmax(220px,1fr)_minmax(260px,1.2fr)_auto]"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="font-medium">{setting.key}</p>
                        {setting.is_encrypted && (
                          <Badge variant="outline" className="gap-1">
                            <EyeOff className="h-3 w-3" />
                            {copy("admin:auto.settings.sensitive")}
                          </Badge>
                        )}
                      </div>
                      <p className="mt-1 text-sm text-muted-foreground">
                        {setting.description || copy("admin:auto.settings.noDescriptionYet")}
                      </p>
                      <p className="mt-2 text-xs text-muted-foreground">
                        {copy("admin:auto.settings.updatedOn")} {formatUpdatedAt(setting.updated_at)}
                      </p>
                    </div>

                    <div className="flex items-center">
                      {isBooleanSetting(setting) ? (
                        <div className="flex items-center gap-3">
                          <Switch
                            checked={Boolean(draft)}
                            onCheckedChange={(checked) => setDraft(setting.key, checked)}
                          />
                          <span className="text-sm text-muted-foreground">
                            {draft ? copy("admin:auto.settings.enable") : copy("admin:auto.settings.deactivate")}
                          </span>
                        </div>
                      ) : (
                        <Input
                          type={setting.key.endsWith("_port") ? "number" : "text"}
                          value={String(draft ?? "")}
                          placeholder={setting.is_encrypted ? copy("admin:auto.settings.leaveBlankOrMaskedToIndicateNoModification") : ""}
                          onChange={(event) =>
                            setDraft(
                              setting.key,
                              setting.key.endsWith("_port")
                                ? Number(event.target.value)
                                : event.target.value
                            )
                          }
                        />
                      )}
                    </div>

                    <div className="flex items-center justify-end gap-2">
                      {dirty && (
                        <Badge variant="secondary">{copy("admin:auto.settings.notSaved")}</Badge>
                      )}
                      <Button
                        size="sm"
                        onClick={() => saveSetting(setting)}
                        disabled={!dirty || isSaving}
                      >
                        <Save className="h-4 w-4 mr-2" />
                        {isSaving ? copy("admin:auto.settings.saving") : copy("admin:auto.categories.save")}
                      </Button>
                    </div>
                  </div>
                );
              })}
            </CardContent>
          </Card>
        ))
      )}
    </div>
  );
}
