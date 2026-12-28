/* 离线提示（W12 §M12：离线只展示离线提示，禁止排队发送批准）。 */

import { useOnlineStatus } from '../hooks/useOnlineStatus';

export function OfflineBanner() {
  const online = useOnlineStatus();
  if (online) return null;
  return (
    <div className='offline-banner' role='status'>
      <span aria-hidden='true'>⚠</span> 当前离线：仅展示缓存内容，操作不可用；批准不可离线提交，恢复网络后请刷新。
    </div>
  );
}
