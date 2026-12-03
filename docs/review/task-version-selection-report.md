# R09 媒体版本选择

Web 和移动端可选择已授权媒体的版本。播放服务返回实际选中的版本 ID，对不匹配的显式请求返回 409。切换版本清除已选轨道，已载入的媒体按当前位置重新协商，初次读取历史失败后重新读取历史。Web 取消旧列表请求，移动端忽略离开条目后返回的结果。离线授权在数据库事务内比较显式请求的上游地址，拒绝与现有活动授权冲突的版本。

| 工作目录 | 命令 | 结果 |
| --- | --- | --- |
| 根目录，改动前 | .venv312/bin/python -m pytest -q backend/tests/test_playback_auth.py -k explicit_version | 1 failed, 34 deselected，PlaybackStart 拒绝 media_source_id |
| 根目录，改动后 | .venv312/bin/python -m pytest -q backend/tests/test_playback_auth.py backend/tests/test_offline*.py | 42 passed, 1 warning，Starlette 依赖弃用提示 |
| frontend | npm test -- player.test | 11 passed |
| frontend | npm run build | 通过，HLS 产物 599.13 kB，Vite 提示超过默认分块阈值 |
| apps/mobile | npm test | 13 passed |

验证使用模拟服务与客户端测试环境。未连接真实媒体服务、运行可见浏览器或构建移动端 SDK。版本列表在客户端最多展示 100 项。

## 评审修复

移动播放器在授权失败、令牌轮换和离线授权失效时，先保存有效位置并标记媒体已卸载。新媒体加载后才恢复读取播放器时钟。在 apps/mobile 执行 npm test，回归用例先复现了卸载后重新载入收到 0 ticks（期望 490000000），修复后 13 项通过。同一用例验证授权失败后切换版本保留 450000000 ticks，并继续覆盖首次历史读取失败后的重试。
