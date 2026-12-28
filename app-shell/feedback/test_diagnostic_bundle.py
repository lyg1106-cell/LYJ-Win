#!/usr/bin/env python3
"""diagnostic_bundle 自测：python3 test_diagnostic_bundle.py，全部通过退出码 0。"""
import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from diagnostic_bundle import (ENGINES, FeedbackReport, OfflineQueue,
                               build_bundle, issue_body, issue_url, log_tail,
                               normalize_engine, redact)

SECRETS = ["hunter2", "abc123token", "test@example.com", "13800138000",
           "860123456789012", "zhangsan", "AA:BB:CC:DD:EE:FF", "192.168.1.5",
           "SN12345678"]
LOG = "\n".join(
    [f"boot line {i}" for i in range(300)]
    + ["login password=hunter2 token: abc123token",
       "mail test@example.com phone 13800138000 imei 860123456789012",
       "path /home/zhangsan/app.log mac AA:BB:CC:DD:EE:FF ip 192.168.1.5 serial=SN12345678",
       "ERROR CMP-001 installer integrity check failed"])


def make_report(**kw):
    base = dict(description="装微信报 NSIS Error", error_code="CMP-001",
                app_version="0.1.1 (2)", device_model="PLK110",
                android_version="17 (API 37)", engine="wine_aux",
                steps="打开安装包", expected="装上", actual="报错",
                usb_devices=["05C6:9008 edl"])
    base.update(kw)
    return FeedbackReport(**base)


def main() -> int:
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"{'PASS' if cond else 'FAIL'}  {name}")

    # 脱敏：所有假秘密都不许出现在脱敏结果里
    red = redact(LOG)
    check("脱敏遮掉全部假秘密", all(s not in red for s in SECRETS))
    check("脱敏保留错误码行", "CMP-001" in red)

    # 日志尾部截断
    tail = log_tail(LOG)
    check("日志尾部 <=200 行", len(tail.splitlines()) <= 200)
    check("日志尾部含最后一行", tail.splitlines()[-1].startswith("ERROR CMP-001"))

    # 校验：未登记错误码 / 未知引擎 / 带序列号的 usb_devices 必须拒绝
    for name, kw in [("拒绝未登记错误码", dict(error_code="XXX-999")),
                     ("拒绝未知引擎", dict(engine="vmware")),
                     ("拒绝非 VID:PID 的 USB 条目", dict(usb_devices=["serial123"])),
                     ("拒绝空描述", dict(description="  "))]:
        try:
            make_report(**kw).validate()
            check(name, False)
        except ValueError:
            check(name, True)

    # 引擎口径：三引擎+none，qemu_x86 在档，旧名归一不新产出
    check("ENGINES 三引擎口径含 qemu_x86",
          ENGINES == {"native_arm64_vm", "qemu_x86", "wine_aux", "none"})
    check("旧引擎名归一",
          normalize_engine("compat") == "wine_aux"
          and normalize_engine("qemu-x64") == "qemu_x86"
          and normalize_engine("qemu-x86") == "qemu_x86"
          and normalize_engine("droidvm-arm64") == "native_arm64_vm"
          and normalize_engine("vmware") == "vmware")
    legacy = make_report(engine="qemu-x64")
    legacy.validate()
    check("validate 归一旧名后入档", legacy.engine == "qemu_x86")
    qemu = make_report(engine="qemu_x86")
    qemu.validate()
    check("qemu_x86 档可校验", qemu.engine == "qemu_x86")

    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        report = make_report()
        zip_path = build_bundle(report, LOG, out)
        check("诊断包 zip 生成", zip_path.exists() and zip_path.stat().st_size > 0)
        with zipfile.ZipFile(zip_path) as zf:
            names = set(zf.namelist())
            check("zip 含四件套", names == {"manifest.json", "report.md",
                                            "env.json", "logs/redacted.log"})
            blob = "\n".join(zf.read(n).decode() for n in names)
            check("zip 内无假秘密", all(s not in blob for s in SECRETS))
            manifest = json.loads(zf.read("manifest.json"))
            check("manifest 字段对齐", manifest["error_code"] == "CMP-001"
                  and manifest["bundle_id"] == report.bundle_id
                  and set(manifest["files"]) == {"report.md", "env.json",
                                                  "logs/redacted.log"})
            body = zf.read("report.md").decode()
        check("Issue 正文含关键字段", all(k in body for k in
              ("CMP-001", "PLK110", "wine_aux", report.bundle_id, "已脱敏")))
        url = issue_url(report, body)
        check("Issue 链接带标签", "feedback" in url and "area%3Acompat" in url
              and "triage" in url)

        # 离线队列：入队 -> 列举 -> 失败重试计数 -> 标记已发删 zip
        queue = OfflineQueue(out / "queue")
        queue.enqueue(zip_path, report)
        items = queue.list()
        check("队列入队可列举", len(items) == 1 and items[0]["status"] == "pending")
        queue.mark(report.bundle_id, "failed")
        check("失败重试计数+1", queue.list()[0]["retries"] == 1)
        queue.mark(report.bundle_id, "sent")
        check("标记已发后 zip 删除", queue.list()[0]["status"] == "sent"
              and not list((out / "queue").glob("*.zip")))

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
