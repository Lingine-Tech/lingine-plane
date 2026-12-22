/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import { useTranslation } from "@plane/i18n";
import { useUser } from "@/hooks/store/user";
import { localSchedule, timed, todayIn, validSchedule } from "./schedule";
import type { Schedule } from "./schedule";

type Props = { value: Schedule; disabled?: boolean; onChange: (next: Schedule) => void; staged?: boolean };
export const ScheduleEditor = observer(function ScheduleEditor({ value, disabled, onChange, staged }: Props) {
  const { t } = useTranslation();
  const zone = useUser().data?.user_timezone || Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [draft, setDraft] = useState<Schedule | null>(null);
  const schedule = draft ?? localSchedule(value, zone);
  const change = (patch: Partial<Schedule>) => {
    const next = { ...schedule, ...patch };
    if (!timed(next)) next.time_zone = null;
    if (staged) setDraft(next);
    else onChange(next);
  };
  const active = timed(schedule);
  const valid = validSchedule(schedule);
  const label = (side: "start" | "target") => t(side === "start" ? "start_date" : "due_date");
  const summary = (["start", "target"] as const)
    .map((side) => [schedule[`${side}_date`], schedule[`${side}_time`]].filter(Boolean).join(" "))
    .filter(Boolean)
    .join(" – ");
  return (
    <details className="px-3 py-1 text-body-xs-regular">
      <summary className="cursor-pointer text-secondary hover:text-primary">
        {t("work_item_schedule.advanced")}
        {active && (
          <span className="ml-2 font-medium text-accent-primary tabular-nums">
            {summary} · {zone}
          </span>
        )}
      </summary>
      <fieldset
        disabled={disabled}
        className="mt-2 flex flex-wrap items-center gap-3 rounded-lg border border-subtle p-3"
      >
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={!active}
            onChange={(event) => {
              const day = schedule.start_date ?? schedule.target_date ?? todayIn(zone);
              change(
                event.target.checked
                  ? { start_time: null, target_time: null, time_zone: null }
                  : {
                      start_date: day,
                      target_date: schedule.target_date ?? day,
                      start_time: "09:00",
                      target_time: "10:00",
                      time_zone: zone,
                    }
              );
            }}
          />
          {t("work_item_schedule.all_day")}
        </label>
        {active &&
          (["start", "target"] as const).map((side) => (
            <div key={side} className="flex items-center gap-1.5">
              <span>{label(side)}</span>
              <input
                className="rounded border border-subtle bg-surface-1 p-1"
                type="date"
                aria-label={label(side)}
                value={schedule[`${side}_date`] ?? ""}
                onChange={(e) => change({ [`${side}_date`]: e.target.value || null })}
              />
              <input
                className="rounded border border-subtle bg-surface-1 p-1"
                type="time"
                step={60}
                aria-label={`${label(side)} · ${zone}`}
                value={schedule[`${side}_time`] ?? ""}
                onChange={(e) => change({ [`${side}_time`]: e.target.value || null, time_zone: zone })}
              />
            </div>
          ))}
        {!valid && (
          <span role="alert" className="text-danger-primary">
            {t("work_item_schedule.invalid")}
          </span>
        )}
        {draft && (
          <>
            <button
              type="button"
              className="text-accent-primary disabled:opacity-50"
              disabled={!valid}
              onClick={() => {
                onChange(draft);
                setDraft(null);
              }}
            >
              {t("save")}
            </button>
            <button type="button" onClick={() => setDraft(null)}>
              {t("cancel")}
            </button>
          </>
        )}
      </fieldset>
    </details>
  );
});
