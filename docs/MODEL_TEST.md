# 模型最小测试记录（第一轮）

测试日期：2026-07-14；设备：RTX 4060 Laptop 8188 MiB；驱动 592.27。

## CosyVoice2

| 项目 | 结果 |
| --- | --- |
| 仓库 | 存在；源码 LICENSE 为 Apache-2.0 |
| 独立环境 | Python 3.10.20，PyTorch 2.3.1+cu121，CUDA 可见 |
| 权重完整性 | **失败**：缺 `llm.pt`、`flow.pt`、`speech_tokenizer_v2.onnx` |
| ttsfrd | **失败**：目录为空 |
| 环境依赖 | **失败**：缺 `onnxruntime`、`hyperpyyaml` |
| 输入/输出推理 | 未执行，Provider 在健康检查阶段正确拒绝 |
| 推理时间/显存峰值/连续泄漏 | 未测试；模型不完整，不能给出有效数据 |
| 错误恢复 | 主 API 不导入模型；Provider 返回 `MODEL_INCOMPLETE`，不会崩溃或静默切换 Mock |
| Windows/WSL | WSL 健康检查已执行；Windows 真实推理待补权重后验证 |
| 模型许可证/商业限制 | 源码 Apache-2.0；当前本地模型卡未提供足够的独立权重许可结论，发布或商业使用前必须向模型发布页/权利人再次核对 |

## Mock TTS

Mock Provider 生成确定性正弦测试 WAV，用于验证缓存、FFmpeg、M4A、时间轴和打包。它不是语音模型，不代表 CosyVoice2 的音质、性能、显存或许可证测试。

## 重新测试命令

模型补齐后先运行：

```bash
.venv/bin/python scripts/check-models.py
```

之后需使用用户确认授权的参考音频执行真实单句，并记录输入文本/参考音频哈希、输出、耗时、`torch.cuda.max_memory_allocated()`、连续 20 次调用曲线与 OOM 恢复。未经授权的真人参考音频不得进入测试。

