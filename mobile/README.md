# 本地发布目录

运行 [Android 构建脚本](../android/build.ps1) 后，此目录会生成 `GTA6-Home.apk` 和 `update.json`。手机首次安装只需 APK。电脑端更新服务需要这两个文件同时存在，并且内容匹配。

两份产物均由本地构建生成，不提交到 Git。后续覆盖更新需沿用原签名，详见[构建与发布说明](../source/README.md)。
