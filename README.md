# 幕间 · 家庭私人影院

React + TypeScript、FastAPI、SQLite。统一家庭入口，接入 Sonarr、Radarr、Prowlarr、qBittorrent、Jellyfin。

**当前为代码候选版；按用户要求暂不部署，真实资源下载到设备播放的完整链路尚未验收。**

## 当前功能

- 作品与本地片库并行搜索、作品身份去重、单个来源故障隔离。
- 完整作品简介、质量和目录选择、指定季追剧、是否监控未来新季、是否立即搜索。
- 已有作品登记保留引擎原有设置；重复提交前重新核对引擎。
- 每 15 秒核对追剧状态，可展开查看集级下载、入库、未播出、未监控与异常状态。
- qBittorrent 任务进度和暂停/继续，兼容 4.x / 5.x 控制接口。
- 分页媒体库、继续观看、最近入库、剧集选集和 Jellyfin 播放入口。
- 家庭访问口令、服务状态与链路配置检查；组件密钥不返回浏览器。
- PWA manifest、图标与离线外壳；不缓存 API、视频或凭据。
- SQLite 备份、校验、恢复到新目录；接口 OpenAPI 与可复现检查工具。

## 开发启动

需要 Python 3.9+（建议 3.12）、Node 24。

```sh
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
.venv/bin/python scripts/cinema.py init
cd frontend
npm ci
npm run build
cd ..
.venv/bin/python scripts/dev.py
```

`init` 在没有 `.env` 时生成随机家庭口令，不覆盖已有配置。填写服务地址和凭据后重启；开发服务仅监听本机 8262，不自动打开浏览器。Windows 使用 `.venv\Scripts\python.exe`，其余 Python 命令相同。

前端开发可在 frontend 目录运行 `npm run dev`，代理到本机 8262。

## 服务连接

1. Sonarr / Radarr：配置媒体根目录、质量规则、可用索引和 qBittorrent 下载器。
2. Prowlarr：添加用户可访问的来源，并配置 Applications 同步到引擎；平台填写 Prowlarr 地址不会自动完成同步。
3. Jellyfin：扫描相同媒体目录，填写 `JELLYFIN_USER_ID` 和 `JELLYFIN_PUBLIC_URL`。
4. 后端 URL 使用后端可访问地址，public URL 使用观看设备可访问地址；容器内 localhost 不代表宿主机。
5. 下载和媒体目录使用同一父目录挂载；硬链接还取决于实际文件系统和权限。

播放通过 Jellyfin 自己的登录和播放器。当前平台共用家庭访问口令，并映射到一个家庭 Jellyfin 用户，不具备独立成员/儿童权限。

## 检查与维护

```sh
.venv/bin/python scripts/verify.py
.venv/bin/python scripts/cinema.py backup --output ./backups/first
.venv/bin/python scripts/cinema.py restore --source ./backups/first --output ./recovered
```

备份不包含 `.env`、其他组件配置或媒体。恢复要求全新目录；切换恢复后的数据库前先停止应用。详情见 [验收标准](docs/ACCEPTANCE.md)、[开发状态](docs/STATUS.md) 和 [OpenAPI](docs/openapi.json)。

## 范围和限制

- 资源覆盖取决于已接入来源，不承诺索引整个互联网；没有预置任何用户私有站点或凭据。
- 资源候选搜索只读；自动抓取、缺集和文件整理由引擎负责，不运行第二套竞争调度器。
- 指定季仅作用于新增作品；已有作品保持原策略。集级自定义订阅、日历、独立成员、通知、站内播放器与原生 App 属于后续范围。
- 服务检查仅验证 API 和配置存在，不能证明来源可用、磁盘可写或播放成功。
- 单实例、单 worker，进程内提交锁；上游写操作超时不会自动重试，重试前先核对作品是否已存在。
- PWA 安装需 HTTPS 或 localhost；不同手机系统的安装能力仍需设备实测。
- Dockerfile/Compose 仅作为部署模板，未进行本轮容器构建或正式部署。Windows 正式部署时需把程序、配置、数据与容器磁盘落实在 D 盘。

## 完整开发路线

[全部代码开发总计划](docs/superpowers/plans/2026-12-02-full-code-roadmap.md) 包含完整规格、5个子计划、22个任务和需求覆盖矩阵。计划项不代表当前已实现。
