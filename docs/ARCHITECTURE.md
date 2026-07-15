# 架构说明

```text
Tauri 2 / React
       │ HTTP on 127.0.0.1
FastAPI + SQLite/Alembic
       │ enqueue
Persistent single GPU Worker
       │
Provider Registry ── EPUB / LLM / TTS / Audio / Alignment / Package
                         │ subprocess
                  CosyVoice2 Python 3.10 env
```

主 API 是轻量环境，不导入 PyTorch。长时间推理由 SQLite 持久化队列交给单 Worker；重启时 `RUNNING` 任务回到 `QUEUED`。CosyVoice2 在独立 Python 进程中加载，阶段结束执行垃圾回收和 CUDA cache 释放。Provider 健康检查失败时不会静默改用另一模型。

书籍工作目录固定为 `workspace/books/{book_id}`，句级 WAV、章节母带、时间轴和导出物分别存放。SQLite 保存逻辑关系和可恢复任务，二进制不进入数据库。

MVP 的 LLM 是明确标记的规则 Provider；对话置信度默认较低，进入人工复核。MVP 对齐来自生成音频的真实帧时长，数据结构已预留 Media Overlays 字段。

