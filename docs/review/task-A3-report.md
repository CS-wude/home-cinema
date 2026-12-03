# A3 家庭成员、策略与设备会话

后端实现首次管理员初始化、网页及设备登录、退出和会话撤销、成员列表和策略修改。网页使用 HttpOnly、SameSite=Strict Cookie，HTTPS 下启用 Secure。Cookie 写操作比对 Origin 和 CSRF 令牌，网页通过登录响应或同源 `GET /api/v1/auth/me` 的响应头读取 CSRF 令牌。设备通过 `POST /api/v1/auth/refresh` 提交 JSON `refresh_token`，同一凭据在并发轮换时只成功一次。设备刷新窗口从登录起 30 天，访问凭据期限使用 `Settings.session_ttl`。网页以无请求体的同一路径配合 CSRF 轮换 Cookie。

`GET /api/v1/auth/sessions` 默认只返回自己的会话。管理员可显式提供 `userId` 查看另一成员的会话，这种查看和撤销均审计。成员策略 PATCH 使用 `policy_revision` 实施乐观并发控制，实质变更和修改密码立即撤销该成员的会话。最后一名启用的管理员不能被降级或停用。新的 Jellyfin 映射须独立，旧数据库中可能存在的重复映射不会阻止迁移，修改涉及的映射时需满足唯一性。旧会话可以继续使用，旧网页会话刷新后固定为 Web 模式。初始化前旧 API 仍允许使用配置口令以兼容现有集成，此行为已弃用；初始化后配置口令不能访问旧 API。Web 只在首次设置表单提交该口令。

网页增加首次设置、登录、成员管理、个人密码修改、会话列表和撤销。管理员可继续使用原有搜索、追剧、下载、Jellyfin 片库和服务设置。普通成员及儿童不进入这些旧管理页面。

## 集成和迁移

父任务已接入 `backend.app.routers.members.router` 并登记 `005_identity_extensions.sql`。A3 未修改迁移、应用工厂或生成的 OpenAPI 文件。所需 SQL 如下。

```sql
ALTER TABLE sessions ADD COLUMN refresh_hash TEXT;
ALTER TABLE sessions ADD COLUMN refresh_expires_at REAL;
ALTER TABLE sessions ADD COLUMN mode TEXT NOT NULL DEFAULT 'device' CHECK(mode IN ('web','device'));
CREATE UNIQUE INDEX sessions_refresh_hash_idx ON sessions(refresh_hash) WHERE refresh_hash IS NOT NULL;
CREATE TABLE identity_audit (
    id INTEGER PRIMARY KEY,
    actor_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    action TEXT NOT NULL,
    created_at REAL NOT NULL
);
```

## 验证

- `.venv312/bin/python -m pytest backend/tests/test_permissions.py -q`。最初刷新回归因缺少功能而失败。最终 10 项通过，有一条 Starlette TestClient 中 AnyIO 弃用警告。
- `.venv312/bin/python -m pytest backend/tests/test_api.py backend/tests/test_features.py backend/tests/test_tracking.py backend/tests/test_permissions.py -q`。55 项通过，有同一条 AnyIO 弃用警告。
- `npm --prefix frontend run build`。TypeScript 和 Vite 构建通过。
- 用 `.venv312/bin/python` 调用 `create_app().openapi()`。确认状态、初始化、登录、当前用户、刷新、退出、会话列表／撤销、密码修改、成员列表／创建／编辑均挂载。
- `git diff --check`。通过。

## 范围和待验证

Jellyfin 映射、未知分级拦截、儿童无法请求旧管理入口通过构造数据测试。实际 Jellyfin 片库、进度、播放及离线授权隔离依赖相关领域 API，未接入真实媒体服务验证。没有运行可见浏览器、部署或提交。生成客户端由父任务统一刷新。

## 家庭领域 Web 页面

`FamilyPanel.tsx` 接入 `/api/v1/family` 搜索和详情、按季或按集指定请求范围、个人请求和订阅、取消订阅、通知、私有片库、继续观看和剧集列表。管理员在家庭影院页面处理审批，影院管理入口仍可访问原有管理功能。成员界面直接显示服务端的权限、配置和策略错误；不展示详情接口拒绝返回的字段。

增量修改经 `npm --prefix frontend run build` 和 `git diff --check` 验证。家庭 API 使用父任务提供并核对的 DTO 契约。没有在浏览器中做交互验收，真实媒体和下载引擎未接入此次验证。家庭订阅工作流及儿童片库与旧请求元数据过滤由父任务的领域路由负责，页面集成不代表整个 C3 已完成。

## 本次修改文件

- 后端身份模块：`backend/app/auth.py`、`backend/app/routers/auth.py`、`backend/app/routers/members.py`。
- 回归用例：`backend/tests/test_permissions.py`。
- 网页账号和成员管理：`frontend/src/App.tsx`、`frontend/src/api.ts`、`frontend/src/TrackingPanel.tsx`、`frontend/src/features/account/Account.tsx`、`frontend/src/features/account/account.css`、`frontend/src/features/admin/Members.tsx`。
- 家庭领域 Web 集成：`frontend/src/features/account/FamilyPanel.tsx`，入口在 `frontend/src/App.tsx`。

## 第一轮审查修复

Jellyfin GUID 在新建和编辑时统一存为小写无连字符格式，写入前将其与其他成员的现有映射按同一规则比较。旧库中安全的简短字母、数字、连字符和下划线 ID 仍可读取；含路径分隔符或查询参数的映射会被拒绝。旧库中等价映射冲突或 ID 不安全时，请求身份不会获得 Jellyfin 用户 ID，直到管理员修复原记录。管理员仍可在成员管理中读取原始记录以排查。没有改动数据库迁移。

- RED：`.venv312/bin/python -m pytest backend/tests/test_permissions.py -q -k jellyfin`，两项失败，分别确认了创建 GUID 别名返回 201 和旧库冲突会话仍携带原映射。
- GREEN：同一命令两项通过，覆盖创建和 PATCH 拒绝重复及不安全 ID、规范存储、冲突映射解除后恢复、旧库不安全 ID 不授予上游身份。
- `.venv312/bin/python -m pytest backend/tests/test_permissions.py backend/tests/test_subscriptions.py -q`，18 项通过，有一条既有 AnyIO 弃用警告。 `git diff --check` 通过。
