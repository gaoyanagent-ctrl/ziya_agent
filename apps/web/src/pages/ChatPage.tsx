/* 对话页（W12 §M12 / W17 单轮 / W19 多轮对话）：
 * - W19 会话区：用户/助手消息对实时呈现；跟进消息以 conversation_id 指向根任务，
 *   对话历史经 Worker 检查点真实持久化（模型上下文 recent 段携带历史），不做虚假回显；
 * - 流式：活动任务订阅 SSE step 事件（delta 增量拼接），完成后呈现完整回答；
 * - 发起器保留 W12 字段（kind/privacy/项目/附件）；kind=chat 且处于会话中时自动跟进。
 */

import { useMemo, useState, type ChangeEvent } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { z } from 'zod';
import { uploadFile } from '../api/client';
import {
  useConversation,
  useCreateTask,
  useHealth,
  useProjects,
  useTaskEvents,
  type ConversationMessage,
} from '../api/hooks';
import { StatusBadge } from '../components/StatusBadge';

const composerSchema = z.object({
  goal: z.string().min(2, '目标至少 2 个字符').max(2000, '目标过长（最多 2000 字）'),
  kind: z.enum(['chat', 'research', 'knowledge', 'build', 'learn']),
  privacy: z.enum(['private', 'public']),
  project_id: z.string(),
  public_search: z.boolean(),
});
type ComposerForm = z.infer<typeof composerSchema>;

function assistantNote(status: string): string {
  if (status === 'QUEUED') return '排队中…';
  if (status === 'RUNNING') return '生成中…';
  if (status === 'FAILED') return '生成失败，可在任务详情查看原因';
  return '本轮无回答';
}

export function ChatPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const conversationId = searchParams.get('c');
  const conversation = useConversation(conversationId ?? undefined);
  const createTask = useCreateTask();
  const projects = useProjects();
  const health = useHealth();
  const [attachments, setAttachments] = useState<string[]>([]);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

  const {
    register,
    handleSubmit,
    watch,
    formState: { errors },
  } = useForm<ComposerForm>({
    resolver: zodResolver(composerSchema),
    defaultValues: {
      goal: '',
      kind: 'chat',
      privacy: 'private',
      project_id: '',
      public_search: false,
    },
  });

  const messages = conversation.data?.messages ?? [];
  // 活动任务：最后一条未终态的用户消息（SSE 订阅其 step 事件做流式呈现）
  const activeTaskId = useMemo(() => {
    const users = messages.filter((m) => m.role === 'user');
    const last = users[users.length - 1];
    return last && (last.status === 'QUEUED' || last.status === 'RUNNING')
      ? last.task_id
      : undefined;
  }, [messages]);
  const live = useTaskEvents(activeTaskId);
  const liveText = useMemo(() => {
    const finals = live.events.filter(
      (e) => e.event === 'step' && typeof e.data['answer'] === 'string',
    );
    if (finals.length > 0) return String(finals[finals.length - 1].data['answer']);
    return live.events
      .filter((e) => e.event === 'step' && typeof e.data['delta'] === 'string')
      .map((e) => String(e.data['delta']))
      .join('');
  }, [live.events]);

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
    // W19：对话跟进——处于会话中且本轮为 chat 时，以 conversation_id 挂到根任务
    if (values.kind === 'chat' && conversationId) body['conversation_id'] = conversationId;
    // W20：对话联网搜索同意——勾选即显式授权 web.public.read（仅 chat）
    if (values.kind === 'chat' && values.public_search) {
      body['requested_scopes'] = ['web.public.read'];
    }
    createTask.mutate(body as never, {
      onSuccess: (task) => {
        if (values.kind === 'chat') {
          // 留在对话页：会话区 + SSE 实时呈现回答
          if (!conversationId) setSearchParams({ c: task.id });
          void conversation.refetch();
        } else {
          navigate('/tasks/' + task.id);
        }
      },
    });
  }

  function startNewConversation() {
    // 清空 URL 参数即离开当前会话（useConversation 随之禁用）
    setSearchParams({});
  }

  const spark = health.data?.integrations.spark;

  function renderAssistant(msg: ConversationMessage) {
    if (msg.task_id === activeTaskId) {
      const text = liveText;
      if (text) {
        return (
          <div className="answer" style={{ whiteSpace: 'pre-wrap' }}>
            {text}
            <span className="muted"> ▍</span>
          </div>
        );
      }
      return <p className="muted">{assistantNote(msg.status)}</p>;
    }
    if (typeof msg.content === 'string' && msg.content) {
      return (
        <div className="answer" style={{ whiteSpace: 'pre-wrap' }}>
          {msg.content}
        </div>
      );
    }
    return <p className="muted">{assistantNote(msg.status)}</p>;
  }

  return (
    <div>
      <div className="panel">
        <h2>
          对话{' '}
          {conversationId ? (
            <button type="button" onClick={startNewConversation}>
              新对话
            </button>
          ) : null}
        </h2>
        <p className="muted model-status">
          模型服务：
          {health.isLoading ? ' 检查中…' : spark === undefined ? ' 状态未知' : spark ? ' 在线' : ' 离线'}
          ・诚实说明：对话由后台 Worker 真实执行；W19 多轮对话已接入（历史经检查点
          真实持久化，模型上下文携带近期对话）；流式输出经 SSE 增量呈现。
        </p>
        {conversationId ? (
          <div className="events" style={{ marginBottom: 12 }}>
            {messages.length === 0 ? (
              <p className="muted">加载会话中…</p>
            ) : (
              messages.map((msg, index) =>
                msg.role === 'user' ? (
                  <div key={msg.task_id + '-u' + index} className="row">
                    <div
                      style={{
                        maxWidth: '80%',
                        border: '1px solid var(--border, #ccc)',
                        borderRadius: 8,
                        padding: 8,
                      }}
                    >
                      <div style={{ whiteSpace: 'pre-wrap' }}>{msg.content}</div>
                      <Link className="muted" to={'/tasks/' + msg.task_id}>
                        任务详情
                      </Link>
                    </div>
                  </div>
                ) : (
                  <div key={msg.task_id + '-a' + index} className="row" style={{ marginTop: 8 }}>
                    <div style={{ maxWidth: '80%' }}>
                      <strong className="muted">ziya</strong>{' '}
                      <StatusBadge status={msg.status} />
                      {renderAssistant(msg)}
                    </div>
                  </div>
                ),
              )
            )}
          </div>
        ) : null}
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <div className="row">
            <label htmlFor="chat-goal">{conversationId ? '跟进消息' : '目标'}</label>
            <textarea
              id="chat-goal"
              rows={3}
              placeholder={conversationId ? '继续追问…' : '例如：帮我整理今天的新闻早报'}
              {...register('goal')}
            />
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
          {watch('kind') === 'chat' ? (
            <div className="row">
              <label className="radio-row">
                <input type="checkbox" {...register('public_search')} /> 允许本次对话联网搜索
                （最新消息会发送给搜索引擎，请勿填写私密内容）
              </label>
            </div>
          ) : null}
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
            {createTask.isPending ? '提交中…' : conversationId ? '发送' : '提交任务'}
          </button>
        </form>
      </div>
    </div>
  );
}
