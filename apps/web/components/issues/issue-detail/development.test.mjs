/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import { actionPayload, controls } from "./development.ts";

test("only delegate and reply send the draft", () => {
  for (const action of ["cancel", "retry"]) {
    assert.deepEqual(actionPayload(action, "draft"), { action });
  }
  for (const action of ["delegate", "reply"]) {
    assert.deepEqual(actionPayload(action, "draft"), { action, text: "draft" });
  }
});

test("only pending questions accept replies and only failed or cancelled runs retry", () => {
  for (const status of ["queued", "running", "waiting"]) {
    assert.equal(controls(status).delegate, false);
    assert.equal(controls(status).reply, status === "waiting");
    assert.equal(controls(status).cancel, true);
  }
  for (const status of ["failed", "cancelled", "completed", undefined]) {
    assert.equal(controls(status).retry, status === "failed" || status === "cancelled");
    assert.equal(controls(status).delegate, true);
  }
});

test("only newer server workflow changes apply, with retry-after respected", async () => {
  const { newerState, retryDelay } = await import("./development.ts");
  const current = { state_id: "todo", updated_at: "2026-01-02" };
  assert.equal(newerState(current, { state_id: "started", updated_at: "2026-01-01" }), false);
  assert.equal(newerState(current, { state_id: "started", updated_at: "2026-01-03" }), true);
  assert.equal(newerState(current, { state_id: "todo", updated_at: "2026-01-03" }), false);
  assert.equal(retryDelay(1, "90"), 90000);
  assert.equal(retryDelay(2), 12000);
  assert.equal(retryDelay(40), 60000);
  assert.equal(retryDelay(1, "Thu, 01 Jan 1970 00:00:30 GMT", 0), 30000);
});

test("polling shares requests, pauses when hidden, resumes on focus and aborts after the last subscriber", async (t) => {
  const { createPoller } = await import("./development.ts");
  const { browser, doc } = mockBrowser(t, true);
  const calls = [];
  const poll = createPoller((url, signal) => new Promise((resolve) => calls.push({ url, signal, resolve })));
  const events = [];
  const stop = poll.subscribe("item", (data) => events.push(data));
  const stop2 = poll.subscribe("item", () => {});
  assert.equal(calls.length, 0);
  doc.hidden = false;
  doc.dispatchEvent(new Event("visibilitychange"));
  browser.dispatchEvent(new Event("focus"));
  assert.equal(calls.length, 1);
  calls[0].resolve({ branch: "test" });
  await Promise.resolve();
  assert.equal(events.at(-1).branch, "test");
  browser.dispatchEvent(new Event("focus"));
  assert.equal(calls.length, 2);
  stop2();
  assert.equal(calls[1].signal.aborted, false);
  stop();
  assert.equal(calls[1].signal.aborted, true);
  browser.dispatchEvent(new Event("focus"));
  assert.equal(calls.length, 2);
});

test("peek keeps PRs with the same number across repositories and excludes other artifacts", async () => {
  const { previewPulls } = await import("./development.ts");
  const review = { kind: "review", number: 12 };
  const ci = { kind: "ci" };
  assert.deepEqual(previewPulls([ci, review]), []);
  const pull = { kind: "pr", number: 12, repo: "a/web", title: "x".repeat(300), base: "main", status: "open" };
  const linked = { kind: "pr", number: 12, repo: "a/api", title: "", status: "linked" };
  assert.deepEqual(previewPulls([pull, review, linked, ci]), [pull, linked]);
});

test("switching issues ignores late results and revoked access clears shared PRs", async (t) => {
  mockBrowser(t, false);
  const { createPoller } = await import("./development.ts");
  const calls = [];
  const poll = createPoller(
    (url, signal) => new Promise((resolve, reject) => calls.push({ url, signal, resolve, reject }))
  );
  const events = [];
  const receive = (data) => events.push(data);
  const stopOld = poll.subscribe("old", receive);
  stopOld();
  assert.ok(calls[0].signal.aborted);
  const stop = poll.subscribe("new", receive);
  calls[0].resolve({ branch: "old" });
  calls[1].resolve({ branch: "new" });
  await Promise.resolve();
  assert.deepEqual(events, [undefined, undefined, { branch: "new" }]);
  const other = [];
  const close = poll.subscribe("new", (data) => other.push(data));
  assert.equal(calls.length, 2);
  const refresh = poll.refresh("new");
  calls[2].reject({ response: { status: 403 } });
  await refresh;
  assert.deepEqual(other, [{ branch: "new" }, undefined]);
  assert.equal(events.at(-1), undefined);
  await poll.refresh("new");
  assert.equal(calls.length, 3);
  close();
  stop();
});

function mockBrowser(t, hidden) {
  const browser = new EventTarget();
  const doc = Object.assign(new EventTarget(), { hidden });
  const original = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  Object.defineProperty(globalThis, "navigator", { value: { onLine: true }, configurable: true });
  globalThis.document = doc;
  globalThis.window = browser;
  t.after(() => {
    delete globalThis.document;
    delete globalThis.window;
    if (original) Object.defineProperty(globalThis, "navigator", original);
    else delete globalThis.navigator;
  });
  return { browser, doc };
}
