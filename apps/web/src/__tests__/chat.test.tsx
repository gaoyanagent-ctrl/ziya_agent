/* 对话页测试（W12 / W19）：Zod 校验、提交创建任务、会话区渲染、
 * 跟进携带 conversation_id、诚实标记展示（MSW 模拟后端）。 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ChatPage } from '../pages/ChatPage';
import { renderPage } from './helpers';

const ROOT = '11111111-1111-4111-8111-111111111111';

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

  it('展示模型服务状态与诚实说明（W19 多轮已接入）', async () => {
    renderPage(<ChatPage />, '/chat');
    await waitFor(() => {
      expect(screen.getByText(/模型服务/)).toBeInTheDocument();
    });
    expect(screen.getByText(/W19 多轮对话已接入/)).toBeInTheDocument();
  });

  it('会话区渲染用户/助手消息对（W19）', async () => {
    renderPage(<ChatPage />, '/chat?c=' + ROOT);
    await waitFor(() => {
      expect(screen.getByText('你好，介绍一下你自己')).toBeInTheDocument();
    });
    expect(screen.getByText('你好，我是 ziya。')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '新对话' })).toBeInTheDocument();
  });

  it('跟进消息携带 conversation_id 且留在对话页', async () => {
    const user = userEvent.setup();
    const { server } = await import('../mocks/server');
    const { http, HttpResponse } = await import('msw');
    const { taskFixture } = await import('../mocks/handlers');
    let body: Record<string, unknown> | null = null;
    server.use(
      http.post('/api/v1/tasks', async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...taskFixture, status: 'QUEUED' }, { status: 202 });
      }),
    );
    renderPage(<ChatPage />, '/chat?c=' + ROOT);
    await waitFor(() => {
      expect(screen.getByText('你好，介绍一下你自己')).toBeInTheDocument();
    });

    await user.type(screen.getByLabelText('跟进消息'), '我刚才问了什么？');
    await user.click(screen.getByRole('button', { name: '发送' }));

    await waitFor(() => {
      expect(body).not.toBeNull();
    });
    expect(body?.['conversation_id']).toBe(ROOT);
    expect(body?.['kind']).toBe('chat');
    expect(body?.['goal']).toBe('我刚才问了什么？');
  });

  it('勾选联网搜索后提交携带 web.public.read 授权（W20）', async () => {
    const user = userEvent.setup();
    const { server } = await import('../mocks/server');
    const { http, HttpResponse } = await import('msw');
    const { taskFixture } = await import('../mocks/handlers');
    let body: Record<string, unknown> | null = null;
    server.use(
      http.post('/api/v1/tasks', async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...taskFixture, status: 'QUEUED' }, { status: 202 });
      }),
    );
    renderPage(<ChatPage />, '/chat');

    await user.type(screen.getByLabelText('目标'), '帮我查一下今天的新闻');
    await user.click(screen.getByLabelText(/允许本次对话联网搜索/));
    await user.click(screen.getByRole('button', { name: '提交任务' }));

    await waitFor(() => {
      expect(body).not.toBeNull();
    });
    expect(body?.['requested_scopes']).toEqual(['web.public.read']);
    expect(body?.['kind']).toBe('chat');
  });

  it('未勾选联网搜索时不携带 requested_scopes（W20）', async () => {
    const user = userEvent.setup();
    const { server } = await import('../mocks/server');
    const { http, HttpResponse } = await import('msw');
    const { taskFixture } = await import('../mocks/handlers');
    let body: Record<string, unknown> | null = null;
    server.use(
      http.post('/api/v1/tasks', async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...taskFixture, status: 'QUEUED' }, { status: 202 });
      }),
    );
    renderPage(<ChatPage />, '/chat');

    await user.type(screen.getByLabelText('目标'), '帮我写一首诗');
    await user.click(screen.getByRole('button', { name: '提交任务' }));

    await waitFor(() => {
      expect(body).not.toBeNull();
    });
    expect(body?.['requested_scopes']).toBeUndefined();
  });
});
