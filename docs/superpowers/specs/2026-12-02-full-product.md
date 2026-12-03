# 幕间完整产品代码规格

状态：规划基线，待实现项不是已完成功能。日期使用用户时区 2026-12-02。

## 目标与完成边界

为家庭提供搜索、收藏、请求、审批、逐集追剧、下载管理、自动整理、字幕、观看、多端续播的统一产品。交付服务端、Web/PWA、Android/iOS App 源码、测试、构建脚本与验收工具。本期不部署、不发布商店、不访问用户私有站点或发送通知到真实账号。

“全部代码开发完成”要求下述 R01—R15 全部有实现和可复现代码检查；不以空壳路由、静态页面、TODO、模拟业务响应或测试数量代替。模拟上游仅可位于测试目录。真实服务、家庭设备、正式证书、手机系统后台行为及完整媒体链路验收单独记录为待环境验证，不能因此宣称产品已实际验收。

范围：电影和剧集；Web/PWA 与 Android/iOS 自研 App。电视端交付遥控器可操作的大屏 Web 和 Jellyfin 客户端兼容入口，不默认另写 Android TV/tvOS 原生 App。音乐、有声书、商业 DRM 解析、自建转码编码器、独立电视商店应用不在已批准的基础产品范围内。可接入来源集合定义搜索覆盖，不承诺搜索全互联网。

## 现有代码基线

现有 backend/app/main.py 同时包含鉴权、SQLite、组件连接和 16 个 API 路径；frontend/src/main.tsx 集中处理导航、登录、搜索与下载。保留现有功能与 46 项测试作为基线，先拆职责再新增产品能力。现有状态只是应用层/模拟上游验证，不是线上链路通过。

## 固定架构决策

- 新开发统一 Python 3.12、Node 24、TypeScript strict；现有 Python 3.9 支持在 A1 任务中完成迁移，不并行维护两套行为。
- FastAPI 模块化单体 + 独立 Worker；SQLite WAL + 版本化迁移，单主机单 Worker；多实例和 PostgreSQL 非本期必需。
- Web 使用 React；移动端使用 React Native + Expo development build；共享 OpenAPI 生成客户端和领域类型，不强求共享 Web DOM 组件。
- Web 播放使用浏览器原生 video/HLS 与 hls.js 回退；移动端通过 expo-video 能力适配。转码继续由 Jellyfin 决策和执行。
- Sonarr/Radarr 是下载/整理执行主体，qBittorrent 管理 BT 传输；平台维护成员意图、审批、执行任务和状态映射，不另外运行重复的下载/入库调度器。
- 请求意图和家庭成员订阅分开：同一作品可有多个成员订阅，但只有一个引擎实体。取消一个成员订阅不得取消其他人的订阅或删除共享文件。
- HolyArrs 提供适配器与能力检查，可作为管理员选择的替代引擎；同一作品不能同时交两个引擎管理。未支持能力明确返回 unsupported。
- 应用 API 使用 /api/v1，旧 /api 路径在 Web 全量迁移完成前保留兼容入口；任务错误有 error.code、error.message、error.retryable。
- 全部可公开契约进入 docs/openapi.json，生成 packages/api-client；每次契约修改检查 Web 与 App 消费方。
- 所有时间按 UTC 存储；按成员时区显示；播出日期不含时区时保持不确定，不能擅自推断已播出。
- 浏览器操作仅使用隐藏的内置浏览器；不得弹窗、展示截图、启动外部浏览器或抢占桌面。
- 不部署、不自动拉取或启动媒体组件、不上传代码到远端构建服务。未来 Windows 部署仍须使用 D 盘。

## 需求清单

