/* 测试渲染助手：QueryClient + Auth + MemoryRouter 包裹。 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { AuthProvider } from "../auth";

export function renderPage(ui: ReactElement, path = "/", pattern?: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const routed = pattern ? (
    <Routes>
      <Route path={pattern} element={ui} />
    </Routes>
  ) : (
    ui
  );
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>{routed}</MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}
