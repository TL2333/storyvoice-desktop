# StoryVoice Desktop / 离线 AI 小说配音工作室

StoryVoice Desktop 是面向 Windows 11 的 React + Tauri 桌面产品，用于在本机导入 EPUB、生成章节音频，并导出一个自包含的 `小说名称.aibook`。运行时正文、声音样本、模型推理、音频处理和打包都留在用户电脑上。

桌面端与 Android 阅读器是两个独立仓库、两个独立软件。两者之间唯一的数据交换方式是文件：桌面端导出 `.aibook`，用户通过 USB、数据线、聊天工具或网盘手动传到手机，再由 Android 应用手动导入。项目没有手机 API、LAN discovery、二维码配对、WebSocket、账号、云同步或自动传输。

## 当前状态

- EPUB spine 解析、稳定 `segment_id`、原 EPUB SHA256 和正文 fingerprint 已实现。
- 句级 WAV、章节 M4A、文本—音频时间轴、角色数据和自包含 `.aibook` 导出已实现。
- 导出前检查 EPUB、章节、音频、时间轴、待审核项和 QC；包写入临时文件、重新打开验证后才原子发布，覆盖必须明确确认。
- `.aibook` 1.0 Schema、有效/无效 fixtures、Android 可复现测试向量和独立校验 CLI 已提供。
- 本地 Voice Sample 支持 WAV、MP3、FLAC、M4A、MP4、MKV；原文件保留本地副本并计算 SHA256，FFmpeg 转为单声道 24 kHz PCM16 WAV 后执行音量、静音和基础音频 QC。
- Mock TTS 是显式选择的确定性测试音，只用于验证流水线，不是 AI 语音。
- CosyVoice2 Provider、隔离探测和推理子进程已接入，但本机环境当前 **NOT READY**，没有执行或声称真实语音推理成功。详见 [CosyVoice2 真实测试记录](docs/COSYVOICE_REAL_TEST.md)。

## 离线边界

Tauri 前端只访问 `http://127.0.0.1:8765`。FastAPI 是桌面应用内部 sidecar，配置和启动入口都会拒绝非 `127.0.0.1` 的监听地址；它不为手机或局域网设备提供服务。主 API 环境不导入 torch、torchaudio 或 CosyVoice，模型检查和推理只在配置的独立 Python 子进程中运行。

Windows 冻结应用的数据写入 `LOCALAPPDATA/StoryVoice`；最终文件写入用户通过系统保存对话框选择的位置。不会把运行数据写进 Program Files。

## 快速开始

Windows PowerShell：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\start-dev.ps1
```

WSL/Linux：

```bash
./scripts/start-dev-wsl.sh
```

也可以分别启动本地 API 和前端：

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn backend.main:app --host 127.0.0.1 --port 8765 --reload
```

```bash
cd desktop
npm ci
npm run dev
```

开发 API 文档位于 `http://127.0.0.1:8765/docs`。浏览器开发模式未提供原生保存对话框；Tauri 桌面模式使用系统保存对话框。

## 校验离线包

```bash
python -m backend.cli.validate_aibook path/to/book.aibook
```

有效包返回退出码 `0` 和 JSON 报告，无效包返回退出码 `2`。默认会用 ffprobe 检查包内音频；`--skip-audio-probe` 仅用于受限诊断，不应作为正式验收。

可提交给独立 Android 仓库的最小资产位于 `protocol/fixtures/valid-minimal/sample.aibook`。协议定义见 [protocol/README.md](protocol/README.md) 和 [离线包协议说明](docs/NVAUDIO.md)。

## 开发验证

```bash
.venv/bin/pytest -q
cd desktop && npm ci && npm run build
```

本轮实测为 104 项 Python 测试全部通过，后端 coverage 75.05%，Vite 8.1.4 前端生产构建通过，npm audit 为 0；当前 WSL 没有 Rust/Cargo，因此没有声称 Tauri/NSIS 原生安装包已构建。完整证据见 [离线包测试记录](docs/OFFLINE_AIBOOK_TEST.md) 和 [流水线审计](docs/OFFLINE_PIPELINE_AUDIT.md)。

## 授权与 Mock 规则

- 只导入本人、已获授权或许可允许使用的文本和声音。
- CosyVoice2 Voice Profile 和具体 Voice Sample 都必须确认授权；样本还必须有准确参考文本且 QC 通过，才能进入真实 Provider。
- Mock 必须以 `tts_provider=mock` 和 `source_type=synthetic_mock` 显式创建；真实 Provider 失败后不会静默回退 Mock。
- 仓库不提交用户 EPUB、真人音频或模型权重；协议 fixtures 只使用自编短文和无真人身份的合成测试音。
