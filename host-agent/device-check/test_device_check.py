#!/usr/bin/env python3
"""device_check 自测（沙盒 mock，未真机）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from device_check import (collect, desensitize, evaluate, parse_collected,
                          render_report)

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name)


GOOD = """== arch ==
arm64-v8a
aarch64
== model/android ==
PLK110
17
37
== mem ==
MemTotal:       16384000 kB
MemAvailable:    8192000 kB
== storage ==
Filesystem Size Used Avail Use% Mounted on
/dev/block/dm-1 256G 100G 150G 40% /data
== root ==
uid=0(root) gid=0(root)
/system/bin/su
/data/adb/magisk
green
== virt nodes ==
crw------- 1 root root 10, 1 /dev/gunyah
ls: /dev/kvm: No such file or directory
ls: /dev/hypervisor: No such file or directory
== cpu ==
model name : ARMv8 Processor
8
== usb ==
mtp,adb
done
"""

f = parse_collected(GOOD)
check("abi", f.abi == "arm64-v8a" and f.machine == "aarch64")
check("model", f.model == "PLK110" and f.sdk == "37")
check("mem", f.mem_total == 16384000 * 1024)
check("storage", f.storage_avail == 150 * 1024**3)
check("root", f.is_root and f.has_su and f.has_magisk)
check("virt gunyah", f.virt_nodes["/dev/gunyah"] is True)
check("virt kvm absent", f.virt_nodes["/dev/kvm"] is False)
check("cpu", f.cpu_cores == 8)
findings = evaluate(f)
check("good no FAIL", not any(x.level == "FAIL" for x in findings))
check("native route", any("原生 ARM64" in x.detail for x in findings))
report = render_report(f, findings)
check("report has verdict", "引擎预判" in report and "未真机" in report)

# 低配/非 arm64/无 Root：FAIL + QEMU 路
BAD = GOOD.replace("arm64-v8a", "armeabi-v7a").replace("aarch64", "armv7l") \
    .replace("16384000", "2097152").replace("150G", "8G") \
    .replace("uid=0(root) gid=0(root)", "uid=2000(shell)") \
    .replace("/system/bin/su", "").replace("/data/adb/magisk", "") \
    .replace("crw------- 1 root root 10, 1 /dev/gunyah",
             "ls: /dev/gunyah: No such file or directory")
bf = parse_collected(BAD)
b = evaluate(bf)
check("bad arch FAIL", any(x.item == "架构" and x.level == "FAIL" for x in b))
check("bad mem FAIL", any(x.item == "内存" and x.level == "FAIL" for x in b))
check("bad storage FAIL", any(x.item == "存储" and x.level == "FAIL" for x in b))
check("bad qemu route", any("QEMU x86 主线" in x.detail for x in b))

# 警告档：5GiB 内存 / 20GiB 可用
WARN = GOOD.replace("16384000", "5242880").replace("150G", "20G")
w = evaluate(parse_collected(WARN))
check("warn mem", any(x.item == "内存" and x.level == "WARN" for x in w))
check("warn storage", any(x.item == "存储" and x.level == "WARN" for x in w))

# 空输入：UNKNOWN 不猜
e = evaluate(parse_collected(""))
check("empty unknown", sum(x.level == "UNKNOWN" for x in e) == 3)

# 脱敏：敏感字段丢弃 + 报告打码
SENS = GOOD + "\nserial: ABC123XYZ\nimei=860000000000000\n"
sf = parse_collected(SENS)
check("sensitive dropped counted", sf.dropped_sensitive >= 1)
check("desensitize", "ABC123" not in desensitize("serial: ABC123XYZ"))
check("report no serial", "ABC123XYZ" not in render_report(sf, evaluate(sf)))

# collect mock：只读命令集，不含写操作/不打开设备
calls = []


def mock_runner(cmd):
    calls.append(cmd)
    table = {
        ("getprop", "ro.product.cpu.abi"): "arm64-v8a",
        ("uname", "-m"): "aarch64",
        ("getprop", "ro.product.model"): "MockPhone",
        ("getprop", "ro.build.version.release"): "16",
        ("getprop", "ro.build.version.sdk"): "36",
        ("grep", "-E", "MemTotal|MemAvailable", "/proc/meminfo"):
            "MemTotal: 8388608 kB\nMemAvailable: 4194304 kB",
        ("df", "-h", "/data"):
            "Filesystem Size Used Avail Use% Mounted on\n/dev/x 128G 64G 60G 50% /data",
        ("id",): "uid=2000(shell)",
        ("which", "su"): "",
        ("which", "magisk"): "",
        ("getprop", "ro.boot.verifiedbootstate"): "green",
        ("grep", "-m1", "model name", "/proc/cpuinfo"): "model name : MockCPU",
        ("grep", "-c", "^processor", "/proc/cpuinfo"): "8",
        ("getprop", "sys.usb.config"): "mtp",
    }
    if cmd[:2] == ["test", "-e"]:
        return "yes" if cmd[2] == "/dev/gunyah" else ""
    return table.get(tuple(cmd), "")


text = collect(runner=mock_runner)
mf = parse_collected(text)
check("mock collect parse", mf.abi == "arm64-v8a" and mf.model == "MockPhone")
check("mock virt", mf.virt_nodes["/dev/gunyah"] is True)
check("mock no-root qemu",
      any("QEMU" in x.detail for x in evaluate(mf)))
flat = " ".join(" ".join(c) for c in calls)
check("collect readonly cmds",
      not any(w in flat for w in ("rm ", "mv ", "setprop", "mount", "dd ",
                                  "flash", "install", ">")))
check("collect no serial prop", "serial" not in flat and "imei" not in flat)

# sh 脚本只读口径
sh = (Path(__file__).parent / "device_check.sh").read_text(encoding="utf-8")
check("sh no write cmds",
      not any(w in sh for w in ("setprop", "mount ", "rm ", "dd ", "flash")))
check("sh sections match parser",
      all(s in sh for s in ("== arch ==", "== mem ==", "== virt nodes ==")))

print(f"device_check 自测 {passed}/{passed + failed} 通过（mock，未真机）")
sys.exit(1 if failed else 0)
