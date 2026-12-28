/* Atlas W12 PWA Service Worker：静态外壳缓存 + 严格绕过纪律（§M12）。
 *
 * 绕过（绝不缓存、绝不代答）：/api/*（含成果下载、审批、事件流）、
 * /livez、/readyz、一切非 GET 请求、跨源请求。
 * 缓存：仅静态外壳（导航回退与静态资源），缓存内绝不出现私人响应。
 * 离线：导航回退到外壳缓存，应用内展示离线提示；禁止排队发送批准。
 */
const SHELL_CACHE = 'atlas-shell-v1';
const SHELL_ASSETS = [
  '/',
  '/index.html',
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((key) => key !== SHELL_CACHE).map((key) => caches.delete(key))),
      )
      .then(() => self.clients.claim()),
  );
});

/* 绕过判定：API / 健康检查 / 事件流 / 非 GET / 跨源一律直连网络。 */
function mustBypass(url, request) {
  if (request.method !== 'GET') return true;
  if (url.origin !== self.location.origin) return true;
  const path = url.pathname;
  if (path.startsWith('/api/')) return true;
  if (path === '/livez' || path === '/readyz') return true;
  return false;
}

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (mustBypass(url, event.request)) return;
  if (event.request.mode === 'navigate') {
    // 导航：网络优先，离线回退外壳缓存（应用内展示离线提示）
    event.respondWith(
      fetch(event.request)
        .then((response) => {
          const copy = response.clone();
          caches
            .open(SHELL_CACHE)
            .then((cache) => cache.put('/index.html', copy))
            .catch(() => {});
          return response;
        })
        .catch(() =>
          caches.match('/index.html').then((cached) => cached || caches.match('/')),
        ),
    );
    return;
  }
  // 静态资源：缓存优先，构建产物（/assets/）回填缓存
  event.respondWith(
    caches.match(event.request).then(
      (cached) =>
        cached ||
        fetch(event.request).then((response) => {
          if (response.ok && url.pathname.startsWith('/assets/')) {
            const copy = response.clone();
            caches
              .open(SHELL_CACHE)
              .then((cache) => cache.put(event.request, copy))
              .catch(() => {});
          }
          return response;
        }),
    ),
  );
});
