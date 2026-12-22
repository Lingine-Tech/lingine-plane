/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
import { combine } from "@atlaskit/pragmatic-drag-and-drop/combine";
import { autoScrollForElements } from "@atlaskit/pragmatic-drag-and-drop-auto-scroll/element";
import { observer } from "mobx-react";
// plane constants
import type { TSupportedFilterTypeForUpdate } from "@plane/constants";
// types
import type { TGroupedIssues, TIssue, TIssueMap, TPaginationData, TSupportedFilterForUpdate } from "@plane/types";
import { EIssuesStoreType, EIssueLayoutTypes } from "@plane/types";
// ui
import { Spinner } from "@plane/blocks/spinner";
import { renderFormattedPayloadDate, cn } from "@plane/utils";
// constants
import { MONTHS_LIST } from "@plane/constants";
// helpers
// hooks
import { useIssues } from "@/hooks/store/use-issues";
import useSize from "@/hooks/use-window-size";
// store
import type { ICycleIssuesFilter } from "@/store/issue/cycle";
import type { ICalendarStore } from "@/store/issue/issue_calendar_view.store";
import type { IModuleIssuesFilter } from "@/store/issue/module";
import type { IProjectIssuesFilter } from "@/store/issue/project";
import type { IProjectViewIssuesFilter } from "@/store/issue/project-views";
// local imports
import { IssueLayoutHOC } from "../issue-layout-HOC";
import type { TRenderQuickActions } from "../list/list-view-types";
import { TimeGrid } from "./time-grid";
import { daySlots, localSchedule, todayIn } from "../../schedule";
import { useUser } from "@/hooks/store/user";
import { CalendarDayTile } from "./day-tile";
import { useTranslation } from "@plane/i18n";
import { CalendarHeader } from "./header";
import { CalendarIssueBlocks } from "./issue-blocks";
import { CalendarWeekDays } from "./week-days";
import { CalendarWeekHeader } from "./week-header";

type Props = {
  issuesFilterStore: IProjectIssuesFilter | IModuleIssuesFilter | ICycleIssuesFilter | IProjectViewIssuesFilter;
  issues: TIssueMap | undefined;
  groupedIssueIds: TGroupedIssues;
  layout: "month" | "week" | "day" | undefined;
  showWeekends: boolean;
  issueCalendarView: ICalendarStore;
  loadMoreIssues: (dateString: string) => void;
  getPaginationData: (groupId: string | undefined) => TPaginationData | undefined;
  getGroupIssueCount: (groupId: string | undefined) => number | undefined;
  quickAddCallback?: (projectId: string | null | undefined, data: TIssue) => Promise<TIssue | undefined>;
  quickActions: TRenderQuickActions;
  handleDragAndDrop: (
    issueId: string | undefined,
    issueProjectId: string | undefined,
    sourceDate: string | undefined,
    destinationDate: string | undefined
  ) => Promise<void>;
  addIssuesToView?: (issueIds: string[]) => Promise<any>;
  readOnly?: boolean;
  updateFilters?: (
    projectId: string,
    filterType: TSupportedFilterTypeForUpdate,
    filters: TSupportedFilterForUpdate
  ) => Promise<void>;
  canEditProperties: (projectId: string | undefined) => boolean;
  isEpic?: boolean;
};

