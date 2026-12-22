/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Temporal } from "@js-temporal/polyfill";
import type { TIssue } from "@plane/types";

export type Schedule = Pick<TIssue, "start_date" | "target_date" | "start_time" | "target_time" | "time_zone">;
export const timed = (value: Partial<Schedule>) => Boolean(value.start_time || value.target_time);
export const todayIn = (zone: string) => Temporal.Now.plainDateISO(zone).toString();

export function localSchedule(value: Schedule, zone: string): Schedule {
  const local: Schedule = {
    start_date: value.start_date,
    target_date: value.target_date,
    start_time: value.start_time?.slice(0, 5) ?? null,
    target_time: value.target_time?.slice(0, 5) ?? null,
    time_zone: timed(value) ? zone : null,
  };
  for (const side of ["start", "target"] as const) {
    const day = value[`${side}_date`],
      clock = value[`${side}_time`];
    if (!day || !clock || !value.time_zone || value.time_zone === zone) continue;
    const dt = Temporal.PlainDateTime.from(`${day}T${clock}`).toZonedDateTime(value.time_zone).withTimeZone(zone);
    local[`${side}_date`] = dt.toPlainDate().toString();
    local[`${side}_time`] = dt.toPlainTime().toString({ smallestUnit: "minute" });
  }
  return local;
}

export function validSchedule(value: Partial<Schedule>) {
  try {
    for (const side of ["start", "target"] as const) {
      const day = value[`${side}_date`],
        clock = value[`${side}_time`];
      if (!clock) continue;
      if (!day || !value.time_zone) return false;
      const dt = Temporal.PlainDateTime.from(`${day}T${clock}`);
      if (!dt.equals(dt.toZonedDateTime(value.time_zone).toPlainDateTime())) return false;
    }
    return (
      !value.start_date ||
      !value.target_date ||
      `${value.start_date}T${value.start_time ?? "00:00"}` <= `${value.target_date}T${value.target_time ?? "23:59"}`
    );
  } catch {
    return false;
  }
}

export type Slot = { id: string; start: number; end: number; column: number; columns: number };
function minutes(clock: string) {
  return Number(clock.slice(0, 2)) * 60 + Number(clock.slice(3, 5));
}
export function daySlots(items: Map<string, Schedule>, date: string) {
  const allDay: string[] = [];
  const slots: Slot[] = [];
  for (const [id, s] of items) {
    const first = s.start_date ?? s.target_date,
      last = s.target_date ?? s.start_date;
    if (!first || !last || date < first || date > last) continue;
    if (!timed(s)) {
      allDay.push(id);
      continue;
    }
    // A lone timestamp gets a 30-minute visual marker, never a persisted duration.
    const start =
      date === first && s.start_time
        ? minutes(s.start_time)
        : !s.start_date && s.target_time
          ? Math.max(0, minutes(s.target_time) - 30)
          : 0;
    const end =
      date === last && s.target_time ? minutes(s.target_time) : !s.target_date ? Math.min(1440, start + 30) : 1440;
    if (end === 0 && date !== first) continue;
    slots.push({ id, start, end, column: 0, columns: 1 });
  }
  slots.sort((a, b) => a.start - b.start || b.end - a.end);
  // Assign lanes independently to each connected group of overlapping intervals.
  let group: Slot[] = [];
  let ends: number[] = [];
  let until = 0;
  function finish() {
    for (const slot of group) slot.columns = ends.length;
  }
  for (const slot of slots) {
    const top = Math.min(slot.start, 1418);
    if (top >= until) {
      finish();
      group = [];
      ends = [];
    }
    const free = ends.findIndex((end) => end <= top);
    slot.column = free < 0 ? ends.length : free;
    ends[slot.column] = Math.max(slot.end, top + 22);
    until = Math.max(until, ends[slot.column]);
    group.push(slot);
  }
  finish();
  return { allDay, slots };
}
