import { copy } from "../../i18n/index.js";
import { useCallback, useEffect, useRef, useState } from "react";
import { Edit, FolderTree, Plus, Trash2 } from "lucide-react";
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
import { adminApi, type Category, type CategoryPayload } from "@/services/adminApi";
import { notifySuccess, reportError } from "@/lib/error-reporting";

const emptyForm: CategoryPayload = {
  name: "",
  slug: "",
  description: "",
  icon: "",
  sort_order: 0
};

export default function AdminCategories() {
  const [categories, setCategories] = useState<Category[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [selectedCategory, setSelectedCategory] = useState<Category | null>(null);
  const [form, setForm] = useState<CategoryPayload>(emptyForm);
  const [isEditorOpen, setIsEditorOpen] = useState(false);
  const [isDeleteOpen, setIsDeleteOpen] = useState(false);
  const requestVersion = useRef(0);

  const fetchCategories = useCallback(async () => {
    const version = ++requestVersion.current;
    try {
      setIsLoading(true);
      const data = await adminApi.getCategories();
      if (version !== requestVersion.current) return;
      setCategories(data);
    } catch (error) {
      if (version !== requestVersion.current) return;
      reportError(error, {
        title: copy("admin:auto.categories.failedToGetCategoryList"),
        userMessage: copy("admin:auto.categories.unableToLoadCategoryListPleaseTryAgain"),
        context: { module: "admin.categories", action: "fetchCategories" }
      });
      setCategories([]);
    } finally {
      if (version === requestVersion.current) setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchCategories();
  }, [fetchCategories]);

  const openCreate = () => {
    setSelectedCategory(null);
    setForm(emptyForm);
    setIsEditorOpen(true);
  };

  const openEdit = (category: Category) => {
    setSelectedCategory(category);
    setForm({
      name: category.name,
      slug: category.slug,
      description: category.description ?? "",
      icon: category.icon ?? "",
      sort_order: category.sort_order
    });
    setIsEditorOpen(true);
  };

  const saveCategory = async () => {
    const payload = {
      ...form,
      name: form.name.trim(),
      slug: form.slug.trim(),
      description: form.description?.trim() || null,
      icon: form.icon?.trim() || null,
      sort_order: Number(form.sort_order) || 0
    };

    try {
      if (selectedCategory) {
        await adminApi.updateCategory(selectedCategory.id, payload);
      } else {
        await adminApi.createCategory(payload);
      }
      setIsEditorOpen(false);
      await fetchCategories();
      notifySuccess(selectedCategory ? copy("admin:auto.categories.categoriesHaveBeenUpdated") : copy("admin:auto.categories.categoryCreated"));
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.categories.failedToSaveCategory"),
        userMessage: copy("admin:auto.categories.categorySavingFailedPleaseCheckNameSlugOr"),
        context: { module: "admin.categories", action: "saveCategory", categoryId: selectedCategory?.id }
      });
    }
  };

  const deleteCategory = async () => {
    if (!selectedCategory) return;
    try {
      await adminApi.deleteCategory(selectedCategory.id);
      setIsDeleteOpen(false);
      await fetchCategories();
      notifySuccess(copy("admin:auto.categories.categoryDeleted"));
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.categories.failedToDeleteCategory"),
        userMessage: copy("admin:auto.categories.categoryDeletionFailedPleaseCheckPermissionsOrAssociated"),
        context: { module: "admin.categories", action: "deleteCategory", categoryId: selectedCategory.id }
      });
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-bold">{copy("admin:auto.adminModules.classificationManagement")}</h2>
          <p className="text-muted-foreground">{copy("admin:auto.categories.maintainPlugInClassificationSortingAndDisplayIcons")}</p>
        </div>
        <Button onClick={openCreate}>
          <Plus className="mr-2 h-4 w-4" />
          {copy("admin:auto.categories.newCategory")}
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
                  <TableHead>{copy("admin:auto.categories.classification")}</TableHead>
                  <TableHead>Slug</TableHead>
                  <TableHead>{copy("admin:auto.categories.numberOfPlugIns")}</TableHead>
                  <TableHead>{copy("admin:auto.categories.sort")}</TableHead>
                  <TableHead className="text-right">{copy("admin:auto.categories.operate")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {categories.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={5} className="py-8 text-center">
                      {copy("admin:auto.categories.noClassificationYet")}
                    </TableCell>
                  </TableRow>
                ) : (
                  categories.map((category) => (
                    <TableRow key={category.id}>
                      <TableCell>
                        <div className="flex items-center gap-3">
                          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10">
                            <FolderTree className="h-4 w-4 text-primary" />
                          </div>
                          <div>
                            <div className="font-medium">{category.name}</div>
                            <div className="max-w-md truncate text-sm text-muted-foreground">
                              {category.description || copy("admin:auto.categories.noDescription")}
                            </div>
                          </div>
                        </div>
                      </TableCell>
                      <TableCell className="font-mono text-sm">{category.slug}</TableCell>
                      <TableCell>{category.plugin_count ?? 0}</TableCell>
                      <TableCell>{category.sort_order}</TableCell>
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-2">
                          <Button variant="ghost" size="icon" onClick={() => openEdit(category)}>
                            <Edit className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="text-red-500 hover:text-red-500"
                            onClick={() => {
                              setSelectedCategory(category);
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
            <DialogTitle>{selectedCategory ? copy("admin:auto.categories.editCategory") : copy("admin:auto.categories.newCategory")}</DialogTitle>
            <DialogDescription>{copy("admin:auto.categories.categoriesWillBeUsedToFilterThePlug")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <Label>{copy("admin:auto.categories.name")}</Label>
                <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
              </div>
              <div className="space-y-2">
                <Label>Slug</Label>
                <Input value={form.slug} onChange={(e) => setForm({ ...form, slug: e.target.value })} />
              </div>
            </div>
            <div className="space-y-2">
              <Label>{copy("admin:auto.categories.describe")}</Label>
              <Textarea value={form.description ?? ""} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <Label>{copy("admin:auto.categories.icon")}</Label>
                <Input value={form.icon ?? ""} onChange={(e) => setForm({ ...form, icon: e.target.value })} />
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
            <Button onClick={saveCategory} disabled={!form.name.trim() || !form.slug.trim()}>{copy("admin:auto.categories.save")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={isDeleteOpen} onOpenChange={setIsDeleteOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy("admin:auto.categories.deleteCategory")}</DialogTitle>
            <DialogDescription>{copy("admin:auto.categories.okToDelete")}{selectedCategory?.name}{copy("admin:auto.categories.message")}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsDeleteOpen(false)}>{copy("admin:auto.reviewApprovalGatePanel.cancel")}</Button>
            <Button variant="destructive" onClick={deleteCategory}>{copy("admin:auto.categories.delete")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
