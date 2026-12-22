/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import { daySlots, localSchedule, validSchedule, timed } from "./schedule.ts";

const dates = { start_date: "2026-03-08", target_date: "2026-03-09" };
const overnight = { ...dates, start_time: "23:30:00", target_time: "01:10:00", time_zone: "Asia/Shanghai" };

test("calendar dates stay fixed for all-day work, even with one endpoint", () => {
  const all = localSchedule(dates, "America/New_York");
  assert.equal(timed(all), false);
  assert.equal(all.start_date, dates.start_date);
  const items = new Map([
    ["both", all],
    ["only", { start_date: dates.start_date, target_date: null }],
  ]);
  assert.deepEqual(daySlots(items, dates.start_date).allDay, ["both", "only"]);
  assert.deepEqual(daySlots(items, dates.target_date).allDay, ["both"]);
});
test("convert both instants and split at viewer midnight", () => {
  const local = localSchedule(overnight, "America/New_York");
  assert.equal(local.target_date, dates.start_date);
  assert.equal(local.start_time, "11:30");
  assert.equal(local.target_time, "13:10");
  const items = new Map([["event", overnight]]);
  assert.equal(daySlots(items, dates.start_date).slots[0].end, 1440);
  assert.equal(daySlots(items, dates.target_date).slots[0].end, 70);
  assert.equal(
    daySlots(new Map([["event", { ...overnight, target_time: "00:00" }]]), dates.target_date).slots.length,
    0
  );
});
test("overlapping slots share space and later groups use full width", () => {
  const items = new Map(
    [
      ["a", ["09:00", "10:00"]],
      ["b", ["09:30", "10:30"]],
      ["c", ["10:00", "10:30"]],
      ["d", ["10:30", "11:00"]],
    ].map(([id, [start_time, target_time]]) => [
      id,
      { ...dates, target_date: dates.start_date, start_time, target_time },
    ])
  );
  assert.deepEqual(
    daySlots(items, dates.start_date).slots.map((s) => [s.column, s.columns]),
    [
      [0, 2],
      [1, 2],
      [0, 2],
      [0, 1],
    ]
  );
});
test("reject missing dates, reversed times and daylight-saving gaps", () => {
  assert.ok(validSchedule(overnight));
  assert.ok(!validSchedule({ ...overnight, start_date: null }));
  assert.ok(!validSchedule({ ...overnight, target_date: dates.start_date }));
  assert.ok(!validSchedule({ ...overnight, start_time: "02:10", time_zone: "America/New_York" }));
});
