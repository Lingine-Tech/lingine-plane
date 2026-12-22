/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProjectState } from "@/hooks/store/use-project-state";
import { Button } from "@makeplane/propel/components/button";
import { API_BASE_URL } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { APIService } from "@/services/api.service";
import { actionPayload, controls, createPoller, newerState, previewPulls } from "./development";

type Run = {
  id: string;
  status: string;
  repo: string;
  version: number;
  events: { sequence: number; type: string; text: string }[];
};
type Panel = {
  state_id: string | null;
  updated_at: string;
  completed_at: string | null;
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

const panels = createPoller<Panel>(
  async (url, signal) => (await service.get(url, {}, { signal, timeout: 12000 })).data
);

export function DevelopmentPanel({
  workspaceSlug,
  projectId,
  issueId,
  editable,
  preview,
}: {
  workspaceSlug: string;
  projectId: string;
  issueId: string;
} & ({ preview: true; editable?: never } | { preview?: false; editable: boolean })) {
  const url = `/api/workspaces/${workspaceSlug}/projects/${projectId}/issues/${issueId}/development/`;
  const {
    rootIssueStore: { issues },
  } = useIssueDetail();
  const states = useProjectState();
  const { t } = useTranslation();
  const [repo, setRepo] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [data, setData] = useState<Panel>();
  useEffect(
    () =>
      panels.subscribe(url, (next) => {
        setData(next);
        if (!next?.branch) return;
        const issue = issues.getIssueById(issueId);
        if (!issue || !newerState(issue, next)) return;
        const { state_id, updated_at, completed_at } = next;
        if (state_id && !states.getStateById(state_id))
          void states
            .fetchProjectStates(workspaceSlug, projectId)
            .catch((error: unknown) => console.warn("State refresh failed", error));
        issues.updateIssue(issueId, { state_id, updated_at, completed_at });
      }),
    [url, issueId, projectId, workspaceSlug, issues, states]
  );
  if (!data?.branch) return null;
  if (preview) {
    const pulls = previewPulls(data.artifacts);
    if (!pulls.length) return null;
    return (
      <section className="text-body-sm min-w-0 rounded-lg border border-subtle px-3 pt-2">
        <strong className="mb-2 block">GitHub</strong>
        <DevelopmentArtifacts artifacts={pulls} />
      </section>
    );
  }
  const latest = data.runs[0];
  const mode = controls(latest?.status);
  const selected = repo || Object.keys(data.repos)[0];
  async function submit(action: Parameters<typeof actionPayload>[0]) {
    setBusy(true);
    setNotice("");
    try {
      await service.post(url, {
        ...actionPayload(action, text),
        repo: selected,
        id: latest?.id,
        version: latest?.version,
      });
      setText("");
    } catch {
      setNotice(t("error"));
    } finally {
      setBusy(false);
      void panels.refresh(url);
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
      <DevelopmentArtifacts artifacts={data.artifacts} />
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

function DevelopmentArtifacts({ artifacts }: { artifacts: Panel["artifacts"] }) {
  return (
    <div className="max-h-56 overflow-auto">
      {artifacts.map((item) => (
        <a
          key={item.repo + ":" + item.key}
          href={item.url}
          target="_blank"
          rel="noreferrer"
          className="flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-subtle py-2 [overflow-wrap:anywhere] hover:underline"
        >
          <span className="text-secondary">{item.repo}</span>
          <span className="font-medium">
            {item.kind.toUpperCase()} {item.number && "#" + item.number} {item.base && " → " + item.base}
          </span>
          <strong
            className={`rounded border border-subtle px-1.5 py-0.5 ${item.status === "open" ? "text-success-primary" : item.status === "closed" ? "text-danger-primary" : "text-secondary"}`}
          >
            {item.status}
          </strong>
          {item.title && <span className="min-w-0">{item.title}</span>}
        </a>
      ))}
    </div>
  );
}
