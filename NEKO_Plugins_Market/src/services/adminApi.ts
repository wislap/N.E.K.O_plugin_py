import * as accessApi from "@/services/admin/access";
import * as categoriesApi from "@/services/admin/categories";
import * as dashboardApi from "@/services/admin/dashboard";
import * as logsApi from "@/services/admin/logs";
import * as pluginsApi from "@/services/admin/plugins";
import * as reviewApi from "@/services/admin/review";
import * as settingsApi from "@/services/admin/settings";
import * as signaturesApi from "@/services/admin/signatures";
import * as usersApi from "@/services/admin/users";
import * as zonesApi from "@/services/admin/zones";

export type {
  Category,
  CategoryPayload,
  DashboardStats,
  LogStats,
  Plugin,
  ReviewCase,
  ReviewApprovalGate,
  ReviewCheckMatrix,
  ReviewCheckRow,
  ReviewCheckConclusion,
  ReviewCheckExecutionState,
  ReviewComment,
  ReviewCommentPayload,
  ReviewCommentUpdatePayload,
  ReviewCounts,
  ReviewDecision,
  ReviewEvidenceCollection,
  ReviewEvidenceFinding,
  ReviewEvidenceRun,
  ReviewEvidenceWaiver,
  ReviewJob,
  ReviewEvent,
  ReviewOverview,
  ReviewOperations,
  ReviewSubmission,
  ReviewSubmissionDetail,
  ReviewSubmissionFacets,
  ReviewSubmissionPage,
  ReviewSubmissionSnapshot,
  ReviewTerminalKind,
  ReviewWorkerActivity,
  ReviewWorkerHealth,
  ReviewWorkerOperations,
  ServerKeyPair,
  SystemSetting,
  User,
  UserPermissions,
  ZoneAdminItem,
  ZonePayload
} from "@/services/admin/types";

export type { ReviewTimelineItem } from "@/services/reviewTimeline";

export {
  canAccessAdminPermission,
  hasAnyAdminAccess
} from "@/services/admin/access";

export const adminApi = {
  ...accessApi,
  ...dashboardApi,
  ...pluginsApi,
  ...usersApi,
  ...categoriesApi,
  ...zonesApi,
  ...signaturesApi,
  ...reviewApi,
  ...settingsApi,
  ...logsApi
};
