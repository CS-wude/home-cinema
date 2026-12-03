# 全部代码能力矩阵

版本：0.2.0，2026-12-03。这里只记录代码与证据，不表示已经部署或通过真实资源、设备与商店验收。

| 要求 | 已实现入口 | 本地证据 | 环境验收 |
|---|---|---|---|
| R01 工程与升级 | 应用工厂、校验配置、SQLite WAL/事务迁移、哈希依赖锁、能力契约 | migrations、contracts、backup_upgrade 测试 | 目标主机升级未运行 |
| R02 成员身份 | 管理员/成员/儿童、独立媒体账号映射、Cookie/设备会话、轮换与撤销、审计 | auth、identity、member 相关测试 | 实际家庭账号未配置 |
| R03 全链权限 | 作品/请求/片库/图片/播放/任务/通知/离线均检查成员；未知儿童分级拒绝 | identity、subscriptions、playback_auth、offline_routes、push、负向集成 | 真实 Jellyfin 用户策略待核对 |
| R04 聚合检索 | 并发、取消、分页、排序、大小/语言/画质筛选、来源归因、候选替换失效 | sources、source_store、rules 与 Web 来源测试 | 覆盖取决于配置来源，未验证全网覆盖 |
| R05 来源适配 | Prowlarr/Jackett/Torznab/Newznab、WebDAV、本地、手动链接；HTTP、BT、NZB 传输 | transfers 的实际临时文件及 HTTP 契约替身测试 | 私有来源/真实下载未运行 |
| R06 家庭工作流 | 收藏、配额、请求/审批、整剧/未来/季/集、质量策略快照与家庭冲突检查 | subscriptions、rules、engine_handlers | 引擎现有规则与目录需实际核对 |
| R07 持久执行 | 围栏租约/续期、幂等、未知结果核对、退避、人工重试、后台对账、SSE/轮询 | jobs、worker、engines、transfers、task_routes | 长时间真实断电与网络恢复待验收 |
| R08 状态分层 | 下载/引擎文件/个人媒体库识别/播放协商区分；提供方 ID 精确映射 | tracking、reconcile、availability、集成链路 | 同名、不同集序和实际扫描时延待验收 |
| R09 媒体维护 | 版本与轨道、字幕上传、匹配更正、空间/权限、隔离预览、共享订阅复核、恢复 | storage、playback_auth、版本选择测试 | Windows 原生文件移动与实际路径权限未运行 |
| R10 站内播放 | 有权媒体协商、受控直放/HLS、音轨字幕/版本切换、续播、下一集、会话撤销 | Web/native 播放测试、隐藏浏览器合成视频解码 | 实际转码、字幕烧录、电视与设备解码待验收 |
| R11 个人首页 | 独立进度按服务端顺序合并、继续观看、最近入库、收藏、个人追剧 | progress、home_progress、availability、隐藏浏览器 | 多设备长期弱网场景待验收 |
| R12 通知 | 站内已读、偏好/免打扰、email/webhook、显式启用的 Web/Expo Push、去重与撤销 | notifications、push 的模拟发送测试 | 未申请证书/未发送真实通知 |
| R13 Web/PWA | 完整中文页面、响应式、键盘/遥控方向键、无障碍标签、离线外壳与升级提示 | Web 测试/构建、私有 API no-store、隐藏浏览器 | PWA 安装与真实大屏遥控待验收 |
| R14 原生 App | Android/iOS 工程、安全会话、搜索/请求/追剧/观看/离线/通知、哈希与授权复核 | native 单元测试、双平台 Hermes 导出 | 原生编译/安装/后台行为/真机仍 not_run |
| R15 交付与恢复 | Web 包、Python wheel、原生工程、哈希清单、升级/备份/恢复、验收工具 | verify.py、build_release.py、build_mobile.py、相关测试 | SDK、签名和真实服务验收单列，不提升为通过 |

HolyArrs 适配采用能力探测；没有经过协议和所有权验证的写操作会明确拒绝。默认执行引擎为 Sonarr/Radarr，同一作品不会由两个引擎自动重复管理。

字幕/语言规则只使用来源明确提供的属性；未知属性不会冒充已验证。媒体库分页达到上限或提供方身份不唯一时保留未知状态，不按标题猜测。下载完成和媒体文件入库均不等于设备已经能够解码。
