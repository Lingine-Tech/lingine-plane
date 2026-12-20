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
