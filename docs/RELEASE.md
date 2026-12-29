## SimOrb 1.1.0 · Windows 与 Linux

在 VNC 桌面直接查看 Spectre 仿真进度，或从 Windows 和 Linux 通过 SSH 监控计算节点。默认的 Linux 本机模式完全离线，无需安装 Python、无需 root。

| 平台 | 下载文件 | 启动 |
| --- | --- | --- |
| Linux x86-64 | `SimOrb-1.1.0-linux-x86_64.tar.gz` | 解压后在桌面终端运行 `./SimOrb/SimOrb --check`，再运行 `./SimOrb/SimOrb` |
| Windows 10/11 x64 | `SimOrb-1.1.0-windows-x86_64.zip` | 解压后双击 `SimOrb.exe` |

下载对应的便携包和 `SHA256SUMS.txt`，核对摘要后使用。请保留解压目录中的许可证、组件清单和源码。GitHub 自动生成的 Source code 压缩包仅含源码。

- Linux 支持透明悬浮球、XEmbed 托盘、跨屏拖动与位置恢复。已验证 CentOS 7.9 和 TigerVNC 1.8.0。图形会话需要 X11 与 XKB。
- 两端均支持网络断开后自动重连。主机密钥变更或认证失败时停止重试。SSH 需要内网可达的 Linux 主机、已核实的主机密钥和 Python 3。
- 优化空闲 CPU、字体缓存和重复日志解析。可用 `--demo` 在离线环境中体验合成任务。

[中文说明](https://github.com/hunkman-tt/SimOrb/blob/v1.1.0/README.md) · [Linux 使用说明](https://github.com/hunkman-tt/SimOrb/blob/v1.1.0/scripts/linux/README.md)

## English

SimOrb now runs directly on Linux desktops and VNC sessions. Local monitoring works offline with an ordinary user account. Both desktop builds support SSH reconnection, Spectre progress and CPU and memory tracking. The interface is in Chinese.

Download the matching portable archive and verify it against `SHA256SUMS.txt`. Linux needs X11 with XKB. Extract the entire archive, then run `./SimOrb/SimOrb --check` or open `SimOrb.exe` on Windows. Use `--demo` to try a synthetic workload.

[English setup and troubleshooting](https://github.com/hunkman-tt/SimOrb/blob/v1.1.0/README_EN.md)
