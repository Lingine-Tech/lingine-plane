/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import { getIssueHierarchy } from "./issue-hierarchy.ts";

const issues = {
  parent: { parent_id: null },
  child: { parent_id: "parent" },
  sibling: { parent_id: "parent" },
  grandchild: { parent_id: "child" },
  other: { parent_id: null },
};

test("a child sorted before its parent only appears in the expanded row", () => {
  const ids = ["child", "other", "parent"];
  const hierarchy = getIssueHierarchy(ids, issues);
  assert.deepEqual(hierarchy.getRootIds(ids), ["other", "parent"]);
  assert.deepEqual(hierarchy.getChildIds("parent"), ["child"]);
  assert.deepEqual(hierarchy.getChildIds("parent", ["sibling", "child", "child", "sibling"]), ["child", "sibling"]);
  assert.deepEqual(hierarchy.getOrderedIds(ids), ["other", "parent", "child"]);
  assert.deepEqual(ids, ["child", "other", "parent"]);
});

test("a cached parent outside the filter or loaded pages does not hide its child", () => {
  const ids = ["grandchild", "child"];
  const firstPage = getIssueHierarchy(ids, issues);
  assert.deepEqual(firstPage.getRootIds(ids), ["child"]);
  assert.deepEqual(firstPage.getChildIds("child"), ["grandchild"]);

  const bothPages = [...ids, "parent"];
  const hierarchy = getIssueHierarchy(bothPages, issues);
  assert.deepEqual(hierarchy.getRootIds(bothPages), ["parent"]);
  assert.deepEqual(hierarchy.getChildIds("parent"), ["child"]);
  assert.deepEqual(hierarchy.getChildIds("child"), ["grandchild"]);
  assert.deepEqual(hierarchy.getOrderedIds(bothPages), ["parent", "child", "grandchild"]);
});

test("a child in a different group is nested once across the whole list", () => {
  const hierarchy = getIssueHierarchy(["child", "other", "parent", "child"], issues);
  assert.deepEqual(hierarchy.getRootIds(["child", "other"]), ["other"]);
  assert.deepEqual(hierarchy.getRootIds(["parent", "child"]), ["parent"]);
  assert.deepEqual(hierarchy.getChildIds("parent"), ["child"]);
  assert.deepEqual(hierarchy.getOrderedIds(["child", "other"]), ["other"]);
  assert.deepEqual(hierarchy.getOrderedIds(["parent", "child"]), ["parent", "child"]);
});

test("expanding an intermediate item cannot duplicate a standalone match", () => {
  const ids = ["parent", "grandchild"];
  const hierarchy = getIssueHierarchy(ids, issues);
  assert.deepEqual(hierarchy.getRootIds(ids), ids);
  assert.deepEqual(hierarchy.getChildIds("parent", ["child"]), ["child"]);
  assert.deepEqual(hierarchy.getChildIds("child", ["grandchild"]), []);
});

test("stale child responses do not duplicate items moved to a different parent", () => {
  const ids = ["parent", "child", "other"];
  const hierarchy = getIssueHierarchy(ids, { ...issues, child: { parent_id: "other" } });
  assert.deepEqual(hierarchy.getChildIds("parent", ["child"]), []);
  assert.deepEqual(hierarchy.getChildIds("other", []), ["child"]);
});

test("the preview depth limit leaves deeper matches reachable", () => {
  const ids = ["a", "b", "c", "d", "e", "f"];
  const chain = Object.fromEntries(ids.map((id, index) => [id, { parent_id: ids[index - 1] ?? null }]));
  const hierarchy = getIssueHierarchy(ids, chain);
  assert.deepEqual(hierarchy.getRootIds(ids), ["a", "e"]);
  assert.deepEqual(hierarchy.getChildIds("c"), ["d"]);
  assert.deepEqual(hierarchy.getChildIds("d", ["e"]), []);
  assert.deepEqual(hierarchy.getChildIds("e"), ["f"]);
});

test("epics and invalid parent cycles remain accessible as flat rows", () => {
  const ids = ["parent", "child"];
  const epics = getIssueHierarchy(ids, issues, true);
  assert.deepEqual(epics.getRootIds(ids), ids);
  const cycle = getIssueHierarchy(ids, { ...issues, parent: { parent_id: "child" } });
  assert.deepEqual(cycle.getRootIds(ids), ids);
  assert.deepEqual(cycle.getChildIds("child", ["parent"]), []);
});
