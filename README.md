# GTA6 家庭串流

用 Android 手机在家中 Wi-Fi 或外地通过 Tailscale 连接 Windows 电脑。游戏在电脑上运行，手机端集成基于 Moonlight Android 12.2 的串流、配对、触控与手柄支持。电脑端使用 Sunshine，当前默认启动器是龙舌兰（Tequila），可以在面板中更换。

## 在新电脑上使用

1. 确认电脑已安装游戏和启动器，具备适用的 NVIDIA 显卡与驱动。当前配置使用 NVENC 和 `192.168.1.0/24` 家庭网段。安装 PowerShell 7 和带 Tk 的 Python，确保能从命令行调用 `pythonw.exe`。
2. 在项目根目录以管理员权限运行 `pwsh -NoProfile -File .\scripts\Install.ps1`。脚本下载并核对 Sunshine 便携版，配置局域网防火墙规则并创建桌面快捷方式。
3. 打开「GTA6 家庭串流」，点「更换启动器」选择实际 EXE 并保存。也可以参考 [launcher.example.json](launcher.example.json) 在根目录创建自己的 `launcher.json`，修改其中的示例路径。进程跟踪测试也需要这份本机配置和有效的启动器路径。
4. 按[安卓构建与发布说明](source/README.md)准备工具并构建客户端。将 `mobile/GTA6-Home.apk` 安装到 Android 11 或更高版本的手机，连上家庭 Wi-Fi，核对面板上的电脑地址并完成首次配对。

2.2 起，应用从桌面打开时会检查家庭电脑发布的更新，首页也可手动检查。2.0 和 2.1 用户需先手动覆盖安装一次。详细操作见[使用说明](使用说明.txt)，其中的地址和路径以本机面板为准。

## 异地串流

2.3 增加独立的异地模式，默认仍走家庭网。先在家中配对，再在两端登录同一 Tailscale 账号。打开电脑面板中的「异地串流」并为自己的安卓手机启用，手机选择「异地 · Tailscale」，填写电脑专网 IPv4 地址。家庭地址与异地地址分别保存，省流设置只对异地会话生效。家中配对、应用更新和本机管理的网络范围保持不变。

电脑端仅对所选手机和 Tailscale 网卡的指定本地地址放行 Sunshine TCP 47984、48010 和 UDP 47998、47999、48000。防火墙规则按地址持续生效。换手机或更换专网账号前应先关闭异地访问。管理员可以在电脑断开专网后运行 `powershell.exe -NoProfile -File .\scripts\Remote-Stream.ps1 -Mode Disable` 恢复家庭网限制。选中设备仍须通过主机配对认证。连接质量取决于实际网络与[专网直连或中继方式](https://tailscale.com/docs/reference/connection-types)。

使用 `-RemoteHost` 构建参数可预填这台电脑的专网地址。默认不预填，地址不会写入仓库。版本发布、手机更新和出门前的检查步骤见[使用说明](使用说明.txt)。

## 项目结构

| 路径 | 用途 |
| --- | --- |
| [android/](android/) | 一体版 Android 客户端、上游补丁、签名和构建脚本 |
| [scripts/](scripts/) | Windows 串流面板、主机安装、配对、启动器和家庭网更新服务 |
| [tests/](tests/) | 主机测试、启动与焦点测试、串流接收测试工具 |
| [source/](source/) | 上游源码归档、依赖版本与 SHA-256 清单 |
| [验证记录.md](验证记录.md) | 历次测试环境、结果和实测范围 |

## 本地数据与许可

游戏和启动器需自行准备。运行数据、私有配置、录屏、签名密钥和生成的安装包都留在本机。更换构建环境前妥善备份原签名身份，单靠克隆仓库无法签出能覆盖既有安装的新版。配对后的设备可以操作电脑桌面，请仅授权可信设备。

Android 客户端按 [GPLv3](android/LICENSE) 提供，第三方组件和相应许可见[开源声明](android/NOTICE.txt)。
