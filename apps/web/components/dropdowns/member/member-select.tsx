/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo } from "react";
import { observer } from "mobx-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Avatar } from "@makeplane/propel/components/avatar";
import { Icon } from "@makeplane/propel/components/icon";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import { ChatOutline, UserCircleOutline } from "@makeplane/propel/icons";
// plane imports
import { MemberSelect as MemberSelectBlock } from "@plane/blocks/property-select";
import type { MemberOption, MemberSelectVariant } from "@plane/blocks/property-select";
import type { SelectPaginationParams, SelectTooltip, SelectTooltipOverride } from "@plane/blocks/select";
import { useTranslation } from "@plane/i18n";
import type { TPaginatedResponse } from "@plane/types";
import { getFileURL } from "@plane/utils";
// hooks
import { useMember } from "@/hooks/store/use-member";
import { useUser } from "@/hooks/store/user";

type MemberSelectWebCommonProps = {
  /** value-agnostic e2e selector — forwarded to the block's trigger as data-testid */
  testId?: string;
  /** Project whose members are offered. Omit it for the workspace roster. */
  projectId?: string;
  /**
   * A bounded, explicit set of member ids to offer instead of the project / workspace roster,
   * client-filtered by the search box.
   */
  memberIds?: string[];
  /** Ids to hide from the options even though they're in scope (e.g. members picked in sibling rows). */
  excludeIds?: string[];
  variant: MemberSelectVariant;
  /** Override the variant's default text-label visibility (avatars stay regardless). */
  showLabel?: boolean;
  /** Add a separate profile menu for selected members in work item display fields. */
  showProfileLinks?: boolean;
  /** Trigger text when more than one member is selected (e.g. "3 assignees"). Multi-select only. */
  multipleLabel?: (count: number) => string;
  /** Pins a "clear" row to the top of the list. Single-select only. */
  clearable?: boolean;
  /** Label shown for the "clear" row. Defaults to the placeholder or "No assignee". Single-select only. */
  clearLabel?: string;
  disabled?: boolean;
  placeholder?: string;
  onClose?: () => void;
  className?: string;
  tooltip?: SelectTooltip;
  /** Tab order of the trigger, for forms that sequence focus explicitly (`ETabIndices`). */
  tabIndex?: number;
};

export type MemberSelectWebProps = MemberSelectWebCommonProps &
  (
    | { multiple: true; value: string[]; onChange: (ids: string[]) => void }
    | { multiple?: false; value: string | null | undefined; onChange: (id: string) => void }
  );

/**
 * Web binding for the presentational `MemberSelect` block. Offers the project roster (guests
 * excluded) when `projectId` is set, the workspace roster otherwise, or an explicit `memberIds` set —
 * fetched on first open when the project roster is not loaded yet — and resolves the selected id(s)
 * into `MemberOption`s for the trigger.
 *
 * CE change: EE sources a paginated members "lite" resource with server-side scopes (`scope`,
 * `teamspaceId`, `scopedProjectIds`, `getPage`); CE reads the member store and serves one page,
 * filtering the search client-side. Suspended workspace members are listed as disabled rows with a
 * "Suspended" badge, as the legacy CE dropdown did (a selected one stays enabled so it can still be
 * removed, and the trigger keeps showing it).
 */
