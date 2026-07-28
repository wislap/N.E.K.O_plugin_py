export interface DismissibleNotification {
  id: number;
  is_read: boolean;
}

export function notificationStateAfterDismiss<T extends DismissibleNotification>(
  notifications: readonly T[],
  unreadCount: number,
  notificationId: number
) {
  const dismissed = notifications.find((notification) => notification.id === notificationId);
  return {
    notifications: notifications.filter((notification) => notification.id !== notificationId),
    unreadCount: dismissed && !dismissed.is_read
      ? Math.max(0, unreadCount - 1)
      : unreadCount,
  };
}

export function stopNotificationDismissEvent(
  event: Pick<Event, "preventDefault" | "stopPropagation">
) {
  event.preventDefault();
  event.stopPropagation();
}
