/* Markdown 安全渲染测试（W12 §M12：禁用原始 HTML、链接协议白名单）。 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Markdown, safeHref } from '../components/Markdown';

describe('Markdown 安全渲染', () => {
  it('原始 HTML 以纯文本呈现，绝不生成脚本元素', () => {
    const { container } = render(
      <Markdown source={'<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>'} />,
    );
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getAllByText(/alert\(1\)/).length).toBe(2);
    expect(container.innerHTML).not.toContain('<script');
  });

  it('javascript: 链接降级为纯文本，不生成 <a>', () => {
    const { container } = render(<Markdown source={'[点我](javascript:alert(1))'} />);
    expect(container.querySelector('a')).toBeNull();
    expect(screen.getByText('点我')).toBeInTheDocument();
  });

  it('data: 与相对地址同样不作为链接', () => {
    const { container } = render(
      <Markdown source={'[a](data:text/html,x) [b](/relative)'} />,
    );
    expect(container.querySelector('a')).toBeNull();
  });

  it('https 链接保留并带 rel=noopener', () => {
    render(<Markdown source={'[官方文档](https://docs.example.com/guide)'} />);
    const link = screen.getByRole('link', { name: '官方文档' });
    expect(link).toHaveAttribute('href', 'https://docs.example.com/guide');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('safeHref 白名单：仅 http/https/mailto 绝对地址', () => {
    expect(safeHref('https://example.com')).toBe('https://example.com');
    expect(safeHref('http://example.com')).toBe('http://example.com');
    expect(safeHref('mailto:a@b.com')).toBe('mailto:a@b.com');
    expect(safeHref('javascript:alert(1)')).toBeNull();
    expect(safeHref('file:///etc/passwd')).toBeNull();
    expect(safeHref('/relative')).toBeNull();
    expect(safeHref('')).toBeNull();
  });

  it('行内与块级子集正常渲染', () => {
    const { container } = render(
      <Markdown source={'# 标题\n\n**加粗** 与 `代码`\n\n- 项目一\n- 项目二'} />,
    );
    expect(screen.getByRole('heading', { name: '标题' })).toBeInTheDocument();
    expect(screen.getByText('加粗')).toBeInTheDocument();
    expect(container.querySelectorAll('ul li').length).toBe(2);
  });
});
