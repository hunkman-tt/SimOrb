<div align="center">

# SimOrb

**面向 Windows 桌面的极简瓷白远程 Linux 监控悬浮球 · 原生支持 Cadence Spectre / Maestro 实时仿真进度与 ETA**

[![License: MIT](https://img.shields.io/badge/License-MIT-2563EB.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-059669.svg)](pyproject.toml)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0F172A.svg)](#快速开始)
[![Zero Remote Agent](https://img.shields.io/badge/Remote-Zero%20Agent%20%7C%20Read--Only-7C3AED.svg)](#安全与只读设计)

**简体中文** | [English](README_EN.md)

<br/>

![SimOrb Showcase](docs/images/demo_hero.png)

*上图由 `python -m simorb --demo` 离线演示数据渲染：左为 56×56 极简瓷白悬浮球，中为 Cadence Spectre/Maestro 仿真进度模式，右为通用 Linux / AI / HPC 活跃进程自动降级模式。*

</div>

---

## 为什么做 SimOrb？

在多人共享的大核 Linux 计算服务器（IC 仿真集群、HPC 节点、AI 训练机）上工作时，你可能经常遇到这些痛点：
- 想知道**服务器还剩多少空闲核**，不想每次切终端敲 `htop` / `top`；
- 想知道**自己占了多少核、别人占了多少核**，避免误判抢资源；
- 跑 **Cadence Spectre / APS / Maestro** 长时间瞬态仿真时，想随时扫一眼**实时进度条、预计剩余时间（ETA）** 以及**是否陷入慢步长卡顿**；
- 服务器没有 root 权限，**不能也不想安装任何服务端 Agent 或常驻守护进程**。

**SimOrb** 用一根**严格只读的单条 SSH 长连接**解决以上全部问题：平时收成桌面角落里一颗 **56 × 56 px 真圆形瓷白悬浮球**，只露出整机 CPU 百分比与双色进度环；单击展开 **Frost Porcelain** 2× 超采样详情卡，一切尽在掌握。

| 维度 | 传统 Web 面板 (哪吒 / Grafana) | 终端工具 (htop / btop) | **SimOrb** |
| :--- | :--- | :--- | :--- |
| 远端安装要求 | 需部署服务端 Agent / root 权限 | 需常开 SSH 终端窗口 | **零服务端安装、零 root 权限、仅需远端 `python3`** |
| 桌面空间占用 | 需占用浏览器标签页/大窗口 | 占满半块屏幕 | **56×56 真圆形瓷白悬浮球（圆外完全透明穿透）** |
| 共享服务器核心视角 | 偏整机维度 | 需手动按用户过滤 | **四象限一目了然：总占核 / 我的占核 / 其他负载 / 剩余空闲** |
| Cadence EDA 深度集成 | 无 | 无 | **免侵入解析 `spectre.out`（支持 `u%/m%/n%` SI 词头）、Maestro `TB#point` 命名、混合平滑 ETA 与慢步长告警** |
| 非 EDA 场景通用性 | 通用 | 通用 | **无 Spectre 作业时自动降级展示当前用户 Top 活跃进程（PyTorch / Python / MATLAB / 编译任务等）** |

---

## 核心特性

### 1. Frost Porcelain 极简瓷白悬浮球（Win32 `UpdateLayeredWindow` 逐像素抗锯齿）

<p align="center">
  <img src="docs/images/demo_orb_states.png" alt="SimOrb 负载分级状态" width="420"/>
</p>

- **极简信息密度**：收起态仅在球心显示整机 CPU 占用率（绿 `<40%` / 琥珀 `40–75%` / 橙 `75–90%` / 红 `>=90%`），边缘内嵌纤细双色进度环（**钴蓝 = 本账号占用**，**暖琥珀 = 其他负载**，浅银 = 空闲）。
- **2× 全画布超采样**：文字与矢量圆环在 2× 分辨率绘制后经 Lanczos 降采样输出，在 Windows 10/11 高分屏与 96 DPI 屏上均锐利如原生。
- **贴边吸附与系统托盘**：左键自由拖动、靠边自动吸附并记忆位置；默认不占任务栏，常驻系统托盘，右键菜单支持刷新频率、透明度、置顶、悬停展开、多服务器切换与 Windows 开机自启。

### 2. 双模式任务仪表卡：EDA 仿真插件 + 通用 Linux 进程降级

- **Cadence Spectre / APS / Maestro 原生插件**：
  - 完整兼容 Spectre 23.1+ 的 SI 词头百分比（`569 u%`、`5.0 m%`、`31.1 n%`、`27.1 %`）；
  - 自动从路径提取 Maestro `TB#point`（如 `TB_LDO_TRAN#1`）或批处理目录名；
  - **混合平滑 ETA**：融合全程平均速率与近 90s 滑窗速率（`0.45 / 0.55`）叠加 EMA 滤波，并在进度停滞 `>=25s` 时触发**慢步长琥珀告警**与平滑衰减；
  - 标题栏自动汇总整批作业 `全完约 ~XXm`，同时识别 `PSS / HB / DC / AC` 阶段与 `Virtuoso / Calibre` 计数。
- **通用 Linux / AI / HPC 自动降级**：
  - 通用任务只显示内核提供的进程名（comm），不读取命令行。离线演示使用虚构任务名。

### 3. 开箱即用的浅色「连接设置」弹窗与离线 `--demo` 体验

- 首次运行无配置时自动弹出 Frost Porcelain 浅色**连接设置弹窗**（右键菜单或详情卡底部「设置」按钮亦可随时打开）：
  - 一键读取并导入本地 **`~/.ssh/config`** 主机配置；
  - 支持 **多服务器 Profile 管理与右键秒切换**；
  - 支持 **SSH 私钥（含加密口令）**、**SSH Agent**、**内存密码登录**；
  - 强制校验主机密钥，未知或已变更的密钥会中止连接。
  - 一键检测 SSH、Linux、Python 和往返延迟。
- 内置 **`--demo` 离线动态演示模式**：无需配置服务器即可体验完整动画交互，支持在右键菜单中即时切换「EDA 仿真场景」与「通用 Linux / AI 进程场景」。

---

## 快速开始

### 方式一：下载 Windows 免安装便携版（推荐）

1. 从 Releases 下载并解压完整的 `SimOrb-windows-x64-portable.zip`，保留许可与源码材料。
2. 直接双击 `SimOrb.exe` 启动（无黑窗，首次启动将自动弹出「连接设置」窗口）；
3. 想先零风险体验界面效果？在命令行执行：
   ```powershell
   .\SimOrb.exe --demo
   ```

### 方式二：从源码运行（Python 3.10+）

```powershell
# 下载并解压本仓库源码后进入项目目录。
cd SimOrb
pip install -r requirements.txt

# 1. 离线动态演示模式（默认 EDA 场景，也可加 --demo-mode general）
$env:PYTHONPATH = "src"
python -m simorb --demo

# 2. 正常启动（首次无配置自动弹出连接设置）
python -m simorb
```

或者以可编辑方式安装到本地环境，直接使用 `simorb` / `simorb-gui` 命令：

```powershell
pip install -e .
simorb --demo
```

### 可选：按需安装 HarmonyOS Sans SC 字体

为遵守字体许可协议，本开源仓库**不包含**任何 `.ttf` 二进制文件。默认状态下 SimOrb 会优雅回退至 Windows 系统字体（`Noto Sans SC` / `微软雅黑` / `Segoe UI`）。

如果你希望在本地启用统一的等宽数字 **HarmonyOS Sans SC** 排版，可运行按需下载脚本将其直接安装到个人目录 `%APPDATA%\SimOrb\fonts\`：

```powershell
python scripts/download_fonts.py
```

---

## 命令行参数

| 参数 | 说明 |
| :--- | :--- |
| `simorb` | 正常启动（单实例防重开；重复启动会唤醒已有悬浮球并展开面板） |
| `simorb --demo` | 离线动态演示模式（独立单实例锁，不影响正在运行的正式监控） |
| `simorb --demo --demo-mode general` | 以「通用 Linux / AI 进程」场景启动演示模式（默认为 `eda`） |
| `simorb --config` | 启动时直接弹出「连接设置」弹窗 |
| `simorb --profile "<名称>"` | 指定启动时激活的服务器 Profile |
| `simorb --export-demo-shots <目录>` | 无头导出高分辨率脱敏演示截图 PNG |
| `simorb --version` | 显示当前版本号 |

---

## 安全与只读设计

1. 远端 Python 以隔离模式运行，不写字节码。探测器只读系统指标和同 UID 的进程数据。EDA 通过已打开文件和工作目录查找日志，读取尾部最多 10 KiB。自定义日志名可能无法识别。
2. 探测器遇到 EOF 或退出指令时结束，25 秒看门狗覆盖等待及采样。内核不可中断的 I/O 可能延迟退出。
3. 密码和私钥口令仅在运行时使用，应用不将其写入配置或错误日志。修改目标或认证方式后须重新输入。
4. 首次连接前通过可信渠道核实服务器密钥并写入 `~/.ssh/known_hosts`。自选文件独立生效。旧版宽松配置自动迁移到严格模式。SSH 配置导入只读取声明式字段，忽略 Match、Include 及执行指令。

---

## 开发、测试与本地打包

```powershell
# 安装开发与打包依赖
python -m pip install --require-hashes --only-binary=:all: -r requirements.lock

# 1. 运行自动化零泄露正则体检
python scripts/audit_leaks.py

# 2. 运行全部单元测试（Spectre SI 词头、Maestro 命名、混合 ETA、配置与 Demo 渲染）
pytest -v

# 3. 本地一键打包免安装 Windows exe 与便携 zip
.\scripts\build_exe.ps1 -MakePortableZip
```

---

## 开源协议与第三方声明

- 本项目源码采用 **[MIT License](LICENSE)** 开源。
- 第三方依赖及可选字体许可详情请参阅 **[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)**。
