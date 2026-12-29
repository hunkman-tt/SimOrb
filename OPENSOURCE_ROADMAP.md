# SimOrb 开源化重构蓝图（交接文档）

## 1. 项目定位与差异化卖点

- **定位**：一款**免服务端安装、零 root 权限、严格只读**的 Windows 桌面极简浅色悬浮球，通过单条 SSH 长连接实时监控远端共享 Linux 计算服务器状态；原生内置 **Cadence Spectre / Maestro 仿真进度条与预计完成时间（ETA）** 解析插件，同时在非 EDA 场景下优雅展示当前登录用户的 Top 高负载进程（Python / PyTorch / HSPICE / VCS / MATLAB 等）。
- **与现有开源工具的核心差异**：
  - 相比 `ServerBox` / `Pharos` / 哪吒面板：免装服务端 Agent、零大窗口占用、平时收成 56×56 真圆形瓷白悬浮球只露百分比；
  - 相比 `rigtop` / `monitorme` / `rtop`：不是终端黑框，而是 Windows 11 桌面级极简瓷白 UI + 2× 文字超采样；
  - 相比 `TrafficMonitor` / `Rainmeter`：开箱即连远程 Linux，直击共享大核服务器「**整机 / 本账号 / 他人 / 空闲核**」四象限痛点；
  - 垂直杀手锏：**全网少见的免侵入 `spectre.out` 实时进度 + 混合平滑 ETA + 慢步长卡顿检测**。

---

## 2. 必须清理的脱敏清单（执行 `git init` 前全部清零）

> 下面均为从原型拷贝过来的遗留硬编码，重构时必须全部删除并替换为通用机制：

1. **`config.py`**：
   - 删除硬编码内网 IP、主机别名、默认用户名、固定私钥路径、`ssh_config` 绝对路径；
   - 默认优先读取标准 `~/.ssh/config` 与 `~/.ssh/known_hosts`，配置与日志落盘至 `%APPDATA%\SimOrb\`；
   - 支持多服务器 Profile 列表（`profiles: List[ServerProfile]` + `active_profile`）。
2. **`main.py`**：
   - 删除硬编码的本地虚拟环境 `site-packages` 路径；
   - `MUTEX_NAME` 去掉内网 IP 后缀，改为 `"Local\\SimOrb_SingleInstance_v1"`；
   - 增加 CLI 参数解析：`--demo`（离线模拟数据演示模式）、`--config`（直接打开设置弹窗）、`--version`。
3. **`collector.py`**：
   - 清除 `ServerSnapshot` 默认值里的硬编码 IP、主机名、账号名和特定 CPU 核数/型号；
   - 清理注释中的固定用户名；
   - 认证方式扩展：支持 **SSH 私钥（含口令密钥）**、**`~/.ssh/config` 自动解析**、**SSH Agent (`allow_agent=True`)**、以及**运行时内存密码输入**（绝不明文写磁盘）；
   - 将主机指纹策略设为可配置项（`strict_host_key: bool`）；
   - 将远端进程/任务采集模块化：
     - **插件 1（内置）**：`Cadence Spectre / APS / Maestro`（保留现有实测通过的 `u%/m%/%` SI 词头解析、混合平滑 ETA、`>=25s` 慢步长检测与 Maestro `TB#point` 命名提取）；
     - **通用回退**：当没有活跃 Spectre/Calibre 作业时，自动展示当前用户 Top 活跃进程（进程名、PID、线程数、实时占核、内存、已运行时长），让非 IC 工程师也能即开即用。
