/* 首页测试（W12）：今日概览、待办、快捷入口。 */

import { screen, waitFor } from '@testing-library/react';
import { HomePage } from '../pages/HomePage';
import { renderPage } from './helpers';

describe('HomePage', () => {
  it('渲染进行中任务与未读通知概览', async () => {
    renderPage(<HomePage />, '/');
    await waitFor(() => {
      expect(screen.getByText('整理本周 LangGraph 官方文档变化并附出处')).toBeInTheDocument();
    });
    expect(screen.getByText('未读通知')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '发起对话任务' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '查知识 / 记笔记' })).toBeInTheDocument();
  });

  it('展示服务状态卡片（健康检查失败不致页面崩溃）', async () => {
    renderPage(<HomePage />, '/');
    await waitFor(() => {
      expect(screen.getByText('服务状态')).toBeInTheDocument();
    });
  });
});
