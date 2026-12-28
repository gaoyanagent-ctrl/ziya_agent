/* 认证上下文：登录/登出/会话检查。CSRF 令牌存 sessionStorage（关页即清）。 */

import { useQueryClient } from '@tanstack/react-query';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { apiRequest, setCsrfToken } from "./api/client";
import type { LoginResponse, SessionInfo } from "./api/types";

interface AuthState {
  loggedIn: boolean;
  checking: boolean;
  login: (login: string, password: string, device: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [loggedIn, setLoggedIn] = useState(false);
  const [checking, setChecking] = useState(true);

  useEffect(() => {
    let cancelled = false;
    apiRequest<unknown>("/api/v1/sessions")
      .then(() => {
        if (!cancelled) setLoggedIn(true);
      })
      .catch(() => {
        if (!cancelled) setLoggedIn(false);
      })
      .finally(() => {
        if (!cancelled) setChecking(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (loginName: string, password: string, device: string) => {
    const result = await apiRequest<LoginResponse>("/api/v1/sessions", {
      method: "POST",
      body: { login: loginName, password, device },
    });
    setCsrfToken(result.csrf_token);
    setLoggedIn(true);
  }, []);

  const logout = useCallback(async () => {
    try {
      const sessions = await apiRequest<SessionInfo[]>("/api/v1/sessions");
      const current = sessions.find((item) => item.current);
      if (current) {
        await apiRequest("/api/v1/sessions/" + encodeURIComponent(current.id), {
          method: "DELETE",
        });
      }
    } finally {
      setCsrfToken(null);
      setLoggedIn(false);
      // W12：登出即清空查询缓存，防止上一用户数据残留。
      queryClient.clear();
    }
  }, []);

  return (
    <AuthContext.Provider value={{ loggedIn, checking, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthState {
  const state = useContext(AuthContext);
  if (!state) throw new Error("useAuth 必须在 AuthProvider 内使用");
  return state;
}
