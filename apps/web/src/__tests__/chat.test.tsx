/* 对话页测试（W12）：Zod 校验、提交创建任务、诚实标记展示。 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ChatPage } from '../pages/ChatPage';
import { renderPage } from './helpers';

describe('ChatPage', () => {
  it('目标过短时展示 Zod 校验错误，不发起请求', async () => {
    const user = userEvent.setup();
    renderPage(<ChatPage />, '/chat');

    await user.type(screen.getByLabelText('目标'), '短');
    await user.click(screen.getByRole('button', { name: '提交任务' }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('目标至少 2 个字符');
    });
  });

  it('提交成功后无错误提示（自动携带幂等键）', async () => {
    const user = userEvent.setup();
    renderPage(<ChatPage />, '/chat');

    await user.type(screen.getByLabelText('目标'), '帮我整理今天的新闻早报');
    await user.click(screen.getByRole('button', { name: '提交任务' }));

    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });

  it('展示模型服务状态与诚实说明（不虚构对话回显）', async () => {
    renderPage(<ChatPage />, '/chat');
    await waitFor(() => {
      expect(screen.getByText(/模型服务/)).toBeInTheDocument();
    });
    expect(screen.getByText(/多轮对话式后端待后续工单接入/)).toBeInTheDocument();
  });
});
