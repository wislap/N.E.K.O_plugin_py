import { post, request } from "./http/client";
import type { User } from "./types";

export const authApi = {
  getCurrentUser() {
    return request<User>("/auth/me");
  },

  logout() {
    return post<{ message: string }>("/auth/logout");
  }
};
