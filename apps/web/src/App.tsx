/* 应用骨架（W12 完整版）：路由 + 顶栏导航 + 认证守卫 + 离线提示。 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { BrowserRouter, NavLink, Navigate, Route, Routes } from 'react-router';
import { AuthProvider, useAuth } from './auth';
import { OfflineBanner } from './components/OfflineBanner';
import { ChatPage } from './pages/ChatPage';
import { ModelsPage } from './pages/ModelsPage';
import { HomePage } from './pages/HomePage';
import { KnowledgePage } from './pages/KnowledgePage';
import { SkillsPage } from './pages/PlaceholderPages';
import { LearnPage } from './pages/LearnPage';
import { LoginPage } from './pages/LoginPage';
import { ProjectDetailPage } from './pages/ProjectDetailPage';
import { ProjectsPage } from './pages/ProjectsPage';
import { SchedulesPage } from './pages/SchedulesPage';
import { SettingsPage } from './pages/SettingsPage';
import { TaskDetailPage } from './pages/TaskDetailPage';
import { TasksPage } from './pages/TasksPage';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false },
    mutations: { retry: 0 },
  },
});

function RequireAuth({ children }: { children: ReactNode }) {
  const { loggedIn, checking } = useAuth();
  if (checking) return <p className="muted" style={{ padding: 24 }}>正在检查会话…</p>;
  if (!loggedIn) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

const NAV_ITEMS: Array<{ to: string; label: string; end?: boolean }> = [
  { to: '/', label: '首页', end: true },
  { to: '/tasks', label: '任务' },
  { to: '/projects', label: '项目' },
  { to: '/chat', label: '对话' },
  { to: '/knowledge', label: '知识' },
  { to: '/schedules', label: '计划' },
  { to: '/learn', label: '学习' },
  { to: '/skills', label: '技能' },
  { to: '/models', label: '模型' },
  { to: '/settings', label: '设置' },
];

function Layout({ children }: { children: ReactNode }) {
  const { loggedIn, logout } = useAuth();
  return (
    <div className="layout">
      <nav className="topbar" aria-label="主导航">
        <span className="brand">Atlas · ziya</span>
        {loggedIn ? (
          <>
            {NAV_ITEMS.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.end}>
                {item.label}
              </NavLink>
            ))}
            <button
              type="button"
              className="secondary"
              style={{ minHeight: 32, padding: '4px 10px' }}
              onClick={() => void logout()}
            >
              注销
            </button>
          </>
        ) : null}
      </nav>
      <OfflineBanner />
      {children}
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BrowserRouter>
          <Layout>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/" element={<RequireAuth><HomePage /></RequireAuth>} />
              <Route path="/tasks" element={<RequireAuth><TasksPage /></RequireAuth>} />
              <Route path="/tasks/:taskId" element={<RequireAuth><TaskDetailPage /></RequireAuth>} />
              <Route path="/projects" element={<RequireAuth><ProjectsPage /></RequireAuth>} />
              <Route
                path="/projects/:projectId"
                element={<RequireAuth><ProjectDetailPage /></RequireAuth>}
              />
              <Route path="/chat" element={<RequireAuth><ChatPage /></RequireAuth>} />
              <Route path="/knowledge" element={<RequireAuth><KnowledgePage /></RequireAuth>} />
              <Route path="/schedules" element={<RequireAuth><SchedulesPage /></RequireAuth>} />
              <Route path="/learn" element={<RequireAuth><LearnPage /></RequireAuth>} />
              <Route path="/skills" element={<RequireAuth><SkillsPage /></RequireAuth>} />
              <Route path="/models" element={<RequireAuth><ModelsPage /></RequireAuth>} />
              <Route path="/settings" element={<RequireAuth><SettingsPage /></RequireAuth>} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Layout>
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  );
}
