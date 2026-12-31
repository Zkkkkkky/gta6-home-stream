# 家庭串流 Android 版源码与构建记录

2026-12-29 的集成版以 [Moonlight for Android v12.2](https://github.com/moonlight-stream/moonlight-android/releases/tag/v12.2) 为基础。应用 ID 为 `cn.home.streamgateway`。改动、构建脚本和声明在相邻的 `android/`。保留该目录和本目录即可查阅上游实现与本地差异。归档只使用公开的上游源文件和依赖源码，没有从本机运行目录打包签名密钥、主机配置、配对记录或日志。OpenSSL 源树有上游自带的测试证书及测试密钥样本。

2.7.0 从加密串流的控制通道接收自适应扳机效果。`android/patch_triggers.py` 和 `android/native_stats.py` 生成原生回调，`android/patch_gamepad.py` 将手柄槽位绑定到实际设备，`StreamTriggers`、`TriggerStream` 和 `DualSenseBluetooth` 负责转发和解除。需有支持虚拟 DualSense 和扳机反馈的串流主机。普通 Xbox 360 模式下仍可使用首页独立测试。

2.7.1 在 `android/patch_gamepad.py` 中接入 `TriggerRefresh`。串流就绪后先上报实体手柄。DualSense 和 Edge 上报 PS 类型，普通手柄上报 Xbox 类型，配合主机的 `gamepad = vhf` 自动选择。`android/native_stats.py` 保留切换槽位时的移除包。普通手柄按住 L2 或 R2 且 40 毫秒内没有新输入时，按槽位重发最新完整状态。新输入立即发送，松开双侧扳机、设备断开、窗口失焦或串流结束时停止补发。单独用屏幕按键或 DualSense 时不启动定时器。

2.7.2 在 `ControllerHandler` 的后台任务中读取实体 DualSense 或 Edge 的 `InputDevice.getBatteryState()`，每 30 秒刷新一次。`StreamTriggers` 按设备与槽位过滤读数，`GameControls` 绘制电量图标和面板百分比。该显示独立于蓝牙扳机输出。Android 11 或未上报电量的设备显示问号。

2.7.3 在游戏内悬浮开关的电池图标旁常驻显示电量百分比。数字区域为 100% 预留固定宽度，切换充电状态时保持显示。未获得读数时隐藏数字。

2.7.4 在解码器直接渲染和均衡帧调度两条路径上统计成功提交的帧数。`RemoteStats` 按实际采样时长计算帧率，读取控制通道往返延迟。`GameControls` 在右上角单行显示这两项，悬浮开关和手柄电量会自动避让。隐藏性能面板不影响异地弱网检测。

## 本地归档

| 文件 | 内容 |
| --- | --- |
| moonlight-android-12.2-full.zip | 完整上游 Android 树，已按原路径补齐 moonlight-common-c 及其 ENet、nanors 子模块，共 617 个文件。含原版 Gradle 工程、NDK 脚本、Opus 和 OpenSSL 预编译静态库 |
| moonlight-mobile-deps-android.zip | 官方构建上述静态库使用的脚本、Opus 和 OpenSSL 源码。只含 Android 构建所需的子模块。Apple 平台所用 SDL、FFmpeg 与 OpenSSL 的额外测试子模块不参与此次构建 |
| moonlight-jvm-sources.zip | Maven Central、Google Maven 和 JitPack 发布的 15 个 Java/Kotlin 源码包。内附 SHA256-URLs.txt |
| SHA256SUMS.txt | 此目录内归档的 SHA-256，可在此目录运行 `sha256sum -c SHA256SUMS.txt` 逐个核对 |
| UPSTREAM.txt | 各 Git 提交和原始下载文件的 SHA-256，官方 APK 和各 ABI 库的 SHA-256，Java 依赖下载地址与原始文件校验值 |

Windows PowerShell 也可在本目录执行以下命令检查归档。

```powershell
Get-Content -LiteralPath .\SHA256SUMS.txt | ForEach-Object {
    $expected, $file = $_ -split '  ', 2
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash -ne $expected) { throw $file }
}
```

归档保留源文件内容和可执行位，没有 Git 历史。这里的 Android 完整包已展开子模块，文件哈希与 GitHub 标签下载包不同。对照原始源码时以固定提交和 Git 树为准。原始 ZIP 若由服务器重新生成，容器字节可能变化，请核对文件内容后再决定是否更新校验值。

## 复建家庭版

在工程根目录下执行。使用 Windows、PowerShell 7、Python 3.11+、curl.exe、JDK 17 与 Android SDK Build Tools。工具根目录通过 `-Tools` 指定，目录结构须与 `android/build.ps1` 中的 `$jdk`、`$sdk` 一致。示例路径下放置 `jdk-17.0.21.1+2/bin` 和 `android-15`，后者应含 aapt2、zipalign、core-lambda-stubs.jar 与 lib/apksigner.jar。首次运行还会下载并按 SHA-256 验证 API 37 的平台文件、D8、原始上游标签包及 15 个依赖。

从 2.4.0 起，还需把 [Windows 版 Android NDK r28c](https://dl.google.com/android/repository/android-ndk-r28c-windows.zip) 保存为工具根目录中的 `ndk-r28c.zip`。构建脚本首次提取前验证 SHA-256 为 `6bec98ac2354d8a919760889a1a41d020132e5e8cfa1b1fe51610a72c36a466b`，后续复用本机 `runtime/android-native` 下的工具链。

```powershell
pwsh -NoProfile -File .\android\build.ps1 -Tools "C:\AndroidTools" -StageOnly
```

- `android/compile.py` 读取原始上游 ZIP 的 Java 与资源，复制到全新暂存目录。它使用 `android/patch_moonlight.py` 和本地源码加入家庭入口与配对流程，并将 LICENSE、NOTICE.txt 打包到 assets。
- `android/fetch-deps.py` 固定所有 JAR/AAR 的 URL 和 SHA-256。它会核对原始缓存并重新生成 Android 类路径，提取 AndroidX Startup 资源和 OkHttp 的 PublicSuffixDatabase.list。
- `android/native_stats.py` 核对本目录的 `moonlight-android-12.2-full.zip`，在暂存源码中加入 `android/packet_stats.h` 的视频 RTP 计数器及 JNI 读取入口，由 NDK 编译四个 ABI 的 `libmoonlight-core.so`。原版库哈希保留在 `UPSTREAM.txt` 中供历史版本对照。无需安装另一个 Moonlight 应用。
- `android/patch_stats.py` 和 `android/patch_recovery.py` 接入统计、弱网降码率和原会话恢复。控制请求和原生会话共用单连接限制。关闭页面会取消尚未完成的请求。异地码率限制仅作用于当次游玩。
- 2.5.0 通过 `android/patch_panel.py`、`android/patch_resolution.py` 和 `android/src/com/limelight/GameControls.java` 接入游戏内面板。分辨率切换会恢复原会话。电脑退出联动需使用主仓库新版 `scripts/Watch-Game.ps1` 和 `scripts/GameExit.cs`。
- 2.6.0 的 `TriggerTestActivity` 在独立进程中使用 `BLUETOOTH_CONNECT` 访问已连接的 DualSense。蓝牙输出参考 [Starwire v0.3.0](https://github.com/SicarioGaming/Starwire/tree/v0.3.0/app/src/main/java/com/limelight/binding/input/dualsense)，用 HiddenApiBypass 6.1 查询设备系统支持的 HID 输出方法。此测试不依赖主机，也不接收游戏指令。ROM 对非公开接口的支持情况需实机验证。
- `-StageOnly` 保留验证后的暂存产物，不覆盖 `mobile/`。全新环境将自行创建签名身份。不同签名不能直接覆盖安装，复建所得 APK 不保证逐字节等同。

## 发布家庭网更新

2.0、2.1 需要手动覆盖安装一次 2.2，保留应用数据。从 2.2 开始，应用会在从桌面打开时检查更新，首页也有手动入口。发布后续版本时，在保留原签名身份的电脑上执行以下步骤。

1. 递增 `android/AndroidManifest.xml` 中的 `android:versionCode`（2.2 为 5），填写新的 `android:versionName`。保持应用 ID 和签名不变。为签名保留本机的 `runtime/keys`，不要随源码或安装包一起分发。
2. 在项目根目录运行 `pwsh -NoProfile -File .\android\build.ps1`。有自定义工具路径时加上 `-Tools`。构建脚本校验 APK，调用 `android/SignRelease.java` 用同一私钥签署更新信息，再将 `mobile/GTA6-Home.apk` 和 `mobile/update.json` 发布到本机。仅测试时使用 `-StageOnly`。额外的 `-TestBaseline` 用于在模拟器暂存版本号 4 的升级起点。
3. 在已配置的家庭电脑上打开串流面板，保持串流服务在线。更新服务在家庭网地址的 TCP 48152 端口读取这两个文件，发布新包后无须重启串流。首次安装只需把 APK 交给手机。手机端校验版本信息签名、APK 大小、SHA-256、应用 ID、版本和签名证书，用户确认后由 Android 安装。

### 家庭管家中转

2.3.2 的正式构建可通过本机的 `runtime/apk-transfer.json` 启用中转，需要 Python 3.11 或更新版本。不配置时跳过，`-StageOnly` 也跳过。个人模式只准备本地副本，发布方通过已登录的家庭管家看板上传。经明确授权的公共模式把已核验的正式 APK 放入看板公共文件夹，所有能使用中转站的账号都可下载。详见项目的 `mobile/README.md`。

### 2.3 异地连接

构建时可选传入 `-RemoteHost` 和主机的 Tailscale IPv4 地址，供首次选择异地串流时预填。省略时由用户在手机输入。预填值会进入该次构建的 APK，请仅分发给自己的设备。2.3 的版本号为 6。

异地模式要求手机已在家庭网完成配对。应用检查 VPN 路由、已配对证书与主机标识，只通过已认证的 HTTPS 发起游戏，随后要求加密 RTSP。控制请求不允许退回明文配对。手机首页的省流选项仅限制当前异地会话，回家后仍使用原有设置。

## 原始 Android 工程与 JNI

解压 `moonlight-android-12.2-full.zip` 后进入 `moonlight-android-12.2/`。也可从 [v12.2 标签](https://github.com/moonlight-stream/moonlight-android/tree/v12.2) 克隆并执行 `git submodule update --init --recursive`。解压版已含子模块，无需这条 Git 命令。

上游指定 JDK 17 源码级别、Android Gradle Plugin 9.4.0、Gradle 9.7.1、compileSdk 37、NDK 29.0.14206865。安装相应工具并配置 Android SDK 路径后运行 `gradlew.bat :app:assembleNonRootRelease`，或在 Linux 上运行 `./gradlew :app:assembleNonRootRelease`。这是**上游版**，保留其 `.unofficial` 后缀。原生链路由 `app/build.gradle` 的 `externalNativeBuild.ndkBuild` 调用 `app/src/main/jni/Android.mk`，传入 `PRODUCT_FLAVOR=nonRoot`。见 [官方构建文件](https://github.com/moonlight-stream/moonlight-android/blob/v12.2/app/build.gradle)。

只编译 JNI 时，可以从上游 Android 根目录使用 NDK 的 ndk-build。下例为 Linux 命令，Windows 对应 ndk-build.cmd。

```sh
cd app/src/main
"$ANDROID_HOME/ndk/29.0.14206865/ndk-build" NDK_PROJECT_PATH=. APP_BUILD_SCRIPT=jni/Android.mk NDK_APPLICATION_MK=jni/Application.mk PRODUCT_FLAVOR=nonRoot APP_ABI="armeabi-v7a arm64-v8a x86 x86_64" NDK_DEBUG=0
```

`jni/Application.mk` 指定 android-21 和 16 KB 页支持。`jni/moonlight-core/Android.mk` 将 JNI 桥接、moonlight-common-c、ENet、nanors、控制器辅助代码，与 NDK cpufeatures、libopus.a 和 libcrypto.a 一起链接。自行编译的库应按 ABI 放到自己的测试构建内，保留原有官方文件及其校验值。

## 原生静态库的来源

[上游更新记录](https://github.com/moonlight-stream/moonlight-android/commit/31b700304a9eb2827516f52c33d9da0845fc1ece) 指向 [moonlight-mobile-deps 的 Android CI](https://github.com/cgutman/moonlight-mobile-deps/blob/419349aa689e8749a9fb91a22dc45531ddd3df45/.github/workflows/build.yml)。该版本由 GitHub Actions 构建，采用 Opus 1.6.1 和 OpenSSL 4.0.2。以这次提交为准，源树内旧 Build.txt 仍提及 AppVeyor。

用 Linux x86-64、Ubuntu 24.04、NDK 29.0.14206865、autoconf、automake、libtool、Perl、make、zip 等工具。将静态库源码包**单独解压到全新的临时目录**，在 `moonlight-mobile-deps-android/` 下执行。上游脚本会重建各自的 android/ 输出目录，且 OpenSSL 脚本末尾会重置 Git 工作树。下例对无 Git 元数据的归档跳过末尾的 Git 清理，以免影响父仓库。

```sh
export NDK="$ANDROID_HOME/ndk/29.0.14206865"
export ANDROID_NDK_ROOT="$NDK"
mkdir -p build
bash opus-android.sh
sed '/^# Clean up in-tree build/,$d' openssl-android.sh | bash
bash archive-android.sh
```

上游 Opus 的 `autogen.sh` 会按 SHA-256 自动获取用于编译的模型数据。归档脚本产出 `moonlight-android-deps.zip` 和 `output/`，其中包含分 ABI 的 `libopus.a`、`libcrypto.a` 与头文件。将 `output/opus` 和 `output/openssl` 的内容分别合并至上游 `app/src/main/jni/moonlight-core/` 对应子目录，保留两个子目录中的 Android.mk，再编译 JNI。已核对上游 Git 提交和文件内容，此处未重跑 Linux 或 NDK 构建。
