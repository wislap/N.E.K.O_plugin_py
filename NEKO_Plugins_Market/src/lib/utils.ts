import { currentLocale } from "../i18n/index.js";
import {
  formatNumber as formatLocalizedNumber,
  formatRelativeTime,
} from "../i18n/format.js";
import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';
import { zones } from '@/data';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function getZoneById(zoneId: string) {
  return zones.find((z) => z.id === zoneId);
}

export function formatNumber(num: number): string {
  return formatLocalizedNumber(num, currentLocale());
}

export function formatDate(dateStr: string): string {
  return formatRelativeTime(dateStr, currentLocale());
}
