/* 离线纪律测试（W12 §M12）：离线展示提示；审批离线时禁止提交。 */

import { screen, waitFor } from '@testing-library/react';
import { OfflineBanner } from '../components/OfflineBanner';
import { TaskDetailPage } from '../pages/TaskDetailPage';
import { renderPage } from './helpers';

describe('离线行为', () => {
  afterEach(() => {
    // 恢复在线状态，避免影响其他用例
    Object.defineProperty(navigator, 'onLine', { value: true, configurable: true });
    window.dispatchEvent(new Event('online'));
  });

  it('离线时展示离线提示，批准/拒绝按钮禁用', async () => {
    Object.defineProperty(navigator, 'onLine', { value: false, configurable: true });
    renderPage(<TaskDetailPage />, '/tasks/abc', '/tasks/:taskId');

    await waitFor(() => screen.getByRole('button', { name: '批准' }));
    // 横幅在应用布局中渲染；此处直接渲染组件验证离线提示存在
    const { container } = renderPage(<OfflineBanner />, '/');
    expect(container.querySelector('.offline-banner')).not.toBeNull();
    expect(screen.getByRole('button', { name: '批准' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '拒绝' })).toBeDisabled();
  });

  it('在线时批准按钮可用', async () => {
    renderPage(<TaskDetailPage />, '/tasks/abc', '/tasks/:taskId');
    await waitFor(() => {
      expect(screen.getByRole('button', { name: '批准' })).toBeEnabled();
    });
    const { container } = renderPage(<OfflineBanner />, '/');
    expect(container.querySelector('.offline-banner')).toBeNull();
  });
});
