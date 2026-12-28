/* 模型配置页测试（W16）：供应商列表/校验/创建、删除二次确认、
 * 路由保存、路由日志渲染、诚实说明。 */

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { resetModelState } from '../mocks/handlers';
import { ModelsPage } from '../pages/ModelsPage';
import { renderPage } from './helpers';

beforeEach(() => {
  resetModelState();
  sessionStorage.setItem('atlas_csrf_token', 'test-csrf');
});

describe('ModelsPage', () => {
  it('渲染供应商列表（含诚实标记）', async () => {
    renderPage(<ModelsPage />, '/models');
    await waitFor(() => {
      expect(screen.getAllByText('spark').length).toBeGreaterThan(0);
    });
    expect(screen.getAllByText('commercial-sim').length).toBeGreaterThan(0);
    expect(screen.getAllByText('私有出口').length).toBeGreaterThan(0);
    expect(screen.getAllByText('模拟器').length).toBeGreaterThan(0);
    // 密钥只出现路径
    expect(screen.getByText('~/.codex/emerald.key')).toBeInTheDocument();
  });

  it('非法供应商 id 被 Zod 拦截', async () => {
    const user = userEvent.setup();
    renderPage(<ModelsPage />, '/models');
    await waitFor(() => screen.getByLabelText('供应商 id'));
    await user.type(screen.getByLabelText('供应商 id'), 'Bad Id');
    await user.type(screen.getByLabelText(/base_url/), 'https://new.example.com');
    await user.type(screen.getByLabelText(/模型 id/), 'model-x');
    await user.click(screen.getByRole('button', { name: '创建供应商' }));
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('小写字母');
    });
  });

  it('创建供应商后出现在列表', async () => {
    const user = userEvent.setup();
    renderPage(<ModelsPage />, '/models');
    await waitFor(() => screen.getByLabelText('供应商 id'));
    await user.type(screen.getByLabelText('供应商 id'), 'test-new');
    await user.type(screen.getByLabelText(/base_url/), 'https://new.example.com');
    await user.type(screen.getByLabelText(/模型 id/), 'model-x');
    await user.click(screen.getByRole('button', { name: '创建供应商' }));
    await waitFor(() => {
      expect(screen.getAllByText('test-new').length).toBeGreaterThan(0);
    });
  });

  it('删除需要二次确认', async () => {
    const user = userEvent.setup();
    renderPage(<ModelsPage />, '/models');
    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: '删除' }).length).toBeGreaterThan(0);
    });
    await user.click(screen.getAllByRole('button', { name: '删除' })[0]);
    expect(screen.getByRole('button', { name: '确认删除？' })).toBeInTheDocument();
  });

  it('保存用途路由（供应商联动模型下拉）', async () => {
    const user = userEvent.setup();
    renderPage(<ModelsPage />, '/models');
    await waitFor(() => screen.getByLabelText('供应商 id'));
    await waitFor(() => {
      const providerSelect = screen.getByLabelText('供应商') as HTMLSelectElement;
      expect(providerSelect.innerHTML).toContain('spark');
    });
    await user.selectOptions(screen.getByLabelText('供应商'), 'spark');
    await waitFor(() => {
      const modelSelect = screen.getByLabelText(/模型（可留空自动）/) as HTMLSelectElement;
      expect(modelSelect.innerHTML).toContain('emerald');
    });
    await user.selectOptions(screen.getByLabelText(/模型（可留空自动）/), 'emerald');
    await user.click(screen.getByRole('button', { name: '保存路由' }));
    await waitFor(() => {
      expect(screen.getAllByText('（自动）').length).toBeGreaterThan(0);
    });
    // 路由表显示 chat → spark → emerald
    expect(screen.getAllByText('emerald').length).toBeGreaterThan(1);
  });

  it('渲染路由日志与诚实说明', async () => {
    renderPage(<ModelsPage />, '/models');
    await waitFor(() => {
      expect(screen.getByText(/ATLAS_SPARK_CONTRACT/)).toBeInTheDocument();
    });
    expect(screen.getByText(/密钥只以文件路径/)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(/2026-12-28T02:00:00/)).toBeInTheDocument();
    });
  });
});
