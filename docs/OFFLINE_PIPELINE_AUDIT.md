# 离线 AI 有声书流水线审计

审计日期：2026-07-15

审计对象：当前共享工作树
结论：离线 EPUB → 音频 → 自包含 `.aibook` 的产品流水线和协议测试已建立；可复现的端到端证据使用显式 Mock TTS。CosyVoice2 本机真实推理当前 **NOT READY**。

## 范围与产品边界

StoryVoice Desktop 是 Windows 11 的 React + Tauri 前端产品，FastAPI 只是随桌面应用运行的本机 sidecar。桌面端和 Android 阅读器是两个独立仓库、两个独立软件；唯一交接物是用户手动复制的 `.aibook` 文件。

本仓库没有 Android 客户端，也没有手机 API、LAN discovery、二维码配对、WebSocket、账号、云同步或自动传输代码。FastAPI 的配置、sidecar 启动参数和前端 URL 检查只接受 `127.0.0.1`，不是局域网服务。

## 审计结论

| 能力 | 状态 | 证据和限制 |
| --- | --- | --- |
| EPUB 导入和 spine 解析 | Real | 读取真实 EPUB ZIP/OPF/XHTML，生成稳定章节、句子、源 SHA-256 和正文 fingerprint。 |
| `chapter_id` / `segment_id` | Real | 按 1-based spine、段落、句子序号生成；协议测试核对包内集合与内嵌 EPUB 完全一致。 |
| 角色/句型分析 | Mock/规则型 | MVP Rule LLM 是明确标记的本地规则 Provider，不是大模型推理；低置信度内容进入审核。 |
| Mock TTS | Mock | 确定性正弦测试音，只用于缓存、拼接、时间轴、导出和恢复测试，不是 AI 语音。 |
| 本地 Voice Sample 导入 | Real | 复制、SHA-256、FFmpeg 单声道 24 kHz PCM16 规范化、时长/采样率记录和 QC 已实现；测试实际覆盖 WAV 转换。 |
| CosyVoice2 接入 | Real infrastructure / Blocked runtime | Provider、独立 Python 探测、结构化错误和长驻 JSONL 推理子进程已实现；同一章节/整书任务复用一次模型加载，并在成功、失败、超时或崩溃后清理。当前源码、模型和依赖不完整，未执行真实推理。 |
| 句级音频缓存 | Real | 根据文本、Voice Profile、样本和 Provider 参数缓存，失败不会静默生成 Mock。 |
| 章节拼接和编码 | Real | FFmpeg 实际拼接句级 WAV，并生成章节音频；生产路径使用 AAC M4A 48 kHz。 |
| 文本—音频时间轴 | Real frame timing | 使用已生成音频的帧边界，携带文本和 EPUB 来源位置；不是 forced alignment 或 WhisperX。 |
| `.nvaudio` / `.aibook` | Real | 自包含 ZIP、Schema、哈希、时间轴、角色、严格校验和 Android fixtures 已实现。端到端测试的语音来源是 Mock。 |
| 原子导出 | Real | 目标目录临时文件、内外包重开校验、成功后原子重命名、失败清理、显式覆盖。 |
| React 前端 | Built | 本轮 `npm ci` 后生产构建通过。 |
| Tauri/NSIS 安装包 | Not tested | 当前 WSL 没有 Rust/Cargo，未构建原生 Tauri shell 或 Windows 安装包。 |
| Android 导入 | Out of repository | 提供协议资产与 fixtures，但本轮没有 Android 工程或设备执行证据。 |

## 本轮实测证据

环境：Python 3.12.3、Node 20.19.6、npm 10.8.2、FFmpeg/ffprobe 6.1.1、NVIDIA GeForce RTX 4060 Laptop GPU 8188 MiB、driver 592.27。

```bash
.venv/bin/pytest -q
```

结果：104 项全部通过。

覆盖范围包括完整 Mock MVP、持久化 Worker 恢复、CosyVoice2 结构化健康状态、四份 Schema、八组有效/无效 fixtures、ZIP 安全限制、跨语言哈希向量、EPUB 解析、缓存和路径、`.aibook` 原子导出、失败清理、Voice Sample 授权和转换。

```bash
.venv/bin/pytest --cov=backend --cov-report=term --cov-fail-under=64 -q
```

结果：104 项通过，总 coverage `75.05%`，高于 CI 的 64% 门槛。

```bash
cd desktop
npm ci --no-audit --no-fund
npm run build
```

