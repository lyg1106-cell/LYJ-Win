# 目标机只读检查清单

> 状态：**待项目负责人在真机上跑**（沙盒无法真机执行，未实测）。
> 全程只读：只看不改，不写文件、不改设置、不刷机、不装驱动。

## 怎么跑（一条可粘贴命令）

在手机终端（如 Termux / MT 管理器终端）里，先执行 `su`（如需 Root 才能看全），
再粘贴下面这一整条：

```sh
echo "== arch =="; getprop ro.product.cpu.abi; uname -m; echo "== model/android =="; getprop ro.product.model; getprop ro.build.version.release; getprop ro.build.version.sdk; echo "== mem =="; grep -E 'MemTotal|MemAvailable' /proc/meminfo; echo "== storage =="; df -h /data /sdcard 2>/dev/null; echo "== root =="; id; which su magisk 2>/dev/null; getprop ro.boot.verifiedbootstate; echo "== virt nodes =="; ls -l /dev/gunyah /dev/kvm /dev/hypervisor 2>&1; ls /sys/class/misc/ 2>/dev/null | grep -iE 'gunyah|kvm'; echo "== cpu =="; grep -m1 'model name' /proc/cpuinfo; grep -c ^processor /proc/cpuinfo; echo "== usb =="; ls /sys/bus/usb/devices/ 2>/dev/null; getprop sys.usb.config; echo done
```

跑完把输出整段发回即可（输出不含账号/密钥/序列号，如出现序列号请先打码）。

## 每项看什么

| 项 | 命令来源 | 判定用途 |
|---|---|---|
| 架构 | `ro.product.cpu.abi` / `uname -m` | 须 arm64-v8a / aarch64，否则引擎卡置灰 |
| 机型/Android | `ro.product.model` 等 | 兼容矩阵登记 |
| 内存 | `/proc/meminfo` | <4GB 硬拦截，<6GB 警告（与 onboarding 体检口径一致） |
| 存储 | `df -h /data` | 可用 <16GB 硬拦截，<32GB 警告 |
| Root | `id` / `which su magisk` | 决定原生 ARM64 虚拟机路是否可用；免 Root 优先，无 Root 走 QEMU 路 |
| 虚拟化节点 | `/dev/gunyah`、`/dev/kvm` 存在性 | Gunyah/KVM 在不在，决定硬件虚拟化可行性（只看存在，不打开使用） |
| CPU | `/proc/cpuinfo` | 核数与型号，性能档位参考 |
| USB | `/sys/bus/usb/devices/`、`sys.usb.config` | USB 主机/OTG 枚举现状，刷机直通预判 |

## 注意

- 只读检查不证明能跑 Windows，只是体检输入；真机桌面/QQ微信/工具箱
  仍须后续实测，未达标不称成品。
- 刷机样本实测用备用机（见 `docs/DECISIONS.md`），主力机只做只读检查。