export const MemberSelect = observer(function MemberSelect(props: MemberSelectWebProps) {
  const {
    projectId,
    memberIds,
    excludeIds,
    variant,
    showLabel,
    showProfileLinks,
    multipleLabel,
    clearable,
    clearLabel,
    disabled,
    placeholder,
    onClose,
    className,
    tooltip,
    testId,
    tabIndex,
  } = props;
  // router params
  const { workspaceSlug } = useParams();
  const slug = workspaceSlug?.toString();
  // store hooks
  const {
    getUserDetails,
    project: { getProjectMemberIds, fetchProjectMembers },
    workspace: { workspaceMemberIds, getWorkspaceMemberDetails, isUserSuspended },
  } = useMember();
  const { data: currentUser } = useUser();
  // translation
  const { t } = useTranslation();
  const resolvedTooltip = useMemo<SelectTooltipOverride | undefined>(() => {
    if (!tooltip) return undefined;
    const override = typeof tooltip === "object" ? tooltip : undefined;
    return {
      heading: override?.heading ?? t("common.members"),
      emptyContent: override?.emptyContent ?? t("common.none"),
    };
  }, [tooltip, t]);
  const excludeSet = useMemo(() => (excludeIds?.length ? new Set(excludeIds) : undefined), [excludeIds]);
  const youLabel = t("you");

  // Resolves an id to a MemberOption — the current user carries a "(You)" suffix everywhere it is
  // shown: trigger label, option rows and read-only display. `name` keeps the plain name for the avatar.
  const toOption = useCallback(
    (id: string): MemberOption => {
      const member = getUserDetails(id);
      const name = member?.display_name ?? "";
      return {
        id,
        display_name: id === currentUser?.id ? `${name} (${youLabel})` : name,
        name,
        avatar_url: getFileURL(member?.avatar_url ?? ""),
        suspended: !!slug && isUserSuspended(id, slug),
      };
    },
    [getUserDetails, currentUser?.id, youLabel, slug, isUserSuspended]
  );

  const getValues = useCallback(
    async ({ search }: SelectPaginationParams): Promise<TPaginatedResponse<MemberOption[]>> => {
      let rosterIds = memberIds ?? (projectId ? getProjectMemberIds(projectId, false) : workspaceMemberIds);
      if (!rosterIds && !memberIds && projectId && slug) {
        await fetchProjectMembers(slug, projectId);
        rosterIds = getProjectMemberIds(projectId, false);
      }
      const query = search?.trim().toLowerCase();
      const results: MemberOption[] = [];
      for (const id of rosterIds ?? []) {
        const member = getUserDetails(id);
        if (!member) continue;
        const searchText = `${member.display_name} ${member.first_name} ${member.last_name}`.toLowerCase();
        if (query && !searchText.includes(query)) continue;
        // Legacy CE ordering: the current user leads the roster (the block then pins the selected ones).
        if (id === currentUser?.id) results.unshift(toOption(id));
        else results.push(toOption(id));
      }
      return { results, next_page_results: false };
    },
    [
      memberIds,
      projectId,
      slug,
      workspaceMemberIds,
      getProjectMemberIds,
      fetchProjectMembers,
      getUserDetails,
      toOption,
      currentUser?.id,
    ]
  );

  const filterOption = useCallback((option: MemberOption) => !excludeSet?.has(option.id), [excludeSet]);

  if (props.multiple) {
    // Resolve in the observer render so MobX re-renders once the members load.
    const selected = props.value.map(toOption);
    const select = (
      <MemberSelectBlock
        multiple
        testId={testId}
        getValues={getValues}
        value={selected}
        onChange={props.onChange}
        variant={variant}
        showLabel={showLabel}
        multipleLabel={multipleLabel}
        disabled={disabled}
        placeholder={placeholder}
        onClose={onClose}
        className={className}
        tooltip={resolvedTooltip}
        filterOption={excludeSet ? filterOption : undefined}
        tabIndex={tabIndex}
      />
    );
    if (!showProfileLinks || !slug) return select;
    const profiles = selected.flatMap((member) => {
      if (member.suspended || !member.name) return [];
      const membership = getWorkspaceMemberDetails(member.id);
      if (!membership) return [];
      return [{ ...member, feishuChatUrl: membership.is_active ? membership.feishu_chat_url : undefined }];
    });
    if (!profiles.length) return select;

    const feishuMembers = profiles.filter((member) => member.feishuChatUrl);
    const singleFeishuUrl = selected.length === 1 ? feishuMembers[0]?.feishuChatUrl : undefined;
    const feishuLabel = t("profile.details.message_on_feishu");

    return (
      <div className="flex min-w-0 items-center gap-1">
        {select}
        <Menu>
          <MenuTrigger
            render={
              <IconButton
                variant="ghost"
                size="sm"
                aria-label={t("profile.label")}
                showTooltip
                icon={<Icon icon={UserCircleOutline} />}
              />
            }
          />
          <MenuContent side="bottom" align="end">
            {profiles.map((member) => (
              <MenuItem
                key={member.id}
                label={member.display_name}
                icon={<Avatar size="xs" src={member.avatar_url ?? ""} alt={member.name} />}
                render={<Link href={`/${slug}/profile/${member.id}`}>{member.display_name}</Link>}
              />
            ))}
          </MenuContent>
        </Menu>
        {singleFeishuUrl ? (
          <IconButton
            variant="ghost"
            size="sm"
            aria-label={feishuLabel}
            icon={<Icon icon={ChatOutline} />}
            nativeButton={false}
            render={<a href={singleFeishuUrl} target="_blank" rel="noopener noreferrer" aria-label={feishuLabel} />}
          />
        ) : (
          feishuMembers.length > 0 && (
            <Menu>
              <MenuTrigger
                render={
                  <IconButton variant="ghost" size="sm" aria-label={feishuLabel} icon={<Icon icon={ChatOutline} />} />
                }
              />
              <MenuContent side="bottom" align="end">
                {feishuMembers.map((member) => (
                  <MenuItem
                    key={member.id}
                    label={member.display_name}
                    icon={<Avatar size="xs" src={member.avatar_url ?? ""} alt={member.name} />}
                    render={
                      <a
                        href={member.feishuChatUrl ?? undefined}
                        target="_blank"
                        rel="noopener noreferrer"
                        aria-label={member.display_name}
                      />
                    }
                  />
                ))}
              </MenuContent>
            </Menu>
          )
        )}
      </div>
    );
  }
  return (
    <MemberSelectBlock
      multiple={false}
      testId={testId}
      getValues={getValues}
      value={props.value ? toOption(props.value) : null}
      onChange={props.onChange}
      variant={variant}
      showLabel={showLabel}
      clearable={clearable}
      clearLabel={clearLabel}
      disabled={disabled}
      placeholder={placeholder}
      onClose={onClose}
      className={className}
      tooltip={resolvedTooltip}
      filterOption={excludeSet ? filterOption : undefined}
      tabIndex={tabIndex}
    />
  );
});
