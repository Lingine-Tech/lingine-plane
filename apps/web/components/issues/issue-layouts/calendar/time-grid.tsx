/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useParams } from "next/navigation";
import { useTranslation } from "@plane/i18n";
import type { TIssueMap } from "@plane/types";
import useIssuePeekOverviewRedirection from "@/hooks/use-issue-peek-overview-redirection";
import { usePlatformOS } from "@/hooks/use-platform-os";
import type { Slot } from "../../schedule";
import type { ReactNode } from "react";

type Props = {
  dates: string[];
  days: Record<string, { allDay: string[]; slots: Slot[] }>;
  issues: TIssueMap;
  isEpic: boolean;
  renderAllDay: (date: string, ids: string[]) => ReactNode;
};
const hours = Array.from({ length: 24 }, (_, i) => i);
const clock = (minutes: number) =>
  [Math.floor(minutes / 60), minutes % 60].map((n) => String(n).padStart(2, "0")).join(":");

export const TimeGrid = observer(function TimeGrid({ dates, days, issues, isEpic, renderAllDay }: Props) {
  const { t } = useTranslation();
  const { workspaceSlug } = useParams();
  const { handleRedirection } = useIssuePeekOverviewRedirection(isEpic);
  const { isMobile } = usePlatformOS();
  return (
    <div
      className="grid w-full divide-x divide-subtle"
      style={{ gridTemplateColumns: `4rem repeat(${dates.length}, minmax(8rem,1fr))` }}
    >
      <div className="sticky top-0 z-10 flex items-center justify-center border-b border-subtle bg-surface-1 text-caption-sm-regular text-secondary">
        {t("work_item_schedule.all_day")}
      </div>
      {dates.map((date) => (
        <div key={date} className="sticky top-0 z-10 max-h-48 overflow-auto border-b border-subtle bg-surface-1">
          <div className="py-2 text-center text-body-xs-medium">
            {new Date(date + "T12:00").toLocaleDateString(undefined, {
              weekday: "short",
              month: "numeric",
              day: "numeric",
            })}
          </div>
          {renderAllDay(date, days[date].allDay)}
        </div>
      ))}
      <div className="text-right text-caption-sm-regular text-tertiary tabular-nums">
        {hours.map((h) => (
          <div key={h} className="h-[60px] pr-2">
            {clock(h * 60)}
          </div>
        ))}
      </div>
      {dates.map((date) => (
        <div key={date} className="relative h-[1440px]">
          {hours.map((h) => (
            <div key={h} className="h-[60px] border-t border-subtle">
              <div className="h-[30px] border-b border-dashed border-subtle opacity-50" />
            </div>
          ))}
          {days[date].slots.map(({ id, start, end, column, columns }) => {
            const issue = issues[id];
            const label = !issue.start_date
              ? "→ " + clock(end)
              : !issue.target_date
                ? clock(start) + " →"
                : `${clock(start)} – ${clock(end)}`;
            return (
              <button
                type="button"
                key={id}
                title={`${label} · ${issue.name}`}
                onClick={() => handleRedirection(workspaceSlug?.toString(), issue, isMobile)}
                className="absolute flex flex-wrap content-start gap-x-1 overflow-hidden rounded-md border-l-2 border-accent-strong bg-accent-primary/10 px-1 py-0.5 text-left text-caption-sm-medium hover:bg-accent-primary/20"
                style={{
                  top: Math.min(start, 1418),
                  height: Math.max(22, end - start),
                  left: `${(100 * column) / columns}%`,
                  width: `calc(${100 / columns}% - 2px)`,
                }}
              >
                <span className="text-accent-primary tabular-nums">{label}</span>
                <span className="truncate">{issue.name}</span>
              </button>
            );
          })}
        </div>
      ))}
    </div>
  );
});
