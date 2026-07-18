import { post, request } from "./http/client";
import type { CurrentUser } from "./types";

export const authApi = {
  getCurrentUser(options: RequestInit = {}) {
    return request<CurrentUser>("/auth/me", options);
  },

  logout() {
    return post<{ message: string }>("/auth/logout");
  }
};