| ID | 必须交付的行为 |
|---|---|
| R01 | 模块化工程、SQLite 升级迁移、生成客户端、配置校验、版本与功能能力报告 |
| R02 | 管理员/成员/儿童账号、登录退出、撤销会话、独立 Jellyfin 用户映射、设备会话管理 |
| R03 | 服务端权限贯穿搜索、详情、订阅、播放、下载控制、通知与离线授权；儿童未知分级默认不可自动开放 |
| R04 | 作品身份/别名/年份/季集映射；多来源并发、取消、超时、去重、筛选排序、来源健康与归因 |
| R05 | Prowlarr、Jackett、Torznab/Newznab、WebDAV/本地目录、手动链接适配；无账号来源和有凭据来源均可配置；不要求实现每家商业网盘 |
| R06 | 个人收藏和家庭请求、审批/拒绝、配额、整剧/季/集/未来集选择、字幕/语言/大小/画质规则、已有作品显式修改 |
| R07 | 持久任务、幂等、写超时后核对、退避与人工重试、状态对账、SSE 实时通知加轮询补偿；重启后可恢复 |
| R08 | 新集日历、缺集/待播/已下载/已入库/媒体已扫描/可播放分层；按 provider ID 与季集关系关联，禁止仅按标题判定 |
| R09 | 媒体版本、字幕与音轨信息、匹配修正、目录权限/剩余空间状态、清理预览、回收保留与恢复；不直接强制删除共享数据 |
| R10 | 站内播放器：播放协商、直放/HLS、字幕音轨切换、拖动、下一集、错误恢复、可撤销播放会话；不下发管理员密钥 |
| R11 | 首页继续观看/最近入库/追剧更新、独立成员进度、跨端顺序合并、收藏与偏好、成人/儿童内容隔离 |
| R12 | 站内通知、可配置 webhook/email；事件去重、失败重试、用户偏好和静默时段；可选 Web Push 原生 Push 均需明确启用 |
| R13 | 完整 Web/PWA 页面、无障碍/手机布局/大屏遥控焦点、连接异常/离线/升级提示；浏览器不缓存密钥和私人 API 响应 |
| R14 | Android/iOS App：服务器连接、登录、搜索、请求、追剧、下载状态、观看、进度同步、通知入口、授权离线文件管理；本地安全存储 |
| R15 | 本地构建脚本、签名配置模板、测试与契约验证、可恢复备份、版本升级检查、文档及真实环境验收工具 |

## 核心类型与约束

- Principal(user_id: str, role: admin|member|child, policy_revision: int, timezone: str)。管理员也必须显式选择受审计的跨成员操作。
- MediaKey(kind: movie|tv, provider: tmdb|tvdb, external_id: str)。映射表可关联多个 provider，不把 provider ID 当成跨 provider 唯一值。
- EpisodeKey(media_key: MediaKey, season: int, episode: int, order: aired|dvd|absolute)。特殊篇与不同集序不自动合并。
- Subscription(id, user_id, media_key, scope, policy_id, active)。scope = all_regular|seasons|episodes|future；与执行引擎的全局监控做并集。
- MediaRequest(id, requester_id, media_key, scope, status, revision)。status = pending|approved|rejected|cancelled；执行结果属于 Task，不混入审批状态。
- Task(id, operation_key, kind, payload_version, state, attempts, lease_until, next_run_at)。state = pending|running|reconciling|retry_wait|succeeded|failed|cancelled；operation_key 唯一。
- Snapshot(media_key, engine_state, downloaded, imported, scanned, playback_capability, observed_at, stale)。不同事实可以同时存在，不能只用一个百分比替代。
- DomainEvent(id, aggregate_id, kind, sequence, created_at, recipient_ids)。事务写入 outbox，通知和 SSE 消费均需按 event id 去重。
- PlaybackSession(id, user_id, item_id, device_id, expires_at, manifest_path, tracks)。manifest_path 仅允许平台会话路径，客户端不得传任意上游 URL。
- ProgressUpdate(item_id, device_id, session_id, sequence, position_ticks, duration_ticks, finished)。同会话按 sequence 单调更新，跨会话由服务端会话顺序合并，不能依赖客户端墙上时钟。

## 权限与数据所有权

管理员管理家庭成员、服务、来源和审批。成员管理自己的订阅/请求/观看进度；是否自动审批由家庭策略决定。儿童不能枚举成人内容、直接控制共享下载器、绕过审批或通过猜测 ID 播放。共享影片不等于共享进度；成员删除不删除共享媒体。

Web 使用 HttpOnly 会话 Cookie、CSRF/Origin 校验；App 使用可撤销设备会话及系统安全存储。Jellyfin 管理员凭据仅在服务端。播放与图片代理都核对当前成员和媒体身份；会话撤销后不得继续获取新分片。外部资源下载、WebDAV 和 webhook 必须校验配置来源、重定向目标与网络边界。

## 不依赖部署即可完成的验证

