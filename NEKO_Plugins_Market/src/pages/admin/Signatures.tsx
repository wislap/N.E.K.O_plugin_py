import { copy, currentLocale } from "../../i18n/index.js";
import { formatDateTime } from "../../i18n/format.js";
import { useCallback, useEffect, useMemo, useState } from "react";
import { CheckCircle, Copy, KeyRound, Plus, PowerOff, ShieldCheck } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { adminApi, type ServerKeyPair } from "@/services/adminApi";
import { getErrorMessage, notifySuccess, reportError } from "@/lib/error-reporting";

function formatDate(value?: string | null) {
  return value ? formatDateTime(value, currentLocale()) : "-";
}

export default function AdminSignatures() {
  const [keys, setKeys] = useState<ServerKeyPair[]>([]);
  const [defaultKey, setDefaultKey] = useState<ServerKeyPair | null>(null);
  const [selectedKey, setSelectedKey] = useState<ServerKeyPair | null>(null);
  const [newKeyName, setNewKeyName] = useState("");
  const [setAsDefault, setSetAsDefault] = useState(true);
  const [message, setMessage] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [isDeactivateOpen, setIsDeactivateOpen] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  const activeKeys = useMemo(() => keys.filter((key) => key.is_active), [keys]);

  const fetchKeys = useCallback(async () => {
    try {
      setIsLoading(true);
      setMessage("");
      const [keyList, currentDefault] = await Promise.all([
        adminApi.getSignatureKeys(),
        adminApi.getDefaultPublicKey().catch(() => null)
      ]);
      setKeys(keyList);
      setDefaultKey(currentDefault);
    } catch (error) {
      setKeys([]);
      setDefaultKey(null);
      const message = getErrorMessage(error, copy("admin:auto.signatures.failedToReadSigningKey"));
      setMessage(message);
      reportError(error, {
        title: copy("admin:auto.signatures.failedToReadSigningKey"),
        userMessage: message,
        context: { module: "admin.signatures", action: "fetchKeys" }
      });
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchKeys();
  }, [fetchKeys]);

  const createKey = async () => {
    if (!newKeyName.trim()) return;
    try {
      setIsSaving(true);
      await adminApi.createSignatureKey(newKeyName.trim(), setAsDefault);
      setIsCreateOpen(false);
      setNewKeyName("");
      setSetAsDefault(true);
      await fetchKeys();
      setMessage(copy("admin:auto.signatures.signingKeyHasBeenCreated"));
      notifySuccess(copy("admin:auto.signatures.signingKeyCreated"));
    } catch (error) {
      const message = getErrorMessage(error, copy("admin:auto.signatures.failedToCreateSigningKey"));
      setMessage(message);
      reportError(error, {
        title: copy("admin:auto.signatures.failedToCreateSigningKey"),
        userMessage: message,
        context: { module: "admin.signatures", action: "createKey", keyName: newKeyName }
      });
    } finally {
      setIsSaving(false);
    }
  };

  const deactivateKey = async () => {
    if (!selectedKey) return;
    try {
      setIsSaving(true);
      await adminApi.deactivateSignatureKey(selectedKey.id);
      setIsDeactivateOpen(false);
      await fetchKeys();
      setMessage(copy("admin:auto.signatures.signingKeyHasBeenDeactivated"));
      notifySuccess(copy("admin:auto.signatures.signingKeyIsDisabled"));
    } catch (error) {
      const message = getErrorMessage(error, copy("admin:auto.signatures.failedToDeactivateSigningKey"));
      setMessage(message);
      reportError(error, {
        title: copy("admin:auto.signatures.failedToDeactivateSigningKey"),
        userMessage: message,
        context: { module: "admin.signatures", action: "deactivateKey", keyId: selectedKey.id }
      });
    } finally {
      setIsSaving(false);
    }
  };

  const copyPublicKey = async (publicKey: string) => {
    try {
      await navigator.clipboard.writeText(publicKey);
      setMessage(copy("admin:auto.signatures.thePublicKeyHasBeenCopied"));
      notifySuccess(copy("admin:auto.signatures.publicKeyCopied"));
    } catch (error) {
      setMessage(copy("admin:auto.signatures.copyingFailedPleaseSelectThePublicKeyContent"));
      reportError(error, {
        severity: "warn",
        title: copy("admin:auto.signatures.failedToCopyPublicKey"),
        userMessage: copy("admin:auto.signatures.copyingFailedPleaseSelectThePublicKeyContent"),
        context: { module: "admin.signatures", action: "copyPublicKey" }
      });
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-bold">{copy("admin:auto.adminModules.signatureManagement")}</h2>
          <p className="text-muted-foreground">{copy("admin:auto.signatures.manageServerSideKeysUsedForPlugIn")}</p>
        </div>
        <Button onClick={() => setIsCreateOpen(true)}>
          <Plus className="mr-2 h-4 w-4" />
          {copy("admin:auto.signatures.createNewKey")}
        </Button>
      </div>

      {message && (
        <Alert>
          <AlertDescription>{message}</AlertDescription>
        </Alert>
      )}

      <div className="grid gap-6 lg:grid-cols-[1fr_380px]">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <KeyRound className="h-5 w-5" />
              {copy("admin:auto.signatures.serverKey")}
            </CardTitle>
            <CardDescription>{copy("admin:auto.signatures.deactivatingAKeyWillNotDeleteHistoricalSignature")}</CardDescription>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <div className="py-8 text-center">{copy("admin:auto.categories.loading")}</div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{copy("admin:auto.categories.name")}</TableHead>
                    <TableHead>{copy("admin:auto.plugins.state")}</TableHead>
                    <TableHead>{copy("admin:auto.plugins.creationTime")}</TableHead>
                    <TableHead className="text-right">{copy("admin:auto.categories.operate")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {keys.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={4} className="py-8 text-center">
                        {copy("admin:auto.signatures.noSigningKeyYet")}
                      </TableCell>
                    </TableRow>
                  ) : (
                    keys.map((key) => (
                      <TableRow key={key.id}>
                        <TableCell>
                          <div className="font-medium">{key.name}</div>
                          <div className="text-xs text-muted-foreground">ID: {key.id}</div>
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-2">
                            {key.is_active ? (
                              <Badge variant="outline" className="border-green-500/20 bg-green-500/10 text-green-500">
                                {copy("admin:auto.signatures.activation")}
                              </Badge>
                            ) : (
                              <Badge variant="outline" className="border-red-500/20 bg-red-500/10 text-red-500">
                                {copy("admin:auto.signatures.deactivated")}
                              </Badge>
                            )}
                            {key.is_default && (
                              <Badge className="bg-primary/10 text-primary hover:bg-primary/10">
                                {copy("admin:auto.signatures.default")}
                              </Badge>
                            )}
                          </div>
                        </TableCell>
                        <TableCell className="text-sm text-muted-foreground">
                          {formatDate(key.created_at)}
                        </TableCell>
                        <TableCell className="text-right">
                          <div className="flex justify-end gap-2">
                            <Button variant="ghost" size="icon" onClick={() => copyPublicKey(key.public_key)}>
                              <Copy className="h-4 w-4" />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="text-red-500 hover:text-red-500"
                              disabled={!key.is_active}
                              onClick={() => {
                                setSelectedKey(key);
                                setIsDeactivateOpen(true);
                              }}
                            >
                              <PowerOff className="h-4 w-4" />
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <ShieldCheck className="h-5 w-5" />
              {copy("admin:auto.signatures.defaultPublicKey")}
            </CardTitle>
            <CardDescription>{copy("admin:auto.signatures.theClientWillUseThePublicPublicKey")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-lg border p-3">
                <div className="text-sm text-muted-foreground">{copy("admin:auto.signatures.activationKey")}</div>
                <div className="mt-1 text-2xl font-bold">{activeKeys.length}</div>
              </div>
              <div className="rounded-lg border p-3">
                <div className="text-sm text-muted-foreground">{copy("admin:auto.signatures.allKeys")}</div>
                <div className="mt-1 text-2xl font-bold">{keys.length}</div>
              </div>
            </div>

            {defaultKey ? (
              <div className="space-y-3">
                <div className="flex items-center gap-2 text-sm font-medium">
                  <CheckCircle className="h-4 w-4 text-green-500" />
                  {defaultKey.name}
                </div>
                <Textarea value={defaultKey.public_key} readOnly className="h-56 font-mono text-xs" />
                <Button variant="outline" className="w-full" onClick={() => copyPublicKey(defaultKey.public_key)}>
                  <Copy className="mr-2 h-4 w-4" />
                  {copy("admin:auto.signatures.copyTheDefaultPublicKey")}
                </Button>
              </div>
            ) : (
              <div className="rounded-lg border border-amber-500/20 bg-amber-500/10 p-4 text-sm text-amber-600">
                {copy("admin:auto.signatures.thereIsNoDefaultPublicKeyPleaseCreate")}
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      <Dialog open={isCreateOpen} onOpenChange={setIsCreateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy("admin:auto.signatures.createANewSigningKey")}</DialogTitle>
            <DialogDescription>{copy("admin:auto.signatures.theSystemWillGenerateANewKeyPair")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label>{copy("admin:auto.signatures.keyName")}</Label>
              <Input value={newKeyName} onChange={(event) => setNewKeyName(event.target.value)} />
            </div>
            <label className="flex items-center justify-between rounded-lg border p-3">
              <span className="text-sm">{copy("admin:auto.signatures.setAsDefaultKey")}</span>
              <Switch checked={setAsDefault} onCheckedChange={setSetAsDefault} />
            </label>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsCreateOpen(false)}>{copy("admin:auto.reviewApprovalGatePanel.cancel")}</Button>
            <Button onClick={createKey} disabled={isSaving || !newKeyName.trim()}>
              {isSaving ? copy("admin:auto.signatures.creating") : copy("admin:auto.signatures.create")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={isDeactivateOpen} onOpenChange={setIsDeactivateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy("admin:auto.signatures.deactivateKey")}</DialogTitle>
            <DialogDescription>
              {copy("admin:auto.signatures.confirmToDisable")}{selectedKey?.name}{copy("admin:auto.signatures.afterDeactivationItCanNoLongerBeUsed")}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsDeactivateOpen(false)}>{copy("admin:auto.reviewApprovalGatePanel.cancel")}</Button>
            <Button variant="destructive" onClick={deactivateKey} disabled={isSaving}>
              {copy("admin:auto.settings.deactivate")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
