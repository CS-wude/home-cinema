# 本地代码交付

范围为总计划 A—E 的 22 项代码任务，功能入口、权限和环境边界见 [能力矩阵](../FEATURE-MATRIX.md)。任务审查及最终修复记录见 [审查记录](../review/final-review.md)，本地保留 `development/full-product` 分支，不执行部署或推送。

## 可复核材料

交付目录为项目根下 `artifacts/release-0.2.0`：

- `source.zip`：代码、锁文件、迁移、契约、配置模板和文档。
- `web.zip`：与验证报告完整文件哈希一致的 Web/PWA 构建。
- `backend/*.whl`：从捕获的源码在干净临时目录生成的后端安装包。
- `native-projects.zip`：Android/iOS 工程与共享客户端。
- `native-export.zip`：双平台 Hermes 字节码与导出元数据，单列为 JavaScript 导出。
- `verification.json`、`native-build-*.json`、`manifest.json`：代码检查、原生前置检查、源文件和产物哈希及未运行项。
- `dependency-licenses.json`：锁定依赖与许可元数据。

最终报告在 `artifacts/verification-final.json`，逐项日志在同名 `.logs` 目录。独立安装包检查记录在 `artifacts/wheel-smoke-final.json`，将实际 wheel 安装到临时目录，在项目之外验证导入、17 次迁移、私有响应头、未登录访问限制、Web 外壳和配置模板。合成视频的真实浏览器观察见 [隐藏浏览器记录](2026-12-03-hidden-browser.md)。这些报告的状态及哈希是证据；目录或文件存在本身不等于通过。

## 重现命令

以下命令不部署服务，不打开浏览器；已有报告或交付目录应改用新的输出路径，避免覆盖历史证据。

```sh
.venv312/bin/python scripts/verify.py --output artifacts/verification-final.json
.venv312/bin/python scripts/build_mobile.py android debug
.venv312/bin/python scripts/build_mobile.py ios simulator
# 在 apps/mobile 目录执行，使用已安装依赖，不调用云构建：
CI=1 EXPO_OFFLINE=1 EXPO_NO_TELEMETRY=1 npx --no-install expo export --platform ios --platform android --output-dir ../../artifacts/mobile-export
# 回到项目根目录：
UV_OFFLINE=1 .venv312/bin/python scripts/build_release.py --output artifacts/release-0.2.0 --verification artifacts/verification-final.json --native-report artifacts/native-android-release.json --native-report artifacts/native-ios-release.json --native-export artifacts/mobile-export
```

原生报告需将对应 `build_mobile.py` 的 JSON 标准输出保存到命令中指定的文件。构建助手退出码 2 表示 failed/not_run，应读取报告，不能解释为原生编译成功。

## 环境边界

当前宿主未通过 Android SDK/离线 Gradle 前置检查，且没有完整 Xcode，因此原生安装包、模拟器和真机均为 `not_run`。发布清单的 `all_code_passed` 因原生构建未运行而保留 false；单独的 `code_checks` 记录后端、Web、native 单元测试、共享客户端、契约和构建结果。真实 Windows 文件读取/移动、Jellyfin、下载器、索引来源、设备解码、离线后台行为和外部通知均未通过实际环境验收。

实际部署或配置媒体组件后，按 [环境验收说明](../ACCEPTANCE.md) 另行验收。此交付不含 `.env`、数据库、解密/签名密钥、私人影片或离线缓存。