结果：依赖安装成功，Vite 8.1.4 生产构建成功，74 个模块完成转换；`npm audit` 报告 0 个已知漏洞。这个结果只证明 React 前端可构建，不等于 Tauri/NSIS 原生应用已构建。

```bash
.venv/bin/python -m backend.cli.validate_aibook \
  protocol/fixtures/valid-minimal/sample.aibook
```

结果：退出码 `0`，一章、三个片段、一个音频，默认 ffprobe 检查通过，无错误或警告。两章 fixture 同样通过。六个无效 fixture 分别按预期返回路径、版本、哈希、缺文件、时间轴和句子集合错误。

详细哈希与复现命令见 [OFFLINE_AIBOOK_TEST.md](OFFLINE_AIBOOK_TEST.md)。

## 导出完整性

导出前 preflight 检查：

- 源 EPUB 是否仍存在，精确字节 SHA-256 和正文 fingerprint 是否仍与导入时一致。
- 每章是否有句子、音频和可读时间轴，时间轴 `segment_id` 顺序和集合是否与数据库一致。
- 音频 QC、待审核数量、章节/句子/音频计数、总时长和预计大小。
- 用户选择的目标路径；Windows 下拒绝写入 Program Files。

写入阶段先在目标父目录产生临时文件。内层 `.nvaudio` 校验成功后才建立外层 `.aibook`，完整外层包再次重开验证后才原子发布。目标已存在时默认抛出错误；前端必须展示明确覆盖确认。测试验证覆盖后包仍可读，且目录没有残留 `*.tmp`。

## Voice Sample 与授权

Voice Sample API 支持 WAV、MP3、FLAC、M4A、MP4 和 MKV。原文件仅复制到本地工作目录并记录 SHA-256；规范化和 QC 都在本机 FFmpeg/ffprobe 完成。CosyVoice2 选择样本时同时要求：

- Voice Profile 已确认声音使用授权。
- 具体 Voice Sample 已确认授权。
- 参考文本非空且准确。
- 样本 QC 已通过。

仓库测试实际执行了 WAV 导入和转换，并验证了允许格式集合、拒绝非法格式/空文本、授权与 QC 筛选。不能把“格式集合测试”表述为每种容器都已完成真实转换测试。

## 协议与 Android 交接

协议当前固定为 `1.0`。Schema 允许未知字段以便兼容扩展，但必填字段和交叉一致性保持严格。校验器覆盖 ZIP 路径穿越、重复路径、符号链接、条目数/展开大小/单文件大小/压缩比、UTF-8、重复 JSON key、哈希、EPUB 解析、fingerprint、章节/句子集合、角色引用和音频时长。

`protocol/fixtures/valid-minimal/sample.aibook` 可复制到任意无关目录后独立校验，包内不含工作区绝对路径。fixture generator 的输出与提交资产逐字节一致。Android 团队应复制 `protocol/schemas/`、`protocol/fixtures/` 和 `protocol/test-vectors/`，在 Android 仓库中建立同等验收；不应调用本仓库 FastAPI。

## CI 状态

`.github/workflows/ci.yml` 已配置：

- Python 3.12、FFmpeg、全新 SQLite migration、pytest 和后端 coverage 下限 64%。
- 有效 `.aibook` CLI 验证与全部无效 fixtures 拒绝。
- fixtures 之外的模型权重、用户 EPUB 和音频二进制扫描。
- Node 22 下的 `npm ci` 与 React production build。
- Windows runner 下的 Rust `cargo check`，使用无模型下载的 sidecar 占位文件检查 Tauri 原生配置。

本轮只验证了本地命令和 workflow 内容，没有观察到 GitHub Actions 远端运行，因此不声称远端 CI 已 green。

## 当前阻塞与下一验收点

1. 修复 CosyVoice 源码子模块、完成正式模型文件并安装独立环境依赖，再用本人或已授权 Voice Sample 做真实推理；当前不能声称 AI 声音生成成功。
2. 在 Windows 11 安装 Rust/Cargo 后构建 Tauri/NSIS，验证 sidecar 打包、首次启动、`LOCALAPPDATA` 数据路径和系统保存对话框。
3. 在独立 Android 仓库运行 Schema、test vectors、有效/无效 fixtures 和手动文件导入测试。
4. 生产多角色分配和实际长篇小说性能仍需单独验收，当前固定集成测试不能替代真实书籍压力测试。
