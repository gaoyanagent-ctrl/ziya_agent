/* 版本冲突测试（W12 §M12）：409 VERSION_CONFLICT → 提示并展示最新内容。 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { TaskDetailPage } from '../pages/TaskDetailPage';
import { renderPage } from './helpers';

describe('版本冲突处理', () => {
  it('命令返回 409 时展示冲突横幅且不显示原始报错', async () => {
    const { server } = await import('../mocks/server');
    const { http, HttpResponse } = await import('msw');
    server.use(
      http.post('/api/v1/tasks/:taskId/commands', () =>
        HttpResponse.json(
          {
            code: 'VERSION_CONFLICT',
            message: '任务版本已变化',
            trace_id: 'mock',
            retryable: false,
            details: { current_version: 2 },
          },
          { status: 409 },
        ),
      ),
    );
    const user = userEvent.setup();
    renderPage(<TaskDetailPage />, '/tasks/abc', '/tasks/:taskId');
    await waitFor(() => screen.getByRole('button', { name: '取消' }));
    await user.click(screen.getByRole('button', { name: '取消' }));

    await waitFor(() => {
      expect(screen.getByText(/版本冲突/)).toBeInTheDocument();
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
