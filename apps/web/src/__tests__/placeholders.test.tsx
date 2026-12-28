/* 诚实占位页测试（W12）：技能页不虚构后端状态；模型页已于 W16 真实接入。 */

import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { SkillsPage } from '../pages/PlaceholderPages';
import { renderPage } from './helpers';

describe('诚实占位页', () => {
  it('技能页标注未接入', () => {
    renderPage(<SkillsPage />, '/skills');
    expect(screen.getByText('未接入')).toBeInTheDocument();
  });
});
