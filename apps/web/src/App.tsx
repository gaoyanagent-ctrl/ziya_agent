/* 应用骨架：路由 + 顶栏 + 认证守卫（W12 S1 范围）。 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { BrowserRouter, NavLink, Navigate, Route, Routes } from "react-router";
import { AuthProvider, useAuth } from "./auth";
import { LoginPage } from "./pages/LoginPage";
import { ProjectDetailPage } from "./pages/ProjectDetailPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { TaskDetailPage } from "./pages/TaskDetailPage";
import { TasksPage } from "./pages/TasksPage";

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

function Layout({ children }: { children: ReactNode }) {
  const { loggedIn, logout } = useAuth();
  return (
    <div className="layout">
      <nav className="topbar" aria-label="主导航">
        <span className="brand">Atlas · ziya</span>
        {loggedIn ? (
          <>
            <NavLink to="/" end>
              任务
            </NavLink>
            <NavLink to="/projects">项目</NavLink>
            <button
              type="button"
              className="secondary"
              style={{ minHeight: 32, padding: "4px 10px" }}
              onClick={() => void logout()}
            >
              注销
            </button>
          </>
        ) : null}
      </nav>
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
              <Route
                path="/"
                element={
                  <RequireAuth>
                    <TasksPage />
                  </RequireAuth>
                }
              />
              <Route
                path="/tasks/:taskId"
                element={
                  <RequireAuth>
                    <TaskDetailPage />
                  </RequireAuth>
                }
              />
              <Route
                path="/projects"
                element={
                  <RequireAuth>
                    <ProjectsPage />
                  </RequireAuth>
                }
              />
              <Route
                path="/projects/:projectId"
                element={
                  <RequireAuth>
                    <ProjectDetailPage />
                  </RequireAuth>
                }
              />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Layout>
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  );
}
