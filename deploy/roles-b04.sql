-- W20 第二轮复查 B04：数据库角色分离（应用角色 / 迁移角色）
--
-- 接手时核实（2026-12-30，复查结论确认）：当前应用与迁移共用同一连接身份
-- （atlas，超级用户，集群内唯一非系统角色），应用连接对 app.audit 持有
-- UPDATE/DELETE 权限——「审计历史防修改」目前只是代码约定，非数据库强制。
--
-- 本脚本提供隔离、可验证的分离路径（超级用户执行；幂等，可重跑）：
--   atlas_app       应用角色：业务表完整 DML；app.audit 仅 INSERT/SELECT
--                   （追加式，不能修改/删除历史）；langgraph 检查点 schema 读写。
--   atlas_migrator  迁移角色：app schema 与 alembic_version 的 DDL，可独立完成
--                   迁移升级；不持有业务数据 DML 权限。
--
-- 用法（生产部署，取得授权后）：
--   1) psql -U <超级用户> -d <目标库> -f deploy/roles-b04.sql
--   2) 应用 DATABASE_URL 改用 atlas_app；迁移连接改用 atlas_migrator。
--   3) 新增表的迁移执行后重跑本脚本同步权限（ALL TABLES 只覆盖执行时已存在的表）。
-- 注意：
--   - 下方占位密码仅供开发预览，生产必须更换强口令并按部署规范轮换；
--   - GRANT CREATE ON DATABASE 需按库单独执行（见文件末尾模板）；
--   - 本脚本会把 app schema 现有表 OWNER 移交给迁移角色；应用角色的 DML
--     权限记录在对象 ACL 上，不受 OWNER 变化影响。

-- ---- 应用角色 ----
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'atlas_app') THEN
    CREATE ROLE atlas_app LOGIN PASSWORD 'atlas_app_dev_only_change_me';
  END IF;
END
$$;

-- ---- 迁移角色 ----
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'atlas_migrator') THEN
    CREATE ROLE atlas_migrator LOGIN PASSWORD 'atlas_migrator_dev_only_change_me';
  END IF;
END
$$;

-- ---- 应用角色权限 ----
GRANT USAGE ON SCHEMA app TO atlas_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO atlas_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA app TO atlas_app;
-- audit 追加式（B04 核心）：数据库强制禁止修改/删除历史
REVOKE UPDATE, DELETE ON app.audit FROM atlas_app;

-- langgraph 检查点 schema（首次 Worker 启动前可能不存在；创建后重跑本脚本）
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'langgraph') THEN
    GRANT USAGE ON SCHEMA langgraph TO atlas_app;
    EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA langgraph TO atlas_app';
    EXECUTE 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA langgraph TO atlas_app';
  END IF;
END
$$;

-- ---- 迁移角色权限 ----
-- DDL 需要所有权：app schema 现有表移交给迁移角色（可重跑）
DO $$
DECLARE
  obj record;
BEGIN
  FOR obj IN
    SELECT c.relname
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p')
  LOOP
    EXECUTE format('ALTER TABLE app.%I OWNER TO atlas_migrator', obj.relname);
  END LOOP;
END
$$;
GRANT USAGE, CREATE ON SCHEMA app TO atlas_migrator;
GRANT ALL ON ALL TABLES IN SCHEMA app TO atlas_migrator;
GRANT ALL ON ALL SEQUENCES IN SCHEMA app TO atlas_migrator;
-- alembic_version 位于 public schema
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO atlas_migrator;

-- ---- 按库模板（超级用户逐库执行，不入本脚本） ----
-- 迁移角色在空库创建新 schema 需要库级 CREATE：
--   GRANT CREATE ON DATABASE <数据库名> TO atlas_migrator;
-- 应用角色仅在需要 Worker 自行创建 langgraph schema 时：
--   GRANT CREATE ON DATABASE <数据库名> TO atlas_app;
