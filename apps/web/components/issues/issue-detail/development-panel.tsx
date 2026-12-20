/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR from "swr";
import { Button } from "@makeplane/propel/components/button";
import { API_BASE_URL } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { APIService } from "@/services/api.service";
import { controls } from "./development";

type Run = {
  id: string;
  status: string;
  repo: string;
  version: number;
  events: { sequence: number; type: string; text: string }[];
};
type Panel = {
  branch: string;
  enabled: boolean;
  repos: Record<string, string>;
  runs: Run[];
  artifacts: {
    key: string;
    url: string;
    repo: string;
    title: string;
    kind: string;
    status: string;
    number?: number;
    base?: string;
  }[];
};
class DevelopmentService extends APIService {}
const service = new DevelopmentService(API_BASE_URL);

export function DevelopmentPanel({ url, editable }: { url: string; editable: boolean }) {
  const { t } = useTranslation();
  const [repo, setRepo] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const { data, mutate, error } = useSWR<Panel>(url, async (path: string) => (await service.get(path)).data, {
    refreshInterval: (current) => (current?.branch ? 10000 : 0),
    shouldRetryOnError: false,
  });
  if (!data?.branch || error) return null;
  const latest = data.runs[0];
  const mode = controls(latest?.status);
  const selected = repo || Object.keys(data.repos)[0];
  async function submit(action: string) {
    setBusy(true);
    setNotice("");
    try {
      await service.post(url, { action, repo: selected, text, id: latest?.id, version: latest?.version });
      setText("");
    } catch {
      setNotice(t("error"));
    } finally {
      setBusy(false);
      void mutate();
    }
  }
  return (
    <section className="text-body-sm mb-4 flex flex-col gap-2 rounded-lg border border-subtle p-3">
      <div className="flex flex-wrap items-center gap-2">
        <strong>GitHub</strong>
        <code>{data.branch}</code>
        <Button
          stretch="auto"
          size="xs"
          variant="secondary"
          label={t("common.actions.copy_branch_name")}
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(data.branch);
              setNotice(t("common.copied"));
            } catch {
              setNotice(t("error"));
            }
          }}
        />
        <span role="status">{notice}</span>
      </div>
      <div className="max-h-56 overflow-auto">
        {data.artifacts.map((item) => (
          <a
            key={item.repo + item.key}
            href={item.url}
            target="_blank"
            rel="noreferrer"
            className="block truncate py-1 hover:underline"
          >
            {item.repo} · {item.kind} {item.number && "#" + item.number} {item.base && " → " + item.base} ·{" "}
            <strong>{item.status}</strong> · {item.title}
          </a>
        ))}
      </div>
      {data.runs.map((run, i) => (
        <details key={run.id} open={i === 0}>
          <summary className="cursor-pointer">
            Agent · {data.repos[run.repo]} · {run.status}
          </summary>
          <div className="max-h-56 overflow-auto">
            {run.events.map((event) => (
              <p key={event.sequence} className="py-1 break-words whitespace-pre-wrap">
                <strong>{event.type}</strong>{" "}
                {event.type === "pr" ? (
                  <a href={event.text} rel="noreferrer" target="_blank" className="underline">
                    {event.text}
                  </a>
                ) : (
                  event.text
                )}
              </p>
            ))}
          </div>
        </details>
      ))}
      {editable && data.enabled && (
        <div className="flex flex-wrap items-center gap-2">
          {mode.delegate && (
            <select
              aria-label="GitHub"
              value={selected}
              onChange={(e) => setRepo(e.target.value)}
              className="rounded border border-subtle p-1"
            >
              {Object.entries(data.repos).map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          )}
          {(mode.delegate || mode.reply) && (
            <>
              <textarea
                aria-label="Agent"
                className="min-w-36 grow rounded border border-subtle p-2"
                rows={2}
                maxLength={4000}
                placeholder={mode.reply ? t("common.actions.reply") : t("description")}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
              <Button
                stretch="auto"
                variant="primary"
                size="sm"
                disabled={busy || !text.trim()}
                label={mode.reply ? t("common.actions.reply") : t("delegate_development")}
                onClick={() => submit(mode.reply ? "reply" : "delegate")}
              />
            </>
          )}
          {mode.retry && (
            <Button
              stretch="auto"
              variant="secondary"
              size="sm"
              disabled={busy}
              label={t("common.retry")}
              onClick={() => submit("retry")}
            />
          )}
          {mode.cancel && (
            <Button
              stretch="auto"
              variant="secondary"
              size="sm"
              disabled={busy}
              label={t("common.cancel")}
              onClick={() => submit("cancel")}
            />
          )}
        </div>
      )}
    </section>
  );
}
