/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export function previewPulls<T extends { kind: string }>(artifacts: T[]) {
  return artifacts.filter((item) => item.kind === "pr");
}

export function actionPayload(action: "delegate" | "reply" | "cancel" | "retry", text: string) {
  return action === "delegate" || action === "reply" ? { action, text } : { action };
}

export function controls(status?: string) {
  const active = status === "queued" || status === "running" || status === "waiting";
  return {
    delegate: !active,
    cancel: active,
    reply: status === "waiting",
    retry: status === "cancelled" || status === "failed",
  };
}

export function retryDelay(failures: number, retryAfter?: string, now = Date.now()) {
  const seconds = Number(retryAfter);
  const requested = Number.isFinite(seconds) ? seconds * 1000 : Date.parse(retryAfter ?? "") - now;
  return Math.max(Math.min(60000, 3000 * 2 ** Math.min(failures, 5)), requested || 0);
}

export function newerState(
  current: { state_id: string | null; updated_at: string },
  next: { state_id: string | null; updated_at: string }
) {
  return next.state_id !== current.state_id && Date.parse(next.updated_at) > Date.parse(current.updated_at);
}

// One scheduled read per URL, shared by the full page and any mounted peek.
export function createPoller<T extends { branch?: string }>(
  fetchPanel: (url: string, signal: AbortSignal) => Promise<T>
) {
  type Subscriber = (data: T | undefined) => void;
  const active = new Map<string, ReturnType<typeof start>>();
  function start(url: string) {
    const listeners = new Set<Subscriber>();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let inFlight: AbortController | undefined;
    let last: T | undefined;
    let failures = 0,
      resumeAt = 0;
    let stopped = false;
    function schedule(delay: number) {
      clearTimeout(timer);
      if (!stopped && !document.hidden && navigator.onLine) timer = setTimeout(refresh, Math.min(delay, 2147483647));
    }
    async function refresh() {
      if (stopped || inFlight || document.hidden || !navigator.onLine) return;
      if (Date.now() < resumeAt) {
        schedule(resumeAt - Date.now());
        return;
      }
      clearTimeout(timer);
      inFlight = new AbortController();
      try {
        const data = await fetchPanel(url, inFlight.signal);
        if (stopped) return;
        last = data;
        failures = 0;
        for (const receive of listeners) receive(data);
        if (data.branch) schedule(3000);
        else stopped = true;
      } catch (error) {
        if (stopped) return;
        const response = (error as { response?: { status: number; headers?: Record<string, string> } })?.response;
        if ([401, 403, 404].includes(response?.status ?? 0)) {
          stopped = true;
          last = undefined;
          for (const receive of listeners) receive(undefined);
          return;
        }
        const delay = retryDelay(++failures, response?.headers?.["retry-after"]);
        resumeAt = Date.now() + delay;
        schedule(delay);
      } finally {
        inFlight = undefined;
      }
    }
    function visibility() {
      if (document.hidden) clearTimeout(timer);
      else void refresh();
    }
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("focus", refresh);
    window.addEventListener("online", refresh);
    return {
      refresh,
      subscribe(receive: Subscriber) {
        listeners.add(receive);
        receive(last);
        if (listeners.size === 1) void refresh();
        return () => {
          listeners.delete(receive);
          if (listeners.size) return;
          stopped = true;
          clearTimeout(timer);
          inFlight?.abort();
          window.removeEventListener("focus", refresh);
          window.removeEventListener("online", refresh);
          document.removeEventListener("visibilitychange", visibility);
          active.delete(url);
        };
      },
    };
  }
  return {
    subscribe(url: string, receive: Subscriber) {
      const poller = active.get(url) ?? start(url);
      active.set(url, poller);
      return poller.subscribe(receive);
    },
    refresh(url: string) {
      return active.get(url)?.refresh();
    },
  };
}
