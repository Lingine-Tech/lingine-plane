/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { Button } from "@makeplane/propel/components/button";
import { IconButton } from "@makeplane/propel/elements/icon-button";
import { ChatOutline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
import { useMember } from "@/hooks/store/use-member";

const EditFeishuCell = observer(function EditFeishuCell({ userId, onEdit }: { userId: string; onEdit: () => void }) {
  const { t } = useTranslation();
  const {
    workspace: { getWorkspaceMemberDetails },
  } = useMember();
  if (!getWorkspaceMemberDetails(userId)?.is_active) return null;

  return (
    <Button
      size="sm"
      variant="tertiary"
      stretch="auto"
      label={t("common.edit")}
      aria-label={t("workspace_settings.settings.members.feishu.title")}
      onClick={onEdit}
    />
  );
});

const FeishuMessageCell = observer(function FeishuMessageCell({ userId }: { userId: string }) {
  const { t } = useTranslation();
  const {
    workspace: { getWorkspaceMemberDetails },
  } = useMember();
  const member = getWorkspaceMemberDetails(userId);
  if (!member?.is_active || !member.feishu_chat_url) return <span className="text-placeholder">—</span>;
  const label = t("profile.details.message_on_feishu");

  return (
    <IconButton
      size="sm"
      variant="secondary"
      render={
        <a href={member.feishu_chat_url} target="_blank" rel="noopener noreferrer" aria-label={label} title={label}>
          <ChatOutline aria-hidden className="size-4" />
        </a>
      }
    />
  );
});

export function useFeishuMemberColumns<TRow extends { member: { id: string } }>(
  canEdit: boolean,
  onEdit: (row: TRow) => void
) {
  const { t } = useTranslation();
  const messageColumn = {
    key: "Feishu message",
    content: t("profile.details.message_on_feishu"),
    thClassName: "text-left whitespace-nowrap",
    tdRender: (row: TRow) => <FeishuMessageCell userId={row.member.id} />,
  };
  if (!canEdit) return [messageColumn];

  return [
    {
      key: "Feishu ID",
      content: t("profile.details.feishu_id"),
      thClassName: "text-left whitespace-nowrap",
      tdRender: (row: TRow) => <EditFeishuCell userId={row.member.id} onEdit={() => onEdit(row)} />,
    },
    messageColumn,
  ];
}
