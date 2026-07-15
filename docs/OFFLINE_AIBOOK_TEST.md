# 离线 `.aibook` 测试记录

测试日期：2026-07-15

测试对象：当前共享工作树
结论：固定有效包、无效包、独立 CLI、复制后校验、确定性生成、完整 Mock 导出和原子覆盖测试通过。音频内容是无真人身份的合成测试音，不是 CosyVoice2 真实推理结果。

## 测试环境

| 项目 | 实测值 |
| --- | --- |
| Python | 3.12.3 |
| Node / npm | 20.19.6 / 10.8.2 |
| FFmpeg / ffprobe | 6.1.1 |
| GPU | NVIDIA GeForce RTX 4060 Laptop GPU，8188 MiB，driver 592.27 |
| Rust/Cargo | 不可用；未执行 Tauri/NSIS 原生构建 |

## 自动测试

```bash
.venv/bin/pytest -q
```

结果：104 项全部通过。

测试覆盖：

- MVP 集成、原子导出、覆盖拒绝和失败清理。
- 持久化任务恢复与 CosyVoice2 长驻 worker 的加载复用、超时、崩溃重启和结构化错误。
- 协议 Schema、有效/无效 fixtures、detached copy、确定性生成、CLI 和跨语言哈希向量。
- ZIP/JSON 安全边界、EPUB 映射、数据库迁移、缓存、路径、Voice 授权、Voice Sample 转换和音频质量。
- Tauri 本机边界、Windows production CORS、公开品牌和发布配置静态检查。

覆盖率命令：

```bash
.venv/bin/pytest --cov=backend --cov-report=term --cov-fail-under=64 -q
```

结果：104 项通过，总 coverage `75.05%`，通过 64% 门槛。

## 有效固定包

命令：

```bash
.venv/bin/python -m backend.cli.validate_aibook \
  protocol/fixtures/valid-minimal/sample.aibook

.venv/bin/python -m backend.cli.validate_aibook \
  protocol/fixtures/valid-multichapter/sample.aibook
```

两条命令均返回退出码 `0`，`valid: true`，`errors: []`，`warnings: []`。默认音频探测已开启。

| Fixture | 书名 | 章 / 句 / 音频 | 总时长 | 文件大小 | package SHA-256 |
| --- | --- | --- | ---: | ---: | --- |
| `valid-minimal` | 星窗测试故事 | 1 / 3 / 1 | 1,200 ms | 41,971 B | `5286dca5d6b2a3b0a1ed5547d57d06111ae3fe3458d50aa803504b6ee430b4df` |
| `valid-multichapter` | 离线旅行测试故事 | 2 / 6 / 2 | 2,600 ms | 87,935 B | `060c8531633d601d3e114ee3d372ef980074123d1d04cfe7b15a7131b83ccc37` |

最小包：

- `source_epub_sha256`: `0cf8e5e87dca12343b1b8a91e4e18616aa85896f0b36fdf05ffc5e88fc26c989`
- `content_fingerprint`: `ee97d9caf07e4416a6eafb85da3e496869cbfef0c5d73633611bf57665107dfd`

两章包：

- `source_epub_sha256`: `199057d5f143c13d4fafd2295b95dbdb58fcd6673707bb29a104366b1c798230`
- `content_fingerprint`: `602cd38579de01ce104da265756178a12e10febfc85df4765a7af4a50661fc21`

## 最小包字节结构

`valid-minimal/unpacked/` 是外层包的 byte-exact 参考，嵌套目录是内层包的 byte-exact 参考：

```text
sample.aibook
├── manifest.json
├── book.epub
└── book.nvaudio       # 嵌套 ZIP 文件

book.nvaudio 解包后
├── manifest.json
├── characters.json
├── audio/ch001.wav
└── sync/ch001.json
```

测试逐 member 比较 ZIP 内容和 unpacked 文件字节，并比较固定 member 顺序。fixture 音频是 PCM16 WAV 16 kHz；这是协议允许的测试格式。桌面生产路径使用 AAC M4A 48 kHz。

## 无效固定包

每个无效包都通过同一个独立 CLI 运行并返回退出码 `2`：

