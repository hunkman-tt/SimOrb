<div align="center">

# SimOrb

**在 Windows 或 Linux 桌面上，随时看见 Spectre 仿真进度、预计剩余时间和服务器负载。**

[![CI](https://github.com/hunkman-tt/SimOrb/actions/workflows/ci.yml/badge.svg)](https://github.com/hunkman-tt/SimOrb/actions/workflows/ci.yml)
[![MIT](https://img.shields.io/badge/License-MIT-2563EB.svg)](LICENSE)
[![Windows and Linux](https://img.shields.io/badge/Windows%20%7C%20Linux-x86__64-0F766E.svg)](#下载与选择)

**简体中文** · [English](README_EN.md) · [Linux 使用说明](scripts/linux/README.md) · [发布记录](https://github.com/hunkman-tt/SimOrb/releases)

![悬浮球、仿真进度和通用任务面板，均为演示数据](docs/images/demo_hero.png)

</div>

在 VNC 里跑仿真，切到另一张原理图后，怎样知道上一个任务还剩多久？SimOrb 把整机 CPU 占用放进一个 56 像素的悬浮球。单击就能查看自己用了多少核、还有多少空闲、哪些任务在跑，以及仿真目前到了哪一步。

## 下载与选择

**v1.1.2** 新增 Spectre 点阵进度识别，修复这类任务一直显示 0% 和“估算中”的问题。面板最多同时显示 9 项任务。Windows 和 Linux 便携包解压即可使用，无需安装 Python 或管理员权限。程序界面为中文。

| 你的工作环境 | 下载 | 运行方式 |
| --- | --- | --- |
| 直接在 Linux 服务器或 VNC 桌面工作，Windows 与服务器隔离 | [Linux x86-64 便携包](https://github.com/hunkman-tt/SimOrb/releases/download/v1.1.2/SimOrb-1.1.2-linux-x86_64.tar.gz) | 默认监控本机，完全离线，不经过 SSH |
| 在 Linux 登录节点上，需要看看另一台计算节点 | [Linux x86-64 便携包](https://github.com/hunkman-tt/SimOrb/releases/download/v1.1.2/SimOrb-1.1.2-linux-x86_64.tar.gz) | 从右键菜单配置目标节点的 SSH |
| Windows 10/11 x64 能访问 Linux 服务器 | [Windows x64 便携包](https://github.com/hunkman-tt/SimOrb/releases/download/v1.1.2/SimOrb-1.1.2-windows-x86_64.zip) | Windows 悬浮球通过 SSH 显示 Linux 任务 |

同时下载 [SHA256SUMS.txt](https://github.com/hunkman-tt/SimOrb/releases/download/v1.1.2/SHA256SUMS.txt)，在目标机核对后再解压。隔离网络请按单位规定导入文件。SSH 只要求客户端能访问指定节点，远端已有可用的 `python3`，支持纯内网。EDA 许可、共享盘和 VNC 的网络要求由现场环境决定。

## 快速开始

### Linux 本机与 VNC

在目标桌面的终端中进入下载目录。选择有执行权限的新目录，保留解压后的完整文件结构。

```sh
pkg=SimOrb-1.1.2-linux-x86_64.tar.gz
awk -v name="$pkg" '$2 == name' SHA256SUMS.txt | sha256sum -c - &&
  tar -xzf "$pkg" &&
  cd SimOrb &&
  ./SimOrb --check &&
  ./SimOrb
```

首次运行默认只读本机。普通账号、X11、XKB 和可用的图形会话是必要条件。已在 CentOS 7.9、glibc 2.17 和 TigerVNC 1.8.0 上验证。无合成器时采用轮廓裁剪，可用 XEmbed 托盘时支持隐藏与唤回。没有托盘也能右键操作。缺少 XKB 的旧 TightVNC、纯终端和原生 Wayland 未获支持。详见 [兼容性、常见问题与构建方法](scripts/linux/README.md)。

### Windows

在下载目录打开 PowerShell，核对校验文件中同名 ZIP 的值。

```powershell
Get-FileHash .\SimOrb-1.1.2-windows-x86_64.zip -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
```

解压后双击 `SimOrb.exe`。首次使用会打开连接设置。可从托盘唤回、创建快捷方式或按需启用登录自启。升级时先退出旧版，再解压到新目录，原有设置保存在用户配置目录。

### SSH 连接

1. 先向管理员核实服务器公钥指纹，将已验证的密钥写入 `known_hosts`。自选的密钥库独立生效。
2. 右键选择连接设置，填写主机、端口与用户名，也可以导入 `~/.ssh/config` 中的声明式配置。支持密钥、密钥口令、Agent 和运行时密码。
3. 测试后保存并连接。一次监控一个节点。如果任务实际在调度后的计算节点，请选择获准访问的执行节点。

<img src="docs/images/demo_settings.png" width="720" alt="SSH 连接设置，合成示例">

## 怎样读悬浮球和详情卡

![CPU 使用率颜色区间](docs/images/demo_orb_states.png)

- **悬浮球** 显示整机 CPU 百分比。蓝色表示当前账号的负载，橙色表示其他负载。单击展开或收起，拖动可吸附边缘。可以开启悬停展开并固定卡片。
- **资源面板** 展示空闲核数、本人占核、内存、负载及近期趋势。Linux 版可在多屏之间拖动，显示器变化时会重新定位。
- **Spectre / APS / Maestro** 识别任务和扫描点，面板根据屏幕高度最多显示 9 项。支持 `tran: time = …`、“当前时间 / 终止时间 (进度%)”和 `......9......8` 三种瞬态日志，处理 `u%`、`m%` 和 `n%` 等量级。优先采用最新记录中的 `time left`，缺失或无效时根据进度和已用时长估算。点阵进度以 ≈ 标记，识别到首个完整刻度后才开始估算。点阵更新间隔较长，因此不触发慢步长提示。PSS 等阶段可能只显示阶段名。
- **通用进程** 没有可展示的 EDA 任务时，列出当前账号的活跃进程、PID、线程数、占核与内存。不解析数字回归测试的 pass/fail。

<p align="center">
  <img src="docs/images/demo_eda_panel.png" width="46%" alt="仿真进度">
  <img src="docs/images/demo_general_panel.png" width="46%" alt="通用进程">
</p>

## 命令行与演示

以下示例使用 Linux 的 `./SimOrb`。Windows 改用 `.\SimOrb.exe`，源码模式使用 `python -m simorb`。

| 参数 | 行为 |
| --- | --- |
| `--demo`、`--demo --demo-mode general` | 使用合成的仿真或通用任务，离线体验，无需连接 |
| `--config`、`--profile "Lab"` | 打开连接设置或选择已保存配置 |
| `--local`、`--ssh`、`--check` | 仅 Linux，分别用于本机、已选远端和自检 |
| `--export-demo-shots shots`、`--version` | 导出演示截图或查询版本 |
| `--licenses` | 查看 Windows 便携版内嵌许可证 |

## 隐私与连接策略

- 仅读取系统汇总指标及当前 Unix UID 的进程，共用同一账号的人无法区分。只读探针通过标准输入接收固定源码，不安装后台服务。远端需 Python 3.6+，建议使用仍受维护的版本。探针收到退出指令、输入关闭或空闲 25 秒后结束。
- 通过已打开的文件和工作目录查找 `spectre.out`，读取末尾最多 10 KiB。通用任务使用进程名，不读取完整命令行。截图前请切换到演示模式，实际任务名可能包含项目信息。
- 校验主机密钥。网络中断后按 1、2、4、8、16、30 秒退避重试，认证失败、主机密钥异常或数据无效时停止。请核实后再手动重连。
- 密码和密钥口令只供当前进程使用。配置包含服务器地址、用户名和路径，不要上传。Windows 使用 `%APPDATA%\SimOrb`，Linux 使用 `$XDG_CONFIG_HOME/simorb`，默认 `~/.config/simorb`。

## 从源码运行与构建

使用支持 Tk 的 Python 3.10+ 和独立虚拟环境。下面的开发命令需要准备依赖，便携版用户无需执行。

```sh
python -m pip install --require-hashes --only-binary=:all: -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m simorb --demo
python -m pytest -q
python scripts/audit_leaks.py
```

- Windows 构建运行 `.\scripts\build_exe.ps1 -MakePortableZip`。Linux 构建见 [Linux 说明](scripts/linux/README.md)。CI 在两个平台运行测试，对主分支和版本标签构建、冒烟验证并校验两个归档。
- Windows 默认使用可用系统字体。可按需在开发环境运行 `python scripts/download_fonts.py` 安装可选字体。Linux 包附带 Noto Sans CJK SC。
- 源码采用 [MIT 许可](LICENSE)。分发时保留完整的许可、清单和源码材料，详见 [第三方声明](THIRD_PARTY_NOTICES.md)。
