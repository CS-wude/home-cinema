# C1 受控 Jellyfin 播放通道

## 交付

- `backend/app/playback.py` 使用成员绑定的 Jellyfin 用户检查播放权限和单项媒体可见性，复用已有儿童分级规则。剧集单集缺少分级时读取该成员可见的剧集分级。协商调用 Jellyfin `POST /Items/{itemId}/PlaybackInfo`，发送保守的浏览器及移动端编解码配置。显式选轨先校验该媒体版本中的轨道，再向 Jellyfin 发送对应索引。
- `backend/app/routers/playback.py` 提供会话创建、撤销、直放、HLS 入口和分片代理。会话有效期为两小时。每次媒体请求均依赖当前 Web Cookie 或 Native Bearer 身份，检查会话归属、时间、撤销状态、成员策略版本、绑定账号和 Jellyfin 当前可见性。HLS 清单仅返回平台代理地址。代理限制配置源、基路径和当前媒体的播放路由，拒绝重定向，将 Jellyfin 凭据留在服务端。
- 代理保留字节范围响应及相关头，限制 HLS 清单大小，并在请求失败、读取完成或连接取消时释放上游响应和 HTTP 客户端。`get_authorized_session` 返回持久化 UTC 会话时间供 C2 决定跨会话进度顺序。
- 迁移 008、主应用路由注册和契约产物由主任务维护。

## 验证

- 先运行 `PYTHONPATH=backend .venv312/bin/python -m pytest backend/tests/test_playback_auth.py -q`，播放模块尚不存在，收集失败。
- 实现后同一命令通过 21 项。包含越权、儿童未知分级、Jellyfin 播放限制、撤销和过期、策略变化、URL 与重定向约束、选轨索引、HLS 地址重写、206 Range、连接关闭以及经真实 FastAPI 路由和 Bearer 身份解析的会话撤销。
- `PYTHONPATH=backend .venv312/bin/python -m pytest backend/tests -q` 通过 120 项。Starlette TestClient 产生一条 AnyIO 别名弃用警告。
- 已核对 Jellyfin 公开源码中的单项可见性、播放协商和流路由。使用单项 API 是因为 Jellyfin 10.10.7 的 ID 列表查询可以跳过库文件夹范围筛选。[单项媒体 API](https://github.com/jellyfin/jellyfin/blob/v10.10.7/Jellyfin.Api/Controllers/UserLibraryController.cs) · [可见性和集合筛选](https://github.com/jellyfin/jellyfin/blob/v10.10.7/Emby.Server.Implementations/Library/LibraryManager.cs) · [播放协商](https://github.com/jellyfin/jellyfin/blob/v10.10.7/Jellyfin.Api/Controllers/MediaInfoController.cs) · [HLS 路由](https://github.com/jellyfin/jellyfin/blob/v10.10.7/Jellyfin.Api/Controllers/DynamicHlsController.cs)

## 环境验证边界

上游请求由测试中的 HTTP 传输或响应模拟验证。真实 Jellyfin 的解码、转码、轨道格式与设备兼容性，以及硬件上的拖动和长时播放仍需验收。C1 统一保留零起点，客户端使用响应中的 `position_ticks` 执行 seek。会话撤销后无法取得新的媒体响应，已发出的字节和播放器已缓存的内容仍可继续播放。平台取消释放代理连接，上游转码任务由 Jellyfin 负责回收。播放配置采用受控范围内的保守默认值，按具体设备逐项协商编解码能力仍待上层提供设备配置。

## 第一轮审查修复

- 播放列表按支持的 HLS 标签和字段重新生成。仅输出类型约束允许的值和平台代理地址，重命名轨道名称及分组，剥除自由文本、会话元数据、未知扩展字段和标签。会改变 URI 解析的内容导向和变量定义，以及当前不支持的加密标签会显式失败。
- 显式切轨要求第二次 Jellyfin 协商的默认轨道与请求一致，并校验同一媒体版本及最终 URL 中的实际轨道参数。显式字幕使用确认的 Encode 交付方式。关闭字幕要求 Jellyfin 返回默认索引 `-1`，随后在 URL 中记录关闭状态并省略清单中的替代字幕轨道。HLS 视频变体及分片地址须保留已协商的轨道参数。返回默认轨道、缺少交付索引、请求未受支持的字幕交付或地址指向其他版本均失败。真实 Jellyfin 字幕烧录和浏览器呈现仍需环境验收。[Jellyfin 默认音轨与字幕](https://github.com/jellyfin/jellyfin/blob/v10.10.7/Jellyfin.Api/Helpers/MediaInfoHelper.cs) · [Jellyfin 流地址参数序列化](https://github.com/jellyfin/jellyfin/blob/v10.10.7/MediaBrowser.Model/Dlna/StreamInfo.cs)
- `.venv312/bin/python -m pytest backend/tests/test_playback_auth.py -q --tb=line` 在修复前复现 9 个失败。修复后通过 33 项，覆盖非 URI 元数据泄露、错误或缺失的选轨回执、字幕 Encode 和关闭成功路径、替代轨过滤及变体地址更换所选音轨的拒绝。
- 与通知模块并行修复期间，完整后端测试首次为 136 通过、1 项通知批次测试失败。通知测试独立复跑通过，最后一次 `.venv312/bin/python -m pytest backend/tests -q` 通过 137 项，保留一条 Starlette TestClient 的弃用警告。

## 第二轮审查修复

VTT 配置使用 Encode，并在显式启用字幕时通过 Jellyfin `AlwaysBurnInSubtitleWhenTranscoding` 请求烧录。继续核对 Jellyfin 返回的字幕索引和最终 HLS 地址中的 Encode 交付方式。关闭字幕保持独立校验。播放 API 契约无需改动。[Jellyfin PlaybackInfo 烧录请求传递](https://github.com/jellyfin/jellyfin/blob/v10.10.7/Jellyfin.Api/Controllers/MediaInfoController.cs)

- `.venv312/bin/python -m pytest backend/tests/test_playback_auth.py -q -k test_playback_http_rechecks_entitlement_and_auth_session --tb=line` 修复前为 1 通过、1 失败，模拟选择 VTT 的路由返回 409。
- `.venv312/bin/python -m pytest backend/tests/test_playback_auth.py -q --tb=line` 修复后 34 通过。新增参数场景经过 Bearer 鉴权、创建播放会话及读取 HLS 清单，并核对上游地址使用 VTT 索引和 Encode。真实 Jellyfin 字幕烧录仍需环境验收。
- `git diff --check -- backend/app/playback.py backend/tests/test_playback_auth.py` 通过。
