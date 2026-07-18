import { createContext, useContext } from "react";
import type { UserPermissions } from "@/services/adminApi";
import type { CurrentUser as ApiUser } from "@/services/types";

export interface AdminSession {
  user: ApiUser | null;
  permissions: UserPermissions | null;
  hasToken: boolean;
  isLoading: boolean;
  isError: boolean;
  logout: () => void;
}

export const AdminSessionContext = createContext<AdminSession | null>(null);

export function useAdminSession() {
  const session = useContext(AdminSessionContext);
  if (!session) {
    throw new Error("useAdminSession must be used within AdminSessionProvider");
  }
  return session;
}
