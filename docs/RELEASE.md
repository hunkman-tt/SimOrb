## SimOrb 1.1.1 · Spectre 仿真进度与剩余时间

修复了部分 Spectre 任务已经运行很久，面板仍显示 0% 和“估算中”的问题。更新适用于 Windows、Linux 本机监控和 SSH 监控。

- 支持 `tran: time = …` 和“当前时间 / 终止时间 (进度%)”两种瞬态日志格式。
- 优先显示最新进度记录中的 `time left`，随 Spectre 写入新记录而更新。即使任务刚启动，只要日志给出了剩余时间，面板就能显示。
- 如果最新记录缺少有效的剩余时间，SimOrb 根据仿真进度和运行时长估算。切换分析阶段后会清除上一阶段的估时。

### 下载与升级

| 平台 | 下载文件 | 启动 |
| --- | --- | --- |
| Linux x86-64 | `SimOrb-1.1.1-linux-x86_64.tar.gz` | 解压后在 X11 或 VNC 桌面终端运行 `./SimOrb/SimOrb --check`，再运行 `./SimOrb/SimOrb` |
| Windows 10/11 x64 | `SimOrb-1.1.1-windows-x86_64.zip` | 解压后双击 `SimOrb.exe` |

下载对应的便携包和 `SHA256SUMS.txt`，核对摘要后退出旧版 SimOrb，解压到新目录。已保存的连接配置可以继续使用，无需重启仿真。请保留解压目录中的许可证、组件清单和源码。

[中文说明](https://github.com/hunkman-tt/SimOrb/blob/v1.1.1/README.md) · [Linux 使用说明](https://github.com/hunkman-tt/SimOrb/blob/v1.1.1/scripts/linux/README.md)

## English

This patch fixes a display issue that left some running Spectre jobs at 0% with no time estimate. Both desktop builds recognize the classic `tran: time = …` format and `current / stop (progress%)` rows.

SimOrb uses `time left` from the latest progress record as soon as Spectre provides it. If the value is missing or invalid, SimOrb estimates the remaining time from progress and elapsed time.

Verify the matching portable archive against `SHA256SUMS.txt`, exit the previous version and extract the entire archive to a new directory. Saved connections carry over. Running simulations can continue during the upgrade. The interface is in Chinese.

[English setup and troubleshooting](https://github.com/hunkman-tt/SimOrb/blob/v1.1.1/README_EN.md)
