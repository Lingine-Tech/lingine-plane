/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { mutate } from "swr";
import { Dialog, DialogContent } from "@makeplane/propel/components/dialog";
import { setToast } from "@plane/blocks/toast";
import { useTranslation } from "@plane/i18n";
import type { ICycle, TCycleCreatePayload, TCycleTabOptions } from "@plane/types";
import { renderFormattedPayloadDate } from "@plane/utils";
import { useCycle } from "@/hooks/store/use-cycle";
import useLocalStorage from "@/hooks/use-local-storage";
import { CycleService } from "@/services/cycle.service";
import { CycleForm } from "./form";

type CycleModalProps = {
  isOpen: boolean;
  handleClose: () => void;
  data?: ICycle | null;
  workspaceSlug: string;
  projectId: string;
};

const cycleService = new CycleService();

export function CycleCreateUpdateModal({ isOpen, handleClose, data, workspaceSlug, projectId }: CycleModalProps) {
  const { t } = useTranslation();
  const { createCycle, updateCycleDetails, fetchAllCycles } = useCycle();
  const { setValue: setCycleTab } = useLocalStorage<TCycleTabOptions>("cycle_tab", "active");

  const handleFormSubmit = async (payload: TCycleCreatePayload) => {
    const { project_id: selectedProjectId, start_date, end_date } = payload;
    const datesChanged =
      start_date !== renderFormattedPayloadDate(data?.start_date) ||
      end_date !== renderFormattedPayloadDate(data?.end_date);
    // Scheduled creation checks every round atomically on the server.
    if (!payload.schedule && start_date && end_date && datesChanged) {
      const check = await cycleService.cycleDateCheck(workspaceSlug, selectedProjectId, {
        start_date,
        end_date,
        ...(data && { cycle_id: data.id }),
      });
      if (!check.status) throw new Error(t("project_cycles.action.update.error.already_exists"));
    }

    if (data) {
      await updateCycleDetails(workspaceSlug, selectedProjectId, data.id, payload);
      setToast({
        type: "success",
        title: t("project_cycles.action.update.success.title"),
        message: t("project_cycles.action.update.success.description"),
      });
    } else {
      const created = await createCycle(workspaceSlug, selectedProjectId, payload);
      if (created.status?.toLowerCase() === "current") void mutate(`PROJECT_ACTIVE_CYCLE_${selectedProjectId}`);
      if (payload.schedule) void fetchAllCycles(workspaceSlug, selectedProjectId);
      setCycleTab("all");
      setToast({
        type: "success",
        title: t("project_cycles.action.update.success.title"),
        message: t("project_cycles.created"),
      });
    }
    handleClose();
  };

  return (
    <Dialog
      open={isOpen}
      disablePointerDismissal
      onOpenChange={(open) => {
        if (!open) handleClose();
      }}
    >
      <DialogContent size="md">
        <CycleForm
          handleFormSubmit={handleFormSubmit}
          handleClose={handleClose}
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          data={data}
        />
      </DialogContent>
    </Dialog>
  );
}
