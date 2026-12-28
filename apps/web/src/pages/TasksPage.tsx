/* 任务页：创建（模拟任务，W02 契约）+ 列表。 */

import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useCreateTask, useTasks } from "../api/hooks";

const KIND_LABELS: Record<string, string> = {
  chat: "对话",
  research: "调研",
  knowledge: "知识",
  build: "构建",
  learn: "学习",
};

export function statusBadgeClass(status: string): string {
  if (status === "SUCCEEDED") return "badge terminal-ok";
  if (status === "FAILED" || status === "CANCELLED") return "badge terminal-bad";
  if (status === "RUNNING" || status === "QUEUED") return "badge running";
  return "badge";
}

export function TasksPage() {
  const tasks = useTasks();
  const createTask = useCreateTask();
  const [kind, setKind] = useState("research");
  const [goal, setGoal] = useState("");
  const [projectId, setProjectId] = useState("");

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const body: Record<string, unknown> = { kind, goal };
    if (projectId) body["project_id"] = projectId;
    createTask.mutate(body as never);
    setGoal("");
  }

  return (
    <div>
      <div className="panel">
        <h2>创建任务</h2>
        <form onSubmit={onSubmit}>
          <div className="row inline">
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="kind">类型</label>
              <select id="kind" value={kind} onChange={(e) => setKind(e.target.value)}>
                {Object.entries(KIND_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            <div className="row" style={{ flex: 3 }}>
              <label htmlFor="goal">目标</label>
              <input
                id="goal"
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
                placeholder="例如：整理本周 LangGraph 文档变化"
                required
              />
            </div>
          </div>
          <div className="row">
            <label htmlFor="project">项目 ID（可选，留空进个人收件箱；构建类必填）</label>
            <input
              id="project"
              value={projectId}
              onChange={(e) => setProjectId(e.target.value)}
              placeholder="留空即可"
            />
          </div>
          {createTask.isError ? (
            <p className="error" role="alert">
              {createTask.error instanceof Error ? createTask.error.message : "创建失败"}
            </p>
          ) : null}
          <button type="submit" disabled={createTask.isPending || !goal.trim()}>
            提交任务
          </button>
          <span className="muted" style={{ marginLeft: 12 }}>
            提交后由模拟 Worker 驱动（真实执行属 W03）
          </span>
        </form>
      </div>

      <div className="panel">
        <h2>任务列表</h2>
        {tasks.isLoading ? <p className="muted">加载中…</p> : null}
        {tasks.isError ? (
          <p className="error" role="alert">
            {tasks.error instanceof Error ? tasks.error.message : "加载失败"}
          </p>
        ) : null}
        {tasks.data ? (
          <table>
            <thead>
              <tr>
                <th>状态</th>
                <th>类型</th>
                <th>目标</th>
                <th>创建时间</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {tasks.data.items.map((task) => (
                <tr key={task.id}>
                  <td>
                    <span className={statusBadgeClass(task.status)}>{task.status}</span>
                  </td>
                  <td>{KIND_LABELS[task.kind] ?? task.kind}</td>
                  <td style={{ overflowWrap: "anywhere" }}>{task.goal ?? task.id.slice(0, 8)}</td>
                  <td className="muted">{task.created_at.slice(0, 19).replace("T", " ")}</td>
                  <td>
                    <Link to={"/tasks/" + task.id}>详情</Link>
                  </td>
                </tr>
              ))}
              {tasks.data.items.length === 0 ? (
                <tr>
                  <td colSpan={5} className="muted">
                    暂无任务
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        ) : null}
      </div>
    </div>
  );
}
