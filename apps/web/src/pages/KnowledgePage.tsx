/* 知识页（W12 §M12 + E02）：检索（受限引用隔离展示）+ 记忆（状态徽章）
 * + 笔记草稿 → 确认入库（幂等）→ 回执（收件箱待整理标记）。 */

import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import {
  useConfirmNote,
  useCreateNoteDraft,
  useKnowledgeSearch,
  useMemories,
  useProjects,
  type KnowledgeSearchResponse,
  type NoteReceipt,
} from '../api/hooks';
import { Markdown } from '../components/Markdown';
import { StatusBadge } from '../components/StatusBadge';

const searchSchema = z.object({
  query: z.string().min(1, '请输入检索关键词').max(200, '关键词过长'),
  project_id: z.string().min(1, '请选择项目'),
});
type SearchForm = z.infer<typeof searchSchema>;

const noteSchema = z.object({
  title: z.string().min(1, '标题必填').max(200, '标题过长'),
  body: z.string().min(1, '正文必填'),
  tags: z.string(),
});
type NoteForm = z.infer<typeof noteSchema>;

export function KnowledgePage() {
  const projects = useProjects();
  const search = useKnowledgeSearch();
  const createDraft = useCreateNoteDraft();
  const confirmNote = useConfirmNote();
  const [projectId, setProjectId] = useState('');
  const [receipt, setReceipt] = useState<NoteReceipt | null>(null);
  const activeProject = projectId || projects.data?.items[0]?.id || '';
  const memories = useMemories(activeProject || undefined);

  const searchForm = useForm<SearchForm>({
    resolver: zodResolver(searchSchema),
    defaultValues: { query: '', project_id: '' },
  });
  const noteForm = useForm<NoteForm>({
    resolver: zodResolver(noteSchema),
    defaultValues: { title: '', body: '', tags: '' },
  });

  function onSearch(values: SearchForm) {
    setReceipt(null);
    setProjectId(values.project_id);
    search.mutate({ project_id: values.project_id, query: values.query });
  }

  function onCreateNote(values: NoteForm) {
    setReceipt(null);
    const tags = values.tags
      .split(/[,，]/)
      .map((tag) => tag.trim())
      .filter(Boolean);
    createDraft.mutate(
      { source: 'manual', title: values.title, body: values.body, tags },
      {
        onSuccess: (draft) => {
          confirmNote.mutate(draft.draft_id, {
            onSuccess: (data) => {
              setReceipt(data);
              noteForm.reset();
            },
          });
        },
      },
    );
  }

  const result = search.data as KnowledgeSearchResponse | undefined;

  return (
    <div>
      <div className="panel">
        <h2>知识检索</h2>
        <form onSubmit={searchForm.handleSubmit(onSearch)} noValidate>
          <div className="row inline">
            <div className="row" style={{ flex: 2 }}>
              <label htmlFor="kb-query">关键词</label>
              <input id="kb-query" placeholder="例如：frp 内网穿透" {...searchForm.register('query')} />
              {searchForm.formState.errors.query ? (
                <p className="error" role="alert">{searchForm.formState.errors.query.message}</p>
              ) : null}
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="kb-project">项目</label>
              <select id="kb-project" {...searchForm.register('project_id')}>
                <option value="">请选择…</option>
                {(projects.data?.items ?? []).map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
              {searchForm.formState.errors.project_id ? (
                <p className="error" role="alert">{searchForm.formState.errors.project_id.message}</p>
              ) : null}
            </div>
          </div>
          <button type="submit" disabled={search.isPending}>
            {search.isPending ? '检索中…' : '检索'}
          </button>
        </form>
        {search.isError ? (
          <p className="error" role="alert">
            {search.error instanceof Error ? search.error.message : '检索失败'}
          </p>
        ) : null}

        {result ? (
          <div>
            <h3>命中（{result.items.length}）</h3>
            {result.items.length === 0 ? <p className="muted">无命中结果。</p> : null}
            <ul className="citation-list">
              {result.items.map((hit) => (
                <li key={hit.doc_id + ':' + hit.block}>
                  <strong>{hit.title}</strong>
                  <p className="muted">{hit.excerpt}</p>
                  <code className="citation">{hit.citation}</code>
                </li>
              ))}
            </ul>
            {result.restricted.length > 0 ? (
              <div className="restricted-box">
                <h3>
                  受限引用（{result.restricted.length}）
                  <span className="badge tone-waiting">受限</span>
                </h3>
                <p className="muted">
                  以下内容处理权限不足（processing_allowed=false），仅展示存在性，不进入模型上下文。
                </p>
                <ul className="citation-list">
                  {result.restricted.map((hit) => (
                    <li key={hit.doc_id + ':' + hit.block}>
                      <strong>{hit.title}</strong>
                      <p className="muted">{hit.citation}</p>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            <h3>模型上下文预览</h3>
            <pre className="context-preview">{result.model_context_preview}</pre>
          </div>
        ) : null}
      </div>

      <div className="panel">
        <h2>项目记忆</h2>
        {memories.isLoading ? <p className="muted">加载中…</p> : null}
        {memories.data && memories.data.items.length === 0 ? (
          <p className="muted">暂无记忆条目。</p>
        ) : null}
        <ul className="memory-list">
          {(memories.data?.items ?? []).map((item) => (
            <li key={item.memory_id}>
              <StatusBadge status={item.state} />{' '}
              <Markdown source={item.content} />
              <span className="muted"> v{item.version}</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="panel">
        <h2>记笔记（确认后进入拾页收件箱，人工整理）</h2>
        <form onSubmit={noteForm.handleSubmit(onCreateNote)} noValidate>
          <div className="row">
            <label htmlFor="note-title">标题</label>
            <input id="note-title" {...noteForm.register('title')} />
            {noteForm.formState.errors.title ? (
              <p className="error" role="alert">{noteForm.formState.errors.title.message}</p>
            ) : null}
          </div>
          <div className="row">
            <label htmlFor="note-body">正文（支持 Markdown）</label>
            <textarea id="note-body" rows={4} {...noteForm.register('body')} />
            {noteForm.formState.errors.body ? (
              <p className="error" role="alert">{noteForm.formState.errors.body.message}</p>
            ) : null}
          </div>
          <div className="row">
            <label htmlFor="note-tags">标签（逗号分隔，可选）</label>
            <input id="note-tags" {...noteForm.register('tags')} />
          </div>
          {createDraft.isError || confirmNote.isError ? (
            <p className="error" role="alert">
              {(createDraft.error ?? confirmNote.error) instanceof Error
                ? ((createDraft.error ?? confirmNote.error) as Error).message
                : '保存失败'}
            </p>
          ) : null}
          <button
            type="submit"
            disabled={createDraft.isPending || confirmNote.isPending}
          >
            {createDraft.isPending || confirmNote.isPending ? '保存中…' : '保存并确认入库'}
          </button>
        </form>
        {receipt ? (
          <div className="note-receipt" role="status">
            <p>
              ✔ 已入库：文档 {receipt.doc_id.slice(0, 8)}… rev {receipt.rev}
            </p>
            <p className="muted">
              {receipt.inbox ? '已进入收件箱，等待人工整理（rag=false，不自动进入模型上下文）。' : '已可被检索。'}
              {receipt.rag ? '（已启用 RAG）' : ''}
            </p>
          </div>
        ) : null}
      </div>
    </div>
  );
}
