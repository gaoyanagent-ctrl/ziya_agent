/* 知识页测试（W12 + E02 口径）：受限引用隔离、引用格式、笔记确认入库回执。 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { KnowledgePage } from '../pages/KnowledgePage';
import { renderPage } from './helpers';

describe('KnowledgePage', () => {
  it('检索结果区分正常命中与受限引用', async () => {
    const user = userEvent.setup();
    renderPage(<KnowledgePage />, '/knowledge');

    await waitFor(() => screen.getByLabelText('关键词'));
    await user.type(screen.getByLabelText('关键词'), 'frp');
    const projectSelect = screen.getByLabelText('项目') as HTMLSelectElement;
    await waitFor(() => {
      expect(projectSelect.options.length).toBe(2);
    });
    await user.selectOptions(projectSelect, '33333333-3333-4333-8333-333333333333');
    await user.click(screen.getByRole('button', { name: '检索' }));

    await waitFor(() => {
      expect(screen.getByText('frp 部署笔记')).toBeInTheDocument();
    });
    // 受限引用：展示存在性但标注受限
    expect(screen.getByText('机密合同（受限）')).toBeInTheDocument();
    expect(screen.getByText('受限')).toBeInTheDocument();
    // 引用格式 kb:// 可见
    expect(screen.getAllByText(/kb:\/\/personal\//).length).toBeGreaterThanOrEqual(2);
  });

  it('检索关键词为空时 Zod 拦截', async () => {
    const user = userEvent.setup();
    renderPage(<KnowledgePage />, '/knowledge');
    await waitFor(() => screen.getByLabelText('关键词'));
    const projectSelect = screen.getByLabelText('项目') as HTMLSelectElement;
    await waitFor(() => {
      expect(projectSelect.options.length).toBe(2);
    });
    await user.selectOptions(projectSelect, '33333333-3333-4333-8333-333333333333');
    await user.click(screen.getByRole('button', { name: '检索' }));
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('请输入检索关键词');
    });
  });

  it('笔记保存后确认入库并展示收件箱回执', async () => {
    const user = userEvent.setup();
    renderPage(<KnowledgePage />, '/knowledge');

    await user.type(screen.getByLabelText('标题'), '演示笔记');
    await user.type(screen.getByLabelText(/正文/), '这是一条演示笔记。');
    await user.click(screen.getByRole('button', { name: '保存并确认入库' }));

    await waitFor(() => {
      expect(screen.getByText(/已进入收件箱，等待人工整理/)).toBeInTheDocument();
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
