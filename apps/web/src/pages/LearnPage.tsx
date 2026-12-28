/* 学习页（W14 真实接入）：材料导入（md/ipynb，绝不执行代码）、课节学习
 * （目标→示例→练习、判题反馈）、进度管理（跳过/重学/完成）、材料换版
 * （差异展示 + 确认映射）。诚实说明：对话式课程输入（kind=learn 任务）
 * 待图编排挂接；本页经进度 REST 接口收口。 */

import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import {
  useAnswerLesson,
  useConfirmMapping,
  useImportLesson,
  useLesson,
  useLessonProgress,
  useLessons,
  useProjects,
  useReplaceMaterial,
  type LessonItem,
} from '../api/hooks';
import { PageState } from '../components/PageState';
import { StatusBadge } from '../components/StatusBadge';

const LESSON_STATUS_LABELS: Record<string, string> = {
  active: '进行中',
  completed: '已完成',
  material_changed: '材料已换版（待确认）',
};

const importSchema = z.object({
  project_id: z.string().min(1, '请选择项目'),
  material_name: z.string().min(1, '材料名必填').max(100, '材料名过长'),
  filename: z
    .string()
    .min(1, '文件名必填')
    .refine((value) => value.endsWith('.md') || value.endsWith('.ipynb'), '仅支持 .md 与 .ipynb'),
  content: z.string().min(1, '材料内容必填'),
});
type ImportForm = z.infer<typeof importSchema>;

const answerSchema = z.object({
  answer: z.string().min(1, '作答内容必填').max(2000, '作答过长'),
});
type AnswerForm = z.infer<typeof answerSchema>;

