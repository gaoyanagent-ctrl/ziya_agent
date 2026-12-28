/* 对话页（W12 §M12 / W17 升级）：RHF + Zod 校验的任务发起器；提交即创建任务并跳转详情。
 * W17：kind=chat 已由 Worker 真实执行（对话图 → 模型网关），回答在任务详情
 * 事件流中实时呈现；诚实标记：当前为单轮问答，多轮记忆与流式输出待后续批次
 * （issues.md #32），不做虚假的聊天回显。 */

import { useState, type ChangeEvent } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { useNavigate } from 'react-router';
import { z } from 'zod';
import { uploadFile } from '../api/client';
import { useCreateTask, useHealth, useProjects } from '../api/hooks';
import { StatusBadge } from '../components/StatusBadge';

const composerSchema = z.object({
  goal: z.string().min(2, '目标至少 2 个字符').max(2000, '目标过长（最多 2000 字）'),
  kind: z.enum(['chat', 'research', 'knowledge', 'build', 'learn']),
  privacy: z.enum(['private', 'public']),
  project_id: z.string(),
});
type ComposerForm = z.infer<typeof composerSchema>;

export function ChatPage() {
  const navigate = useNavigate();
  const createTask = useCreateTask();
  const projects = useProjects();
  const health = useHealth();
  const [attachments, setAttachments] = useState<string[]>([]);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<ComposerForm>({
    resolver: zodResolver(composerSchema),
    defaultValues: { goal: '', kind: 'chat', privacy: 'private', project_id: '' },
  });

  async function onPickFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setUploadError(null);
    setUploading(true);
    try {
      const result = await uploadFile(file, null, null);
      setAttachments((list) => [...list, String(result['filename'] ?? file.name)]);
    } catch (exc) {
      setUploadError(exc instanceof Error ? exc.message : '上传失败');
    } finally {
      setUploading(false);
    }
  }

  function onSubmit(values: ComposerForm) {
    const body: Record<string, unknown> = {
      kind: values.kind,
      goal: values.goal,
      privacy: values.privacy,
    };
    if (values.project_id) body['project_id'] = values.project_id;
    createTask.mutate(body as never, {
      onSuccess: (task) => navigate('/tasks/' + task.id),
    });
  }

  const spark = health.data?.integrations.spark;

  return (
    <div>
      <div className="panel">
        <h2>发起任务</h2>
        <p className="muted model-status">
          模型服务：
          {health.isLoading ? ' 检查中…' : spark === undefined ? ' 状态未知' : spark ? ' 在线' : ' 离线'}
          ・诚实说明：对话由后台 Worker 真实执行（W17 已接入模型网关，单轮问答）；多轮记忆与流式输出待后续批次。
        </p>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <div className="row">
            <label htmlFor="chat-goal">目标</label>
            <textarea id="chat-goal" rows={3} placeholder="例如：帮我整理今天的新闻早报" {...register('goal')} />
            {errors.goal ? (
              <p className="error" role="alert">{errors.goal.message}</p>
            ) : null}
          </div>
          <div className="row inline">
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="chat-kind">类型</label>
              <select id="chat-kind" {...register('kind')}>
                <option value="chat">对话</option>
                <option value="research">调研</option>
                <option value="knowledge">知识</option>
                <option value="build">构建</option>
                <option value="learn">学习</option>
              </select>
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="chat-project">项目（可选）</label>
              <select id="chat-project" {...register('project_id')}>
                <option value="">个人收件箱</option>
                {(projects.data?.items ?? []).map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <fieldset className="row">
            <legend>隐私级别</legend>
            <label className="radio-row">
              <input type="radio" value="private" {...register('privacy')} /> 私人（private）
            </label>
            <label className="radio-row">
              <input type="radio" value="public" {...register('privacy')} /> 公开（public）
            </label>
          </fieldset>
          <div className="row">
            <label htmlFor="chat-attach">附件（可选，先上传后随任务引用）</label>
            <input id="chat-attach" type="file" disabled={uploading} onChange={onPickFile} />
            {uploading ? <p className="muted">上传中…</p> : null}
            {uploadError ? (
              <p className="error" role="alert">{uploadError}</p>
            ) : null}
            {attachments.length > 0 ? (
              <ul className="muted">
                {attachments.map((name) => (
                  <li key={name}>已上传：{name}</li>
                ))}
              </ul>
            ) : null}
          </div>
          {createTask.isError ? (
            <p className="error" role="alert">
              {createTask.error instanceof Error ? createTask.error.message : '提交失败'}
            </p>
          ) : null}
          <button type="submit" disabled={createTask.isPending || uploading}>
            {createTask.isPending ? '提交中…' : '提交任务'}
          </button>
        </form>
      </div>
      <div className="panel">
        <h2>说明</h2>
        <p className="muted">
          任务创建后进入队列，可在任务详情页通过事件流查看进度。
          <StatusBadge status="QUEUED" />
        </p>
      </div>
    </div>
  );
}
