/* 计划页（W12 §M12）：定时计划列表（下三次触发 + 时区）+ 新建/编辑（RHF+Zod，
 * cron 五段校验）+ 暂停/恢复 + 删除二次确认。 */

import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import {
  useCreateSchedule,
  useDeleteSchedule,
  useSchedules,
  useUpdateSchedule,
  type ScheduleItem,
} from '../api/hooks';
import { PageState } from '../components/PageState';

/* cron 五段（分 时 日 月 周）：允许数字、*、/、,、- 组合；不做完整日历语义校验
 * （以后端调度器为准，这里拦截明显笔误）。 */
const CRON_FIELD = /^[0-9*/,-]+$/;
const scheduleSchema = z.object({
  name: z.string().min(1, '名称必填').max(100, '名称过长'),
  project_id: z.string().min(1, '请选择项目'),
  cron_expr: z
    .string()
    .min(1, 'cron 表达式必填')
    .refine(
      (value) => value.trim().split(/\s+/).length === 5,
      'cron 必须是五段：分 时 日 月 周',
    )
    .refine(
      (value) => value.trim().split(/\s+/).every((field) => CRON_FIELD.test(field)),
      'cron 段含非法字符',
    ),
  timezone: z.string().min(1, '时区必填'),
  catchup_policy: z.enum(['catchup_latest', 'skip']),
});
type ScheduleForm = z.infer<typeof scheduleSchema>;

export function SchedulesPage() {
  const schedules = useSchedules();
  const createSchedule = useCreateSchedule();
  const updateSchedule = useUpdateSchedule();
  const deleteSchedule = useDeleteSchedule();
  const [editing, setEditing] = useState<ScheduleItem | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<ScheduleForm>({
    resolver: zodResolver(scheduleSchema),
    defaultValues: {
      name: '',
      project_id: '',
      cron_expr: '0 8 * * *',
      timezone: 'Asia/Shanghai',
      catchup_policy: 'catchup_latest',
    },
  });

  function onSubmit(values: ScheduleForm) {
    if (editing) {
      updateSchedule.mutate(
        {
          scheduleId: editing.schedule_id,
          patch: {
            name: values.name,
            cron_expr: values.cron_expr,
            timezone: values.timezone,
            catchup_policy: values.catchup_policy,
          },
        },
        { onSuccess: () => setEditing(null) },
      );
      return;
    }
    createSchedule.mutate(values as never, {
      onSuccess: () => reset(),
    });
  }

  function startEdit(item: ScheduleItem) {
    setEditing(item);
    setConfirmDeleteId(null);
    reset({
      name: item.name,
      project_id: item.project_id,
      cron_expr: item.cron_expr,
      timezone: item.timezone,
      catchup_policy: item.catchup_policy === 'skip' ? 'skip' : 'catchup_latest',
    });
  }

  const busy = createSchedule.isPending || updateSchedule.isPending;
  const error =
    schedules.error instanceof Error ? schedules.error.message : schedules.isError ? '加载失败' : null;

  return (
    <div>
      <div className="panel">
        <h2>{editing ? '编辑计划' : '新建计划'}</h2>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <div className="row inline">
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="sched-name">名称</label>
              <input id="sched-name" {...register('name')} />
              {errors.name ? <p className="error" role="alert">{errors.name.message}</p> : null}
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="sched-cron">cron（分 时 日 月 周）</label>
              <input id="sched-cron" placeholder="0 8 * * *" {...register('cron_expr')} />
              {errors.cron_expr ? (
                <p className="error" role="alert">{errors.cron_expr.message}</p>
              ) : null}
            </div>
          </div>
          <div className="row inline">
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="sched-tz">时区</label>
              <input id="sched-tz" {...register('timezone')} />
              {errors.timezone ? <p className="error" role="alert">{errors.timezone.message}</p> : null}
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="sched-catchup">错过补偿策略</label>
              <select id="sched-catchup" {...register('catchup_policy')}>
                <option value="catchup_latest">补跑最近一次</option>
                <option value="skip">跳过</option>
              </select>
            </div>
          </div>
          {!editing ? (
            <div className="row">
              <label htmlFor="sched-project">项目 ID</label>
              <input id="sched-project" placeholder="项目 UUID" {...register('project_id')} />
              {errors.project_id ? (
                <p className="error" role="alert">{errors.project_id.message}</p>
              ) : null}
            </div>
          ) : null}
          {createSchedule.isError || updateSchedule.isError ? (
            <p className="error" role="alert">
              {(createSchedule.error ?? updateSchedule.error) instanceof Error
                ? ((createSchedule.error ?? updateSchedule.error) as Error).message
                : '保存失败'}
            </p>
          ) : null}
          <button type="submit" disabled={busy}>
            {busy ? '保存中…' : editing ? '保存修改' : '创建计划'}
          </button>
          {editing ? (
            <button
              type="button"
              className="secondary"
              style={{ marginLeft: 8 }}
              onClick={() => {
                setEditing(null);
                reset();
              }}
            >
              取消编辑
            </button>
          ) : null}
        </form>
      </div>

      <div className="panel">
        <h2>计划列表</h2>
        <PageState
          loading={schedules.isLoading}
          error={error}
          empty={(schedules.data?.items.length ?? 0) === 0}
          emptyText="暂无定时计划。"
          onRetry={() => void schedules.refetch()}
        >
          <ul className="schedule-list">
            {(schedules.data?.items ?? []).map((item) => (
              <li key={item.schedule_id} className="schedule-item">
                <div>
                  <strong>{item.name}</strong>{' '}
                  <span className={item.enabled ? 'badge running' : 'badge'}>
                    {item.enabled ? '启用' : '已暂停'}
                  </span>
                  <p className="muted">
                    cron {item.cron_expr} ・ {item.timezone}
                  </p>
                  <p className="muted">
                    下三次触发：
                    {item.next_occurrences.length === 0
                      ? ' 无（表达式可能不再触发）'
                      : item.next_occurrences
                          .map((occ) => occ.local_time + '（' + occ.at_utc + ' UTC）')
                          .join(' 、 ')}
                  </p>
                </div>
                <div className="actions">
                  <button
                    type="button"
                    className="secondary"
                    disabled={updateSchedule.isPending}
                    onClick={() =>
                      updateSchedule.mutate({
                        scheduleId: item.schedule_id,
                        patch: { enabled: !item.enabled },
                      })
                    }
                  >
                    {item.enabled ? '暂停' : '恢复'}
                  </button>
                  <button type="button" className="secondary" onClick={() => startEdit(item)}>
                    编辑
                  </button>
                  {confirmDeleteId === item.schedule_id ? (
                    <>
                      <button
                        type="button"
                        className="danger"
                        disabled={deleteSchedule.isPending}
                        onClick={() => {
                          deleteSchedule.mutate(item.schedule_id, {
                            onSuccess: () => setConfirmDeleteId(null),
                          });
                        }}
                      >
                        确认删除
                      </button>
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        取消
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="danger"
                      onClick={() => setConfirmDeleteId(item.schedule_id)}
                    >
                      删除
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </PageState>
      </div>
    </div>
  );
}
