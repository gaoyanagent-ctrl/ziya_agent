/* 任务详情：快照 + 命令（If-Match 版本）+ 审批面板（W05）+ SSE 事件流。 */

import { useState } from "react";
import { Link, useParams } from "react-router";
import { useTask, useTaskCommand, useTaskEvents } from "../api/hooks";
import { ApprovalPanel } from "./ApprovalPanel";
import { statusBadgeClass } from "./TasksPage";

const ACTION_LABELS: Record<string, string> = {
  pause: "暂停",
  resume: "恢复",
  cancel: "取消",
  reply: "回复",
  reconcile: "核查",
  rerun: "重跑",
};

export function TaskDetailPage() {
  const { taskId = "" } = useParams();
  const task = useTask(taskId);
  const command = useTaskCommand(taskId);
  const { events, connected, closed } = useTaskEvents(taskId);
  const [evidence, setEvidence] = useState("");

  const snapshot = task.data;
  const version = snapshot?.version ?? 0;

  function sendAction(action: string) {
    const body: Record<string, unknown> = { action };
    if (action === "reconcile") body["evidence"] = evidence || "（无）";
    if (action === "reply") body["input_ref"] = evidence;
    command.mutate({ ...body, version } as never);
  }

  return (
    <div>
      <div className="panel">
        <h2>
          任务 <Link to="/">/ 返回</Link>
        </h2>
        {task.isLoading ? <p className="muted">加载中…</p> : null}
        {task.isError ? (
          <p className="error" role="alert">
            {task.error instanceof Error ? task.error.message : "加载失败"}
          </p>
        ) : null}
        {snapshot ? (
          <div>
            <p>
              <span className={statusBadgeClass(snapshot.status)}>{snapshot.status}</span>{" "}
              <span className="muted">
                版本 {snapshot.version} ・ 类型 {snapshot.kind} ・ seq {snapshot.last_seq}
              </span>
            </p>
            <p style={{ overflowWrap: "anywhere" }}>{snapshot.goal}</p>
            <div className="actions">
              {(snapshot.available_actions ?? []).map((action) => (
                <button
                  key={action}
                  type="button"
                  className={action === "cancel" ? "danger" : "secondary"}
                  disabled={command.isPending}
                  onClick={() => sendAction(action)}
                >
                  {ACTION_LABELS[action] ?? action}
                </button>
              ))}
            </div>
            {(snapshot.available_actions ?? []).includes("reconcile") ||
            (snapshot.available_actions ?? []).includes("reply") ? (
              <div className="row" style={{ marginTop: 12 }}>
                <label htmlFor="evidence">核查证据 / 回复内容</label>
                <textarea
                  id="evidence"
                  value={evidence}
                  onChange={(e) => setEvidence(e.target.value)}
                  rows={2}
                />
              </div>
            ) : null}
            {command.isError ? (
              <p className="error" role="alert">
                {command.error instanceof Error ? command.error.message : "命令失败"}
              </p>
            ) : null}
          </div>
        ) : null}
      </div>

      <div className="panel">
        <h2>
          事件流{" "}
          <span className="muted">
            {closed ? "（任务已结束）" : connected ? "（已连接）" : "（连接中/重连）"}
          </span>
        </h2>
        <ul className="events">
          {events.map((event) => (
            <li key={event.id}>
              <span className="seq">#{event.id}</span>
              <strong>{event.event}</strong>{" "}
              <span className="muted">
                {typeof event.data["status"] === "string" ? event.data["status"] : ""}
              </span>
            </li>
          ))}
          {events.length === 0 ? <li className="muted">暂无事件</li> : null}
        </ul>
      </div>

      <ApprovalPanel taskId={taskId} />
    </div>
  );
}
