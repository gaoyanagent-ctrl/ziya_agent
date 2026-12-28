/* 安全 Markdown 渲染（W12 §M12：禁用原始 HTML，清洗链接；应用拒绝内联执行生成内容）。
 *
 * 实现口径：解析 Markdown 子集为 React 元素——全部文本经 JSX 插值（天然转义），
 * 绝不使用 innerHTML / dangerouslySetInnerHTML；原始 HTML 以纯文本呈现。
 * 链接白名单：仅 http/https/mailto 绝对地址；其余（javascript:、data:、相对地址）
 * 降级为纯文本，不生成 <a>。
 */

import { createElement, type ReactNode } from 'react';

const SAFE_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);

function safeHref(href: string): string | null {
  const trimmed = href.trim();
  if (!trimmed) return null;
  try {
    const url = new URL(trimmed);
    return SAFE_PROTOCOLS.has(url.protocol) ? trimmed : null;
  } catch {
    return null; // 相对地址与非法地址一律不作为链接
  }
}

/** 行内解析：**粗体**、*斜体*、`代码`、[文本](地址)。其余按原文输出。 */
function renderInline(text: string, keyBase: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let rest = text;
  let index = 0;
  while (rest.length > 0) {
    index = 0;
    let matched = false;
    // 链接 [文本](地址)
    const linkMatch = /^\[([^\]]*)\]\(([^)\s]*)\)/.exec(rest);
    if (linkMatch) {
      const [, label, href] = linkMatch;
      const href_ = safeHref(href);
      if (href_) {
        nodes.push(
          <a key={keyBase + '-a' + index} href={href_} target='_blank' rel='noopener noreferrer'>
            {renderInline(label, keyBase + '-al' + index)}
          </a>,
        );
      } else {
        nodes.push(<span key={keyBase + '-pl' + index}>{label}</span>);
      }
      rest = rest.slice(linkMatch[0].length);
      matched = true;
      index += 1;
    }
    if (!matched) {
      const codeMatch = /^`([^`]+)`/.exec(rest);
      if (codeMatch) {
        nodes.push(<code key={keyBase + '-c' + index}>{codeMatch[1]}</code>);
        rest = rest.slice(codeMatch[0].length);
        matched = true;
      }
    }
    if (!matched) {
      const boldMatch = /^\*\*([^*]+)\*\*/.exec(rest);
      if (boldMatch) {
        nodes.push(<strong key={keyBase + '-b' + index}>{boldMatch[1]}</strong>);
        rest = rest.slice(boldMatch[0].length);
        matched = true;
      }
    }
    if (!matched) {
      const emMatch = /^\*([^*]+)\*/.exec(rest);
      if (emMatch) {
        nodes.push(<em key={keyBase + '-e' + index}>{emMatch[1]}</em>);
        rest = rest.slice(emMatch[0].length);
        matched = true;
      }
    }
    if (!matched) {
      // 累积普通文本（至下一个行内标记；从 1 起查找，避免未成对标记死循环）
      let cut = rest.length;
      for (const marker of ['`', '*', '[']) {
        const at = rest.indexOf(marker, 1);
        if (at !== -1 && at < cut) cut = at;
      }
      nodes.push(rest.slice(0, cut));
      rest = rest.slice(cut);
    }
    index += 1;
  }
  return nodes;
}

/** 块级解析：围栏代码、列表（- / 1.）、标题（#..####）、段落。 */
export function renderMarkdown(source: string): ReactNode[] {
  const lines = (source ?? '').split(/\r?\n/);
  const blocks: ReactNode[] = [];
  let paragraph: string[] = [];
  let listItems: string[] = [];
  let listOrdered = false;
  let codeLines: string[] | null = null;
  let key = 0;

  const flushParagraph = () => {
    if (paragraph.length === 0) return;
    const text = paragraph.join('\n');
    paragraph = [];
    blocks.push(<p key={'p' + key++}>{renderInline(text, 'p' + key)}</p>);
  };
  const flushList = () => {
    if (listItems.length === 0) return;
    const items = listItems;
    listItems = [];
    const children = items.map((item, i) => <li key={'li' + key + '-' + i}>{renderInline(item, 'li' + key + '-' + i)}</li>);
    blocks.push(
      listOrdered ? (
        <ol key={'ol' + key++}>{children}</ol>
      ) : (
        <ul key={'ul' + key++}>{children}</ul>
      ),
    );
  };

  for (const line of lines) {
    if (codeLines) {
      if (line.trim().startsWith('```')) {
        blocks.push(
          <pre key={'pre' + key++}>
            <code>{codeLines.join('\n')}</code>
          </pre>,
        );
        codeLines = null;
      } else {
        codeLines.push(line);
      }
      continue;
    }
    if (line.trim().startsWith('```')) {
      flushParagraph();
      flushList();
      codeLines = [];
      continue;
    }
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      flushParagraph();
      flushList();
      const level = Math.min(heading[1].length + 2, 6); // 标题层级下沉，避免与页面标题冲突
      blocks.push(
        createElement(
          'h' + level,
          { key: 'h' + key++ },
          renderInline(heading[2], 'h' + key),
        ),
      );
      continue;
    }
    const unordered = /^[-*]\s+(.*)$/.exec(line);
    if (unordered) {
      flushParagraph();
      if (listItems.length > 0 && listOrdered) flushList();
      listOrdered = false;
      listItems.push(unordered[1]);
      continue;
    }
    const ordered = /^\d+[.)]\s+(.*)$/.exec(line);
    if (ordered) {
      flushParagraph();
      if (listItems.length > 0 && !listOrdered) flushList();
      listOrdered = true;
      listItems.push(ordered[1]);
      continue;
    }
    if (line.trim() === '') {
      flushParagraph();
      flushList();
      continue;
    }
    flushList();
    paragraph.push(line);
  }
  if (codeLines) {
    blocks.push(
      <pre key={'pre' + key++}>
        <code>{codeLines.join('\n')}</code>
      </pre>,
    );
  }
  flushParagraph();
  flushList();
  return blocks;
}

export function Markdown({ source }: { source: string }) {
  return <div className='markdown'>{renderMarkdown(source)}</div>;
}

export { safeHref };
