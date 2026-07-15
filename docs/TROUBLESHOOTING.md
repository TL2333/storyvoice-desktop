# 故障排查

- **CosyVoice2 unavailable**：运行 `.venv/bin/python scripts/check-models.py`。必须补齐 `llm.pt`、`flow.pt`、`speech_tokenizer_v2.onnx`、ttsfrd，并在独立环境安装仓库要求的依赖。不要把文件从临时下载目录盲目移动后宣称模型完整，应按模型来源校验哈希。
- **CUDA OOM**：确认只有一个 GPU Worker，关闭其他占用 GPU 的模型，重启失败任务。8GB 显存不应让文本 LLM 与 TTS 同时常驻。
- **FFmpeg not found**：安装 FFmpeg，将 `bin` 加入 Windows PATH，然后运行 `scripts/check-ffmpeg.ps1`。
- **整书生成被阻止**：低置信度句子必须在文本编辑器中确认，或修正角色/类型后取消“待复核”。
- **Tauri 无法编译**：安装 Rust stable MSVC、Visual Studio 2022 C++ Build Tools、Windows 10/11 SDK 与 WebView2 Runtime。
- **端口占用**：默认端口固定为 `127.0.0.1:8765`。开发时若必须调整，需要同时修改 sidecar 启动参数与桌面端 `VITE_API_BASE`；正式版还需重新构建，不能只修改 `.env`。
- **数据库结构错误**：不要删除数据后依赖自动建表；运行 `alembic current` 和 `alembic upgrade head`。
