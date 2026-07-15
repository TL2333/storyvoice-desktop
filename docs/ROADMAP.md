# 后续开发清单

## 第二轮：单旁白生产化

- 补齐并校验 CosyVoice2 权重/ttsfrd，完成授权参考音频的真实最小测试、泄漏测试和 8GB 显存压测。
- 声音素材上传、FFmpeg 清洗、VAD、试听确认；发音词典 CRUD。
- EPUBCheck sidecar、封面提取、导航标题完善、复杂 EPUB 回归语料。
- 两遍 loudnorm、削波/静音/响度质量检查和失败句批量重试 UI。

## 第三轮：多角色

- 接入本地文本 LLM，人物别名/关系、逐句说话人和结构化输出校验。
- 人物表、角色声音映射、批量审核、上下文窗口与人工修订反馈。

## 后续

- WhisperX、pyannote、GPT-SoVITS、IndexTTS2 独立 Provider。
- 训练数据和不可覆盖的模型版本管理。
- EPUB 3 Media Overlays/SMIL、签名更新、手机端协议兼容测试。

