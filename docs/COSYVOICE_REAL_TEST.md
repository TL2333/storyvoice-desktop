# CosyVoice2 真实环境测试记录

测试日期：2026-07-15

最终状态：**NOT READY**

真实推理：**未执行**
真实生成音频或 `.aibook`：**无**

这份记录只报告当前机器的真实预检结果。Mock 流水线通过不能替代 CosyVoice2 推理证据，Provider 也不会在真实推理失败时静默回退 Mock。

## 执行命令

```bash
.venv/bin/python scripts/check-models.py
```

结果：退出码 `2`，顶层 `status = SOURCE_MISSING`，`ready = false`。该命令是只读预检：不下载模型、不构造模型、不读取权重、不运行推理。

## 硬件与独立 Python

| 检查 | 实测结果 |
| --- | --- |
| GPU | NVIDIA GeForce RTX 4060 Laptop GPU，8188 MiB，driver 592.27 |
| CosyVoice Python | `<AI_MODELS_ROOT>/envs/cosyvoice/bin/python`（公开报告已去除本机用户名） |
| Python 版本 | 3.10.20，解释器可执行 |
| torch | 2.3.1+cu121 |
| torchaudio | 2.3.1+cu121 |
| Torch CUDA | `available: true`，1 个设备，CUDA 12.1，cuDNN 8902 |
| ONNX Runtime provider | 空；`onnxruntime` 未安装，`CUDAExecutionProvider` 不可用 |

CUDA 结论需要精确区分：Torch 已识别并可用这块 GPU，所以不能报告 `CUDA_UNAVAILABLE`；但 CosyVoice2 完整运行条件还要求 ONNX Runtime CUDA provider，当前 `cuda.ok = false`。由于依赖门禁已经失败，本次顶层错误列表是 `SOURCE_MISSING`、`MODEL_INCOMPLETE`、`DEPENDENCY_MISSING`，没有伪造第四个 CUDA 状态。

## 实际阻塞

### 1. `SOURCE_MISSING`

源码目录存在：

```text
<AI_MODELS_ROOT>/repos/CosyVoice
```

但缺少：

```text
third_party/Matcha-TTS/matcha/__init__.py
```

源码目录还缺少可识别的 Git revision 元数据，因此无法确认当前 CosyVoice 源码版本。

### 2. `MODEL_INCOMPLETE`

模型目录存在：

```text
<AI_MODELS_ROOT>/models/cosyvoice2/CosyVoice2-0.5B
```

根目录缺少三个正式文件：

```text
llm.pt
flow.pt
speech_tokenizer_v2.onnx
```

探测到以下下载临时文件，但临时文件不能算作完整模型权重：

```text
._____temp/CosyVoice-BlankEN/model.safetensors
._____temp/flow.cache.pt
._____temp/flow.pt
._____temp/llm.pt
._____temp/speech_tokenizer_v2.onnx
```

### 3. `DEPENDENCY_MISSING`

独立 Python 环境缺少：

```text
cosyvoice-import
diffusers
einops
hyperpyyaml
inflect
matcha
omegaconf
onnxruntime
openai-whisper
pyyaml
regex
scipy
soundfile
tiktoken
transformers
ttsfrd-or-wetext
x-transformers
```

其中 `cosyvoice-import` 当前首先被缺失的 `hyperpyyaml` 阻断；文本前端既没有可用 `ttsfrd` 资源，也没有 `wetext`。

## 未执行项目

报告中的相关字段为：

```text
reference_audio.checked = false
reference_audio.ok = null
inference.attempted = false
inference.ok = null
```

因此本次没有：

- 校验任何本人或已授权的参考声音样本及其准确 transcript。
- 加载 CosyVoice2 模型。
- 运行零样本/跨语言/复刻语音推理。
- 生成真实 CosyVoice2 WAV、章节 M4A 或 `.aibook`。
- 评价音质、速度、显存峰值或长篇稳定性。

## 重新验收条件

只有完成以下事项后才能把状态改为 READY：

1. 恢复完整 CosyVoice 源码和 `third_party/Matcha-TTS`，并固定可追踪的源码 revision。
2. 让 `llm.pt`、`flow.pt`、`speech_tokenizer_v2.onnx` 等正式文件完整落在模型根目录；不能把临时下载目录改名后直接当成有效模型。
3. 在配置的 Python 3.10 独立环境安装并实际 import 全部依赖，包括带 `CUDAExecutionProvider` 的 ONNX Runtime，以及 `ttsfrd` 资源或 `wetext`。
4. 重新运行无推理预检并取得退出码 `0`、`status = READY`：

   ```bash
   .venv/bin/python scripts/check-models.py
   ```

5. 用本人或已获得明确许可的 Voice Sample、准确参考文本重新检查样本：

   ```bash
   .venv/bin/python scripts/check-models.py \
     --reference-audio /absolute/path/to/authorized.wav \
     --reference-transcript "与样本一致的准确文本"
   ```

   这一步仍是预检，不是推理。

6. 最后通过桌面真实 CosyVoice2 Provider 生成短句，保留结构化推理报告、输出 WAV 的 ffprobe 信息和 SHA-256，再生成完整章节和 `.aibook`。在这些证据实际产生前，文档必须继续标记 **NOT READY**。
