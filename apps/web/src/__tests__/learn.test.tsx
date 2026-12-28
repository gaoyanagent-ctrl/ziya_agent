/* 学习页测试（W14）：导入校验、判题反馈与进度推进、诚实标记。 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { LearnPage } from '../pages/LearnPage';
import { renderPage } from './helpers';

async function selectProject(user: ReturnType<typeof userEvent.setup>, label: string) {
  const select = screen.getByLabelText(label) as HTMLSelectElement;
  await waitFor(() => {
    expect(select.options.length).toBe(2);
  });
  await user.selectOptions(select, '33333333-3333-4333-8333-333333333333');
}

describe('LearnPage', () => {
  it('导入表单 Zod 校验（文件名与内容必填）', async () => {
    const user = userEvent.setup();
    renderPage(<LearnPage />, '/learn');
    await waitFor(() => screen.getByLabelText('材料名'));

    await user.type(screen.getByLabelText('材料名'), '测试材料');
    await user.clear(screen.getByLabelText(/文件名/));
    await user.type(screen.getByLabelText(/文件名/), 'notes.txt');
    await user.click(screen.getByRole('button', { name: '导入材料' }));

    await waitFor(() => {
      expect(screen.getAllByRole('alert').length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText('仅支持 .md 与 .ipynb')).toBeInTheDocument();
    });
  });

  it('导入成功后课程出现在列表（自动携带幂等键）', async () => {
    const user = userEvent.setup();
    renderPage(<LearnPage />, '/learn');
    await waitFor(() => screen.getByLabelText('材料名'));

    await selectProject(user, '项目');
    await user.type(screen.getByLabelText('材料名'), 'Python 入门');
    await user.type(screen.getByLabelText(/材料内容/), '## 第一章\n目标：x');
    await user.click(screen.getByRole('button', { name: '导入材料' }));

    await waitFor(() => {
      expect(screen.getByText('我的课程')).toBeInTheDocument();
      expect(screen.getAllByText('继续学习').length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('判题：答错有反馈（附参考答案），答对推进进度', async () => {
    const user = userEvent.setup();
    renderPage(<LearnPage />, '/learn');
    await waitFor(() => screen.getByRole('button', { name: '继续学习' }));
    await user.click(screen.getByRole('button', { name: '继续学习' }));

    await waitFor(() => screen.getByLabelText('作答'));
    expect(screen.getByText(/绝不自动执行代码/)).toBeInTheDocument();

    await user.type(screen.getByLabelText('作答'), '512');
    await user.click(screen.getByRole('button', { name: '提交答案' }));
    await waitFor(() => {
      expect(screen.getByText(/回答不正确。参考答案：1024/)).toBeInTheDocument();
    });

    await user.type(screen.getByLabelText('作答'), '1024');
    await user.click(screen.getByRole('button', { name: '提交答案' }));
    await waitFor(() => {
      expect(screen.getByText(/回答正确/)).toBeInTheDocument();
    });
    // 推进到第二章
    expect(screen.getByText('第二章 条件与循环')).toBeInTheDocument();
  });
});
