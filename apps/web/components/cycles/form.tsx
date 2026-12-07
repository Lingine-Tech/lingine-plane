/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { format } from "date-fns";
import { observer } from "mobx-react";
import useSWR from "swr";
import { PROJECT_DETAILS } from "@plane/constants";
import { Controller, useForm } from "react-hook-form";
// plane imports
import {
  DialogActions,
  DialogBody,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { InputField } from "@makeplane/propel/components/input-field";
import { TextAreaField } from "@makeplane/propel/components/text-area-field";
import { SelectField } from "@makeplane/propel/components/select-field";
import { SwitchField } from "@makeplane/propel/components/switch-field";
// types
import { useTranslation } from "@plane/i18n";
import { DateRangeSelect } from "@plane/blocks/property-select";
import { Button } from "@makeplane/propel/components/button";
import { CalendarOutline } from "@makeplane/propel/icons";
import type { ICycle, TCycleCreatePayload, TCycleSchedule } from "@plane/types";
import { getDate, getDayInTimezone, renderFormattedPayloadDate } from "@plane/utils";
// components
import { ProjectSelect } from "@/components/dropdowns/project/project-select";
// hooks
import { useProject } from "@/hooks/store/use-project";
import { cycleFormError, validateCycleSchedule } from "./form-validation";
import { useUserProfile } from "@/hooks/store/user";
import { useUser } from "@/hooks/store/user/user-user";

type Props = {
  handleFormSubmit: (values: TCycleCreatePayload) => Promise<void>;
  handleClose: () => void;
  projectId: string;
  workspaceSlug: string;
  data?: ICycle | null;
};

const scheduleForm = "project_settings.cycles.auto_schedule.form";

export const CycleForm = observer(function CycleForm({
  handleFormSubmit,
  handleClose,
  projectId,
  workspaceSlug,
  data,
}: Props) {
  const { t } = useTranslation();
  const { getProjectById, joinedProjectIds, fetchProjectDetails } = useProject();
  const { projectsWithCreatePermissions } = useUser();
  const { data: userProfile } = useUserProfile();
  const [schedule, setSchedule] = useState<TCycleSchedule | null>(null);
  const {
    formState: { errors, isSubmitting },
    handleSubmit,
    control,
    setError,
    clearErrors,
    watch,
  } = useForm<Omit<TCycleCreatePayload, "schedule">>({
    defaultValues: {
      project_id: data?.project_id || projectId,
      name: data?.name ?? "",
      description: data?.description ?? "",
      start_date: renderFormattedPayloadDate(data?.start_date) ?? null,
      end_date: renderFormattedPayloadDate(data?.end_date) ?? null,
    },
  });
  const selectedProjectId = watch("project_id") || joinedProjectIds.find((id) => projectsWithCreatePermissions?.[id]);
  const timezone = getProjectById(selectedProjectId)?.timezone;
  // The workspace project list omits timezones until a project's details have been fetched.
  const { error: projectLoadError } = useSWR(
    selectedProjectId && !timezone ? PROJECT_DETAILS(workspaceSlug, selectedProjectId) : null,
    () => fetchProjectDetails(workspaceSlug, selectedProjectId!)
  );
  const projectToday = getDayInTimezone(new Date(), timezone);

  const onSubmit = handleSubmit(async (values) => {
    if (!selectedProjectId || (schedule && !timezone)) return;
    const payload = { ...values, project_id: selectedProjectId, ...(schedule && { schedule }) };
    const validationError = validateCycleSchedule(
      payload,
      format(getDayInTimezone(new Date(), timezone), "yyyy-MM-dd")
    );
    if (validationError) {
      setError("root", { message: t(validationError) });
      return;
    }
    try {
      await handleFormSubmit(payload);
    } catch (error) {
      setError("root", { message: cycleFormError(error) || t("something_went_wrong_please_try_again") });
    }
  });

  return (
    <form className="flex min-h-0 flex-1 flex-col" noValidate onSubmit={onSubmit}>
      <DialogMain>
        <DialogHeader>
          <div className="flex items-center gap-x-3">
            {!data && (
              <Controller
                control={control}
                name="project_id"
                render={({ field: { onChange } }) => (
                  <ProjectSelect
                    value={selectedProjectId ?? null}
                    onChange={(val) => {
                      if (val) onChange(val);
                    }}
                    multiple={false}
                    variant="pill-sm"
                    filterOption={(id) => !!projectsWithCreatePermissions?.[id]}
                  />
                )}
              />
            )}
            <DialogHeading>
              <DialogTitle>{data ? t("project_cycles.update_cycle") : t("project_cycles.create_cycle")}</DialogTitle>
            </DialogHeading>
          </div>
        </DialogHeader>
        <DialogBody tabIndex={0}>
          <div className="space-y-3">
            <div className="space-y-1">
              <Controller
                name="name"
                control={control}
                rules={{
                  required: t("title_is_required"),
                  maxLength: {
                    value: 255,
                    message: t("title_should_be_less_than_255_characters"),
                  },
                }}
                render={({ field: { value, onChange } }) => (
                  <InputField
                    size="xl"
                    orientation="vertical"
                    error={errors?.name?.message}
                    name="name"
                    type="text"
                    placeholder={t("title")}
                    value={value}
                    onChange={onChange}
                    aria-label={t("title")}
                  />
                )}
              />
            </div>
            <div>
              <Controller
                name="description"
                control={control}
                render={({ field: { value, onChange } }) => (
                  <TextAreaField
                    size="xl"
                    autoResize
                    maxRows={8}
                    error={errors?.description?.message}
                    name="description"
                    placeholder={t("description")}
                    aria-label={t("description")}
                    value={value}
                    onChange={onChange}
                  />
                )}
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Controller
                control={control}
                name="start_date"
                render={({ field: { value: startDateValue, onChange: onChangeStartDate } }) => (
                  <Controller
                    control={control}
                    name="end_date"
                    render={({ field: { value: endDateValue, onChange: onChangeEndDate } }) => (
                      <DateRangeSelect
                        variant="pill-sm"
                        className="max-w-none"
                        disabled={!timezone}
                        minDate={projectToday}
                        defaultMonth={projectToday}
                        clearable
                        clearLabel={t("common.clear")}
                        value={{
                          from: getDate(startDateValue) ?? null,
                          to: getDate(endDateValue) ?? null,
                        }}
                        onChange={(val) => {
                          onChangeStartDate(val.from ? renderFormattedPayloadDate(val.from) : null);
                          onChangeEndDate(val.to ? renderFormattedPayloadDate(val.to) : null);
                        }}
                        icon={<CalendarOutline />}
                        placeholder={`${t("start_date")} - ${t("end_date")}`}
                        weekStartsOn={userProfile?.start_of_the_week}
                      />
                    )}
                  />
                )}
              />
            </div>
            {!data && (
              <div className="space-y-3 border-t border-subtle pt-3">
                <SwitchField
                  label={t("project_settings.cycles.auto_schedule.heading")}
                  size="md"
                  switchSize="sm"
                  checked={!!schedule}
                  onCheckedChange={(checked) => {
                    clearErrors("root");
                    setSchedule(checked ? { cooldown_days: 0, future_cycles: 1, auto_rollover: false } : null);
                  }}
                />
                {schedule && (
                  <>
                    <div className="grid gap-3 sm:grid-cols-2">
                      <InputField
                        size="lg"
                        orientation="vertical"
                        label={t(`${scheduleForm}.cooldown_period.label`)}
                        endIcon={t(`${scheduleForm}.cooldown_period.unit`)}
                        type="number"
                        min={0}
                        step={1}
                        required
                        value={Number.isNaN(schedule.cooldown_days) ? "" : schedule.cooldown_days}
                        onChange={(event) => setSchedule({ ...schedule, cooldown_days: event.target.valueAsNumber })}
                      />
                      <SelectField<1 | 2 | 3 | "forever">
                        label={t(`${scheduleForm}.number_of_cycles.label`)}
                        size="lg"
                        variant="secondary"
                        width="fit"
                        options={[
                          { value: 1 },
                          { value: 2 },
                          { value: 3 },
                          { value: "forever", label: t("project_cycles.schedule.forever") },
                        ]}
                        value={schedule.future_cycles ?? "forever"}
                        onValueChange={(value) => {
                          if (value !== null)
                            setSchedule({ ...schedule, future_cycles: value === "forever" ? null : value });
                        }}
                      />
                    </div>
                    <SwitchField
                      size="md"
                      switchSize="sm"
                      label={t(`${scheduleForm}.auto_rollover.label`)}
                      description={t(`${scheduleForm}.auto_rollover.tooltip`)}
                      checked={schedule.auto_rollover}
                      onCheckedChange={(checked) => setSchedule({ ...schedule, auto_rollover: checked })}
                    />
                  </>
                )}
              </div>
            )}
            {(errors.root?.message || projectLoadError) && (
              <p role="alert" className="text-body-sm-regular whitespace-pre-line text-danger-primary">
                {errors.root?.message || t("something_went_wrong_please_try_again")}
              </p>
            )}
          </div>
        </DialogBody>
      </DialogMain>
      <DialogActions>
        <Button variant="secondary" size="md" stretch="auto" onClick={handleClose} label={t("common.cancel")} />
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          type="submit"
          loading={isSubmitting}
          disabled={!selectedProjectId || (!!schedule && !timezone) || isSubmitting}
          label={
            data
              ? isSubmitting
                ? t("common.updating")
                : t("project_cycles.update_cycle")
              : isSubmitting
                ? t("common.creating")
                : t("project_cycles.create_cycle")
          }
        />
      </DialogActions>
    </form>
  );
});
