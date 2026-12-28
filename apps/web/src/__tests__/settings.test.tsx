/* 设置页测试（W12）：服务健康、设备会话吊销二次确认、通知标记已读。 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SettingsPage } from '../pages/SettingsPage';
import { renderPage } from './helpers';

describe('SettingsPage', () => {
  it('渲染服务健康与集成状态', async () => {
    renderPage(<SettingsPage />, '/settings');
    await waitFor(() => {
      expect(screen.getByText('0.1.0')).toBeInTheDocument();
    });
    // 执行器离线（fixtures：executor=false）→ 状态徽章显示失败
    expect(screen.getAllByText('失败').length).toBe(1);
  });

  it('吊销非当前设备需要二次确认', async () => {
    const user = userEvent.setup();
    renderPage(<SettingsPage />, '/settings');
    await waitFor(() => screen.getByText('phone'));

    const revokeButtons = screen.getAllByRole('button', { name: '吊销' });
    expect(revokeButtons.length).toBe(1); // 当前设备的吊销按钮禁用，但仅 phone 可点
    await user.click(revokeButtons[0]);
    expect(screen.getByRole('button', { name: '确认吊销' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '确认吊销' }));
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });

  it('通知可标记已读', async () => {
    const user = userEvent.setup();
    renderPage(<SettingsPage />, '/settings');
    await waitFor(() => screen.getByRole('button', { name: '标记已读' }));
    await user.click(screen.getByRole('button', { name: '标记已读' }));
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: '标记已读' })).not.toBeInTheDocument();
    });
  });
});
