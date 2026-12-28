# 与探针 G3 对接的验证步骤

探针侧定义见 `../usb-probe/README.md`（G0–G5、证据四样：
探针日志、QMP 记录、设备管理器截图、adb 输出）。本文只补
QEMU 补丁侧的对接细节与判定，不重复探针步骤。**全部未真机
验证**，是落地联调时的执行单。

## 前置（缺一不进 G3）

1. 补丁已 rebase 到目标树并编出 QEMU；构建自检四关全过
   （见 build-switches.md：libusb YES、`usb-host,help` 含
   fdname、query-commands 含 getfd、假 fdname 报错口径对）。
2. 客户机启动参数含 `-device qemu-xhci,id=xhci0` 与
   `-qmp unix:<path>,server,nowait`；Windows 镜像预装
   WinUSB INF 与 platform-tools（探针 README 前提 2）。
3. 探针与 QEMU 同一条 QMP 连接完成 getfd + device_add
   （命名 fd 是 per-monitor 的，换连接取不到）。
4. fdname 字母开头（如 `usbprobe0`）：monitor 拒绝数字
   开头名。落地时核对探针 MainActivity 实际传的名，
   不合规先改探针再测，不要改 QEMU 放宽。
5. 记录基线：QEMU 进程 fd 数
   （`ls /proc/<qemu-pid>/fd | wc -l`，PRoot 内路径以
   实际为准）、客户机设备管理器初始状态截图。

## G3 执行与判定（补丁侧观测点）

探针按钮二自动连做 G0 握手 → G2 getfd → G3 device_add，
命令形如（探针 QmpFdSender 已实现，id/bus/port/fdname
以探针实际传值为准）：

```json
{"execute":"getfd","arguments":{"fdname":"usbprobe0"}}
{"execute":"device_add","arguments":{"driver":"usb-host","id":"usb0","bus":"xhci0.0","port":1,"fdname":"usbprobe0"}}
```

| 观测点 | 通过 | 失败定位 |
|---|---|---|
| device_add 返回 | `{"return":{}}` | 报属性不存在 → 补丁没进构建，回 build-switches 自检 2；报取不到 fd/fdname not found → getfd 与 device_add 不同 monitor，或 monitor_cur() 不是发 getfd 的 monitor（补丁未核对项 1），先查这条再改代码；报互斥 → 探针同时传了 vendorid 等属性，改探针 |
| QEMU fd 数 | getfd 后 +1，device_add 后不回落（fd 被 wrap 持有） | getfd 成功但 fd 数不变 → ancillary data 没真带上（探针 README 已列最常见假成功），查探针 setFileDescriptorsForSend 时序；device_add 后 fd 数回落且设备没出现 → wrap 失败路径 close 了 fd，看 QEMU stderr 的 libusb_wrap_sys_device 错误码 |
| QEMU stderr | 无 libusb 扫描/权限报错刷屏 | 出现 /dev/bus/usb 权限类报错 → 普通 ctx 被触发枚举（autoscan 或 info usbhost），查 fd 设备是否误进 hostdevs；wrap 报 NOT_SUPPORTED/ACCESS → libusb 版本或 fd 形态问题，记错误码回补丁组 |
| 客户机侧（5 秒内） | 设备出现、硬件 ID 与目标一致、WinUSB 绑定无 Code 28/52、`info usb` 可见 | 未知设备 → INF 没覆盖，不算补丁失败（探针口径）；出现又消失 → reset/供电/claim 失败，查 QEMU 日志 claim interfaces 与带电 Hub；完全不出现但 device_add 成功 → ep_update/attach 段问题，查 ddesc 读取是否为空（wrap 后描述符读取未验项） |
| 形态保持 | 目标机保持 adb 形态不跳变 | device_add 后目标机重枚举/掉线 → close/reset 语义或 claim 时序问题，记录跳变前后 VID/PID 与时间戳，回补丁组定 reset 策略 |

## G3 过后顺延（不在本单判定内）

- G4 adb 连通、G5 清理复现按探针 README 跑；**G5 的
  closefd 预期失败**：命名 fd 已被 device_add 消费，
  closefd 同名报 not found 是正确行为。探针须先改口径
  （closeFd 失败只记日志不抛错、fd 泄漏判定改看 QEMU
  fd 数回基线）再跑 G5，否则会误判探针失败。此改动属
  探针组下一轮，本单只标注。
- 第二轮复现时 fdname 可复用同名（上一轮已被消费、
  getfd 重新登记），若报重名说明上一轮 getfd 后没被
  device_add 消费，先 closefd 清理再重跑，不要换名绕过。

## 证据留存（在探针四样之外加）

- QEMU 启动完整命令行与版本、构建自检四关输出。
- QEMU stderr 全程日志（libusb 错误码原文）。
- 基线/getfd 后/device_add 后/device_del 后四时点
  QEMU fd 数。
- 失败时记录：门号、QMP 原始返回、错误码、目标机
  VID/PID 与形态，修完从该门重跑不跳门（探针口径）。
