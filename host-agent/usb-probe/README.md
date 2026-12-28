# USB fd 直通最小探针（UsbProbe）

开发部 · USB 探针组。包名 `com.winonandroid.usbprobe`，versionName 0.1.1
（versionCode 2），minSdk 26 / targetSdk 34，纯 Java 无第三方依赖，
构建方式与 `../app/` 相同（aapt2 → javac → d8 → zipalign → apksigner，
无 Gradle，不碰 Vectras 构建目录）。

## 只验证一件事

安卓 App 拿到的 adb 设备 fd，经 QMP `getfd` 进 QEMU、
`device_add fdname` 后，客户机 Windows 能用 adb 连上。
不做编排、不做自动授权、不做模式切换，全部手动触发，
六道门逐门判定，前门不过不进后门（梦梦的muse 探针设计）。

探针通过只证明 fd 直通闭环，不证明模式切换、MTK 时序、
自动授权——那是下一阶段编排层验收。

## 工程构成

- `AndroidManifest.xml`：`android.hardware.usb.host` feature
  （required=false）、WAKE_LOCK、`USB_DEVICE_ATTACHED`
  intent-filter + `@xml/usb_device_filter` meta-data
  （设为默认处理应用后同设备自动授权，是编排层前提）。
- `res/xml/usb_device_filter.xml`：十进制 VID/PID——
  高通 9008/900E（1478:36872/36878）、MTK BROM/Preloader/DA
  （3725:3/8192/8193）、adb 接口 FF/42/01、fastboot 接口 FF/42/03。
- `src/.../MainActivity.java`：一个 Activity 两个按钮 + 日志窗口。
  按钮一过 G1，按钮二过 G0+G2+G3，再点一次做 G5 清理。
  顶部可改 QMP Unix socket 路径（默认 `/data/local/tmp/qmp.sock`，
  须 PRoot 内外都可见）。
- `src/.../QmpFdSender.java`：真实 QMP 实现——连接握手、
  `getfd`（`LocalSocket.setFileDescriptorsForSend` 带 SCM_RIGHTS）、
  `device_add/del`、`closefd`（预期失败只记日志，见 G5）、
  `info usb`。不是空壳；
  但依赖 QEMU 侧补丁（见下），未真机验证。

## 前提（缺一不可）

1. **打过 fdname 补丁的 QEMU**：开 libusb、合入
   `usb_host_reset_state`，且 `usb-host` 已加引用命名 fd 的
   `fdname` 属性（上游尚无此属性，补丁要点见梦梦的muse
   代码级清单第三节）。没补丁时 G3 会报属性不存在，
   这是预期失败、不是探针 bug。
2. 客户机 Windows ARM64 镜像预装 `pocketnt_winusb.inf`
   和 platform-tools，启动带 `-device qemu-xhci,id=xhci0`
   与 `-qmp unix:<path>,server,nowait`（QMP 必须是 Unix
   socket，TCP 带不了 SCM_RIGHTS）。
3. 一台开 USB 调试的目标设备 + OTG 线（建议带电 Hub）。

## 真机验证步骤（G0–G5）

证据留存四样：探针日志、QMP 记录、设备管理器截图、adb 输出。

- **G0 前置**：启动虚拟机，探针里填对 socket 路径，点按钮二
  （先过 G1）。通过：日志出现 greeting 且
  `qmp_capabilities` 成功、客户机 xHCI 无叹号。
  连不上查 socket 路径 PRoot 内外可见性和 SELinux。
- **G1 授权打开**：插设备点按钮一。通过：弹窗只出现一次、
  日志 fd>0 且 VID/PID 一致、接口列表含 FF/42/01。
  弹窗不出现查 device_filter；openDevice 空多为占用或形态不对；
  fd 为负先修 App 层。
- **G2 getfd**：点按钮二（fdname=`usbprobe0`，字母开头；
  monitor 拒绝数字开头名，探针 getFd/deviceAdd/closeFd 均
  先校验、数字开头直接抛错不发命令）。通过：QMP 返回成功**且 QEMU 进程
  fd 数 +1**（宿主侧 `ls /proc/<qemu-pid>/fd | wc -l` 前后对比）。
  成功但 fd 没增加 = ancillary data 没真带上（最常见假成功）。
- **G3 device_add**：按钮二续自动做。通过：QMP 成功、
  客户机 5 秒内出现设备、硬件 ID 一致、WinUSB 绑定无
  Code 28/52、`info usb` 可见。未知设备是 INF 没覆盖，
  不算补丁失败，单独记录；出现又消失多为 reset 或供电。
- **G4 adb 连通**：客户机里 `adb devices` → 目标点允许 →
  `adb shell getprop ro.product.model` → `adb push` 10MB
  文件并校验哈希。通过：device 状态、shell 回显、push 一致。
  unauthorized 先点允许，还不行查 adbkey；offline 回 G3
  查端点/reset；push 断开换带电 Hub 复测再下结论。
- **G5 清理复现**：再点按钮二（device_del + closefd）。
  **closefd 同名必然失败属预期**：命名 fd 在 device_add 时已被
  `monitor_fd_param` 消费（条目移除），fd 随 device_del 的
  libusb_close 关闭；探针 closeFd 对 error 响应只记日志不抛错，
  日志会明示「预期失败」。**泄漏判定不看 closefd，看 QEMU
  进程 fd 数回基线**：基线 / getfd 后（+1）/ device_add 后
  （不回落，fd 被 wrap 持有）/ device_del 后（回基线）四时点
  `ls /proc/<qemu-pid>/fd | wc -l` 对比，device_del 后不回
  基线才算泄漏。
  通过：设备消失、fd 数回基线；整套 G1–G4 重跑第二轮全过
  （fdname 复用同名 `usbprobe0`，上一轮已被消费、getfd 重新
  登记；若报重名说明上一轮 getfd 后没被 device_add 消费，
  先 closefd 清理再重跑，不要换名绕过）；拔线状态再跑应
  明确报错、不崩溃不假成功。第二轮失败查 reset_state 合入；
  拔线崩溃必须修完再进编排层。

总判定：G0–G5 全过且第二轮复现成功才算探针通过；
任何一门失败记录门号、日志、返回值，修完从该门重跑不跳门。

## 构建

```bash
./build.sh   # 产物 ./UsbProbe.apk，含 apksigner verify + badging 输出
```

## 未验证（如实标注）

- 沙盒无真机：USB 授权弹窗、fd 真传递、QEMU 补丁联调、
  客户机 adb 连通均未实测，只验了 APK 结构（dex/签名/badging）。
- QEMU `fdname` 属性补丁尚未落地，G3 在补丁就绪前必然失败。
- socket 默认路径 `/data/local/tmp/qmp.sock` 只是占位，
  实际路径取决于 QEMU 运行时（PRoot 映射）真机确定后改输入框。
- 签名：debug.keystore 固定在工程根（build.sh 已修 $PWD 漂移坑，
  此前 keystore 落进 build/dex 每轮被删、每版换证书）。
  v0.1.1 起证书固定；与 v0.1.0 证书不同，真机装过旧版须先卸载再装。

## 迁入说明（2026-12-28）

来源：本地工程 `win-on-android/usb-probe/` 复制迁入，原处保留；
已同步至 v0.1.1（versionCode 2）。状态：APK 已编出并验过
dex/签名/badging，未真机验证；QEMU fdname 补丁未落地前 G3
必然失败（预期内）。keystore 与 APK 产物未入库，构建需自备签名。
