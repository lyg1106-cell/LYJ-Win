#!/bin/sh
# 栖境Win 目标机只读检查采集（手机端）
# 只读红线：只看不改——不写文件、不改设置、不刷机、不装驱动；
# 虚拟化节点只 ls 存在性，不打开设备；不采集序列号/IMEI/账号。
# 跑法：手机终端先 su（如需 Root 才能看全），再 sh device_check.sh
# 或直接粘贴 README 里的一条命令。输出整段发回即可。
echo "== arch =="; getprop ro.product.cpu.abi; uname -m
echo "== model/android =="; getprop ro.product.model; getprop ro.build.version.release; getprop ro.build.version.sdk
echo "== mem =="; grep -E 'MemTotal|MemAvailable' /proc/meminfo
echo "== storage =="; df -h /data /sdcard 2>/dev/null
echo "== root =="; id; which su magisk 2>/dev/null; getprop ro.boot.verifiedbootstate
echo "== virt nodes =="; ls -l /dev/gunyah /dev/kvm /dev/hypervisor 2>&1; ls /sys/class/misc/ 2>/dev/null | grep -iE 'gunyah|kvm'
echo "== cpu =="; grep -m1 'model name' /proc/cpuinfo; grep -c ^processor /proc/cpuinfo
echo "== usb =="; ls /sys/bus/usb/devices/ 2>/dev/null; getprop sys.usb.config
echo done