export function LearnPage() {
  const projects = useProjects();
  const lessons = useLessons();
  const importLesson = useImportLesson();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const lesson = useLesson(selectedId ?? undefined);
  const answer = useAnswerLesson(selectedId ?? '');
  const progress = useLessonProgress(selectedId ?? '');
  const replaceMaterial = useReplaceMaterial(selectedId ?? '');
  const confirmMapping = useConfirmMapping(selectedId ?? '');
  const [feedbackView, setFeedbackView] = useState<{ correct: boolean | null; feedback: string } | null>(null);
  const [swapText, setSwapText] = useState('');

  const importForm = useForm<ImportForm>({
    resolver: zodResolver(importSchema),
    defaultValues: { project_id: '', material_name: '', filename: 'course.md', content: '' },
  });
  const answerForm = useForm<AnswerForm>({
    resolver: zodResolver(answerSchema),
    defaultValues: { answer: '' },
  });

  function onImport(values: ImportForm) {
    importLesson.mutate(values, {
      onSuccess: (item) => {
        setSelectedId(item.lesson_id);
        importForm.reset();
      },
    });
  }

  const data = lesson.data;
  const currentChapter =
    data?.chapters.find((chapter) => chapter.chapter_id === data.progress.current_chapter_id) ??
    null;
  const pendingChange = (data?.progress.pending_change ?? null) as
    | { added: string[]; removed: string[]; changed: string[]; requires_confirmation: boolean }
    | null;

  function onSubmitAnswer(values: AnswerForm) {
    if (!data || !currentChapter) return;
    setFeedbackView(null);
    answer.mutate(
      { chapter_id: currentChapter.chapter_id, answer: values.answer },
      {
        onSuccess: (result) => {
          setFeedbackView({ correct: result.correct, feedback: result.feedback });
          answerForm.reset();
        },
      },
    );
  }

  const listError =
    lessons.error instanceof Error ? lessons.error.message : lessons.isError ? '加载失败' : null;

  return (
    <div>
      <div className="panel">
        <h2>导入学习材料</h2>
        <p className="muted">
          支持 .md 与 .ipynb；导入只读取文本（章节 / Markdown / 代码），忽略已嵌入的执行输出，
          <strong>绝不自动执行代码</strong>。
        </p>
        <form onSubmit={importForm.handleSubmit(onImport)} noValidate>
          <div className="row inline">
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="learn-project">项目</label>
              <select id="learn-project" {...importForm.register('project_id')}>
                <option value="">请选择…</option>
                {(projects.data?.items ?? []).map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
              {importForm.formState.errors.project_id ? (
                <p className="error" role="alert">{importForm.formState.errors.project_id.message}</p>
              ) : null}
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="learn-name">材料名</label>
              <input id="learn-name" {...importForm.register('material_name')} />
              {importForm.formState.errors.material_name ? (
                <p className="error" role="alert">{importForm.formState.errors.material_name.message}</p>
              ) : null}
            </div>
          </div>
          <div className="row">
            <label htmlFor="learn-filename">文件名（.md / .ipynb）</label>
            <input id="learn-filename" {...importForm.register('filename')} />
            {importForm.formState.errors.filename ? (
              <p className="error" role="alert">{importForm.formState.errors.filename.message}</p>
            ) : null}
          </div>
          <div className="row">
            <label htmlFor="learn-content">材料内容</label>
            <textarea id="learn-content" rows={5} {...importForm.register('content')} />
            {importForm.formState.errors.content ? (
              <p className="error" role="alert">{importForm.formState.errors.content.message}</p>
            ) : null}
          </div>
          {importLesson.isError ? (
            <p className="error" role="alert">
              {importLesson.error instanceof Error ? importLesson.error.message : '导入失败'}
            </p>
          ) : null}
          <button type="submit" disabled={importLesson.isPending}>
            {importLesson.isPending ? '导入中…' : '导入材料'}
          </button>
        </form>
      </div>

      <div className="panel">
        <h2>我的课程</h2>
        <PageState
          loading={lessons.isLoading}
          error={listError}
          empty={(lessons.data?.items.length ?? 0) === 0}
          emptyText="暂无课程，先导入一份材料。"
          onRetry={() => void lessons.refetch()}
        >
          <ul className="schedule-list">
            {(lessons.data?.items ?? []).map((item: LessonItem) => (
              <li key={item.lesson_id} className="schedule-item">
                <div>
                  <strong>{item.material_name}</strong>{' '}
                  <span className="badge">rev {item.material_rev}</span>{' '}
                  <StatusBadge
                    status={
                      item.status === 'active'
                        ? 'RUNNING'
                        : item.status === 'completed'
                          ? 'SUCCEEDED'
                          : 'WAITING_APPROVAL'
                    }
                  />
                  <span className="muted"> {LESSON_STATUS_LABELS[item.status] ?? item.status}</span>
                  <p className="muted">{item.chapters.length} 个课节</p>
                </div>
                <div className="actions">
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      setSelectedId(item.lesson_id);
                      setFeedbackView(null);
                    }}
                  >
                    {selectedId === item.lesson_id ? '正在学习' : '继续学习'}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </PageState>
      </div>

      {data ? (
        <div className="panel">
          <h2>
            {data.material_name} · rev {data.material_rev}
          </h2>
          {data.status === 'material_changed' && pendingChange ? (
            <div className="conflict-banner" role="status">
              <p>材料已换版，进度映射需要你确认（不会静默错位）：</p>
              <ul className="muted">
                {pendingChange.changed.length > 0 ? <li>标题变化：{pendingChange.changed.join('、')}</li> : null}
                {pendingChange.added.length > 0 ? <li>新增：{pendingChange.added.join('、')}</li> : null}
                {pendingChange.removed.length > 0 ? <li>移除：{pendingChange.removed.join('、')}</li> : null}
              </ul>
              <button
                type="button"
                disabled={confirmMapping.isPending}
                onClick={() => confirmMapping.mutate()}
              >
                确认进度映射
              </button>
            </div>
          ) : null}
          {data.progress.remapped_reset && data.progress.remapped_reset.length > 0 ? (
            <p className="muted">已重置无映射章节的进度：{data.progress.remapped_reset.join('、')}</p>
          ) : null}

          {currentChapter ? (
            <div>
              <h3>{currentChapter.title}</h3>
              <p>
                <strong>目标：</strong>
                {currentChapter.goal}
              </p>
              <p>
                <strong>示例：</strong>
                <code>{currentChapter.example}</code>
              </p>
              <p>
                <strong>练习：</strong>
                {currentChapter.exercise}
                {currentChapter.exercise_kind === 'open' ? '（开放题，不自动判分）' : ''}
              </p>
              <form onSubmit={answerForm.handleSubmit(onSubmitAnswer)} noValidate>
                <div className="row">
                  <label htmlFor="learn-answer">作答</label>
                  <textarea id="learn-answer" rows={2} {...answerForm.register('answer')} />
                  {answerForm.formState.errors.answer ? (
                    <p className="error" role="alert">{answerForm.formState.errors.answer.message}</p>
                  ) : null}
                </div>
                {answer.isError ? (
                  <p className="error" role="alert">
                    {answer.error instanceof Error ? answer.error.message : '提交失败'}
                  </p>
                ) : null}
                <button type="submit" disabled={answer.isPending || data.status === 'material_changed'}>
                  {answer.isPending ? '判题中…' : '提交答案'}
                </button>
              </form>
              {feedbackView ? (
                <div className="note-receipt" role="status">
                  <p>
                    {feedbackView.correct === true ? '✔ 回答正确。' : feedbackView.correct === false ? '✘ 回答不正确。' : 'ℹ 已记录。'}
                    {feedbackView.feedback}
                  </p>
                </div>
              ) : null}
              <div className="actions" style={{ marginTop: 12 }}>
                <button
                  type="button"
                  className="secondary"
                  disabled={progress.isPending}
                  onClick={() => progress.mutate({ action: 'skip' })}
                >
                  跳过本课节
                </button>
                <button
                  type="button"
                  className="secondary"
                  disabled={progress.isPending}
                  onClick={() => progress.mutate({ action: 'restudy', chapter_id: currentChapter.chapter_id })}
                >
                  重学本课节
                </button>
                <button
                  type="button"
                  className="secondary"
                  disabled={progress.isPending}
                  onClick={() => progress.mutate({ action: 'complete' })}
                >
                  标记完成
                </button>
              </div>
            </div>
          ) : (
            <p role="status">✔ 本课程已完成，可重学任一课节。</p>
          )}

          <h3>学习历史（只增不减）</h3>
          <ul className="muted">
            {data.progress.attempts.map((attempt) => (
              <li key={attempt.attempt_no}>
                第 {attempt.attempt_no} 次 ・ {attempt.chapter_id} ・{' '}
                {attempt.correct === true ? '正确' : attempt.correct === false ? '错误' : '已记录'} ・{' '}
                {attempt.answer}
              </li>
            ))}
            {data.progress.attempts.length === 0 ? <li>暂无作答记录</li> : null}
          </ul>

          <h3>替换教材（换版需确认映射）</h3>
          <div className="row">
            <label htmlFor="learn-swap">新材料内容（.ipynb/.md 文本）</label>
            <textarea id="learn-swap" rows={3} value={swapText} onChange={(e) => setSwapText(e.target.value)} />
          </div>
          {replaceMaterial.isError ? (
            <p className="error" role="alert">
              {replaceMaterial.error instanceof Error ? replaceMaterial.error.message : '换版失败'}
            </p>
          ) : null}
          <button
            type="button"
            className="secondary"
            disabled={!swapText.trim() || replaceMaterial.isPending}
            onClick={() =>
              replaceMaterial.mutate(
                {
                  filename: data.material_name.endsWith('.ipynb') ? 'material.ipynb' : 'material.md',
                  content: swapText,
                },
                { onSuccess: () => setSwapText('') },
              )
            }
          >
            提交换版
          </button>
        </div>
      ) : null}
    </div>
  );
}
