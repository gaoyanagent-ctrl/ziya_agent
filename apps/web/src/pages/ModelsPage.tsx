/* 模型配置页（W16）：供应商管理 + 用途路由偏好 + 路由日志（只读）。
 * 诚实纪律：密钥只展示文件路径，绝不读取/回显内容；路由是「偏好」，最终
 * 选择仍经隐私过滤与质量排序；契约测试走 CLI（ATLAS_SPARK_CONTRACT=1）。 */

import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import {
  useCreateModelProvider,
  useDeleteModelProvider,
  useDeleteModelRoute,
  useEffectiveRoutes,
  useModelProviders,
  useModelRoutingLog,
  useModelRoutes,
  type ModelProviderItem,
  useUpdateModelProvider,
  useUpsertModelRoute,
} from '../api/hooks';
import { PageState } from '../components/PageState';

const DEFAULT_PURPOSES = ['chat', 'research', 'knowledge', 'build', 'learn', 'summary', 'notify'];

const providerSchema = z.object({
  provider_id: z
    .string()
    .regex(/^[a-z0-9][a-z0-9_-]{0,63}$/, '小写字母/数字/下划线/连字符，首字符须字母或数字'),
  kind: z.enum(['private_net', 'cloud']),
  base_url: z
    .string()
    .url('须为完整 URL')
    .refine((value) => /^https?:\/\//.test(value), '仅支持 http/https'),
  models_text: z.string().min(1, '至少配置一个模型 id'),
  api_key_file: z.string().max(500, '路径过长'),
  quality_score: z.number({ message: '须为数字' }).min(0, '0–10').max(10, '0–10'),
  notes: z.string().max(500, '上限 500 字符'),
});
type ProviderForm = z.infer<typeof providerSchema>;

const routeSchema = z.object({
  purpose: z
    .string()
    .regex(/^[a-z0-9_-]{1,64}$/, '小写字母/数字/下划线/连字符'),
  provider_id: z.string().min(1, '请选择供应商'),
  model_id: z.string(),
});
type RouteForm = z.infer<typeof routeSchema>;

export function ModelsPage() {
  const providers = useModelProviders();
  const createProvider = useCreateModelProvider();
  const updateProvider = useUpdateModelProvider();
  const deleteProvider = useDeleteModelProvider();
  const routes = useModelRoutes();
  const upsertRoute = useUpsertModelRoute();
  const deleteRoute = useDeleteModelRoute();
  const effective = useEffectiveRoutes();
  const routingLog = useModelRoutingLog(50);

  const [editing, setEditing] = useState<ModelProviderItem | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<ProviderForm>({
    resolver: zodResolver(providerSchema),
    defaultValues: {
      provider_id: '',
      kind: 'cloud',
      base_url: '',
      models_text: '',
      api_key_file: '',
      quality_score: 0,
      notes: '',
    },
  });

  const {
    register: registerRoute,
    handleSubmit: handleRouteSubmit,
    reset: resetRoute,
    watch: watchRoute,
    formState: { errors: routeErrors },
  } = useForm<RouteForm>({
    resolver: zodResolver(routeSchema),
    defaultValues: { purpose: 'chat', provider_id: '', model_id: '' },
  });

  function onSubmit(values: ProviderForm) {
    const models = values.models_text
      .split(/[,，\s]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    const base = {
      kind: values.kind,
      base_url: values.base_url.trim(),
      models,
      api_key_file: values.api_key_file.trim(),
      quality_score: values.quality_score,
      notes: values.notes.trim(),
    };
    if (editing) {
      updateProvider.mutate(
        { providerId: editing.provider_id, patch: base },
        { onSuccess: () => setEditing(null) },
      );
      return;
    }
    createProvider.mutate(
      { provider_id: values.provider_id.trim(), ...base },
      { onSuccess: () => reset() },
    );
  }

  function startEdit(item: ModelProviderItem) {
    setEditing(item);
    setConfirmDeleteId(null);
    reset({
      provider_id: item.provider_id,
      kind: item.kind,
      base_url: item.base_url,
      models_text: item.models.join(', '),
      api_key_file: item.api_key_file,
      quality_score: item.quality_score,
      notes: item.notes,
    });
  }

  const selectedRouteProvider = watchRoute('provider_id');
  const selectedProvider = (providers.data?.providers ?? []).find(
    (item) => item.provider_id === selectedRouteProvider,
  );
  const busy = createProvider.isPending || updateProvider.isPending;
  const error =
    providers.error instanceof Error
      ? providers.error.message
      : providers.isError
        ? '加载失败'
        : null;
  const list = providers.data?.providers ?? [];

  return (
    <div>
      <div className="panel">
        <h2>模型供应商</h2>
        <PageState
          loading={providers.isLoading}
          error={error}
          empty={list.length === 0}
          emptyText="尚未配置供应商（首次访问会受信配置引导导入）"
          onRetry={() => providers.refetch()}
        >
          <table>
            <thead>
              <tr>
                <th>id</th>
                <th>类别</th>
                <th>base_url</th>
                <th>模型</th>
                <th>质量分</th>
                <th>密钥文件</th>
                <th>状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {list.map((item) => (
                <tr key={item.provider_id}>
                  <td>{item.provider_id}</td>
                  <td>
                    <span className={item.kind === 'private_net' ? 'badge tone-ok' : 'badge'}>
                      {item.kind === 'private_net' ? '私有出口' : '云'}
                    </span>
                    {item.simulated ? (
                      <span className="badge tone-waiting" style={{ marginLeft: 4 }}>
                        模拟器
                      </span>
                    ) : null}
                  </td>
                  <td className="muted">{item.base_url}</td>
                  <td>{item.models.join(', ')}</td>
                  <td>{item.quality_score.toFixed(1)}</td>
                  <td className="muted">{item.api_key_file || '（未配置）'}</td>
                  <td>
                    {item.available ? (
                      <span className="badge tone-ok">启用</span>
                    ) : (
                      <span className="badge tone-waiting">停用</span>
                    )}
                  </td>
                  <td>
                    <button type="button" onClick={() => startEdit(item)}>
                      编辑
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        updateProvider.mutate({
                          providerId: item.provider_id,
                          patch: { available: !item.available },
                        })
                      }
                    >
                      {item.available ? '停用' : '启用'}
                    </button>
                    {confirmDeleteId === item.provider_id ? (
                      <button
                        type="button"
                        className="danger"
                        onClick={() => {
                          deleteProvider.mutate(item.provider_id, {
                            onSuccess: () => setConfirmDeleteId(null),
                          });
                        }}
                      >
                        确认删除？
                      </button>
                    ) : (
                      <button type="button" onClick={() => setConfirmDeleteId(item.provider_id)}>
                        删除
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </PageState>
        {deleteProvider.error ? (
          <p className="error" role="alert">
            {deleteProvider.error instanceof Error
              ? deleteProvider.error.message
              : '删除失败（被路由引用时须先解除路由）'}
          </p>
        ) : null}
      </div>

      <div className="panel">
        <h2>{editing ? `编辑供应商：${editing.provider_id}` : '新增供应商'}</h2>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <div className="row inline">
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="model-provider-id">供应商 id</label>
              <input
                id="model-provider-id"
                disabled={Boolean(editing)}
                {...register('provider_id')}
              />
              {errors.provider_id ? (
                <p className="error" role="alert">
                  {errors.provider_id.message}
                </p>
              ) : null}
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="model-provider-kind">类别</label>
              <select id="model-provider-kind" {...register('kind')}>
                <option value="cloud">云</option>
                <option value="private_net">私有出口</option>
              </select>
            </div>
          </div>
          <div className="row inline">
            <div className="row" style={{ flex: 2 }}>
              <label htmlFor="model-provider-url">base_url（http/https）</label>
              <input id="model-provider-url" placeholder="https://example.com/v1" {...register('base_url')} />
              {errors.base_url ? (
                <p className="error" role="alert">
                  {errors.base_url.message}
                </p>
              ) : null}
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="model-provider-quality">质量分（0–10）</label>
              <input id="model-provider-quality" type="number" step="0.1" {...register('quality_score', { valueAsNumber: true })} />
              {errors.quality_score ? (
                <p className="error" role="alert">
                  {errors.quality_score.message}
                </p>
              ) : null}
            </div>
          </div>
          <div className="row">
            <label htmlFor="model-provider-models">模型 id（逗号分隔）</label>
            <input id="model-provider-models" placeholder="emerald, other-model" {...register('models_text')} />
            {errors.models_text ? (
              <p className="error" role="alert">
                {errors.models_text.message}
              </p>
            ) : null}
          </div>
          <div className="row">
            <label htmlFor="model-provider-key">密钥文件路径（只存路径，系统绝不读取内容）</label>
            <input id="model-provider-key" placeholder="~/.config/xxx.key" {...register('api_key_file')} />
          </div>
          <div className="row">
            <label htmlFor="model-provider-notes">备注（≤500 字符）</label>
            <input id="model-provider-notes" {...register('notes')} />
          </div>
          <div className="row inline">
            <button type="submit" className="primary" disabled={busy}>
              {busy ? '保存中…' : editing ? '保存修改' : '创建供应商'}
            </button>
            {editing ? (
              <button
                type="button"
                onClick={() => {
                  setEditing(null);
                  reset();
                }}
              >
                取消
              </button>
            ) : null}
          </div>
          {createProvider.error || updateProvider.error ? (
            <p className="error" role="alert">
              {createProvider.error instanceof Error
                ? createProvider.error.message
                : updateProvider.error instanceof Error
                  ? updateProvider.error.message
                  : '保存失败'}
            </p>
          ) : null}
        </form>
      </div>

      <div className="panel">
        <h2>用途路由（偏好）</h2>
        <p className="muted">
          路由只是偏好：最终模型选择仍经过隐私过滤（私有任务绝不路由到云供应商）与质量排序。
        </p>
        <PageState
          loading={routes.isLoading}
          error={routes.isError ? '加载失败' : null}
          empty={(routes.data?.routes ?? []).length === 0}
          emptyText="尚未配置用途路由（默认走质量排序自动选择）"
        >
          <table>
            <thead>
              <tr>
                <th>用途</th>
                <th>供应商</th>
                <th>模型</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {(routes.data?.routes ?? []).map((route) => (
                <tr key={route.purpose}>
                  <td>{route.purpose}</td>
                  <td>{route.provider_id}</td>
                  <td>{route.model_id ?? '（自动）'}</td>
                  <td>
                    <button type="button" onClick={() => deleteRoute.mutate(route.purpose)}>
                      删除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </PageState>
        <form
          onSubmit={handleRouteSubmit((values) =>
            upsertRoute.mutate(
              {
                purpose: values.purpose.trim(),
                provider_id: values.provider_id,
                model_id: values.model_id.trim() || null,
              },
              { onSuccess: () => resetRoute({ purpose: values.purpose, provider_id: '', model_id: '' }) },
            ),
          )}
          noValidate
        >
          <div className="row inline">
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="model-route-purpose">用途</label>
              <input id="model-route-purpose" list="model-purpose-options" {...registerRoute('purpose')} />
              <datalist id="model-purpose-options">
                {DEFAULT_PURPOSES.map((purpose) => (
                  <option key={purpose} value={purpose} />
                ))}
              </datalist>
              {routeErrors.purpose ? (
                <p className="error" role="alert">
                  {routeErrors.purpose.message}
                </p>
              ) : null}
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="model-route-provider">供应商</label>
              <select id="model-route-provider" {...registerRoute('provider_id')}>
                <option value="">请选择</option>
                {list.map((item) => (
                  <option key={item.provider_id} value={item.provider_id}>
                    {item.provider_id}
                  </option>
                ))}
              </select>
              {routeErrors.provider_id ? (
                <p className="error" role="alert">
                  {routeErrors.provider_id.message}
                </p>
              ) : null}
            </div>
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="model-route-model">模型（可留空自动）</label>
              <select id="model-route-model" {...registerRoute('model_id')}>
                <option value="">自动</option>
                {(selectedProvider?.models ?? []).map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="row inline">
            <button type="submit" className="primary" disabled={upsertRoute.isPending}>
              {upsertRoute.isPending ? '保存中…' : '保存路由'}
            </button>
          </div>
          {upsertRoute.error ? (
            <p className="error" role="alert">
              {upsertRoute.error instanceof Error ? upsertRoute.error.message : '路由保存失败'}
            </p>
          ) : null}
        </form>
      </div>

      <div className="panel">
        <h2>生效视图</h2>
        <PageState
          loading={effective.isLoading}
          error={effective.isError ? '加载失败' : null}
          empty={(effective.data?.routes ?? []).length === 0}
        >
          <table>
            <thead>
              <tr>
                <th>用途</th>
                <th>偏好供应商</th>
                <th>偏好模型</th>
                <th>供应商状态</th>
              </tr>
            </thead>
            <tbody>
              {(effective.data?.routes ?? []).map((route) => (
                <tr key={route.purpose}>
                  <td>{route.purpose}</td>
                  <td>{route.provider_id ?? '（自动）'}</td>
                  <td>{route.model_id ?? '（自动）'}</td>
                  <td>
                    {route.provider_available === null ? (
                      <span className="muted">—</span>
                    ) : route.provider_available ? (
                      <span className="badge tone-ok">可用</span>
                    ) : (
                      <span className="badge tone-waiting">停用</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </PageState>
      </div>

      <div className="panel">
        <h2>路由日志（只读）</h2>
        <PageState
          loading={routingLog.isLoading}
          error={routingLog.isError ? '加载失败' : null}
          empty={(routingLog.data?.entries ?? []).length === 0}
          emptyText="暂无路由记录（真实调用发生后由网关写入）"
        >
          <table>
            <thead>
              <tr>
                <th>时间</th>
                <th>用途</th>
                <th>供应商</th>
                <th>模型</th>
              </tr>
            </thead>
            <tbody>
              {(routingLog.data?.entries ?? []).map((entry, index) => (
                <tr key={index}>
                  <td className="muted">{String(entry.ts ?? '—')}</td>
                  <td>{String(entry.purpose ?? '—')}</td>
                  <td>{String(entry.provider_id ?? '—')}</td>
                  <td>{String(entry.model_id ?? '—')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </PageState>
      </div>

      <div className="panel">
        <h2>说明与诚实标记</h2>
        <ul className="muted">
          <li>密钥只以文件路径出现在配置中；本页面与 API 绝不读取或回显密钥内容。</li>
          <li>
            模型接口兼容性契约测试走 CLI：ATLAS_SPARK_CONTRACT=1（W13 门控），页面不展示未验证的
            契约结论。
          </li>
          <li>worker 按用途路由自动分派待图编排批次落地（问题清单 #31）；当前路由为保存态偏好。</li>
        </ul>
      </div>
    </div>
  );
}
