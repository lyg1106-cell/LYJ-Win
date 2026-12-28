#!/usr/bin/env python3
"""exe 分流器 CLI：静态解析 PE，推荐引擎（未真机验证）。

核心逻辑在 router_core.py（PE 解析/需求推导/引擎推荐/
compatdb 对接）；本文件只做命令行入口与兼容包装。
引擎口径与 safety/compatdb 一致：native_arm64_vm /
qemu_x86 / wine_aux，x64 标实验，未知 exe 仅提醒不隔离。
用法: exe_router.py <exe> [exe...] [--json] [--root]
      [--hw-virt] [--prefer-speed]
"""
import json
import os
import sys
from dataclasses import asdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from router_core import (HostCapability, assess, derive_requirement,
                         parse_pe_file)


def parse_pe(path):
    """兼容旧接口：返回 dict（字段为新口径，含全量 sha256）。"""
    info = parse_pe_file(path)
    req = derive_requirement(info)
    d = asdict(info)
    d["arch"] = info.arch.value
    d["gui"], d["console"] = info.gui, info.console
    d["signed"] = info.signed_present
    d["flags"] = {f: True for f in info.flags}
    d["requirement"] = {
        "needs_kernel_driver": req.needs_kernel_driver,
        "driver_arch": req.driver_arch.value if req.driver_arch else None,
        "suspected_driver": req.suspected_driver,
        "needs_usb_passthrough": req.needs_usb_passthrough,
        "evidence": list(req.evidence),
    }
    return d


def route(target, host=None, prefer_speed=False):
    """兼容旧接口：[(引擎, 评级, 理由)]，引擎为新口径枚举值。

    target 可为文件路径或 PeInfo；旧版 route(parse_pe(path))
    的 dict 入参已退役（dict 无原始字节无法重判）。
    """
    info = parse_pe_file(target) if isinstance(target, str) else target
    req = derive_requirement(info)
    decision = assess(info, req, host or HostCapability(),
                      prefer_speed=prefer_speed)
    return [(c.engine.value, c.grade, c.reason)
            for c in decision.candidates]


def main(argv):
    as_json = "--json" in argv
    host = HostCapability(root_available="--root" in argv,
                          hw_virt_available="--hw-virt" in argv)
    prefer_speed = "--prefer-speed" in argv
    paths = [a for a in argv if not a.startswith("--")]
    results = []
    for p in paths:
        info = parse_pe_file(p)
        req = derive_requirement(info)
        decision = assess(info, req, host, prefer_speed=prefer_speed)
        results.append((info, req, decision))
    if as_json:
        out = []
        for info, req, decision in results:
            d = parse_pe_dict(info, req)
            d["decision"] = {
                "primary_engine": decision.primary_engine.value
                if decision.primary_engine else None,
                "candidates": [
                    {"engine": c.engine.value, "grade": c.grade,
                     "reason": c.reason, "experimental": c.experimental}
                    for c in decision.candidates],
                "fallback_chain": [e.value
                                   for e in decision.fallback_chain],
                "experimental": decision.experimental,
                "badge": decision.badge,
                "warnings": list(decision.warnings),
                "driver_note": decision.driver_note,
                "confidence": decision.confidence,
                "unknown_exe": decision.unknown_exe,
                "default_focus": decision.default_focus,
                "recommended_choice": decision.recommended_choice,
            }
            out.append(d)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    for info, req, decision in results:
        print(f"\n== {info.file_name}  {info.arch.value} "
              f"{info.subsystem_name} {info.size // 1024}KB "
              f"overlay={info.overlay_bytes // 1024}KB "
              f"signature={info.signature_status}"
              + (f"  {info.product_name} {info.file_version}"
                 if info.product_name else ""))
        if not info.is_pe:
            print("   ", info.error)
            continue
        print("   imports:", ", ".join(info.imports[:12]))
        print("   flags:", ", ".join(info.flags))
        if req.evidence:
            print("   需求依据:", "；".join(req.evidence))
        for cand in decision.candidates:
            mark = "实验 " if cand.experimental else ""
            print(f"   [{cand.grade}] {mark}{cand.engine.value}: "
                  f"{cand.reason}")
        for w in decision.warnings:
            print("   !", w)


def parse_pe_dict(info, req):
    d = asdict(info)
    d["arch"] = info.arch.value
    d["gui"], d["console"] = info.gui, info.console
    d["signed"] = info.signed_present
    d["signature_status"] = info.signature_status
    d["flags"] = list(info.flags)
    d["requirement"] = {
        "needs_kernel_driver": req.needs_kernel_driver,
        "driver_arch": req.driver_arch.value if req.driver_arch else None,
        "suspected_driver": req.suspected_driver,
        "needs_usb_passthrough": req.needs_usb_passthrough,
        "evidence": list(req.evidence),
    }
    return d


if __name__ == "__main__":
    main(sys.argv[1:])
