/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import useSWR from "swr";
import type { TIssue, TIssueServiceType } from "@plane/types";
import { useIssueDetail } from "./store/use-issue-detail";

export function useExpandedSubIssues(
  workspaceSlug: string | undefined,
  issue: TIssue | undefined,
  expanded: boolean,
  loadedChildCount: number,
  serviceType: TIssueServiceType
) {
  const { subIssues } = useIssueDetail(serviceType);
  const projectId = issue?.project_id;
  const issueId = issue?.id;
  const childCount = issue?.sub_issues_count ?? 0;
  const key =
    expanded &&
    workspaceSlug &&
    projectId &&
    issueId &&
    childCount > loadedChildCount &&
    !subIssues.subIssuesByIssueId(issueId)
      ? (["expanded-sub-issues", serviceType, workspaceSlug, projectId, issueId] as const)
      : null;

  useSWR(key, ([, , slug, parentProjectId, parentId]) => subIssues.fetchSubIssues(slug, parentProjectId, parentId), {
    revalidateOnFocus: false,
  });

  return childCount > 0 || loadedChildCount > 0;
}