| Fixture | 必须出现的错误码 | package SHA-256 |
| --- | --- | --- |
| `invalid-hash` | `HASH_MISMATCH` | `c71b10363086ed8eea73ade3728ee7a4e0aa6a1c5029c22f4c7836f6d25fe252` |
| `invalid-missing-audio` | `MISSING_FILE` | `09d3dbcdfcd0eaed35663367e07a2bfc82b991cee25f6081efd3c61624b90886` |
| `invalid-overlap` | `INVALID_TIMELINE` | `eb2f124a58d85b247d1be9a2cf6355ca19108afde6c913a4bc7a0dcc14acf854` |
| `invalid-path` | `INVALID_PATH` | `a39fd5c7136c297ed5b79bd5e4eb04d9720d81c6f5b731892bce34f1be2e0071` |
| `invalid-segment` | `SEGMENT_MISMATCH` | `e31a44db31b4d2773c6906872a5951ddad4f332b3556dec32530609b87be4685` |
| `invalid-version` | `UNSUPPORTED_VERSION` | `2250ccaac1ac9089cbd18584ad09c72e56baccc53c42327e83a6545361df8a23` |

测试要求预期错误码至少出现在报告中；校验器可以同时报告由同一损坏引起的其他一致性错误。

## 跨设备与确定性证据

- 两个有效 fixture 都复制到 pytest 创建的无关目录 `received-on-another-device/` 后重新校验，结果仍有效且 package SHA-256 不变。
- 测试扫描外层、内层和 JSON 路径字段，确认没有仓库绝对路径、`/home/` 或 Windows drive path。
- `scripts/generate-protocol-fixtures.py --output-root <temp>` 在临时目录重建全部 fixtures 和 test vectors，文件集合和每个文件字节都与提交资产完全一致。
- CLI 测试在独立子进程运行，不启动 FastAPI、SQLite 或桌面应用。
- SHA-256 与正文 fingerprint 的固定向量由 Python 实现重算；Android 应用可以用同一向量验证跨语言一致性。

## 完整导出与原子写入

集成测试使用自建短 EPUB 和显式 `tts_provider=mock` / `source_type=synthetic_mock`：

1. 导入 EPUB 并建立稳定章节和句子。
2. 生成确定性句级 Mock WAV，验证缓存复用。
3. 用真实 FFmpeg 生成章节音频和基于帧边界的时间轴。
4. 导出 `.nvaudio` 和默认 `.aibook`。
5. 验证外层只含 `manifest.json`、`book.epub`、`book.nvaudio`。
6. 用完整协议校验器重开包，并复制到 detached 目录后再用 API 和 CLI 校验。

原子导出测试把文件写入明确目标路径，确认第二次不带 `overwrite` 的写入被拒绝；带 `overwrite=true` 后重新发布的包仍有效，并且目标目录没有遗留 `*.tmp`。

## 校验器覆盖清单

- Draft 2020-12 Schema、必填字段、字段类型和格式版本。
- 未知 JSON 字段可忽略，缺少必填字段仍拒绝，重复 JSON key 拒绝。
- ZIP 路径穿越、绝对/drive/backslash 路径、符号链接、重复规范化路径。
- 10,000 条目、2 GiB 总展开、1 GiB 单 member、1,000 压缩比和 16 MiB JSON 限制。
- 精确 EPUB bytes SHA-256、内层包 SHA-256、可选音频/时间轴 SHA-256。
- EPUB 可解析性、书名、正文 fingerprint、章节和句子集合。
- 角色引用、章节/音频引用、片段唯一性、非重叠时间线、计数和时长。
- ffprobe 音频可读性，声明时长与实际时长容差 1,000 ms。

## 前端构建

```bash
cd desktop
npm ci --no-audit --no-fund
npm run build
```

结果：Vite 8.1.4 构建成功，74 个模块完成转换，主 JS 约 200.17 kB、gzip 约 63.65 kB；`npm audit` 报告 0 个已知漏洞。Cargo 不可用，所以没有执行或声称 Tauri/NSIS 原生构建成功。

## 证据限制

- 有声书集成测试的语音是 Mock 正弦测试音；它证明本地文件流水线，不证明 CosyVoice2 音质或真实推理。
- 时间轴来自音频帧边界，不是 forced alignment 或 WhisperX。
- 固定 fixtures 是自编短文和合成音，未包含用户小说、真人声音或模型权重。
- 本轮没有 Android 工程或设备；只证明交接资产可脱离仓库目录独立校验。
- 本轮没有 Windows 原生 Tauri/NSIS 构建，也没有观察 GitHub Actions 远端运行。
