/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import { i18nInstance, initPromise } from "./instance";

test("starts in Simplified Chinese and falls back to English for missing translations", async () => {
  await initPromise;
  assert.equal(i18nInstance.language, "zh-CN");
  assert.equal(i18nInstance.t("your_work", { ns: "common" }), "我的工作");
  assert.equal(i18nInstance.t("admin_settings.title", { ns: "settings" }), "实例管理");
  assert.equal(i18nInstance.t("admin_settings.setup", { ns: "settings" }), "设置您的 Plane 实例");

  i18nInstance.addResource("en", "common", "test_fallback_only", "English fallback");
  assert.equal(i18nInstance.t("test_fallback_only", { ns: "common" }), "English fallback");
});
