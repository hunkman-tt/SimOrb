# SimOrb — 开源项目工作区规范 (`AGENTS.md`)

> 本仓库为面向 GitHub 发布的**公开开源项目**（SimOrb，MIT 协议），与任何个人日常运行环境完全隔离，所有运行态文件均独立存放在用户配置目录 `%APPDATA%\SimOrb\` 中。

## 1. 安全与脱敏红线（最高优先级）

1. **先脱敏，后 `git init`**：**严禁在完成全量脱敏与正则体检通过前执行 `git init` / `git commit`**，确保 Git 提交历史零污染。
2. **禁止出现的敏感/本机字样**：源码、注释、配置模板、测试用例、截图、README 及 Git commit 中严禁出现任何真实内网 IP（含点分与下划线变形）、真实机台名、个人账号名、Windows 本机绝对路径（含个人盘符或用户主目录硬编码路径）、私有 SSH 配置路径、特定芯片项目/网表/Case 名称。
3. **凭据零明文落盘**：支持密码或口令密钥认证时，绝不可将明文密码写入 `settings.json` 或日志（仅驻留内存或使用系统凭据库）。
4. **字体许可合规**：`fonts/*.ttf`（华为 `HarmonyOS Sans SC`）已被 `.gitignore` 排除，**严禁将原始 `.ttf` 二进制提交进开源仓库**；源码默认优雅回退至系统字体，同时提供用户端按需下载脚本 `scripts/download_fonts.py`（或在发布独立成品包时按华为条款附带声明）。
5. **远端只读底线**：SSH 远端探测脚本保持 100% 只读、单长连接、仅扫描当前 SSH 登录用户自身 UID 进程（绝不窥探其他用户进程），并在 stdin EOF 或超时后自动退出零残留。

## 2. 会话启动必读

1. 阅读本文件 `AGENTS.md` 与完整重构蓝图 [`OPENSOURCE_ROADMAP.md`](OPENSOURCE_ROADMAP.md)；
2. 明确本轮范围（脱敏重构 → GUI 连接配置 → 通用化与插件化 → `--demo` 演示模式与截图 → PyInstaller/GitHub Actions 打包 → 脱敏体检与建仓）；
3. 推送或打 Release 前必须执行自动化敏感词扫描与实机/Demo 视觉验收。

## 3. 技术与工程约定

- **技术栈**：Python 3.10+、Tkinter + Win32 `UpdateLayeredWindow`（逐像素抗锯齿悬浮球与柔和阴影）、Pillow 2× 全画布文字超采样、`paramiko`（尽量保持超轻量第三方依赖，仅核心必需包）。
- **用户配置路径**：所有运行态文件（`settings.json`、`.wake_port`、`last_error.log`）统一存放到 `%APPDATA%\SimOrb\`，保证程序可安装于只读目录（如 `Program Files`）或以单文件 `.exe` 绿色运行。
- **跨用户兼容**：绝不依赖特定 `uv` / `.venv` 硬编码路径；兼容标准 Python、venv 及 PyInstaller 打包后的 `sys.frozen` 环境。
