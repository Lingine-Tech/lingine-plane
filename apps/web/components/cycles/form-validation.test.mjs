/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import { getDayInTimezone, renderFormattedPayloadDate } from "@plane/utils";
import { cycleFormError, validateCycleSchedule } from "./form-validation.ts";

const schedule = { cooldown_days: 0, future_cycles: 2, auto_rollover: false };
const payload = { start_date: "2026-03-01", end_date: "2026-03-01", schedule };

test("the same instant is today for one project and already tomorrow for another", () => {
  const instant = new Date("2026-03-01T15:30:00Z");
  const projectDay = (zone) => renderFormattedPayloadDate(getDayInTimezone(instant, zone));
  assert.equal(projectDay("America/Los_Angeles"), "2026-03-01");
  assert.equal(projectDay("Asia/Tokyo"), "2026-03-02");
  assert.equal(validateCycleSchedule(payload, projectDay("America/Los_Angeles")), undefined);
  assert.equal(
    validateCycleSchedule(payload, projectDay("Asia/Tokyo")),
    "project_settings.cycles.auto_schedule.form.start_date.validation.past"
  );
});

test("only scheduled cycles require a complete, ordered range", () => {
  const today = "2026-03-01";
  assert.equal(validateCycleSchedule({ start_date: null, end_date: null }, today), undefined);
  for (const dates of [{ start_date: null }, { end_date: null }, { end_date: "2026-02-28" }]) {
    assert.equal(validateCycleSchedule({ ...payload, ...dates }, today), "project_cycles.schedule.date_range_required");
  }
});

test("cooldown accepts zero and positive whole days", () => {
  for (const days of [0, 2]) {
    assert.equal(
      validateCycleSchedule({ ...payload, schedule: { ...schedule, cooldown_days: days } }, payload.start_date),
      undefined
    );
  }
  for (const days of [-1, 0.5, NaN]) {
    assert.equal(
      validateCycleSchedule({ ...payload, schedule: { ...schedule, cooldown_days: days } }, payload.start_date),
      "project_cycles.schedule.cooldown_whole_days"
    );
  }
});

test("the form displays DRF details, nested field errors and date-check errors", () => {
  assert.equal(cycleFormError({ detail: "Conflict" }), "Conflict");
  assert.equal(
    cycleFormError({ schedule: [{ cooldown_days: ["Whole days only"] }, "Conflict"] }),
    "Whole days only\nConflict"
  );
  assert.equal(cycleFormError("Invalid schedule"), "Invalid schedule");
  assert.equal(cycleFormError(new Error("Occupied dates")), "Occupied dates");
  assert.equal(cycleFormError(undefined), "");
});
