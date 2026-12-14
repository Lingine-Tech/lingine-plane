/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TIssueMap } from "@plane/types";

export const MAX_NESTING_LEVEL = 3;

export type IssueHierarchy = ReturnType<typeof getIssueHierarchy>;

export function getIssueHierarchy(issueIds: string[], issuesMap: TIssueMap, isEpic = false) {
  // Only parents in the current results can take the place of a top-level row.
  const ids = new Set(issueIds);
  const children = new Map<string, string[]>();
  const roots: string[] = [];
  for (const id of ids) {
    const parentId = issuesMap[id]?.parent_id;
    if (isEpic || !parentId || !ids.has(parentId) || !issuesMap[parentId]) {
      roots.push(id);
      continue;
    }
    const siblings = children.get(parentId) ?? [];
    siblings.push(id);
    children.set(parentId, siblings);
  }

  // Rows at the depth limit open a preview. Start a new tree for deeper matches
  // so they remain reachable. Cycles have no root and stay flat.
  const nested = new Set<string>();
  let level = roots;
  let depth = 0;
  while (level.length) {
    const next = level.flatMap((id) => children.get(id) ?? []);
    depth = depth === MAX_NESTING_LEVEL ? 0 : depth + 1;
    if (depth > 0) {
      for (const id of next) nested.add(id);
    }
    level = next;
  }

  const getRootIds = (groupIds: string[]) => groupIds.filter((id) => !nested.has(id));

  // Keep bulk selection in row order and limited to matches from the query.
  function getOrderedIds(groupIds: string[]) {
    const ordered: string[] = [];
    function append(id: string) {
      ordered.push(id);
      for (const childId of children.get(id) ?? []) {
        if (nested.has(childId)) append(childId);
      }
    }
    getRootIds(groupIds).forEach(append);
    return ordered;
  }

  return {
    getRootIds,
    getOrderedIds,
    getChildIds(parentId: string, fetchedIds: string[] = []) {
      // Keep the query's sort order and append only additional children from expansion.
      const matches = children.get(parentId)?.filter((id) => nested.has(id)) ?? [];
      if (!fetchedIds.length) return matches;
      const extra = fetchedIds.filter((id) => !ids.has(id) && issuesMap[id]?.parent_id === parentId);
      return [...matches, ...new Set(extra)];
    },
  };
}
