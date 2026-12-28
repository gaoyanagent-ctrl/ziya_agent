/* 项目列表页（W10 契约）：项目与进度摘要。 */

import { Link } from "react-router";
import { useProjects } from "../api/hooks";

export function ProjectsPage() {
  const projects = useProjects();

  return (
    <div className="panel">
      <h2>项目</h2>
      {projects.isLoading ? <p className="muted">加载中…</p> : null}
      {projects.isError ? (
        <p className="error" role="alert">
          {projects.error instanceof Error ? projects.error.message : "加载失败"}
        </p>
      ) : null}
      {projects.data ? (
        <table>
          <thead>
            <tr>
              <th>名称</th>
              <th>成果数</th>
              <th>任务数</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {projects.data.items.map((project) => (
              <tr key={project.id}>
                <td>{project.name}</td>
                <td>{project.progress.artifact_count}</td>
                <td>{project.progress.task_count}</td>
                <td>
                  <Link to={"/projects/" + project.id}>进入</Link>
                </td>
              </tr>
            ))}
            {projects.data.items.length === 0 ? (
              <tr>
                <td colSpan={4} className="muted">
                  暂无项目
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      ) : null}
    </div>
  );
}
