/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export function controls(status?: string) {
  const active = status === "queued" || status === "running" || status === "waiting";
  return {
    delegate: !active,
    cancel: active,
    reply: status === "waiting",
    retry: status === "cancelled" || status === "failed",
  };
}
