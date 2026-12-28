/* 审批与操作账本面板（W05 / M05）：待审动作展示摘要，L4 须重新认证口令。

诚实声明：面板数据来自真实 API；演示站点的外发执行由 mock worker 的
DemoSender 模拟（非真实外部系统），真实工具网关在 W07 落地。
 */

import { useState } from "react";
import { useApprovals, useDecideApproval, useOperations } from "../api/hooks";
import { useOnlineStatus } from "../hooks/useOnlineStatus";
import type { ApprovalItem } from "../api/types";

const APPROVAL_STATUS_LABELS: Record<string, string> = {
  PENDING: "待审批",
  APPROVED: "已批准",
  REJECTED: "已拒绝",
  EXPIRED: "已过期",
  CONSUMED: "已执行",
  SUPERSEDED: "已失效",
};

const OPERATION_STATE_LABELS: Record<string, string> = {
  PREPARED: "就绪",
  DISPATCHED: "已派发",
  CONFIRMED: "已确认",
  NOT_SENT: "未发送",
  UNKNOWN: "结果未知（待对账）",
};

function approvalBadgeClass(status: string): string {
  if (status === "APPROVED" || status === "CONSUMED") return "badge terminal-ok";
  if (status === "REJECTED" || status === "EXPIRED" || status === "SUPERSEDED") {
    return "badge terminal-bad";
  }
  if (status === "PENDING") return "badge running";
  return "badge";
}

function operationBadgeClass(state: string): string {
  if (state === "CONFIRMED") return "badge terminal-ok";
  if (state === "UNKNOWN" || state === "NOT_SENT") return "badge terminal-bad";
  return "badge running";
}

export function ApprovalPanel({ taskId }: { taskId: string }) {
  const approvals = useApprovals(taskId);
  const operations = useOperations(taskId);
  const decide = useDecideApproval(taskId);
  const online = useOnlineStatus();
  const [passwords, setPasswords] = useState<Record<string, string>>({});

  const items = approvals.data?.items ?? [];
  const ops = operations.data?.items ?? [];

  function submit(approval: ApprovalItem, decision: "approve" | "reject") {
    decide.mutate({
      approvalId: approval.id,
      decision,
      reauthPassword: passwords[approval.id] || undefined,
    });
  }

  return (
    <div className="panel">
      <h2>审批与操作账本</h2>
      {approvals.isError ? (
        <p className="error" role="alert">
          审批加载失败
        </p>
      ) : null}
      {approvals.isLoading ? <p className="muted">加载中…</p> : null}
      {!approvals.isLoading && items.length === 0 ? (
        <p className="muted">暂无审批</p>
      ) : null}
      <ul className="events">
        {items.map((approval) => (
          <li key={approval.id}>
            <div>
              <span className={approvalBadgeClass(approval.status)}>
                {APPROVAL_STATUS_LABELS[approval.status] ?? approval.status}
              </span>{" "}
              <span className="badge">{approval.risk}</span>{" "}
              <strong>{approval.summary["tool"]}</strong>{" "}
              <span className="muted">
                {approval.summary["effect"]} → {approval.summary["target"]}
              </span>
            </div>
            <div className="muted" style={{ overflowWrap: "anywhere" }}>
              步骤 {approval.summary["step_id"]} ・ 数据级别 {approval.data_level} ・ 有效期至{" "}
              {approval.expires_at}
            </div>
            {approval.status === "PENDING" ? (
              <div className="actions">
                {approval.summary["reauth_required"] ? (
                  <div className="row" style={{ margin: 0, minWidth: 240 }}>
                    <label htmlFor={"reauth-" + approval.id}>重新认证口令（L4 必需）</label>
                    <input
                      id={"reauth-" + approval.id}
                      type="password"
                      value={passwords[approval.id] ?? ""}
                      onChange={(e) =>
                        setPasswords((previous) => ({
                          ...previous,
                          [approval.id]: e.target.value,
                        }))
                      }
                    />
                  </div>
                ) : null}
                <button
                  type="button"
                  disabled={decide.isPending || !online}
                  title={online ? undefined : "离线时不可提交批准"}
                  onClick={() => submit(approval, "approve")}
                >
                  批准
                </button>
                <button
                  type="button"
                  className="danger"
                  disabled={decide.isPending || !online}
                  title={online ? undefined : "离线时不可提交拒绝"}
                  onClick={() => submit(approval, "reject")}
                >
                  拒绝
                </button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
      {decide.isError ? (
        <p className="error" role="alert">
          {decide.error instanceof Error ? decide.error.message : "审批决定失败"}
        </p>
      ) : null}
      {ops.length > 0 ? (
        <div>
          <h3>操作账本</h3>
          <ul className="events">
            {ops.map((operation) => (
              <li key={operation.id}>
                <span className={operationBadgeClass(operation.state)}>
                  {OPERATION_STATE_LABELS[operation.state] ?? operation.state}
                </span>{" "}
                <strong>{operation.tool}</strong>{" "}
                <span className="muted">
                  步骤 {operation.logical_step} ・ 幂等键 {operation.idempotency_key.slice(0, 8)} ・
                  回执 {operation.has_receipt ? "已保存" : "未保存"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
