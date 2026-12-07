/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCycleCreatePayload } from "@plane/types";

export function validateCycleSchedule({ schedule, start_date, end_date }: TCycleCreatePayload, today: string) {
  if (!schedule) return;
  if (!start_date || !end_date || end_date < start_date) return "project_cycles.schedule.date_range_required";
  if (start_date < today) return "project_settings.cycles.auto_schedule.form.start_date.validation.past";
  if (!Number.isSafeInteger(schedule.cooldown_days) || schedule.cooldown_days < 0) {
    return "project_cycles.schedule.cooldown_whole_days";
  }
}

// DRF validation errors may be strings, arrays, or field dictionaries nested inside either.
export function cycleFormError(error: unknown): string {
  if (typeof error === "string") return error.trim();
  if (error instanceof Error) return error.message;
  if (!error || typeof error !== "object") return "";
  return Object.values(error).map(cycleFormError).filter(Boolean).join("\n");
}
