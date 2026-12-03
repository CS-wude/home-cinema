# B3 专业引擎执行适配

## 交付

- `backend/app/engines/base.py` 定义媒体身份、订阅并集、能力、引擎引用与终止错误。
- `backend/app/engines/arr.py`、`sonarr.py`、`radarr.py` 按 TVDB 或 TMDB 精确身份核对，创建时使用明确的质量配置与根目录，并为新记录附加 `home-cinema` 标签。远端手动记录需要改变监控时要求管理员处理。最后一个订阅取消时更新受管记录的监控状态。同步路径只执行 GET、POST 和 PUT。
- `backend/app/engines/handler.py` 消费 `sync_subscription`，重新读取当前家庭订阅并集、检查作品引擎绑定，并在重试前核对实际监控状态。单集文件存在不会被视为全剧已经满足监控意图。
- `backend/app/engines/qbittorrent.py` 通过单一 v1 磁力链接的 info hash 核对提交结果，隔离 4.x 的 `paused` 和 5.x 的 `stopped`。
- `backend/app/engines/holyarrs.py` 通过原生标题列表探测当前实例是否支持已验证的读取能力，并明确拒绝未经验证的订阅写操作。
- `scripts/run_worker.py` 提供显式 `--once` 与 `--loop`，用数据库旁的进程锁排除并行的本机 CLI。首次创建需要为对应引擎配置 `SONARR_QUALITY_PROFILE_ID`、`SONARR_ROOT_FOLDER_PATH` 或 `RADARR_QUALITY_PROFILE_ID`、`RADARR_ROOT_FOLDER_PATH`。

- 获批的整剧、季和单集在监控同步后，通过 Sonarr `EpisodeSearch` 排入已播且缺文件的授权集。电影缺文件时排入 Radarr `MoviesSearch`。远端搜索的接收状态按审批操作键持久化，进程重启后核对命令队列。未来订阅保存原始请求时间，并集以仍有效的最早请求时间为边界。
- Worker 读取项目根目录 `.env`，已设置的环境变量优先。进程锁在 Windows 使用 `msvcrt`，在 POSIX 使用 `fcntl`。

## 核验的上游接口

- Sonarr 官方 v3 OpenAPI 与 SeriesController。核验 series、series lookup、episode、episode monitor、tag、quality profile、root folder 和 monitorNewItems 的字段。
- Radarr 官方 API v3 OpenAPI。核验 movie、TMDB lookup、tag、quality profile 和 root folder。
- qBittorrent 官方 WebUI API 4.1 和 5.0 文档。核验 app version、按 hashes 查询 torrent 与添加 torrent 的版本字段。
- HolyArrs 官方 API Routes 和 Old-app API Clients。原生标题列表已记录在路由表。旧版客户端兼容文档明确说明逐用户标签不会附着在标题上，不能据此建立家庭所有权对账。

## 验证命令

- `.venv/bin/python -m pytest backend/tests/test_engines.py -q` 在实现前因引擎模块缺失失败，固定了测试初始状态。
- `.venv312/bin/python -m pytest backend/tests/test_engines.py -q` 通过 12 项测试，覆盖写成功后响应丢失、单集导入后的逐集核对、家庭并集、手动记录、DVD/绝对顺序、配置缺失、HolyArrs 能力、qBittorrent 版本差异及 worker 拒绝跨引擎切换。
- `.venv312/bin/python -m black backend/app/engines backend/tests/test_engines.py scripts/run_worker.py` 通过。

- `.venv312/bin/python -m pytest backend/tests/test_engines.py backend/tests/test_jobs.py -q` 通过 17 项测试。
- `.venv312/bin/python scripts/run_worker.py --help` 输出两种显式运行模式；`--once` 使用临时空数据库退出 0，未访问媒体服务。
- `git diff --check` 退出 0。

- 新增测试在实现前分别因未来集按当前时间筛选和搜索模块缺失而失败。随后 `.venv312/bin/python -m pytest backend/tests/test_engines.py backend/tests/test_jobs.py backend/tests/test_subscriptions.py -q` 通过 26 项测试，其中覆盖真实 SQLite + worker 的写后超时恢复、无命令证据时拒绝重发、未来集时间边界、Windows 锁模拟。测试输出含现有 Starlette/AnyIO 弃用警告。
- 再次使用临时空数据库运行 worker `--once` 和 `git diff --check` 均退出 0。Windows 锁由模拟验证，未在 Windows 主机执行。

## 规格待补齐

- HolyArrs 的可安全重复执行写接口、作品引擎迁移的管理员流程、切换前的远端数据核对。当前家庭执行只绑定 Sonarr 或 Radarr。
- 服务端候选持久化与候选主动执行入口，以及来源授权和候选替换校验。qBittorrent 适配器支持已获授权的磁力链接执行，当前家庭 job 未注册候选执行。
- Usenet、HTTP/WebDAV/local 暂存与导入、手动链接的作品确认。
- 处理只按 aired 顺序。远端命令队列会清理历史，服务时钟偏差也可能影响按入队时间的匹配；失去可验证证据时任务保留未确认并按既有重试规则结束。搜索确认表示引擎接收命令，下载及导入状态另行对账。
- 使用模拟传输核验。真实组件凭据、部署版本和服务行为未验收。

## 第一轮审查修复

- 搜索预留按引擎、命令及电影或单集 ID 消除重叠。确认提交覆盖一小时，之后查询远端队列确认较旧命令是否仍在执行。未确认提交阻止重叠重发。明确的 HTTP 429 清除本次预留供后续重试；验证拒绝（含 422）终止当前任务。创建冲突只有在重查得到原标签或准确外部身份时视为已覆盖。
- 手动库记录只检查监控覆盖，保留额外监控的季集。搜索预留前在同一 SQLite 事务内复查当前订阅修订号。没有修订字段的旧任务使用后续取消与审批记录判定是否已被替代。
- RED `.venv312/bin/python -m pytest backend/tests/test_engines.py -q` 输出 `6 failed, 15 passed in 0.39s`。
- GREEN `.venv312/bin/python -m pytest backend/tests/test_engines.py backend/tests/test_jobs.py backend/tests/test_subscriptions.py -q` 输出 `33 passed, 1 warning in 1.32s`，警告来自 Starlette/AnyIO 的现有别名弃用。
- `.venv312/bin/python -m black backend/app/engines backend/tests/test_engines.py` 和 `git diff --check` 均退出 0。

## 第二轮审查修复

- 较早的缺集命令在终止时仍有未确认的远端结果，后续整季审批会持久化并发出未覆盖的剧集 ID。重叠剧集以原操作键独立对账。证据缺失时保留未确认状态，证据到达后完成对账。回归验证单集任务已终止、其余九集只提交一次，以及较晚返回的单集命令证据能解除依赖。
- RED `.venv312/bin/python -m pytest backend/tests/test_engines.py -q` 输出 `1 failed, 22 passed in 0.60s`，原实现只提交第 1 集。
- GREEN `.venv312/bin/python -m pytest backend/tests/test_engines.py backend/tests/test_jobs.py backend/tests/test_subscriptions.py -q` 输出 `34 passed, 1 warning in 1.43s`，警告来自已有 Starlette/AnyIO 别名弃用。
- `.venv312/bin/python -m black backend/app/engines/search.py backend/tests/test_engines.py` 和 `git diff --check` 均退出 0。使用真实 SQLite 和模拟传输，未调用在线引擎。
