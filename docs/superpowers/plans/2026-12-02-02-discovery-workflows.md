# B · 搜索、追剧与媒体流程 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 完成从资源发现到可播放状态的领域逻辑。

**Architecture:** 模块化单体与独立 Worker；复用专业媒体组件。本计划依赖总规格及前序任务的稳定契约，不直接访问前序模块的私有数据库表。

**Tech Stack:** Python 3.12 / FastAPI / SQLite WAL / React / TypeScript / Node 24；移动端 React Native + Expo development build。

**Spec:** [../specs/2026-12-02-full-product.md](../specs/2026-12-02-full-product.md)；同时阅读总计划中的依赖关系与类型约定。

## Global Constraints

- 浏览器操作仅使用隐藏的内置浏览器；不得弹窗、展示截图、启动外部浏览器或抢占桌面。
- 不部署、不自动拉取或启动媒体组件、不上传代码到远端构建服务。未来 Windows 部署仍须使用 D 盘。
- 全部可公开契约进入 docs/openapi.json，生成 packages/api-client；每次契约修改检查 Web 与 App 消费方。
- 所有时间按 UTC 存储；按成员时区显示；播出日期不含时区时保持不确定，不能擅自推断已播出。
- 所有文件路径相对 /Users/wude/Documents/wude/home-cinema；测试目录可创建模拟上游，业务模块禁止固定模拟响应。

## Review Focus

1. 家庭共享作品的取消/删除不能影响其他成员；由 B2 的并集订阅测试固定。
2. 儿童猜测资源 ID 或复用旧播放会话不能越权；由 A3/C1 的权限测试固定。
3. 上游已接受写操作但客户端超时，重启重试不能重复下载；由 A4/B3 的恢复测试固定。
4. 不同集序、同名片和升级版本不能误判完成；由 B1/B4 的身份和多事实测试固定。
5. 会话撤销、离线缓存和旧版本升级不能泄露或丢失私人数据；由 A3/C4/D4/E2 的测试固定。

---

### Task B1: 媒体身份与来源插件

**Requirements:** R04,R05

**Files:**
- Create/Modify: `backend/app/media/identity.py`
- Create/Modify: `backend/app/sources/`
- Create/Modify: `backend/app/routers/search.py`
- Create/Modify: `frontend/src/features/search/`
- Create/Modify: `packages/api-client/`
- Test: `backend/tests/test_sources.py`

**Interfaces:**
- Consumes: A2 MediaKey/EpisodeKey 契约；A3 Principal
- Produces: `SourceAdapter.search(query: SearchQuery, principal: Principal) -> SearchPage; resolve_identity(candidate: dict) -> MediaKey | None; GET /api/v1/search`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_sources.py` 添加 `test_same_title_different_year_not_merged` 及所需参数化场景。**
  固定断言：Prowlarr/Jackett/Torznab/Newznab/WebDAV/本地/手动链接各有契约用例；同名异年分离、别名合并、取消超时局部返回；大小/语言/画质筛选；路径穿越、重定向和来源凭据不可泄露。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_sources.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：抓取任务使用来源候选的服务端引用，不信任客户端随意提交下载 URL。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: b1 媒体身份与来源插件"`；不自动推送。

### Task B2: 个人订阅、审批与配额

**Requirements:** R06,R03

**Files:**
- Create/Modify: `backend/app/subscriptions/`
- Create/Modify: `backend/app/requests/`
- Create/Modify: `backend/app/routers/requests.py`
- Create/Modify: `frontend/src/features/requests/`
- Create/Modify: `frontend/src/features/admin/Approvals.tsx`
- Test: `backend/tests/test_subscriptions.py`

**Interfaces:**
- Consumes: A3 authorize_media；A4 enqueue；B1 MediaKey
- Produces: `request_media(principal: Principal, media_key: MediaKey, scope: dict, policy_id: str) -> MediaRequest; approve_request(principal: Principal, request_id: str, revision: int) -> Task`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_subscriptions.py` 添加 `test_unsubscribe_preserves_other_members` 及所需参数化场景。**
  固定断言：两成员订阅同剧仅一个引擎实体；取消一人不影响另一人；拒绝无任务；审批版本冲突不覆盖；儿童不能自批；同事务配额检查防并发超限；季/集/未来集均有执行意图。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_subscriptions.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：订阅意图聚合后交给引擎；修改已有作品要求显式操作并显示影响。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: b2 个人订阅、审批与配额"`；不自动推送。

### Task B3: 专业引擎适配与写操作恢复

**Requirements:** R06,R07

**Files:**
- Create/Modify: `backend/app/engines/base.py`
- Create/Modify: `backend/app/engines/sonarr.py`
- Create/Modify: `backend/app/engines/radarr.py`
- Create/Modify: `backend/app/engines/holyarrs.py`
- Create/Modify: `backend/app/downloaders/qbittorrent.py`
- Test: `backend/tests/test_engines.py`

