# StoryVoice 离线包协议 1.0

本文是 `.aibook` 和内嵌 `.nvaudio` 的实现约定。JSON Schema 是字段类型和必填项的权威定义，位于 `protocol/schemas/`；固定 fixtures 与跨语言测试向量位于 `protocol/fixtures/` 和 `protocol/test-vectors/`。

## 容器结构

两个格式都是 ZIP。外层 `.aibook` 必须恰好包含三个文件：

```text
book.aibook
├── manifest.json
├── book.epub
└── book.nvaudio
```

内层 `.nvaudio` 包含两个清单以及 manifest 引用的每章音频和时间轴，不允许存在未被引用的额外文件：

```text
book.nvaudio
├── manifest.json
├── characters.json
├── audio/
│   ├── ch001.m4a
│   └── ...
└── sync/
    ├── ch001.json
    └── ...
```

桌面生产导出使用 AAC M4A 48 kHz。协议允许 `aac`、`opus` 和 `pcm_s16le`；固定 fixtures 使用 PCM16 WAV 16 kHz，因此 Android importer 不得只按生产文件扩展名实现。

## 格式名与版本

- `.aibook` manifest：`format = "ai-book-package"`。
- `.nvaudio` manifest：`format = "novel-voice-package"`。
- 每章 timeline：`format = "novel-voice-timeline"`。
- 当前生产版本：`format_version = "1.0"`。
- 正文算法名：`content_fingerprint_algorithm = "storyvoice-spine-segments-sha256-v1"`。

Producer 必须写 `1.0`。Consumer 必须拒绝未知 major，以及比自身实现更新的 minor；当前实现支持 major `1`、minor `0`，所以实际只接受 `1.0`。

所有 Schema 都设置 `additionalProperties: true`。Consumer 必须忽略不认识的 JSON 字段，以允许兼容扩展；这不表示可以忽略必填字段、字段类型、固定格式名、版本或交叉引用错误。重复 JSON key 是无效 JSON，不能用“最后一个值覆盖前值”的方式接受。

## JSON 与路径规则

- JSON 使用 UTF-8；时间全部使用整数毫秒。
- ZIP member 和 JSON 中的包内资源路径只能使用 `/`。
- 拒绝绝对路径、Windows drive-letter 路径、反斜杠、空路径、`.`、`..` 路径穿越、控制字符、规范化后重复路径和符号链接。
- 在解压或分配大块内存之前检查 ZIP 限制：最多 10,000 个条目；总展开大小 2 GiB；单个 member 1 GiB；压缩比最大 1,000；单个 JSON 最大 16 MiB。
- 不应把包内容直接解压到应用数据目录。先在受控临时目录中校验，再按 importer 自己的事务规则发布。

## 哈希

所有 SHA-256 使用 64 位小写十六进制。

`source_epub_sha256` 是对外层 `book.epub` 精确原始字节计算的 SHA-256，不是对解压后的 EPUB 文件树计算。外层 `.aibook`、内层 `.nvaudio` 必须报告同一个值。

外层 `audio_package_sha256` 必须等于 `book.nvaudio` 精确字节的 SHA-256。每章可声明 `audio_sha256` 和 `timeline_sha256`；一旦声明就必须与相应 member 的精确字节相符。

`content_fingerprint` 算法如下：

1. 使用与桌面端相同的 EPUB spine 顺序和内容过滤规则取得稳定句段文本。
2. 对每个句段，把每一段 Unicode whitespace 序列折叠为一个 ASCII 空格 `U+0020`。
3. 去除句段首尾空白，省略规范化后为空的句段。
4. 以一个 LF `U+000A` 连接各句段，末尾不增加 LF。
5. 将结果编码为不带 BOM 的 UTF-8，计算 SHA-256，并输出小写十六进制。

跨语言实现必须用 `protocol/test-vectors/content-fingerprint.json` 验证空句段、省略规则、中文文本和 Unicode 空白折叠；通用 SHA-256 向量位于 `protocol/test-vectors/sha256.json`。

## 稳定章节与句子标识

Builtin EPUB parser 按 spine 从 1 开始编号章节，生成 `chapter_id = ch{spine_index:03d}`。每章内按内容段落和句子从 1 开始编号，生成：

```text
segment_id = ch{spine_index:03d}-p{paragraph_index:04d}-s{sentence_index:04d}
```

例如 `ch001-p0002-s0001`。`chapter_id` 在书内唯一，`segment_id` 在整本书内唯一。Importer 必须核对 `.nvaudio` 的章节集合和句子集合与内嵌 EPUB 的重新解析结果完全一致；未知、遗漏或重复标识均应拒绝。

时间轴同时保存 `text`、`segment_type`、`speaker_id`、可选 `emotion`、`source_href`、可选 `source_fragment`、`paragraph_index` 和 `sentence_index`。Android 可以直接用这些字段做高亮，不应从音频文件名推断句子映射。

## 时间轴与角色

每章 timeline 的 `chapter_id` 和 `audio` 必须与 `.nvaudio` manifest 的章节记录相同。片段按播放顺序排列并满足：

```text
0 <= start_ms < end_ms <= duration_ms
```

相邻片段允许有停顿间隙，但不得重叠。停顿计入章节 `duration_ms`，不归属于句子区间。manifest 和 timeline 的章节时长必须一致；探测到的音频时长与声明时长最多相差 1,000 ms，用于容纳音频容器舍入。

`characters.json` 至少包含一个角色。每个角色要求唯一 `character_id` 和非空 `canonical_name`，可以携带 `description`、`aliases` 和 `voice_profile_id`。每个 timeline `speaker_id` 必须引用存在的角色。

## 外层与内层一致性

Importer 至少执行以下检查：

- `.aibook` 只含三个规定 member，格式名和版本受支持。
- `book.epub` 是可解析 EPUB，精确字节哈希与 manifest 相符。
- 重新解析后的书名、正文 fingerprint、章节集合和句子集合与包内数据一致。
- `book.nvaudio` 哈希正确，且内外 `book_id`、书名、EPUB 哈希、正文 fingerprint 和算法名完全一致。
- 内外章节数、句子数、音频数和总时长完全一致。
- 每个 manifest 引用的 member 存在，且没有未引用的内层文件。
- 角色引用、章节引用、音频引用、时间范围、可选 member 哈希和实际音频时长全部有效。

## 独立校验 CLI

CLI 不需要启动 FastAPI、SQLite 或桌面应用：

```bash
python -m backend.cli.validate_aibook path/to/book.aibook
```

有效包输出 JSON 报告并返回 `0`；无效包输出错误码并返回 `2`。默认使用 ffprobe 检查音频。`--skip-audio-probe` 只用于受限诊断，不能作为正式 importer 验收。

## Android 交接资产

Android 仓库可以直接复制以下目录作为 importer 契约：

- `protocol/schemas/`：Draft 2020-12 Schema。
- `protocol/fixtures/valid-minimal/`：一章、三个片段的最小有效包和 byte-exact unpacked tree。
- `protocol/fixtures/valid-multichapter/`：两章有效包。
- `protocol/fixtures/invalid-*/`：版本、重叠、路径、哈希、缺音频和句子集合错误。
- `protocol/test-vectors/`：SHA-256 和正文 fingerprint 的跨语言向量。

这些 fixture 仅包含自编短文与无真人身份的合成测试音。它们用于离线文件兼容性测试，不表示桌面端与 Android 之间存在 API、LAN 或同步关系。
