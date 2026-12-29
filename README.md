# GTA6 家庭串流

在家庭 Wi-Fi 下用 Android 手机连接 Windows 电脑。游戏在电脑上运行，手机端集成基于 Moonlight Android 12.2 的串流、配对、触控与手柄支持。电脑端使用 Sunshine，当前默认启动器是龙舌兰（Tequila），可以在面板中更换。

## 在新电脑上使用

1. 确认电脑已安装游戏和启动器，具备适用的 NVIDIA 显卡与驱动。当前配置使用 NVENC 和 `192.168.1.0/24` 家庭网段。安装 PowerShell 7 和带 Tk 的 Python，确保能从命令行调用 `pythonw.exe`。
2. 在项目根目录以管理员权限运行 `pwsh -NoProfile -File .\scripts\Install.ps1`。脚本下载并核对 Sunshine 便携版，配置局域网防火墙规则并创建桌面快捷方式。
3. 打开「GTA6 家庭串流」，点「更换启动器」选择实际 EXE 并保存。也可以参考 [launcher.example.json](launcher.example.json) 在根目录创建自己的 `launcher.json`，修改其中的示例路径。进程跟踪测试也需要这份本机配置和有效的启动器路径。
4. 按[安卓构建与发布说明](source/README.md)准备工具并构建客户端。将 `mobile/GTA6-Home.apk` 安装到 Android 11 或更高版本的手机，连上家庭 Wi-Fi，核对面板上的电脑地址并完成首次配对。

2.2 起，应用从桌面打开时会检查家庭电脑发布的更新，首页也可手动检查。2.0 和 2.1 用户需先手动覆盖安装一次。详细操作见[使用说明](使用说明.txt)，其中的地址和路径以本机面板为准。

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
