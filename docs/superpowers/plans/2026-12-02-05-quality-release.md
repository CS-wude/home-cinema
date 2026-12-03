# E · 完整代码验收与交付 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 形成可复现的代码候选包和准确的未验收边界。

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

### Task E1: 全端契约和故障矩阵

**Requirements:** R15,R01

**Files:**
- Create/Modify: `backend/tests/contracts/`
- Create/Modify: `backend/tests/integration/`
- Create/Modify: `frontend/tests/e2e/`
- Create/Modify: `apps/mobile/tests/`
- Create/Modify: `scripts/verify.py`
- Create/Modify: `docs/openapi.json`
- Test: `backend/tests/integration/test_family_workflow.py`

**Interfaces:**
- Consumes: A—D全部公开接口
- Produces: `verify_code(targets: list[str]) -> VerificationReport with passed/failed/not_run states`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/integration/test_family_workflow.py` 添加 `test_search_request_approve_download_import_playback_contract` 及所需参数化场景。**
  固定断言：三角色全流程与越权；来源超时/分页截断/重复事件/引擎写超时/服务重启；Web与App共享契约；模拟上游与业务代码物理隔离；未运行项不得转为passed。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/integration/test_family_workflow.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：代码E2E以受控HTTP组件替身和开发音视频验证，不标记真实媒体链路完成。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: e1 全端契约和故障矩阵"`；不自动推送。

### Task E2: 迁移、备份恢复和升级兼容

**Requirements:** R15,R01

**Files:**
- Create/Modify: `scripts/cinema.py`
- Create/Modify: `backend/migrations/`
- Create/Modify: `backend/tests/test_backup_upgrade.py`
- Create/Modify: `docs/OPERATIONS.md`
- Test: `backend/tests/test_backup_upgrade.py`

**Interfaces:**
- Consumes: A1迁移；A3成员；A4任务/outbox；D4离线授权
- Produces: `backup_database(source: Path, destination: Path) -> BackupManifest; validate_restore(path: Path) -> RestoreReport`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_backup_upgrade.py` 添加 `test_restore_sessions_and_inflight_tasks_safely` 及所需参数化场景。**
  固定断言：旧原型数据可升级；新成员/订阅/任务完整备份；已撤销会话不复活；恢复到新目录；升级中断可恢复；降级到不兼容schema明确拒绝；媒体与外部凭据边界清楚。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_backup_upgrade.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：恢复任务后先核对外部执行结果，不能把备份中的pending任务全部重发。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: e2 迁移、备份恢复和升级兼容"`；不自动推送。

### Task E3: 本地构建、材料和总覆盖审查

**Requirements:** R15

**Files:**
- Create/Modify: `scripts/build_release.py`
- Create/Modify: `docs/ACCEPTANCE.md`
- Create/Modify: `docs/STATUS.md`
- Create/Modify: `docs/FEATURE-MATRIX.md`
- Create/Modify: `README.md`
- Test: `backend/tests/test_release_manifest.py`

**Interfaces:**
- Consumes: E1 VerificationReport；D5 BuildReport；E2 BackupManifest
- Produces: `build_release(output: Path) -> ReleaseManifest including source hashes, schema version, supported capability matrix, verification references`。跨任务类型均按总规格定义；未实现模块不得以静态假响应替代。

- [ ] **Step 1: 在 `backend/tests/test_release_manifest.py` 添加 `test_missing_native_build_cannot_mark_all_code_passed` 及所需参数化场景。**
  固定断言：Web/PWA包、后端安装包、Android/iOS工程与可得本地构建、依赖锁和许可清单；无.env/令牌/私人媒体；每个R均有实现文件/测试/构建证据；缺少SDK保留not_run。
- [ ] **Step 2: 运行该测试，确认新增行为缺失时失败，失败原因与本任务相关。**
  命令：`.venv/bin/python -m pytest backend/tests/test_release_manifest.py -v`。首次引入测试运行器时将其固定版本和命令纳入本任务。
- [ ] **Step 3: 在上述文件实现 Interfaces 定义的行为。**
  决策：不上传远端、不推送Git、不签署商店协议、不发布应用；真实链路待验收清单随包交付。
- [ ] **Step 4: 运行同一测试并通过，再运行受影响消费方的类型/契约检查。**
  期望：目标断言通过，既有兼容行为保留；不能将未连接组件、未安装SDK或未运行测试记为通过。
- [ ] **Step 5: 更新 OpenAPI、功能矩阵和验证记录；自查权限、失败恢复与契约影响。**
  使用总计划的完成条件，记录实际运行命令与结果，不只记录测试数量。
- [ ] **Step 6: 在独立项目 Git 仓中创建本地检查点。**
  执行前先确认本目录不是其他项目仓库，按任务文件显式 `git add`，使用 `git commit -m "feat: e3 本地构建、材料和总覆盖审查"`；不自动推送。

