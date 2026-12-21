/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import { controls } from "./development.ts";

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
  const browser = new EventTarget();
  const doc = Object.assign(new EventTarget(), { hidden: true });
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
