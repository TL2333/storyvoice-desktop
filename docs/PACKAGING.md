# Windows 打包

前置条件：Python 3.11 x64、Node 20、Rust stable MSVC、VS 2022 C++ Build Tools、WebView2、FFmpeg。CosyVoice2 仍作为外部隔离环境管理，不塞入主安装包。

在 x64 PowerShell 中运行：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\package-windows.ps1
```

脚本将 FastAPI 打为目标三元组命名的 sidecar，再由 Tauri 生成 NSIS 安装包。目标输出位于 `desktop\src-tauri\target\release\bundle\nsis`。发布前必须在干净 Windows 11 虚拟机中验证安装/卸载、WebView2、FFmpeg 路径、数据库迁移和 GPU Provider 健康检查。

