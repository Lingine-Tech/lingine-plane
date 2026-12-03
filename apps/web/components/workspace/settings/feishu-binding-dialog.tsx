/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import type { FormEvent } from "react";
import useSWR, { useSWRConfig } from "swr";
import { Button } from "@makeplane/propel/components/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogActions,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { InputField } from "@makeplane/propel/components/input-field";
import { USER_PROFILE_PROJECT_SEGREGATION } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { useMember } from "@/hooks/store/use-member";
import { WorkspaceService } from "@/services/workspace.service";

const workspaceService = new WorkspaceService();
const bindingErrorLabels = {
  not_configured: "integrations.not_configured",
  invalid_contact: "workspace_settings.settings.members.feishu.invalid_contact",
  not_found: "workspace_settings.settings.members.feishu.not_found",
  ambiguous_contact: "workspace_settings.settings.members.feishu.not_found",
  already_bound: "workspace_settings.settings.members.feishu.already_bound",
} as const;

type Props = { workspaceSlug: string; userId: string; memberName: string; onClose: () => void };

export function FeishuBindingDialog({ workspaceSlug, userId, memberName, onClose }: Props) {
  const { t } = useTranslation();
  const {
    workspace: { setMemberFeishuChatUrl },
  } = useMember();
  const { mutate: mutateCache } = useSWRConfig();
  const { data, error, mutate } = useSWR(["member-feishu-binding", workspaceSlug, userId], () =>
    workspaceService.getMemberFeishuBinding(workspaceSlug, userId)
  );
  const [contact, setContact] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [updated, setUpdated] = useState(false);
  const [bindingError, setBindingError] = useState<string>();

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!data?.enabled || !contact.trim() || isSubmitting) return;
    setIsSubmitting(true);
    setUpdated(false);
    setBindingError(undefined);
    try {
      const binding = await workspaceService.bindMemberFeishu(workspaceSlug, userId, contact.trim());
      if (binding.chat_url) setMemberFeishuChatUrl(workspaceSlug, userId, binding.chat_url);
      await mutate(binding, { revalidate: false });
      void mutateCache(USER_PROFILE_PROJECT_SEGREGATION(workspaceSlug, userId));
      setContact("");
      setUpdated(true);
    } catch (err) {
      const code = (err as { code?: string } | undefined)?.code;
      const errorLabel = code && bindingErrorLabels[code as keyof typeof bindingErrorLabels];
      setBindingError(t(errorLabel || "something_went_wrong_please_try_again"));
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !isSubmitting && onClose()}>
      <DialogContent size="md">
        <form onSubmit={submit}>
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>{t("workspace_settings.settings.members.feishu.title")}</DialogTitle>
                <DialogDescription>{t("workspace_settings.settings.members.feishu.description")}</DialogDescription>
              </DialogHeading>
            </DialogHeader>
            <div className="space-y-1 text-body-sm-regular">
              <p className="font-medium break-words">{memberName}</p>
              <p className="break-all text-secondary">
                {t("profile.details.feishu_id")}: {data?.open_id ?? t("common.none")}
              </p>
            </div>
            {data?.enabled ? (
              <InputField
                id="feishu-contact"
                label={t("workspace_settings.settings.members.feishu.contact")}
                orientation="vertical"
                size="md"
                autoComplete="off"
                maxLength={254}
                required
                disabled={isSubmitting}
                value={contact}
                onChange={(event) => {
                  setContact(event.target.value);
                  setBindingError(undefined);
                  setUpdated(false);
                }}
              />
            ) : (
              <p className="text-body-sm-regular text-secondary">
                {error
                  ? t("something_went_wrong_please_try_again")
                  : data
                    ? t("integrations.not_configured")
                    : t("integrations.loading")}
              </p>
            )}
            {bindingError && (
              <p role="alert" className="text-body-sm-regular text-danger-primary">
                {bindingError}
              </p>
            )}
            {updated && (
              <p role="status" className="text-body-sm-regular text-secondary">
                {t("success")}
              </p>
            )}
          </DialogMain>
          <DialogActions>
            <Button
              variant="secondary"
              size="md"
              stretch="auto"
              label={t("close")}
              onClick={onClose}
              disabled={isSubmitting}
            />
            {data?.enabled && (
              <Button
                type="submit"
                variant="primary"
                size="md"
                stretch="auto"
                label={t("workspace_settings.settings.members.feishu.submit")}
                disabled={!contact.trim()}
                loading={isSubmitting}
              />
            )}
          </DialogActions>
        </form>
      </DialogContent>
    </Dialog>
  );
}
