import { put, request } from "@/services/http/client";
import type { SystemSetting } from "@/services/types";

export function getSettings() {
  return request<{ settings: SystemSetting[] }>("/admin/settings");
}

export function updateSetting(key: string, value: string | number | boolean | null) {
  return put<{ message: string; key: string; value?: string | number | boolean | null }>(
    `/admin/settings/${encodeURIComponent(key)}`,
    { value }
  );
}