**Interfaces:**
- Consumes: A4 Task；B2 聚合订阅意图
- Produces: `EngineAdapter.capabilities() -> set[str]; apply_subscription(media_key: MediaKey, scope: dict, operation_key: str) -> EngineReference; reconcile(operation_key: str) -> Task`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_engines.py` 添加 `test_timeout_after_accept_does_not_duplicate` 及所需参数化场景。**
  固定断言：Sonarr/Radarr 整剧/季/集规则准确；qBittorrent4/5差异隔离；HolyArrs能力契约覆盖实际支持字段；不支持操作明确 unsupported；同作品切换引擎需迁移核对，不双引擎执行。候选被替换、身份不确定、下载协议未配置时拒绝执行；手动链接需用户确认作品/季集。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_engines.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：先冻结目标 API 契约再实现；HolyArrs 不冒充支持未核实能力。补充 execute_candidate(principal: Principal, request_id: str, candidate_id: str) -> Task；由服务器核对候选与作品身份、审批和来源权限。torrent/Usenet交给对应下载器，HTTP/WebDAV/local受控暂存后交给引擎导入，不重复整理。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: b3 专业引擎适配与写操作恢复"`；不自动推送。

### Task B4: 后台对账与实时状态

**Requirements:** R07,R08

**Files:**
- Create/Modify: `backend/app/reconcile.py`
- Create/Modify: `backend/app/events/stream.py`
- Create/Modify: `backend/app/media/mapping.py`
- Create/Modify: `frontend/src/features/tracking/`
- Create/Modify: `frontend/src/hooks/useEvents.ts`
- Test: `backend/tests/test_reconcile.py`

**Interfaces:**
- Consumes: A4 DomainEvent；B3 EngineReference；B1 EpisodeKey
- Produces: `reconcile_media(media_key: MediaKey) -> Snapshot; GET /api/v1/events with Last-Event-ID; GET /api/v1/subscriptions/{id}/episodes`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_reconcile.py` 添加 `test_imported_not_yet_scanned_is_not_playable` 及所需参数化场景。**
  固定断言：downloaded/imported/scanned/playable 分离；整季包不误分配；不同集序不自动合并；分页缺失标 stale；断线可续事件；事件过期发 resync；无页面打开也可推进状态。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_reconcile.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：SSE 仅推当前成员可见事件；轮询为兼容与恢复，不再承担唯一调度职责。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: b4 后台对账与实时状态"`；不自动推送。

### Task B5: 日历、规则与通知

**Requirements:** R08,R12

**Files:**
- Create/Modify: `backend/app/calendar.py`
- Create/Modify: `backend/app/notifications/`
- Create/Modify: `frontend/src/features/calendar/`
- Create/Modify: `frontend/src/features/notifications/`
- Test: `backend/tests/test_notifications.py`

**Interfaces:**
- Consumes: A3 成员时区；A4 outbox；B4 Snapshot
- Produces: `get_calendar(principal: Principal, start: datetime, end: datetime) -> list[CalendarItem]; deliver_event(event_id: str, channel: str) -> Delivery`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_notifications.py` 添加 `test_retry_deduplicates_and_respects_quiet_hours` 及所需参数化场景。**
  固定断言：跨时区/夏令时日历无重复；无时区播出日期保留不确定；站内/邮件/webhook去重、退避、取消订阅和静默时段；测试不发送到真实地址。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_notifications.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：Push 适配接口在此冻结，实际设备通道由 D5 消费。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: b5 日历、规则与通知"`；不自动推送。

### Task B6: 整理、版本、字幕与空间管理

**Requirements:** R09

**Files:**
- Create/Modify: `backend/app/library/`
- Create/Modify: `backend/app/subtitles/`
- Create/Modify: `frontend/src/features/library/`
- Create/Modify: `frontend/src/features/admin/Storage.tsx`
- Test: `backend/tests/test_storage.py`

**Interfaces:**
- Consumes: B1 身份；B4 Snapshot；A3 权限
- Produces: `preview_cleanup(principal: Principal, rule_id: str) -> CleanupPreview; apply_cleanup(principal: Principal, preview_id: str, revision: int) -> Task; list_tracks(item_id: str) -> list[Track]`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_storage.py` 添加 `test_cleanup_never_removes_shared_active_media` 及所需参数化场景。**
  固定断言：多版本与字幕音轨可区分；人工映射修正可撤销；空间不足暂停新增；硬链接/权限错误解释准确；陈旧预览拒绝；有其他成员收藏/活动做种/播放租约的文件不清理；先回收保留并可恢复。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_storage.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：不重新实现引擎导入；平台提供配置、预览和受控调用。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: b6 整理、版本、字幕与空间管理"`；不自动推送。

