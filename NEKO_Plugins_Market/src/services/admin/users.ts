import {
  del,
  post,
  put,
  request
} from "@/services/http/client";
import type { AdminUserCreate, PaginatedResponse, User } from "@/services/types";
import { queryString } from "@/services/utils";

export function getUsers(params: { q?: string; page?: number; page_size?: number } = {}) {
  const query = queryString(params);
  return request<PaginatedResponse<User>>(`/admin/users${query}`);
}

export async function getAllUsers() {
  const data = await getUsers({ page: 1, page_size: 100 });
  return data.items;
}

export function updateUser(userId: number, data: Partial<User>) {
  return put<User>(`/admin/users/${userId}`, data);
}

export function createUser(data: AdminUserCreate) {
  return post<User>("/admin/users", data);
}

export function deleteUser(userId: number) {
  return del<{ message: string }>(`/admin/users/${userId}`);
}
