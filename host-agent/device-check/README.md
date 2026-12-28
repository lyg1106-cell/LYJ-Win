# device-check — 目标机只读检查

栖境Win 里程碑0 M0-01：目标机体检输入采集。**全程只读**：只看不改，
不写文件、不改设置、不刷机、不装驱动；虚拟化节点只看存在性、不打开；
不采集序列号/IMEI/账号。判定阈值与 onboarding 体检一致
（内存 <4GiB 硬拦截/<6GiB 警告，可用存储 <16GiB 硬拦截/<32GiB 警告，
架构须 arm64；Root/硬件虚拟化只决定原生 ARM64 路，免 Root 走 QEMU，
x64 为实验档）。

## 手机跑法（一条可粘贴命令）

在手机终端（如 Termux / MT 管理器终端）里，先执行 `su`（如需 Root
才能看全；没有 Root 也能跑，只是少看几项），再粘贴下面这一整条：

```sh
echo "== arch =="; getprop ro.product.cpu.abi; uname -m; echo "== model/android =="; getprop ro.product.model; getprop ro.build.version.release; getprop ro.build.version.sdk; echo "== mem =="; grep -E 'MemTotal|MemAvailable' /proc/meminfo; echo "== storage =="; df -h /data /sdcard 2>/dev/null; echo "== root =="; id; which su magisk 2>/dev/null; getprop ro.boot.verifiedbootstate; echo "== virt nodes =="; ls -l /dev/gunyah /dev/kvm /dev/hypervisor 2>&1; ls /sys/class/misc/ 2>/dev/null | grep -iE 'gunyah|kvm'; echo "== cpu =="; grep -m1 'model name' /proc/cpuinfo; grep -c ^processor /proc/cpuinfo; echo "== usb =="; ls /sys/bus/usb/devices/ 2>/dev/null; getprop sys.usb.config; echo done
```

跑完把输出整段发回即可（不含账号/密钥/序列号，如出现序列号请先打码）。
同内容脚本版：`device_check.sh`（先 `su` 如需，再 `sh device_check.sh`）。

## 判定与脱敏报告（电脑/沙盒侧）

```sh
python3 device_check.py --input collected.txt        # 解析采集输出出报告
python3 device_check.py --collect                    # 本机只读采集（设备上有 python 时）
python3 device_check.py --input collected.txt --json
```

报告自动脱敏：敏感字段丢弃计数、标识类键值打码。判定含架构/内存/
存储 PASS-WARN-FAIL-UNKNOWN、Root 与虚拟化节点 INFO、引擎预判。

## 当前状态

脚本与判定逻辑已落仓，沙盒 mock 自测通过（`test_device_check.py`）；
**未真机验证**，等负责人在目标机跑回输出。只读检查不证明能跑
Windows，桌面/QQ微信/工具箱仍须后续实测，未达标不称成品。
清单版说明见 `docs/DEVICE-READONLY-CHECK.md`。