4. **`renderer.py`**：
   - 修复趋势图图例硬编码用户名 → 动态显示 `snap.username`（或 `"我的"`）；
   - 兼容中/英界面文案预留（或先统一高质感中文 + 清晰英文术语，按需加 `lang` 切换）；
   - 支持在 `sys.frozen`（PyInstaller 单文件/便携包）下自动查找同级或 `%APPDATA%\SimOrb\fonts\` 中的字体，缺失时平滑回退到本机 `Noto Sans SC` / `微软雅黑` / `Segoe UI`；
   - 任务卡片对通用非仿真进程（无进度条时）做简洁单行/双行渲染，视觉干净不突兀。
5. **`startup.py` / 启动入口**：
   - 彻底去除本机 `uv` / 盘符路径 / 个人用户名路径和描述里的内网 IP；
   - 兼容 `sys.frozen`（打包 `.exe` 直接指向自身）与源码运行（通过 `sys.executable` 自动定位 GUI `pythonw.exe`）。
6. **`README.md`**：
   - 删除所有真实 IP、机台名、硬件型号、账号名与项目网表 Case 名；
   - 使用 `--demo` 模式渲染的脱敏高清截图重新制作双语或中文主 README（+ `README_EN.md`）。

---

## 3. 目标目录结构

```text
SimOrb/
├── AGENTS.md
├── OPENSOURCE_ROADMAP.md
├── LICENSE                       # MIT License
├── THIRD_PARTY_NOTICES.md        # 第三方库 & 可选鸿蒙字体许可声明
├── README.md                     # 中文主说明（含 Demo 截图与安装指南）
├── README_EN.md                  # 英文说明（面向国际 GitHub 工程师）
├── pyproject.toml                # 标准 Python 打包配置（核心依赖仅 paramiko + Pillow）
├── requirements.txt
├── settings.example.json         # 脱敏配置示例
├── .gitignore
├── .github/
│   └── workflows/
│       └── release.yml           # Windows PyInstaller 自动打包便携版 zip + exe 发布到 Releases
├── scripts/
│   ├── download_fonts.py         # 可选：一键从华为官方下载 HarmonyOS Sans SC 到本地用户目录
│   ├── build_exe.ps1             # 本地一键 PyInstaller 打包验证脚本
│   └── audit_leaks.py            # 发布前自动化敏感信息正则体检脚本
├── src/
│   └── simorb/
│       ├── __init__.py
│       ├── __main__.py
│       ├── main.py               # 入口 + CLI (--demo / --config) + 单实例锁
│       ├── config.py             # %APPDATA%\SimOrb 配置管理 + ~/.ssh/config 读取 + 多主机 Profile
│       ├── collector.py          # 单连接只读 SSH 采集器 + 通用/EDA 插件化任务解析
│       ├── demo_provider.py      # 离线高仿真动态 Demo 数据源（用于 --demo 体验与无风险截宣传图）
│       ├── renderer.py           # Frost Porcelain 2x 超采样渲染器（悬浮球 + 410px 详情卡）
│       ├── layered.py            # Win32 UpdateLayeredWindow 逐像素分层窗体
│       ├── tray.py               # 原生 Win32 系统托盘
│       ├── settings_dialog.py    # 首次启动 & 右键「连接设置」可视化配置弹窗（含测试连接）
│       ├── icons.py              # 瓷白图标生成器
│       ├── startup.py            # 桌面快捷方式 & Windows 开机自启
│       └── app.py                # 主控制器（含多服务器切换、右键菜单）
└── tests/
    ├── test_spectre_parser.py    # Spectre 23.1 SI 词头、Maestro 命名、ETA 与慢步长单元测试
    └── test_config_and_demo.py   # 配置读写、脱敏默认值与 Demo 渲染冒烟测试
```

---

## 4. 关键验收门禁（全部通过才可 `git init` & 推 GitHub）

1. **零泄露体检**：运行 `scripts/audit_leaks.py`，扫描全仓所有文件，确保 0 命中任何个人 IP、账号、机台、本地盘符路径与项目代号；
2. **单元测试全绿**：`pytest` 通过全部解析器、配置与渲染测试；
3. **Demo 模式视觉验收**：`python -m simorb --demo` 启动正常，导出悬浮球 + 展开卡片脱敏截图并目视确认清晰对齐；
4. **首次引导 & 真实连接验收**：清空临时配置后启动能优雅弹出「连接设置」窗口；填入配置测试连接成功并正常采集；
5. **便携打包验证**：PyInstaller 打出无黑窗 `SimOrb.exe` 实测双击可用、右键开机自启正常；
6. **干净建仓**：确认 `git status` 无 `.ttf` / `settings.json` / 日志后执行首次 `git init && git commit`。
