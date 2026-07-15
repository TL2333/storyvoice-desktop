# 第一轮未完成模块

第一轮仅承诺可运行的单旁白最小闭环，以下功能没有被表述为完成：

- CosyVoice2 真实推理：本地权重和环境不完整，已提供隔离子进程 Provider 与明确错误。
- 生产级文本 LLM：当前是规则 Mock；人物别名、关系和对话归属尚未实现。
- 声音素材清洗工作台：基础 FFmpeg 转换已实现，VAD、转写、说话人分离和试听确认待后续。
- VoiceTrainingProvider：只有统一扩展点；GPT-SoVITS/IndexTTS2 训练与不可覆盖版本尚未接入。
- 完整音频工程：MVP 有拼接、停顿、响度归一化、淡入淡出和基础 QC；两遍 loudnorm、异常静音裁剪、削波修复和批量 QC UI 待后续。
- EPUBCheck：支持配置外部可执行文件/JAR，但本机未安装，因而未执行真实 EPUBCheck。
- 复杂 EPUB：spine、nav/NCX 与 XHTML 已处理；插图/扫描/漫画 EPUB 的 Qwen2.5-VL 分支未接入。
- 18 个生产页面：第一轮桌面端提供项目导入、章节/句子编辑、低置信度确认、Voice Profile、生成、导出、任务状态和 Provider 状态；素材清洗、训练、完整人物关系、日志查看等仍是后续页面。
- EPUB 3 Media Overlays/SMIL、自动更新、手机端读取器和发布签名未实现；数据结构已预留字段。
- Windows NSIS：打包脚本和 Tauri sidecar 已提供，但当前 WSL 未安装 Rust/Cargo，不能声称已生成或验证 `StoryVoiceDesktop-Setup.exe`。
