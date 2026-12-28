/* 登录页（W01 契约 + W12 RHF/Zod 校验）：登录名/口令/设备；成功后 CSRF 入 sessionStorage。 */

import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { useNavigate } from 'react-router';
import { z } from 'zod';
import { useAuth } from '../auth';

const loginSchema = z.object({
  login: z.string().min(1, '登录名必填').max(64, '登录名过长'),
  password: z.string().min(1, '口令必填').max(128, '口令过长'),
  device: z.string().min(1, '设备名必填').max(64, '设备名过长'),
});
type LoginForm = z.infer<typeof loginSchema>;

export function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginForm>({
    resolver: zodResolver(loginSchema),
    defaultValues: { login: '', password: '', device: 'web' },
  });

  async function onSubmit(values: LoginForm) {
    setServerError(null);
    try {
      await login(values.login, values.password, values.device || 'web');
      navigate('/', { replace: true });
    } catch (exc) {
      setServerError(exc instanceof Error ? exc.message : '登录失败');
    }
  }

  return (
    <div className="login-wrap">
      <div className="panel">
        <h2>Atlas · ziya 个人助理</h2>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <div className="row">
            <label htmlFor="login">登录名</label>
            <input
              id="login"
              autoComplete="username"
              {...register('login')}
            />
            {errors.login ? <p className="error" role="alert">{errors.login.message}</p> : null}
          </div>
          <div className="row">
            <label htmlFor="password">口令</label>
            <input
              id="password"
              type="password"
              autoComplete="current-password"
              {...register('password')}
            />
            {errors.password ? (
              <p className="error" role="alert">{errors.password.message}</p>
            ) : null}
          </div>
          <div className="row">
            <label htmlFor="device">设备名</label>
            <input id="device" {...register('device')} />
            {errors.device ? <p className="error" role="alert">{errors.device.message}</p> : null}
          </div>
          {serverError ? (
            <p className="error" role="alert">{serverError}</p>
          ) : null}
          <button type="submit" disabled={isSubmitting}>
            {isSubmitting ? '登录中…' : '登录'}
          </button>
        </form>
      </div>
    </div>
  );
}
