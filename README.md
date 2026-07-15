# StoryVoice Desktop / AI 小说配音工作室

StoryVoice Desktop 是一个基于 React 与 Tauri 的本地优先桌面前端产品，面向 Windows 11，用于处理用户自有、已获授权或允许使用的 EPUB 和声音素材。项目不会提供未经授权克隆真人声音的默认流程。

当前版本是第一轮 MVP：可导入 EPUB、解析章节与句子、生成稳定 `segment_id`、创建旁白 Voice Profile、生成句级测试 WAV、拼接章节 M4A、生成时间轴并导出 `.nvaudio`。CosyVoice2 通过隔离子进程 Provider 接入；当模型健康检查失败时不会静默回退，开发测试需显式选择 `mock` Provider。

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

也可以分别启动：

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn backend.main:app --host 127.0.0.1 --port 8765 --reload
```

```bash
cd desktop
npm install
npm run dev
```

API 文档位于 `http://127.0.0.1:8765/docs`。完整说明见 [docs](docs/)。

第一轮真实结果见 [测试报告](docs/TEST_REPORT.md)、[项目审计](docs/AUDIT.md)、[模型测试](docs/MODEL_TEST.md) 与 [未完成模块](docs/UNFINISHED.md)。

## 安全边界

- Voice Profile 必须记录授权确认；CosyVoice2 Provider 拒绝未确认授权的参考音频。
- 上传文件名和 EPUB ZIP 路径经过校验，工作产物仅写入 `workspace/books/{book_id}`。
- 大模型不在 API 请求线程中运行，GPU 队列默认并发为 1。
- `mock` 生成的是可验证流程的合成测试音，不代表真实 TTS 质量或 CosyVoice2 测试成功。
