import assert from "node:assert/strict";
import test from "node:test";

import {
  notificationStateAfterDismiss,
  stopNotificationDismissEvent,
} from "../src/lib/notification-dismissal.js";

test("关闭未读通知会移出列表并同步减少未读数", () => {
  assert.deepEqual(notificationStateAfterDismiss([
    { id: 1, is_read: false, title: "待处理" },
    { id: 2, is_read: true, title: "已读" },
  ], 1, 1), {
    notifications: [{ id: 2, is_read: true, title: "已读" }],
    unreadCount: 0,
  });
});

test("关闭已读通知不会错误减少未读数", () => {
  assert.equal(notificationStateAfterDismiss([
    { id: 1, is_read: true },
    { id: 2, is_read: false },
  ], 1, 1).unreadCount, 1);
});

test("关闭按钮阻止通知菜单项继续处理同一次交互", () => {
  let prevented = false;
  let stopped = false;
  stopNotificationDismissEvent({
    preventDefault() {
      prevented = true;
    },
    stopPropagation() {
      stopped = true;
    },
  });
  assert.equal(prevented, true);
  assert.equal(stopped, true);
});
