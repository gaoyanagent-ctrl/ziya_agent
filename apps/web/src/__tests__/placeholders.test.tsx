/* 诚实占位页测试（W12）：学习/技能/模型页不虚构后端状态。 */

import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { LearnPage, ModelsPage, SkillsPage } from '../pages/PlaceholderPages';
import { renderPage } from './helpers';

describe('诚实占位页', () => {
  it('学习页标注未接入并说明 W14 计划', () => {
    renderPage(<LearnPage />, '/learn');
    expect(screen.getByText('未接入')).toBeInTheDocument();
    expect(screen.getByText(/W14/)).toBeInTheDocument();
  });

  it('技能页标注未接入', () => {
    renderPage(<SkillsPage />, '/skills');
    expect(screen.getByText('未接入')).toBeInTheDocument();
  });

  it('模型页标注未接入并指向 W13 契约测试', () => {
    renderPage(<ModelsPage />, '/models');
    expect(screen.getByText('未接入')).toBeInTheDocument();
    expect(screen.getByText(/ATLAS_SPARK_CONTRACT/)).toBeInTheDocument();
  });
});