单元测试、应用集成测试、上游 HTTP 契约回放、开发用生成音视频的播放器交互测试、权限负向测试、Worker 崩溃恢复测试、隐藏浏览器 E2E、Android 模拟器/iOS Simulator 构建与测试（需要相应 SDK）、OpenAPI 客户端消费检查。SDK 缺失可准备代码与脚本，但相关构建项保持未通过，不得记为完成。

## 单列的环境验收

实际来源覆盖、真实影片下载、入库与做种、Jellyfin 实际转码和设备解码、电视端、手机后台下载/Push、AirPlay/Cast、弱网、证书与应用签名属于真实环境验收。当前不执行、不默认创建账号、不申请推送证书，也不把它们从最终产品验收清单中移除。

## 共享契约补充

这些类型在 A2 的 backend/app/contracts.py / OpenAPI 中定义，并生成到 packages/api-client，不由各任务各自另起定义。

- Settings：database_path、service_connections、worker_poll_seconds、session_ttl、offline_grant_ttl_seconds；offline_grant_ttl_seconds 默认 259200（72小时），管理员可在 3600—604800 范围配置，超出拒绝。
- SearchQuery：text、kind、page、page_size（1—100）、language、resolution、min_size、max_size、source_ids、sort（relevance|size|seeders|date）。
- SearchPage：items: list[SearchCandidate]、next_cursor: str | None、source_errors: list[SourceError]、partial: bool。
- SearchCandidate：candidate_id（服务端不透明引用）、media_key: MediaKey | None、title、source_id、protocol（torrent|usenet|http|webdav|local）、size_bytes、language、resolution、seeders、published_at、match_confidence；不包含站点密码或可复用下载URL。
- EngineReference：engine_id、entity_id、media_key、operation_key；引擎内部编号不代替平台稳定身份。
- CalendarItem：media_key、episode_key、air_time_utc: datetime | None、air_date_local: str | None、timezone_known: bool、state。
- Track：track_id、kind（audio|subtitle）、language、codec、title、is_default、is_forced；不公开上游本地文件路径。
- CleanupPreview：id、revision、expires_at、affected_item_ids、blocked_reasons、estimated_reclaim_bytes；空间估算区分硬链接，不承诺删除目录大小等于实际释放量。
- DeviceProfile：device_id、platform、supported_codecs、supported_containers、max_resolution、supports_hls、supports_subtitle_formats；服务端仍核对实际媒体信息。
- ProgressRecord：user_id、item_id、session_id、sequence、position_ticks、duration_ticks、finished、updated_at。
- Delivery：id、event_id、recipient_id、channel、state（pending|sent|failed|suppressed）、attempts、next_retry_at；sent 仅指通道接受，不等同用户已读。
- DeviceSession：id、user_id、device_id、access_token、expires_at、refresh_token；服务端存令牌摘要，Web Cookie 不将refresh_token暴露给JS，App存系统安全存储。
- OfflineGrant：id、user_id、device_id、item_id、expires_at、content_hash、byte_length、download_session_id；退出/撤销在联网时核对，离线最长有效期明确可见。
- VerificationReport / BuildReport：steps，每步有命令、目标、started_at、ended_at、status（passed|failed|not_run）、artifact_paths、evidence_hashes，不包含真实密钥。
- BackupManifest / RestoreReport / ReleaseManifest：schema_version、格式版本、校验和、兼容版本、included/excluded数据类别、验证引用；ReleaseManifest 另列版本、依赖锁摘要和feature_matrix。

资源执行按协议分流：torrent 通过 qBittorrent/选定引擎；Usenet 仅在已配置支持下载器时启用，否则返回unsupported；HTTP/WebDAV/local通过受控暂存任务，再调用选定引擎的导入能力。平台不自行重复整理同一文件。手动链接必须由用户确认对应作品/季集，识别不确定时保持待确认，不自动归入同名作品。

Web/移动端的可见资源与来源权限一致；儿童策略同时作用于元数据、海报、日历、播放、字幕与通知内容，不只隐藏主列表。

移动技术参考（固定版本在D1能力验证后锁定，不以latest浮动依赖发布）：
- https://reactnative.dev/docs/security
- https://docs.expo.dev/versions/latest/sdk/video/
- https://github.com/video-dev/hls.js
- https://jellyfin.org/docs/general/clients/
