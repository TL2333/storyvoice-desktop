# API 说明

开发环境启动后，交互式 OpenAPI 位于 `http://127.0.0.1:8765/docs`。

核心流程：

1. `POST /api/books/import`，multipart 字段名 `epub`。
2. `GET /api/books/{book_id}/chapters` 与 `/segments`。
3. `POST /api/voice-profiles` 创建授权声音；Mock 测试音使用 `source_type=synthetic_mock`。
4. `POST /api/segments/{segment_id}/generate?book_id=...` 或 `POST /api/books/{book_id}/generate`，返回持久化任务。
5. 轮询 `GET /api/jobs/{job_id}`；可 pause/resume/cancel/retry。
6. `POST /api/books/{book_id}/export`，任务结果包含 `export_id`；从 `/api/exports/{export_id}/download` 下载。

`GET /api/providers/status` 会显示真实 Provider 可用性；`active_tts=mock` 只表示开发配置，不代表 CosyVoice2 已通过测试。

