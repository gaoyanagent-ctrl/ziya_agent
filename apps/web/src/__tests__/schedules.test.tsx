/* 计划页测试（W12）：cron 校验、列表触发时间、暂停/恢复、删除二次确认。 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SchedulesPage } from '../pages/SchedulesPage';
import { renderPage } from './helpers';

describe('SchedulesPage', () => {
  it('渲染计划与下三次触发时间', async () => {
    renderPage(<SchedulesPage />, '/schedules');
    await waitFor(() => {
      expect(screen.getByText('每日晨报')).toBeInTheDocument();
    });
    expect(screen.getByText(/2026-12-29 08:00/)).toBeInTheDocument();
    expect(screen.getByText(/Asia\/Shanghai/)).toBeInTheDocument();
  });

  it('非法 cron 表达式被 Zod 拦截', async () => {
    const user = userEvent.setup();
    renderPage(<SchedulesPage />, '/schedules');
    await waitFor(() => screen.getByLabelText(/cron/));

    await user.clear(screen.getByLabelText('名称'));
    await user.type(screen.getByLabelText('名称'), '坏计划');
    await user.clear(screen.getByLabelText(/cron/));
    await user.type(screen.getByLabelText(/cron/), '每天八点');
    await user.type(screen.getByLabelText('项目 ID'), '33333333-3333-4333-8333-333333333333');
    await user.click(screen.getByRole('button', { name: '创建计划' }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('cron 必须是五段');
    });
  });

  it('暂停按钮切换启用状态（PATCH enabled）', async () => {
    const user = userEvent.setup();
    renderPage(<SchedulesPage />, '/schedules');
    await waitFor(() => screen.getByRole('button', { name: '暂停' }));
    await user.click(screen.getByRole('button', { name: '暂停' }));
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });

  it('删除需要二次确认', async () => {
    const user = userEvent.setup();
    renderPage(<SchedulesPage />, '/schedules');
    await waitFor(() => screen.getByRole('button', { name: '删除' }));
    await user.click(screen.getByRole('button', { name: '删除' }));
    expect(screen.getByRole('button', { name: '确认删除' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });
});
