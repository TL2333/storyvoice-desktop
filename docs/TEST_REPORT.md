# 第一轮测试报告

测试日期：2026-07-14；环境：WSL2/Linux、Python 3.12.3、Node 20.19.6、FFmpeg 6.1.1、RTX 4060 Laptop 8188 MiB。

## 自动测试

```text
.venv/bin/pytest --cov=backend --cov-report=term-missing -q
17 passed
backend statement coverage: 64%
```

覆盖的用例包括 EPUB spine 解析、中文切句、稳定且唯一的 `segment_id`、manifest/时间轴校验、重叠/越界/缺失 ID、缓存键、Zip/path traversal、Windows 安全输出名、声音授权、静音/空音频检查、Alembic 全表迁移、Mock 单句 WAV、章节 AAC、缓存命中、`.nvaudio`、`.aibook`、中断恢复和失败任务重试。

`alembic check` 输出 `No new upgrade operations detected`；迁移测试确认需求中的 16 张表全部存在。

## 实际 API 闭环

使用 FastAPI `TestClient` 与真实持久化 Worker 执行：

```text
EPUB multipart 导入 → 2 章 / 7 句
创建 synthetic_mock 旁白
单句任务 → COMPLETED，690 ms WAV
整书任务 → COMPLETED
导出任务 → COMPLETED
```

OpenAPI 中要求的 19 个端点全部存在；`/api/health`、`/api/providers/status`、`/openapi.json` 均返回 HTTP 200。

实际 `.nvaudio` 含 `manifest.json`、`characters.json`、两章 `audio/*.m4a` 和两章 `sync/*.json`。ffprobe 确认章节音频为 AAC、48 kHz、单声道，示例第一章时长 4.2 秒。

## 桌面端

从重新生成的 `package-lock.json` 执行 `npm ci` 成功；`npm run build` 的 TypeScript 与 Vite 生产构建成功：80 个模块，JS 190.82 kB（gzip 60.62 kB）。

Tauri 原生构建命令到达 Cargo 阶段后明确失败：当前 WSL 未安装 Cargo/Rust。因而 NSIS 安装包脚本已实现但未在本机产出/验证 EXE。

## Provider 与模型

- FFmpeg/ffprobe 检查通过。
- Mock TTS 闭环通过；它只生成测试音，不是语音质量测试。
- CosyVoice2 健康检查正确返回不可用：缺 `llm.pt`、`flow.pt`、`speech_tokenizer_v2.onnx`；既有 ttsfrd 为空，隔离环境还缺依赖。
- 因模型不完整，未执行真实输入/输出、耗时、显存峰值与泄漏测试；详见 `MODEL_TEST.md`。
- Windows 11、Python 3.11、Tauri/NSIS 与真实 CosyVoice2 仍需在权重和工具链齐备后复测。

