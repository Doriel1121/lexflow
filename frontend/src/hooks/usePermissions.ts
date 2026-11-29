import { useAuth } from "../context/AuthContext";
import { canAccessClients, canAssignCases, hasWriteAccess } from "../lib/rbac";

/**
 * What the signed-in user may do, mirroring the API's role checks — so a button is shown
 * only when pressing it can work (a viewer never meets "Operation not permitted").
 */
export function usePermissions() {
  const { user } = useAuth();
  return {
    canWrite: hasWriteAccess(user?.role),
    canAssignCases: canAssignCases(user?.role),
    canAccessClients: canAccessClients(user?.role),
  };
}
