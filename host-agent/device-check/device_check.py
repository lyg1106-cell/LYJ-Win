#!/usr/bin/env python3
"""栖境Win 目标机只读检查：采集解析 + 体检判定 + 脱敏报告。

只读红线：只读取属性/文件存在性/容量，不写文件、不改设置、不打开
虚拟化设备节点（只 stat 存在性）、不采集序列号/IMEI/账号等标识。
阈值与 app-shell/onboarding 体检口径一致：
  内存 <4GiB 硬拦截、<6GiB 警告；可用存储 <16GiB 硬拦截、<32GiB 警告；
  架构须 arm64；Root/硬件虚拟化只决定原生 ARM64 路可用性，免 Root 走 QEMU。
未真机验证：沙盒内仅 mock 自测，判定为体检输入，不证明能跑 Windows。
"""
import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field

GIB = 1024 ** 3
RAM_FAIL, RAM_WARN = 4 * GIB, 6 * GIB
STORAGE_FAIL, STORAGE_WARN = 16 * GIB, 32 * GIB
VIRT_NODES = ("/dev/gunyah", "/dev/kvm", "/dev/hypervisor")

# 绝不采集/输出的标识类键（出现即丢弃并计数）
FORBIDDEN_KEYS = ("serial", "imei", "meid", "android_id", "mac", "bluetooth",
                  "account", "token", "password", "key")
_SENSITIVE_RE = re.compile(
    r"(?i)\b(serial|imei|meid|android[_ ]?id|mac|token|password)\b\s*[:=]?\s*\S+")


def desensitize(text):
    """报告输出前最后一道脱敏：标识类键值整段打码。"""
    return _SENSITIVE_RE.sub(lambda m: m.group(1) + "=[已打码]", text or "")


@dataclass
class DeviceFacts:
    abi: str = ""
    machine: str = ""
    model: str = ""
    android_release: str = ""
    sdk: str = ""
    mem_total: int = 0        # bytes, 0=未知
    mem_available: int = 0
    storage_avail: int = 0    # /data 可用 bytes, 0=未知
    is_root: bool = False
    has_su: bool = False
    has_magisk: bool = False
    verified_boot: str = ""
    virt_nodes: dict = field(default_factory=dict)  # path -> bool 存在性
    cpu_cores: int = 0
    cpu_model: str = ""
    usb_config: str = ""
    dropped_sensitive: int = 0


def _kb(line):
    m = re.search(r"(\d+)\s*kB", line)
    return int(m.group(1)) * 1024 if m else 0


def parse_collected(text):
    """解析 device_check.sh / 文档一条命令的输出（== section == 分段）。"""
    f = DeviceFacts()
    section = ""
    for raw in (text or "").splitlines():
        line = raw.strip()
        m = re.match(r"==\s*(.+?)\s*==$", line)
        if m:
            section = m.group(1).lower()
            continue
        if not line or line == "done":
            continue
        low = line.lower()
        if any(k in low.split(":")[0].split("=")[0] for k in FORBIDDEN_KEYS) \
                and (":" in line or "=" in line):
            f.dropped_sensitive += 1
            continue
        if section == "arch":
            if "arm" in low or "aarch" in low or "x86" in low:
                if not f.abi:
                    f.abi = line
                elif not f.machine:
                    f.machine = line
        elif section == "model/android":
            if not f.model:
                f.model = line
            elif not f.android_release:
                f.android_release = line
            elif not f.sdk:
                f.sdk = line
        elif section == "mem":
            if line.startswith("MemTotal"):
                f.mem_total = _kb(line)
            elif line.startswith("MemAvailable"):
                f.mem_available = _kb(line)
        elif section == "storage":
            # df -h 行：Filesystem Size Used Avail Use% Mounted；取 /data 行 Avail
            parts = line.split()
            if len(parts) >= 6 and parts[-1] in ("/data", "/sdcard") \
                    and not f.storage_avail:
                f.storage_avail = _parse_human(parts[3])
        elif section == "root":
            if "uid=0" in line:
                f.is_root = True
            if line.endswith("/su") or line == "su":
                f.has_su = True
            if "magisk" in low:
                f.has_magisk = True
            if low in ("green", "yellow", "orange", "red"):
                f.verified_boot = low
        elif section == "virt nodes":
            for node in VIRT_NODES:
                if node in line:
                    # ls -l 成功行以权限串开头；报错行含 No such
                    f.virt_nodes[node] = "no such" not in low \
                        and "permission denied" not in low
            if low in ("gunyah", "kvm"):
                f.virt_nodes["/dev/" + low] = True
        elif section == "cpu":
            if "model name" in low and ":" in line:
                f.cpu_model = line.split(":", 1)[1].strip()
            elif line.isdigit():
                f.cpu_cores = int(line)
        elif section == "usb":
            f.usb_config = line
    for node in VIRT_NODES:
        f.virt_nodes.setdefault(node, False)
    return f


