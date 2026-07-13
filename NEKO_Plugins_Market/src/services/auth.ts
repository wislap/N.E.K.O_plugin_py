import { post, request } from "./http/client";
import type { User } from "./types";

export const authApi = {
  getCurrentUser(options: RequestInit = {}) {
    return request<User>("/auth/me", options);
  },

  logout() {
    return post<{ message: string }>("/auth/logout");
  }
};
