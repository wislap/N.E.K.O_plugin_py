import { copy } from "../../i18n/index.js";
import { useCallback, useEffect, useRef, useState } from "react";
import { Edit, Layers3, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { adminApi, type ZoneAdminItem, type ZonePayload } from "@/services/adminApi";
import { notifySuccess, reportError } from "@/lib/error-reporting";

const emptyForm: ZonePayload = {
  name: "",
  slug: "",
  description: "",
  icon: "",
  color: "#8b5cf6",
  sort_order: 0
};

export default function AdminZones() {
  const [zones, setZones] = useState<ZoneAdminItem[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [selectedZone, setSelectedZone] = useState<ZoneAdminItem | null>(null);
  const [form, setForm] = useState<ZonePayload>(emptyForm);
  const [isEditorOpen, setIsEditorOpen] = useState(false);
  const [isDeleteOpen, setIsDeleteOpen] = useState(false);
  const requestVersion = useRef(0);

  const fetchZones = useCallback(async () => {
    const version = ++requestVersion.current;
    try {
      setIsLoading(true);
      const data = await adminApi.getAdminZones();
      if (version !== requestVersion.current) return;
      setZones(data);
    } catch (error) {
      if (version !== requestVersion.current) return;
      reportError(error, {
        title: copy("admin:auto.zones.failedToGetPartitionList"),
        userMessage: copy("admin:auto.zones.unableToLoadPartitionListPleaseTryAgain"),
        context: { module: "admin.zones", action: "fetchZones" }
      });
      setZones([]);
    } finally {
      if (version === requestVersion.current) setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchZones();
  }, [fetchZones]);

  const openCreate = () => {
    setSelectedZone(null);
    setForm(emptyForm);
    setIsEditorOpen(true);
  };

  const openEdit = (zone: ZoneAdminItem) => {
    setSelectedZone(zone);
    setForm({
      name: zone.name,
      slug: zone.slug,
      description: zone.description ?? "",
      icon: zone.icon ?? "",
      color: zone.color ?? "#8b5cf6",
      sort_order: zone.sort_order
    });
    setIsEditorOpen(true);
  };

  const saveZone = async () => {
    const payload = {
      ...form,
      name: form.name.trim(),
      slug: form.slug.trim(),
      description: form.description?.trim() || null,
      icon: form.icon?.trim() || null,
      color: form.color?.trim() || null,
      sort_order: Number(form.sort_order) || 0
    };

    try {
      if (selectedZone) {
        await adminApi.updateZone(selectedZone.id, {
          name: payload.name,
          description: payload.description,
          icon: payload.icon,
          color: payload.color,
          sort_order: payload.sort_order
        });
      } else {
        await adminApi.createZone(payload);
      }
      setIsEditorOpen(false);
      await fetchZones();
      notifySuccess(selectedZone ? copy("admin:auto.zones.partitionUpdated") : copy("admin:auto.zones.partitionCreated"));
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.zones.failedToSavePartition"),
        userMessage: copy("admin:auto.zones.partitionSaveFailedPleaseCheckNameSlugOr"),
        context: { module: "admin.zones", action: "saveZone", zoneId: selectedZone?.id }
      });
    }
  };

  const deleteZone = async () => {
    if (!selectedZone) return;
    try {
      await adminApi.deleteZone(selectedZone.id);
      setIsDeleteOpen(false);
      await fetchZones();
      notifySuccess(copy("admin:auto.zones.partitionDeleted"));
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.zones.failedToDeletePartition"),
        userMessage: copy("admin:auto.zones.partitionDeletionFailedPleaseCheckPermissionsOrAssociated"),
        context: { module: "admin.zones", action: "deleteZone", zoneId: selectedZone.id }
      });
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-bold">{copy("admin:auto.adminModules.partitionManagement")}</h2>
          <p className="text-muted-foreground">{copy("admin:auto.zones.maintainHomepagePartitionsColorMatchingAndDisplayOrder")}</p>
        </div>
        <Button onClick={openCreate}>
          <Plus className="mr-2 h-4 w-4" />
          {copy("admin:auto.zones.createNewPartition")}
        </Button>
      </div>

      <Card>
        <CardContent className="pt-6">
          {isLoading ? (
            <div className="py-8 text-center">{copy("admin:auto.categories.loading")}</div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{copy("admin:auto.zones.partition")}</TableHead>
                  <TableHead>Slug</TableHead>
                  <TableHead>{copy("admin:auto.zones.color")}</TableHead>
                  <TableHead>{copy("admin:auto.categories.sort")}</TableHead>
                  <TableHead className="text-right">{copy("admin:auto.categories.operate")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {zones.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={5} className="py-8 text-center">
                      {copy("admin:auto.zones.noPartitionYet")}
                    </TableCell>
                  </TableRow>
                ) : (
                  zones.map((zone) => (
                    <TableRow key={zone.id}>
                      <TableCell>
                        <div className="flex items-center gap-3">
                          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10">
                            <Layers3 className="h-4 w-4 text-primary" />
                          </div>
                          <div>
                            <div className="font-medium">{zone.name}</div>
                            <div className="max-w-md truncate text-sm text-muted-foreground">
                              {zone.description || copy("admin:auto.categories.noDescription")}
                            </div>
                          </div>
                        </div>
                      </TableCell>
                      <TableCell className="font-mono text-sm">{zone.slug}</TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <span
                            className="h-4 w-4 rounded-full border"
                            style={{ backgroundColor: zone.color ?? "#8b5cf6" }}
                          />
                          <span className="font-mono text-sm">{zone.color ?? "-"}</span>
                        </div>
                      </TableCell>
                      <TableCell>{zone.sort_order}</TableCell>
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-2">
                          <Button variant="ghost" size="icon" onClick={() => openEdit(zone)}>
                            <Edit className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="text-red-500 hover:text-red-500"
                            onClick={() => {
                              setSelectedZone(zone);
                              setIsDeleteOpen(true);
                            }}
                          >
                            <Trash2 className="h-4 w-4" />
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

      <Dialog open={isEditorOpen} onOpenChange={setIsEditorOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{selectedZone ? copy("admin:auto.zones.editPartition") : copy("admin:auto.zones.createNewPartition")}</DialogTitle>
            <DialogDescription>{copy("admin:auto.zones.partitionsWillAffectTheHomePageEntranceAnd")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <Label>{copy("admin:auto.categories.name")}</Label>
                <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
              </div>
              <div className="space-y-2">
                <Label>Slug</Label>
                <Input
                  value={form.slug}
                  disabled={Boolean(selectedZone)}
                  onChange={(e) => setForm({ ...form, slug: e.target.value })}
                />
              </div>
            </div>
            <div className="space-y-2">
              <Label>{copy("admin:auto.categories.describe")}</Label>
              <Textarea value={form.description ?? ""} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </div>
            <div className="grid gap-4 sm:grid-cols-3">
              <div className="space-y-2">
                <Label>{copy("admin:auto.categories.icon")}</Label>
                <Input value={form.icon ?? ""} onChange={(e) => setForm({ ...form, icon: e.target.value })} />
              </div>
              <div className="space-y-2">
                <Label>{copy("admin:auto.zones.color")}</Label>
                <Input value={form.color ?? ""} onChange={(e) => setForm({ ...form, color: e.target.value })} />
              </div>
              <div className="space-y-2">
                <Label>{copy("admin:auto.categories.sort")}</Label>
                <Input
                  type="number"
                  value={form.sort_order}
                  onChange={(e) => setForm({ ...form, sort_order: Number(e.target.value) })}
                />
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsEditorOpen(false)}>{copy("admin:auto.reviewApprovalGatePanel.cancel")}</Button>
            <Button onClick={saveZone} disabled={!form.name.trim() || !form.slug.trim()}>{copy("admin:auto.categories.save")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={isDeleteOpen} onOpenChange={setIsDeleteOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy("admin:auto.zones.deletePartition")}</DialogTitle>
            <DialogDescription>{copy("admin:auto.categories.okToDelete")}{selectedZone?.name}{copy("admin:auto.categories.message")}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsDeleteOpen(false)}>{copy("admin:auto.reviewApprovalGatePanel.cancel")}</Button>
            <Button variant="destructive" onClick={deleteZone}>{copy("admin:auto.categories.delete")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
