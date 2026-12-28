/* 列表与页面通用状态：加载、空态、失败、重试（W12 §M12 每个列表必备）。 */

import type { ReactNode } from 'react';

interface PageStateProps {
  loading: boolean;
  error: string | null;
  empty?: boolean;
  emptyText?: string;
  loadingText?: string;
  onRetry?: () => void;
  children: ReactNode;
}

export function PageState({
  loading,
  error,
  empty = false,
  emptyText = '暂无内容',
  loadingText = '加载中…',
  onRetry,
  children,
}: PageStateProps) {
  if (loading) {
    return (
      <p className='state-loading' aria-busy='true' role='status'>
        {loadingText}
      </p>
    );
  }
  if (error) {
    return (
      <div className='state-error' role='alert'>
        <p>
          <span aria-hidden='true'>✘</span> 加载失败：{error}
        </p>
        {onRetry ? (
          <button type='button' className='primary' onClick={onRetry}>
            重试
          </button>
        ) : null}
      </div>
    );
  }
  if (empty) {
    return <p className='state-empty'>{emptyText}</p>;
  }
  return <>{children}</>;
}
