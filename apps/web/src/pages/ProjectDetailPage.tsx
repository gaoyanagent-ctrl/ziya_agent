/* 项目详情（W10 契约）：成果清单、上传、鉴权下载、导出（含哈希校验标记）。 */

import { useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import { useArtifacts, useExport, useProject, useUpload } from "../api/hooks";
import { downloadUrl } from "../api/client";

function formatSize(size: number): string {
  if (size < 1024) return size + " B";
  if (size < 1024 * 1024) return (size / 1024).toFixed(1) + " KiB";
  return (size / 1024 / 1024).toFixed(1) + " MiB";
}

export function ProjectDetailPage() {
  const { projectId = "" } = useParams();
  const project = useProject(projectId);
  const artifacts = useArtifacts(projectId);
  const upload = useUpload(projectId);
  const exportManifest = useExport(projectId);
  const fileInput = useRef<HTMLInputElement>(null);
  const [exportOpen, setExportOpen] = useState(false);

  function onUploadClick() {
    fileInput.current?.click();
  }

  function onFileChosen(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (file) upload.mutate(file);
    event.target.value = "";
  }

  function onExportClick(event: FormEvent) {
    event.preventDefault();
    setExportOpen(true);
  }

  const manifest = exportOpen ? exportManifest.data : undefined;

  return (
    <div>
      <div className="panel">
        <h2>
          {project.data ? project.data.name : "项目"} <Link to="/projects">/ 返回</Link>
        </h2>
        {project.data ? (
          <p className="muted">
            成果 {project.data.progress?.artifact_count ?? 0} 个 ・ 任务 {project.data.progress?.task_count ?? 0} 个 ・
            隐私 {project.data.privacy}
          </p>
        ) : null}
      </div>

      <div className="panel">
        <h2>成果文件</h2>
        <div className="actions" style={{ marginTop: 0, marginBottom: 12 }}>
          <button type="button" onClick={onUploadClick} disabled={upload.isPending}>
            {upload.isPending ? "上传中…" : "上传文件"}
          </button>
          <input
            ref={fileInput}
            type="file"
            style={{ display: "none" }}
            onChange={onFileChosen}
            aria-label="选择要上传的文件"
          />
          <button type="button" className="secondary" onClick={onExportClick}>
            导出清单
          </button>
        </div>
        {upload.isError ? (
          <p className="error" role="alert">
            {upload.error instanceof Error ? upload.error.message : "上传失败"}
          </p>
        ) : null}
        {artifacts.isLoading ? <p className="muted">加载中…</p> : null}
        {artifacts.data ? (
          <ul className="file-list">
            {artifacts.data.items.map((item) => (
              <li key={item.id}>
                <span className="grow">{item.filename}</span>
                <span className="muted">{formatSize(item.size)}</span>
                <span className="muted" title={item.sha256}>
                  {item.sha256.slice(0, 8)}
                </span>
                <a href={downloadUrl(item.id)}>下载</a>
              </li>
            ))}
            {artifacts.data.items.length === 0 ? (
              <li className="muted">暂无成果文件</li>
            ) : null}
          </ul>
        ) : null}
      </div>

      {manifest ? (
        <div className="panel">
          <h2>导出清单（哈希校验：{manifest.hash_verified ? "通过" : "未通过"}）</h2>
          <pre style={{ overflowX: "auto", fontSize: 12 }}>{JSON.stringify(manifest, null, 2)}</pre>
        </div>
      ) : null}
    </div>
  );
}
