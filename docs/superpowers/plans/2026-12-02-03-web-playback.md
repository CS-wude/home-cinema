# C · Web 播放与家庭体验 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把后台组件能力转化为完整、可访问的 Web/PWA 产品。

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

### Task C1: 播放协商与受控媒体通道

**Requirements:** R10,R03

**Files:**
- Create/Modify: `backend/app/playback/`
- Create/Modify: `backend/app/routers/playback.py`
- Create/Modify: `backend/app/proxy.py`
- Test: `backend/tests/test_playback_auth.py`

**Interfaces:**
- Consumes: A3 Principal；B4 Snapshot；B6 Track
- Produces: `start_playback(principal: Principal, item_id: str, device: DeviceProfile) -> PlaybackSession; POST /api/v1/playback/sessions; GET /api/v1/playback/{session_id}/manifest`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_playback_auth.py` 添加 `test_revoked_session_cannot_fetch_next_segment` 及所需参数化场景。**
  固定断言：用户与媒体许可双校验；猜测ID/过期/撤销/儿童会话拒绝；HLS清单重写/Range/seek/取消资源释放；不暴露管理员密钥；任意URL与重定向不能变成开放代理。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_playback_auth.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：Jellyfin 决定直放/转码；客户端只访问平台受控会话路径。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: c1 播放协商与受控媒体通道"`；不自动推送。

### Task C2: 站内播放器与播放进度

**Requirements:** R10,R11

**Files:**
- Create/Modify: `frontend/src/features/player/`
- Create/Modify: `backend/app/progress.py`
- Create/Modify: `backend/app/routers/progress.py`
- Test: `backend/tests/test_progress.py`

**Interfaces:**
- Consumes: C1 PlaybackSession；A3 Principal
- Produces: `save_progress(principal: Principal, update: ProgressUpdate) -> ProgressRecord; GET /api/v1/me/continue-watching; PlayerController.start(session: PlaybackSession) -> Promise<void>`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_progress.py` 添加 `test_late_device_update_cannot_rewind_new_session` 及所需参数化场景。**
  固定断言：原生HLS/回退播放器、首帧、拖动、字幕/音轨、下一集和错误重试；旧会话延迟上报不覆盖新会话；单会话seq单调；用户退出不继续上报。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_progress.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：浏览器 E2E 使用开发生成的可播放音视频，独立于用户媒体和实际Jellyfin。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: c2 站内播放器与播放进度"`；不自动推送。

### Task C3: 完整页面、导航与家庭权限交互

**Requirements:** R11,R13,R06

**Files:**
- Create/Modify: `frontend/src/features/home/`
- Create/Modify: `frontend/src/features/account/`
- Create/Modify: `frontend/src/features/admin/`
- Create/Modify: `frontend/src/router.tsx`
- Create/Modify: `frontend/src/ui/`
- Test: `frontend/tests/e2e/family-journey.spec.ts`

**Interfaces:**
- Consumes: A2 CinemaClient；A3权限；B2审批；B5日历通知；C2进度
- Produces: `AppRouter with /home /search /titles/:key /requests /subscriptions /downloads /library /calendar /notifications /settings`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `frontend/tests/e2e/family-journey.spec.ts` 添加 `member_request_to_approved_subscription` 及所需参数化场景。**
  固定断言：管理员/成员/儿童完整路径；刷新和深链接正常；失效会话回登录；按来源展示错误；空/加载/权限/离线状态完整；普通成员不见组件技术配置。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`cd frontend && npm run test:e2e -- tests/e2e/family-journey.spec.ts`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：不要只补后台接口；每个R需求都必须有对应可操作页面和错误路径。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: c3 完整页面、导航与家庭权限交互"`；不自动推送。

### Task C4: PWA、离线与大屏交互

**Requirements:** R13,R15

**Files:**
- Create/Modify: `frontend/public/sw.js`
- Create/Modify: `frontend/public/manifest.webmanifest`
- Create/Modify: `frontend/src/features/connectivity/`
- Create/Modify: `frontend/src/ui/focus/`
- Create/Modify: `frontend/tests/e2e/`
- Test: `frontend/tests/e2e/pwa-privacy.spec.ts`

**Interfaces:**
- Consumes: A3会话；C3 AppRouter
- Produces: `OfflineShellPolicy.allow_cache(request: Request) -> boolean; FocusNavigator.move(direction: Direction) -> Element`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `frontend/tests/e2e/pwa-privacy.spec.ts` 添加 `logout_does_not_restore_private_response` 及所需参数化场景。**
  固定断言：首次安装/升级/旧缓存清理；仅外壳离线，私密响应不缓存；键盘/遥控方向键和返回；手机横竖屏；焦点可见；登录深链接不会缓存旧用户片库。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`cd frontend && npm run test:e2e -- tests/e2e/pwa-privacy.spec.ts`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：App离线视频与PWA外壳是两个功能，不能用浏览器cache替代授权离线媒体管理。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: c4 PWA、离线与大屏交互"`；不自动推送。

