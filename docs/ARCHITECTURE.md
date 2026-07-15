# StoryVoice Desktop 架构

## 产品边界

StoryVoice Desktop 是 Windows 11 本地前端产品。桌面端和 Android 阅读器是两个独立仓库、两个独立应用；运行时不互相连接。

```text
Windows 11 桌面端
┌─────────────────────────────────────────────────────────────┐
│ React UI ── Tauri 2                                         │
│                  │ HTTP，仅 127.0.0.1                       │
│                  ▼                                          │
│ FastAPI sidecar ── SQLite/Alembic ── 持久化单 Worker         │
│                  │                                          │
│                  ├─ EPUB / Rule LLM / Audio / Package       │
│                  └─ 子进程：Mock TTS 或 CosyVoice2          │
└─────────────────────────────────────────────────────────────┘
                         │
                         │ 导出一个自包含的 book.aibook
                         ▼
                  用户手动复制文件
                         │
                         ▼
              独立 Android 阅读器手动导入
```

图中的最后一段是文件传递，不是网络连接。项目没有手机 API、LAN discovery、二维码配对、WebSocket、账号、云同步或自动传输。USB、数据线、聊天工具、网盘等只是用户自行选择的复制渠道，不属于协议或应用运行时。

## 桌面运行时

- React 负责书籍、角色、Voice Sample、生成任务、审核、导出前检查和系统保存对话框界面。
- Tauri release 启动本地 sidecar；前端 API 地址、应用配置和 sidecar 入口都只允许 `http://127.0.0.1:8765`。
- FastAPI 只服务本机前端，不是 Android 或局域网服务端。主 API 环境不导入 torch、torchaudio 或 CosyVoice。
- SQLite 保存书籍结构、角色、样本元数据、音频记录和任务状态。Alembic 管理数据库迁移。
- 单 Worker 从 SQLite 队列取任务，避免并发争用单块 GPU。进程重启时遗留的 `RUNNING` 任务回到 `QUEUED`，失败任务可以重试。
- Provider Registry 隔离 EPUB、LLM、TTS、音频、对齐和打包实现。真实 Provider 健康检查或推理失败时不会静默切换成 Mock。

## 本地数据位置

开发模式默认把书籍工作目录放在仓库的 `workspace/` 下，每本书使用独立目录保存源 EPUB、句级 WAV、章节音频、时间轴和临时导出物。Voice Sample 按 Profile 和 Sample ID 单独保存在 `voicebank/voices/`，同时保留本地源文件副本和规范化 WAV；大二进制不写入 SQLite。

Windows 冻结应用使用 `LOCALAPPDATA/StoryVoice` 作为应用数据根目录。最终 `.aibook` 写入用户通过系统保存对话框选择的位置，不写入 Program Files。

## 离线生成流水线

```text
EPUB 原始字节
  ├─ SHA-256
  └─ spine 顺序解析
       ├─ chapter_id / segment_id
       ├─ 正文 fingerprint
       └─ 角色与句子审核
              │
              ▼
       显式选择 TTS Provider
       ├─ Mock：确定性正弦测试音
       └─ CosyVoice2：独立 Python 子进程
              │
              ▼
       句级 WAV ── FFmpeg 拼接 ── 章节 M4A
                               └─ 毫秒时间轴
                                      │
                                      ▼
                              book.nvaudio
                                      │
                             + 原始 book.epub
                                      ▼
                                book.aibook
```

EPUB Provider 按 spine 顺序解析正文。当前稳定标识格式是 `chNNN-pNNNN-sNNNN`，三个序号都从 1 开始；同一 EPUB 和同一解析器产生相同标识。包内时间轴同时携带完整文本、`source_href`、段落序号和句子序号，Android 不应依靠猜测重新建立映射。

章节拼接和容器编码由本机 FFmpeg 实际执行。当前时间范围来自已生成音频的帧边界，不是 forced alignment，也不是 WhisperX 对齐。生产桌面导出 AAC M4A 48 kHz；协议 fixtures 为便于跨平台复现使用 PCM16 WAV 16 kHz。

## Voice Sample 工作流

1. 用户为 Voice Profile 导入 WAV、MP3、FLAC、M4A、MP4 或 MKV，并填写准确参考文本。
2. 后端把原文件复制到本机 `voicebank/voices/`，计算源文件 SHA-256；不会上传到外部服务。
3. FFmpeg 生成单声道 24 kHz PCM16 WAV。
4. 后端记录时长、采样率，并执行音量、静音和削波检查。
5. CosyVoice2 选择样本时同时要求 Profile 授权、样本授权、非空参考文本和通过的 QC。
6. Provider 子进程接收规范化本地路径、参考文本和授权状态。任何真实 Provider 错误都会显式返回，不会生成 Mock 替代品。

## 导出事务

导出前检查源 EPUB 是否存在、原始字节 SHA-256、正文 fingerprint、章节和句子集合、章节音频、时间轴顺序、音频 QC、待审核项、数量、总时长和大小。默认目标格式是 `.aibook`。

后端在目标目录创建临时文件，先生成并校验 `book.nvaudio`，再生成外层包，然后重新打开完整 `.aibook` 执行协议校验。只有校验通过才原子重命名到用户选择的最终路径；失败时删除临时文件。已有文件默认拒绝，只有前端明确确认并传入 `overwrite=true` 才能覆盖。

## Real 与 Mock 状态

- Builtin EPUB 解析、哈希和正文 fingerprint：真实实现。
- Rule LLM：明确标记的规则型 MVP Provider，不是大模型推理。
- Mock TTS：确定性合成测试音，只验证缓存、拼接、时间轴和打包。
- 音频拼接、时间轴生成、协议校验和原子导出：真实本地实现。
- CosyVoice2：Provider、隔离探测和推理子进程已接入，但本机依赖、源码和模型不完整，当前 **NOT READY**，没有真实推理成功证据。

当前 WSL 已通过 React 生产构建，但没有安装 Rust/Cargo，因此本轮未构建或验证 Tauri/NSIS Windows 原生安装包。
