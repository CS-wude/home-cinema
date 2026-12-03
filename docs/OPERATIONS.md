# 本地开发、恢复与交付

这些是准备好的操作入口，本次开发不会自动执行部署或连接真实服务。

## 启动代码

Python 3.12+、Node 24。Python 依赖见 backend/requirements.lock（完整哈希锁），开发依赖见 backend/requirements-dev.lock。前端和 App 分别执行 npm ci，使用各自 package-lock.json。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r backend/requirements.lock
.venv/bin/python -m pip install --require-hashes -r backend/requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/cinema.py init
.venv/bin/python scripts/dev.py --env .env
```

初始化配置不会覆盖现有 .env。首次登录页使用初始化口令建立管理员。后续使用成员账号，分别绑定 Jellyfin 用户，初始化口令不再替代会话。服务地址和凭据只在服务器配置；平台来源与 Prowlarr/Arr 的自动化来源是独立配置，不能认为添加一个即自动同步另一个。

后台执行器需单独显式启动：

```sh
.venv/bin/python scripts/run_worker.py --env .env --loop
```

单实例锁、租约和未知结果核对保护共享任务。Worker 负责执行、对账、离线文件准备、可配置通知。浏览器关闭后仍可持续工作。没有配置引擎质量档案和媒体根目录时，新增自动化作品会明确失败；在配置修正后从后台任务入口核对后重试。

Windows 使用 .venv\Scripts\python.exe。未来部署到指定 Windows 主机时，组件、配置、数据和媒体路径应显式放 D 盘；当前没有执行该部署。Compose 是可选模板，不会自动启用局域网公开访问或为媒体组件代建账号。实际路径挂载、ACL、TLS、硬链接与剩余空间需按目标环境验收。

## 来源、导入与维护

来源凭据及私有候选由 sources.key 加密。检索范围来自配置的来源，不承诺字面意义的全网覆盖。手动 HTTP 链接必须属于配置的来源根地址；magnet 以确定的信息哈希核对，NZB 通过已配置下载器接收。源文件不会在检索时移动或删除。

HTTP/WebDAV/本地文件先进入私有暂存区。管理员确认提供方编号和剧集季集后可显式请求引擎导入；引擎必须能访问同一暂存路径。命令接受、下载完成、入库记录和媒体扫描是不同状态，不凭标题或单一百分比推断完成。

媒体清理需设置 CINEMA_LIBRARY_ROOTS，先预览再确认隔离。当前家庭订阅中的媒体、无法验证身份或已变化的文件不会被清理。文件移动拒绝覆盖既有目标；隔离记录可恢复，至少保留七天且不会自动永久清空。旧身份预览必须重新生成，已经隔离的文件仍有恢复入口。

## 通知与离线授权

邮件需要服务端 SMTP/TLS 配置，webhook 根源必须在 CINEMA_WEBHOOK_ORIGINS 显式允许。Web/Expo Push 默认关闭；启用还需相应的密钥、发送配置和设备主动授权，不在本次开发期间申请或发送。

离线文件仅供授权账号与设备使用。有效期默认 72 小时，可在一小时到七天之间配置。联网恢复后校验会话、成员策略和授权；完全离线期间不能即时获知远程撤销，有效期届满后本地不允许播放。更换账号不会展示之前账号的本地文件。客户端下载有大小上限、断点状态、完整 SHA-256 校验及删除入口。

## 备份与恢复

```sh
.venv/bin/python scripts/cinema.py backup --source data/cinema.sqlite --output backups/new-backup
.venv/bin/python scripts/cinema.py restore --source backups/new-backup --output recovered/new-data --key /secure/sources.key
```

默认备份包含保密数据库（包括成员密码哈希和加密设置），不包含解密密钥、.env、媒体、暂存文件或离线缓存。单独安全保管 sources.key；也可以在明确选用 --include-secrets 时把密钥与备份一起保存到私有备份位置。错误密钥、数据篡改、迁移校验错误和不兼容的新版本会被拒绝。

恢复仅发布到新目录，先在私有临时目录完成验证与升级。恢复后撤销所有会话与离线授权、清除设备推送注册；未结束的远端任务先核对结果，不直接重发。通知的未确认发送结果保持未知，不盲目补发。恢复不会移动媒体，也不会重新启用已经撤销的会话。

## 可复现检查与本地包

```sh
.venv/bin/python scripts/generate_client.py
.venv/bin/python scripts/verify.py --output artifacts/verification.json
.venv/bin/python scripts/build_mobile.py android debug
.venv/bin/python scripts/build_mobile.py ios simulator
.venv/bin/python scripts/build_release.py --output artifacts/new-release --verification artifacts/verification.json
```

verify 不会部署或打开浏览器。构建报告区分 passed、failed、not_run，记录命令、目标、时间和证据哈希；原生工具缺失不会被记为成功。Android 本地 debug 构建在需要时生成公开约定的开发签名，发行签名必须另行配置。后端 wheel 包含数据库迁移；Web 与原生工程分别打包。发布清单列出源文件与产物哈希，不包含私有配置、数据库或生产签名密钥。Docker 模板和实际目标设备构建需要另行执行验收。
