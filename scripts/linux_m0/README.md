# SimOrb Linux M0 · 本地技术验证

这是隔离的模拟仿真原型，供内部验证使用。当前不提供正式 Linux 发行版，也不更改 Windows 入口。程序复用 v1 的采集、Spectre 日志解析和卡片绘图，在 Linux 子进程内通过匿名管道采样。不会自动连接 SSH、上传数据或下载组件。

## 试用

在获准使用的 Linux x86-64 桌面或 VNC 会话内，用普通账号校验并解压完整目录。程序目录可以只读，所在挂载点须允许执行。请勿把软件放在其他人可写的目录。

```sh
sha256sum -c SHA256SUMS.txt
tar -xzf SimOrb-M0-linux-x86_64.tar.gz
cd SimOrb-M0
./SimOrb-M0 --check
./SimOrb-M0 --demo
./SimOrb-M0
```

- `--check` 在现有 X11 显示上创建窗口资源，采样两次，校验探针退出，成功输出不含机台和账号的 JSON 后退出。非零退出码 2 表示账号或平台不符合要求，3 表示 Tk 无法打开显示，1 表示其他验证失败。
- `--demo` 只显示合成数据。无参数时读取当前 Linux 机器的聚合负载、本人进程和本人可读取的仿真日志。共享同一个 Unix 账号的多个人无法按 UID 区分，建议仅使用演示模式。
- 单击展开，拖动定位，卡片右下角收起。右键或设置可选刷新间隔和退出。点击窗口后也可按 Esc。没有系统托盘或合成器也可用。
- 本机模式仅覆盖当前节点。若在登录节点看不到仿真，请先确认任务实际在哪台机器。M0 没有远程连接设置或调度器集成。纯终端不能显示悬浮球。
- 需要可访问的 X11、基础系统运行库、可读的 procfs 和普通用户的执行权限。无需在目标机安装 Python、Tk、pip、字体或守护进程。悬浮球采用有底色的小窗，尚未实现透明角穿透、多屏恢复和托盘。
- 本包没有经过生产发行的依赖安全和许可准入。仅在隔离测试环境使用，勿上传到公共 Release。旧系统组件、其他发行版和企业桌面策略需另验。

## 离线构建复现

以下步骤仅面向构建者。编译和打包都在普通用户拥有的独立目录进行。不要向目标机安装构建依赖，也不要替换系统 glibc 或 FreeType。

1. 准备 EL7 x86-64 用户空间、GCC、binutils、make、glibc 头文件、zlib、JPEG、FreeType 开发文件和 X11 运行库。使用 CPython 3.13.18 常规 x86-64 Linux 目录版，带 Tcl/Tk 9.0.5。验证时使用 python-build-standalone 的 20261215 install_only_stripped 产物，SHA256 为 `ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7`。
2. 从仓库锁文件筛选目标 Linux 可用的包，保留版本和哈希，Pillow 单独处理。预置 manylinux2014 兼容 wheel 与通用 wheel，仅离线安装。额外构建依赖 pybind11 3.1.0 的 wheel SHA256 为 `b8488090f8acffbcb6b5d6a85571a6827a0a2981ffb75e5a0b27b87c4a6b7dd0`。
3. 准备 Pillow 13.0.0 的源码包，SHA256 为 `cdcd1ba258178f7356d74170c9a81ba4eab6a5d55748bc402a5a2a6fe6be3510`。使用 GCC 的 gnu11 模式在 EL7 生成本地 wheel。FreeType 2.15.0 源码包的 SHA256 为 `93cd47eb719c325107f2d3cf087d06299e944c3b48a40b55537302304dea1dd5`。使用独立前缀构建其共享库。建议从固定源码重新构建，不要复制开发者机器的系统库。
4. 在专用输入目录备好下表资料。核对私有 FreeType 构建记录中的 SHA256。打包脚本仅使用本地输入，并核验 ELF 符号要求、字体和私有字体库。不得把输入目录放进公开源码。

| 输入文件 | 来源 |
| --- | --- |
| NotoSansCJKsc-Regular.otf、OFL.txt | Noto CJK 仓库版本 f8d157532fbfaeda587e826d4cd5b21a49186f7c 的 Sans 简体中文常规 OTF 和原始许可 |
| libfreetype.so.6、FTL.TXT | 私有构建的实际共享库和 FreeType 许可文件 |
| Tcl.txt、Tk.txt | Tcl 与 Tk 各自 core-9-0-5 的 license.terms |
| README、README-turbo.txt、zlib.txt | 构建系统 libjpeg-turbo 的两份说明和 zlib 的 README |
| paramiko-source.tar.gz | 仓库锁定的 Paramiko 5.1.0 对应源码归档 |

从已校验并解压的 FreeType 源码目录构建。以下示例中的路径变量由构建者设置，均使用绝对路径。

```sh
./configure --prefix="$FT_PREFIX" --enable-shared --disable-static --without-brotli --without-harfbuzz --without-bzip2 --without-png --with-zlib=yes
make -j3
make install
```

从仓库根目录，用准备好的构建解释器离线生成 Pillow wheel 和便携包。打包过程使用 `--onedir`。Windows 的锁文件、CI 和打包脚本保持原样。

```sh
CC=gcc LDSHARED='gcc -shared' CFLAGS='-O2 -std=gnu11 -fPIC -march=x86-64' AR=ar MAX_CONCURRENCY=3 \
  "$PY" -IB -m pip wheel --no-index --no-deps --no-build-isolation "$PILLOW_SOURCE" -w "$WHEELHOUSE"
"$PY" -IB -m pip install --no-index --no-deps --find-links "$WHEELHOUSE" pillow==13.0.0
"$PY" -IB scripts/linux_m0/build.py "$INPUTS" "$OUT" --freetype-sha256 "$FT_SHA256"
```

## 复核与限制

1. 用干净测试用户、空配置、无外网和现有 X11 或 VNC 桌面执行上面的三种启动方式。检查中文、拖动、展开、菜单、断开重连、收起、退出。VNC 服务由测试环境提供，程序本身不启动服务或监听端口。
2. 具备单独测试解释器时可执行 `python3 -IB scripts/linux_m0/verify.py "$EXE"`。仅在专用测试会话运行。它将一个短命子进程标记为 spectre，持有合成日志，核对 27.1% 瞬态数据、无显示退出码、日志未改写和正常 EOF。验证器用 Python，解压后的应用无需系统 Python。
3. 检查 ELF 需求只是准入的一部分。需要在真实旧内核下复测，并覆盖只读程序目录、临时目录禁止执行、无额外权限、未安装系统 Python 和无网卡。保留合成数据截图，避免采集真实工程信息。
4. M0 为避免修改 Windows 代码，临时复用了现有解码方法和字体缓存。后续需提取稳定的公共接口。没有完整批次清单时隐藏整批 ETA。单任务估算沿用 v1 的算法，准确性仍需脱敏样本验证。

本软件使用 FreeType 项目开发的组件，FreeType 及其作者保留相应权利。字体使用 SIL OFL 1.1。项目源码采用 MIT。随附的第三方库保留各自的许可证，见 licenses 目录。Paramiko 随附源码和 LGPL 许可，可在独立构建环境替换该库重新打包并调试修改。公开发布前仍需完成全部间接依赖、运行时和对应源码的合规复核。
