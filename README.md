# 幕间 · 家庭私人影院

家庭个人使用的 Web/PWA 与 Android/iOS 客户端。后端为 FastAPI + SQLite，接入 Sonarr/Radarr、qBittorrent、Jellyfin、索引服务和配置的文件来源。

当前交付范围是完整计划的代码与本地验证，暂不部署。真实资源下载、设备解码、通知送达与签名安装不由模拟测试替代。

功能包括独立成员和儿童权限、个人收藏与进度、家庭请求和审批、整剧/季/集/未来更新、质量规则、聚合来源搜索、可靠后台任务、下载暂存与显式导入、站内直放/HLS、轨道和媒体版本切换、日历与通知、授权离线下载、可恢复的媒体隔离与备份。来源覆盖由配置决定；HolyArrs 未确认的写能力会明确拒绝。

- 完整能力与证据：docs/FEATURE-MATRIX.md
- 开发及本地包：docs/OPERATIONS.md
- 验收边界和清单：docs/ACCEPTANCE.md
- 当前状态：docs/STATUS.md
- API：docs/openapi.json；生成客户端：packages/api-client

快速开发：安装 Python 3.12+ 与 Node 24，按 OPERATIONS 安装锁定依赖，构建 frontend，使用 scripts/cinema.py init 生成本地配置，再显式启动 scripts/dev.py。执行器通过 scripts/run_worker.py --loop 单独运行。脚本不会自动打开浏览器。

原生工程位于 apps/mobile。开发用 JS/Hermes 导出与原生 SDK 构建分别验证。SDK、签名及实际设备环境尚未完成的项目会保持 not_run，不标为通过。没有自动推送、商店发布或真实服务部署。