export const CalendarChart = observer(function CalendarChart(props: Props) {
  const {
    issuesFilterStore,
    issues,
    groupedIssueIds,
    layout,
    showWeekends,
    issueCalendarView,
    loadMoreIssues,
    handleDragAndDrop,
    quickActions,
    quickAddCallback,
    addIssuesToView,
    getPaginationData,
    getGroupIssueCount,
    updateFilters,
    canEditProperties,
    readOnly = false,
    isEpic = false,
  } = props;
  // states
  const { t } = useTranslation();
  const zone = useUser().data?.user_timezone || Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [selectedDate, setSelectedDate] = useState<Date>(() => new Date(todayIn(zone) + "T12:00"));
  //refs
  const scrollableContainerRef = useRef<HTMLDivElement | null>(null);
  // store hooks
  const {
    issues: { viewFlags },
  } = useIssues(EIssuesStoreType.PROJECT);

  const [windowWidth] = useSize();

  const { enableIssueCreation, enableQuickAdd } = viewFlags || {};

  const calendarPayload = issueCalendarView.calendarPayload;

  const allWeeksOfActiveMonth = issueCalendarView.allWeeksOfActiveMonth;

  const formattedDatePayload = renderFormattedPayloadDate(selectedDate) ?? undefined;

  // Enable Auto Scroll for calendar
  useEffect(() => {
    const element = scrollableContainerRef.current;

    if (!element) return;

    return combine(
      autoScrollForElements({
        element,
      })
    );
  }, []);

  if (!calendarPayload || !formattedDatePayload)
    return (
      <div className="grid h-full w-full place-items-center">
        <Spinner />
      </div>
    );

  // A long or shifted interval can originate in a group outside the visible days.
  // Pagination always uses the original server grouping.
  const pendingGroup = Object.keys(groupedIssueIds).find(
    (key) => getPaginationData(key)?.nextPageResults ?? groupedIssueIds[key].length < (getGroupIssueCount(key) ?? 0)
  );
  const schedules = new Map<string, ReturnType<typeof localSchedule>>();
  for (const id of new Set(Object.values(groupedIssueIds).flat())) {
    const issue = issues?.[id];
    if (issue) schedules.set(id, localSchedule(issue, zone));
  }
  const dates =
    layout === "month"
      ? Object.values(allWeeksOfActiveMonth ?? {}).flatMap((week) => Object.keys(week))
      : layout === "day"
        ? [renderFormattedPayloadDate(issueCalendarView.calendarFilters.activeWeekDate)!]
        : Object.keys(issueCalendarView.allDaysOfActiveWeek ?? {}).filter(
            (date) => showWeekends || ![0, 6].includes(new Date(date + "T12:00").getDay())
          );
  const days: Record<string, ReturnType<typeof daySlots>> = {};
  const grouped: TGroupedIssues = {};
  for (const date of dates) {
    const day = daySlots(schedules, date);
    days[date] = day;
    grouped[date] = [...day.allDay, ...day.slots.map((slot) => slot.id)];
  }
  const issueIdList = grouped[formattedDatePayload] ?? [];

  return (
    <>
      <div className="flex h-full w-full flex-col overflow-hidden">
        <CalendarHeader
          setSelectedDate={setSelectedDate}
          issuesFilterStore={issuesFilterStore}
          updateFilters={updateFilters}
        />

        {pendingGroup && (
          <button
            type="button"
            className="self-center rounded-md px-3 py-1 text-body-xs-medium text-accent-primary hover:bg-layer-2"
            onClick={() => loadMoreIssues(pendingGroup)}
          >
            {t("common.load_more")}
          </button>
        )}
        <IssueLayoutHOC layout={EIssueLayoutTypes.CALENDAR}>
          <div
            className={cn("flex w-full flex-col overflow-y-auto md:h-full", {
              "vertical-scrollbar scrollbar-lg": windowWidth > 768,
            })}
            ref={scrollableContainerRef}
          >
            {layout === "month" && <CalendarWeekHeader isLoading={!issues} showWeekends={showWeekends} />}
            <div className={layout === "month" ? "h-full w-full" : "w-full"}>
              {layout === "month" && (
                <div className="grid h-full w-full grid-cols-1 divide-y-[0.5px] divide-subtle-1">
                  {allWeeksOfActiveMonth &&
                    Object.entries(allWeeksOfActiveMonth).map(([weekKey, week]) => (
                      <CalendarWeekDays
                        selectedDate={selectedDate}
                        setSelectedDate={setSelectedDate}
                        handleDragAndDrop={handleDragAndDrop}
                        issuesFilterStore={issuesFilterStore}
                        key={weekKey}
                        week={week}
                        issues={issues}
                        groupedIssueIds={grouped}
                        enableQuickIssueCreate={enableQuickAdd}
                        disableIssueCreation={!enableIssueCreation}
                        quickActions={quickActions}
                        quickAddCallback={quickAddCallback}
                        addIssuesToView={addIssuesToView}
                        readOnly={readOnly}
                        canEditProperties={canEditProperties}
                        isEpic={isEpic}
                      />
                    ))}
                </div>
              )}
              {layout !== "month" && issues && dates.length > 0 && (
                <TimeGrid
                  dates={dates}
                  days={days}
                  issues={issues}
                  isEpic={isEpic}
                  renderAllDay={(date, ids) => {
                    const day = issueCalendarView.allDaysOfActiveWeek?.[date];
                    return (
                      day && (
                        <CalendarDayTile
                          date={day}
                          selectedDate={selectedDate}
                          setSelectedDate={setSelectedDate}
                          handleDragAndDrop={handleDragAndDrop}
                          issuesFilterStore={issuesFilterStore}
                          issues={issues}
                          groupedIssueIds={{ [date]: ids }}
                          quickActions={quickActions}
                          enableQuickIssueCreate={enableQuickAdd}
                          disableIssueCreation={!enableIssueCreation}
                          quickAddCallback={quickAddCallback}
                          addIssuesToView={addIssuesToView}
                          readOnly={readOnly}
                          canEditProperties={canEditProperties}
                          isEpic={isEpic}
                        />
                      )
                    );
                  }}
                />
              )}
            </div>
          </div>
        </IssueLayoutHOC>
        {/* mobile view */}
        {layout === "month" && (
          <div className="md:hidden">
            <p className="p-4 text-h5-semibold">
              {`${selectedDate.getDate()} ${
                MONTHS_LIST[selectedDate.getMonth() + 1].title
              }, ${selectedDate.getFullYear()}`}
            </p>
            <CalendarIssueBlocks
              date={selectedDate}
              issueIdList={issueIdList}
              quickActions={quickActions}
              enableQuickIssueCreate={enableQuickAdd}
              disableIssueCreation={!enableIssueCreation}
              quickAddCallback={quickAddCallback}
              addIssuesToView={addIssuesToView}
              readOnly={readOnly}
              canEditProperties={canEditProperties}
              isDragDisabled
              isMobileView
              isEpic={isEpic}
            />
          </div>
        )}
      </div>
    </>
  );
});
