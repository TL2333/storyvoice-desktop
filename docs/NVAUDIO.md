# `.nvaudio` 1.0 协议

`.nvaudio` 是 ZIP 容器，根目录必须包含 UTF-8 `manifest.json`、`characters.json`，章节 AAC 位于 `audio/`，时间轴位于 `sync/`。

`manifest.json` 的 `format` 固定为 `novel-voice-package`、`format_version` 固定为 `1.0`。`source_epub_sha256` 验证源文件，`content_fingerprint` 验证按 spine 顺序规范化后的正文。章节记录包含稳定 `chapter_id`、原 EPUB `href`、音频和时间轴相对路径，并预留 `media_overlay`。

时间轴使用毫秒整数。片段必须有唯一 `segment_id`，满足 `0 <= start_ms < end_ms <= duration_ms`，且不得重叠。停顿不属于句子区间，但计入章节总时长。

`.aibook` 也是 ZIP，包含自己的 `manifest.json`、`book.epub` 和 `book.nvaudio`。读取端必须拒绝路径穿越条目，并在播放前比对 EPUB 哈希/正文指纹。

