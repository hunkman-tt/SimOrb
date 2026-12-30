## SimOrb 1.1.2 · Spectre 点阵进度与剩余时间

当 Spectre 用点号和倒数数字报告进度时，旧版面板会一直显示 0% 和“估算中”。本次修复适用于 Windows 和 Linux，覆盖本机与 SSH 监控。

- 新增 `......9......8` 点阵格式，支持跨行和中间插入文件打开提示的日志。保留 `tran: time = …` 和“当前时间 / 终止时间 (进度%)”两种格式。
- 优先使用最新进度记录中的 `time left`。该字段缺失或无效时，根据进度和已用时长估算。点阵进度在出现首个完整刻度后用 ≈ 标记，刻度间隔较长时不会误报慢步长。
- 屏幕高度足够时，面板最多同时显示 9 项任务。小屏幕仍会为底部按钮保留空间。
- 修复部分登录 Shell 处理引号时导致 SSH 连接测试或采集启动失败的问题。

### 下载与升级

| 平台 | 下载文件 | 启动 |
| --- | --- | --- |
| Linux x86-64 | `SimOrb-1.1.2-linux-x86_64.tar.gz` | 解压后在 X11 或 VNC 桌面终端运行 `./SimOrb/SimOrb --check`，再运行 `./SimOrb/SimOrb` |
| Windows 10/11 x64 | `SimOrb-1.1.2-windows-x86_64.zip` | 解压后双击 `SimOrb.exe` |

下载对应的便携包和 `SHA256SUMS.txt`，核对摘要后退出旧版 SimOrb，解压到新目录。已保存的连接配置可以继续使用，无需重启仿真。请保留解压目录中的许可证、组件清单和源码。

[中文说明](https://github.com/hunkman-tt/SimOrb/blob/v1.1.2/README.md) · [Linux 使用说明](https://github.com/hunkman-tt/SimOrb/blob/v1.1.2/scripts/linux/README.md)

## English

SimOrb now recognizes Spectre’s compact `......9......8` markers across line breaks and file-open messages. This fixes jobs stuck at 0% in the panel. Both builds still support `tran: time = …` and `current / stop (progress%)` rows.

SimOrb uses `time left` from the latest progress record when available. Otherwise it estimates the remaining time from progress and elapsed time. Compact progress is marked ≈ after the first complete marker. Long gaps between markers no longer trigger slow-step warnings.

The panel fits up to nine jobs when space permits. This release also fixes SSH connection tests and probe startup on login shells that strip nested quotes.

Verify the matching portable archive against `SHA256SUMS.txt`, exit the previous version and extract the entire archive to a new directory. Saved connections carry over. Running simulations can continue during the upgrade. The interface is in Chinese.

[English setup and troubleshooting](https://github.com/hunkman-tt/SimOrb/blob/v1.1.2/README_EN.md)