def _parse_human(s):
    m = re.match(r"([\d.]+)\s*([KMGT]?)$", s.strip(), re.I)
    if not m:
        return 0
    mult = {"": 1, "K": 1024, "M": 1024**2, "G": GIB, "T": 1024**4}
    return int(float(m.group(1)) * mult[m.group(2).upper()])


def collect(runner=None):
    """在设备本机只读采集（runner 可注入以便 mock 自测）。

    runner(cmd_list) -> stdout str。默认 subprocess 只读命令；
    虚拟化节点只用 test -e 判存在，绝不打开设备。
    """
    def default_runner(cmd):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            return r.stdout or ""
        except Exception:
            return ""
    run = runner or default_runner
    out = []
    out.append("== arch ==")
    out.append(run(["getprop", "ro.product.cpu.abi"]).strip())
    out.append(run(["uname", "-m"]).strip())
    out.append("== model/android ==")
    for prop in ("ro.product.model", "ro.build.version.release",
                 "ro.build.version.sdk"):
        out.append(run(["getprop", prop]).strip())
    out.append("== mem ==")
    out.append(run(["grep", "-E", "MemTotal|MemAvailable", "/proc/meminfo"]))
    out.append("== storage ==")
    out.append(run(["df", "-h", "/data"]))
    out.append("== root ==")
    out.append(run(["id"]).strip())
    out.append(run(["which", "su"]).strip())
    out.append(run(["which", "magisk"]).strip())
    out.append(run(["getprop", "ro.boot.verifiedbootstate"]).strip())
    out.append("== virt nodes ==")
    for node in VIRT_NODES:
        exists = run(["test", "-e", node, "&&", "echo", "yes"]).strip() == "yes" \
            if runner else _exists(node)
        out.append(f"{node} {'exists' if exists else 'No such file'}")
    out.append("== cpu ==")
    out.append(run(["grep", "-m1", "model name", "/proc/cpuinfo"]).strip())
    out.append(run(["grep", "-c", "^processor", "/proc/cpuinfo"]).strip())
    out.append("== usb ==")
    out.append(run(["getprop", "sys.usb.config"]).strip())
    out.append("done")
    return "\n".join(x for x in out if x != "")


def _exists(path):
    import os
    return os.path.exists(path)  # 只 stat，不打开


@dataclass
class Finding:
    item: str
    level: str  # PASS / WARN / FAIL / UNKNOWN / INFO
    detail: str


