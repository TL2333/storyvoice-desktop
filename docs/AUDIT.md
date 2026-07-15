# 第一轮项目审计（2026-07-14）

## 范围与结论

审计了 `/home/litianze2001/code` 下的顶层项目（排除 `.git`、`node_modules`、虚拟环境和构建产物）并搜索 FastAPI、Tauri、SQLite、EPUB、CosyVoice2、FFmpeg、Provider、Worker 与 ModelManager。当前工作区不存在 Novel Voice Studio 或同名代码，因此在独立的 `novel-voice-studio/` 初始化，不复用或修改无关仓库。

## 已完成/部分完成/缺失（编码前）

| 分类 | 结果 |
| --- | --- |
| 已完成 | 无本项目模块 |
| 部分完成 | 本机已有 CosyVoice 仓库、部分模型文件和独立 Python 3.10 环境 |
| 缺失 | FastAPI/Tauri/SQLite/EPUB/Provider/Worker/ModelManager/FFmpeg Service 全部项目代码 |
| 无法运行 | CosyVoice2：模型目录缺 `llm.pt`、`flow.pt`、`speech_tokenizer_v2.onnx`；`CosyVoice-ttsfrd` 为空；环境缺 `onnxruntime` 与 `hyperpyyaml` |
| 重复代码 | 本项目不存在，因而无重复；其他仓库不属于本项目范围 |
| 既有测试 | 本项目不存在，因而没有可运行的既有测试 |

## 环境

- Python：系统仅发现 3.12.3；CosyVoice 隔离环境为 3.10.20。
- Node.js 20.19.6 / npm 10.8.2。
- WSL FFmpeg/ffprobe 6.1.1 可用。
- Rust/Cargo 未安装，因此当前 WSL 只能验证 React 构建，不能验证 Tauri 原生编译。
- NVIDIA GeForce RTX 4060 Laptop GPU，8188 MiB，CUDA 在 CosyVoice 环境可见。

## 风险

- **显存**：8GB 不适合 LLM、TTS、WhisperX、pyannote 同时常驻。默认单 GPU Worker、阶段切换卸载、OOM 映射为可恢复任务错误。
- **依赖**：CosyVoice 与主 API 的 Python/CUDA 依赖冲突概率高，必须保持独立环境并通过子进程调用。
- **模型完整性**：现有 CosyVoice2 下载不完整，不允许将 Mock 测试表述为真实模型成功。
- **许可证**：本地 CosyVoice 源码许可证为 Apache-2.0；模型卡和每个用户导入素材仍需分别核对。软件只接受已授权声音，授权责任和确认信息进入 Voice Profile。
- **工具链**：Windows 打包前需安装 Rust MSVC、WebView2、Visual Studio C++ Build Tools 与 Tauri CLI。
- **格式**：EPUB 是 ZIP 容器，需防 Zip Slip/Zip Bomb/XXE；不使用页码定位。

