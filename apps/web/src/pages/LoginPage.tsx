/* 登录页（W01 契约）：登录名/口令/设备；成功后 CSRF 入 sessionStorage。 */

import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { useAuth } from "../auth";

export function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [loginName, setLoginName] = useState("");
  const [password, setPassword] = useState("");
  const [device, setDevice] = useState("web");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await login(loginName, password, device || "web");
      navigate("/", { replace: true });
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "登录失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <div className="panel">
        <h2>Atlas · ziya 个人助理</h2>
        <form onSubmit={onSubmit}>
          <div className="row">
            <label htmlFor="login">登录名</label>
            <input
              id="login"
              value={loginName}
              onChange={(e) => setLoginName(e.target.value)}
              autoComplete="username"
              required
            />
          </div>
          <div className="row">
            <label htmlFor="password">口令</label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
          </div>
          <div className="row">
            <label htmlFor="device">设备名</label>
            <input id="device" value={device} onChange={(e) => setDevice(e.target.value)} />
          </div>
          {error ? <p className="error" role="alert">{error}</p> : null}
          <button type="submit" disabled={busy}>
            {busy ? "登录中…" : "登录"}
          </button>
        </form>
      </div>
    </div>
  );
}