def evaluate(f):
    findings = []
    arch = (f.abi + " " + f.machine).lower()
    if "arm64" in arch or "aarch64" in arch:
        findings.append(Finding("架构", "PASS", f"{f.abi or f.machine}，两条引擎路都可评估"))
    elif arch.strip():
        findings.append(Finding("架构", "FAIL", f"{f.abi or f.machine} 非 arm64，引擎卡置灰"))
    else:
        findings.append(Finding("架构", "UNKNOWN", "未采到架构，未核实"))

    if not f.mem_total:
        findings.append(Finding("内存", "UNKNOWN", "未采到 MemTotal，未核实"))
    elif f.mem_total < RAM_FAIL:
        findings.append(Finding("内存", "FAIL",
                                f"{f.mem_total/GIB:.1f}GiB <4GiB，真 Windows 跑不起来"))
    elif f.mem_total < RAM_WARN:
        findings.append(Finding("内存", "WARN",
                                f"{f.mem_total/GIB:.1f}GiB，够跑但选轻量版本/关后台"))
    else:
        findings.append(Finding("内存", "PASS", f"{f.mem_total/GIB:.1f}GiB"))

    if not f.storage_avail:
        findings.append(Finding("存储", "UNKNOWN", "未采到 /data 可用空间，未核实"))
    elif f.storage_avail < STORAGE_FAIL:
        findings.append(Finding("存储", "FAIL",
                                f"可用 {f.storage_avail/GIB:.1f}GiB <16GiB 系统盘下限"))
    elif f.storage_avail < STORAGE_WARN:
        findings.append(Finding("存储", "WARN",
                                f"可用 {f.storage_avail/GIB:.1f}GiB，ISO+系统盘+快照偏紧"))
    else:
        findings.append(Finding("存储", "PASS", f"可用 {f.storage_avail/GIB:.1f}GiB"))

    root = f.is_root or f.has_su or f.has_magisk
    findings.append(Finding(
        "Root", "INFO",
        "已 Root（原生 ARM64 路可评估）" if root
        else "未见 Root：免 Root 优先，走 QEMU x86 路（x64 为实验档）"))

    present = [n for n, ok in f.virt_nodes.items() if ok]
    findings.append(Finding(
        "虚拟化节点", "INFO",
        ("存在 " + "、".join(present) + "（仅存在性，未打开验证）") if present
        else "未见 gunyah/kvm/hypervisor 节点，硬件虚拟化路大概率不可用"))

    native_ok = ("arm64" in arch or "aarch64" in arch) and root and bool(present)
    findings.append(Finding(
        "引擎预判", "INFO",
        "原生 ARM64 虚拟机可评估 + QEMU 备选" if native_ok
        else "免 Root QEMU x86 主线（驱动可装；x64 实验档单独标注）"))
    return findings


def render_report(f, findings):
    lines = ["# 栖境Win 目标机只读检查报告（脱敏）", "",
             f"- 机型/Android: {f.model or '未知'} / "
             f"{f.android_release or '?'} (SDK {f.sdk or '?'})",
             f"- CPU: {f.cpu_model or '未知'} × {f.cpu_cores or '?'} 核",
             f"- USB 配置: {f.usb_config or '未知'}",
             f"- verifiedboot: {f.verified_boot or '未知'}",
             f"- 已丢弃敏感字段: {f.dropped_sensitive} 项", "",
             "| 项 | 判定 | 说明 |", "|---|---|---|"]
    for x in findings:
        lines.append(f"| {x.item} | {x.level} | {x.detail} |")
    lines += ["", "> 只读体检输入，未真机验证能跑 Windows；"
              "桌面/QQ微信/工具箱须后续实测，未达标不称成品。"]
    return desensitize("\n".join(lines))


def main(argv=None):
    ap = argparse.ArgumentParser(description="栖境Win 目标机只读检查（脱敏报告）")
    ap.add_argument("--input", help="解析已采集文本文件（device_check.sh 输出）")
    ap.add_argument("--collect", action="store_true", help="本机只读采集后判定")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)
    if args.input:
        with open(args.input, encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
    elif args.collect:
        text = collect()
    else:
        text = sys.stdin.read()
    facts = parse_collected(text)
    findings = evaluate(facts)
    if args.json:
        print(desensitize(json.dumps(
            {"facts": {k: v for k, v in facts.__dict__.items()},
             "findings": [x.__dict__ for x in findings]},
            ensure_ascii=False, indent=2)))
    else:
        print(render_report(facts, findings))
    return 1 if any(x.level == "FAIL" for x in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
