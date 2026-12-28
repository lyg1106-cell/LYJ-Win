#!/usr/bin/env python3
"""router_core 自测：python3 test_router_core.py，全部通过退出码 0。

PE 样本全部合成构造（不依赖真实 exe），另真接 safety /
compatdb 兄弟模块验证适配口径。
"""
import struct
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "safety"))
sys.path.insert(0, str(HERE.parent / "compatdb"))
from router_core import (Engine, ExeArch, HostCapability, assess,
                         build_compat_query, derive_requirement,
                         parse_pe_bytes, query_compat, recommend,
                         to_safety_profile, to_safety_requirement)
import safety_core as safety
import compatdb_core as compat

checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


# ------------------------------------------------ 合成 PE 构造器
def _align4(n):
    return (n + 3) & ~3


def _version_blob(product="栖境工具", version="1.2.3.4",
                  company="Qijing"):
    def node(key, value=b"", vlen=0, vtype=1, children=b""):
        kb = key.encode("utf-16-le") + b"\0\0"
        body = kb
        body += b"\0" * (_align4(6 + len(kb)) - 6 - len(kb))
        body += value
        body += b"\0" * (_align4(6 + len(body)) - 6 - len(body))
        body += children
        return struct.pack("<HHH", 6 + len(body), vlen, vtype) + body

    def string(key, val):
        return node(key, val.encode("utf-16-le") + b"\0",
                    vlen=len(val) + 1)

    table = node("080404b0", children=b"".join([
        string("ProductName", product),
        string("FileVersion", version),
        string("CompanyName", company)]))
    sfi = node("StringFileInfo", children=table)
    fixed = struct.pack("<I", 0xFEEF04BD) + b"\0" * 48
    return node("VS_VERSION_INFO", value=fixed, vlen=52, vtype=0,
                children=sfi)


def build_pe(machine=0x8664, subsystem=2, imports=(), delay_imports=(),
             funcs=None, clr=False, cert=False, overlay=b"",
             version=True, dll=False, extra_strings=b""):
    """最小 PE：单节 .rdata(RVA 0x1000, raw 0x200, 大小 0x800)。"""
    is64 = machine in (0x8664, 0xAA64)
    funcs = funcs or {}
    sec = bytearray(0x800)
    RVA = 0x1000

    def put_str(off, s):
        b = s.encode() + b"\0"
        sec[off:off + len(b)] = b
        return off + len(b)

    # 字符串区 0x100 起：DLL 名与函数名
    str_off = 0x100
    name_off = {}
    for dll_name in list(imports) + list(delay_imports):
        name_off[dll_name] = str_off
        str_off = put_str(str_off, dll_name)
    func_off = {}
    for dll_name, fnames in funcs.items():
        for fn in fnames:
            func_off[(dll_name, fn)] = str_off
            struct.pack_into("<H", sec, str_off, 0)   # hint
            str_off = put_str(str_off + 2, fn)

    def write_imports(base_off, dlls, delay):
        desc_size = 32 if delay else 20
        thunk_off = base_off + desc_size * (len(dlls) + 1)
        step = 8 if is64 else 4
        fmt = "<Q" if is64 else "<I"
        for i, dll_name in enumerate(dlls):
            entries = [RVA + func_off[(dll_name, fn)]
                       for fn in funcs.get(dll_name, [])]
            ilt = thunk_off
            for j, e in enumerate(entries + [0]):
                struct.pack_into(fmt, sec, ilt + j * step, e)
            thunk_off = ilt + (len(entries) + 1) * step
            d = base_off + i * desc_size
            if delay:
                struct.pack_into("<IIIII", sec, d, 0,
                                 RVA + name_off[dll_name], 0,
                                 RVA + ilt, RVA + ilt)
            else:
                struct.pack_into("<IIIII", sec, d, RVA + ilt, 0, 0,
                                 RVA + name_off[dll_name], RVA + ilt)
        return base_off if dlls else 0

    imp_off = write_imports(0x000, list(imports), delay=False)
    delay_off = write_imports(0x400, list(delay_imports), delay=True)

    # 版本资源目录 0x500 起
    rsrc_off = 0
    if version:
        blob = _version_blob()
        blob_off = 0x580
        sec[blob_off:blob_off + len(blob)] = blob
        # data entry @0x560, lang dir @0x540, name dir @0x520, root @0x500
        struct.pack_into("<II", sec, 0x560, RVA + blob_off, len(blob))
        # 目录项偏移相对资源目录起点（0x500），非节内绝对偏移
        for dir_off, entry_name, target in (
                (0x540, 0x409, 0x60), (0x520, 1, 0x40 | 0x80000000),
                (0x500, 16, 0x20 | 0x80000000)):
            struct.pack_into("<IIHHHH", sec, dir_off, 0, 0, 0, 0, 0, 1)
            struct.pack_into("<II", sec, dir_off + 16, entry_name, target)
        rsrc_off = 0x500

    if extra_strings:
        sec[0x700:0x700 + len(extra_strings)] = extra_strings

    opt_size = 240 if is64 else 224
    hdr = bytearray(0x200)
    hdr[0:2] = b"MZ"
    struct.pack_into("<I", hdr, 0x3C, 0x80)
    hdr[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", hdr, 0x84, machine, 1, 0, 0, 0,
                     opt_size, 0x2000 if dll else 0x0002)
    opt = 0x98
    struct.pack_into("<H", hdr, opt, 0x20B if is64 else 0x10B)
    struct.pack_into("<H", hdr, opt + 68, subsystem)
    struct.pack_into("<I", hdr, opt + (108 if is64 else 92), 16)
    dd_base = opt + (112 if is64 else 96)

    def set_dd(i, rva, size):
        struct.pack_into("<II", hdr, dd_base + i * 8, rva, size)

    if imp_off or imports:
        set_dd(1, RVA + imp_off, 20 * (len(imports) + 1))
    if delay_imports:
        set_dd(13, RVA + delay_off, 32 * (len(delay_imports) + 1))
    if rsrc_off:
        set_dd(2, RVA + rsrc_off, 0x100)
    if clr:
        set_dd(14, RVA + 0x600, 72)
    sec_hdr = opt + opt_size
    hdr[sec_hdr:sec_hdr + 8] = b".rdata\0\0"
    struct.pack_into("<IIII", hdr, sec_hdr + 8, 0x800, RVA, 0x800, 0x200)
    data = bytes(hdr) + bytes(sec) + overlay
    if cert:
        cert_blob = struct.pack("<IHH", 16, 0x200, 0x2) + b"\0" * 8
        cert_at = len(data)
        data += cert_blob
        data = bytearray(data)
        struct.pack_into("<II", data, dd_base + 4 * 8, cert_at, 16)
        data = bytes(data)
    return data


HOST = HostCapability()                       # 免 Root 默认宿主
HOST_ROOT = HostCapability(root_available=True, hw_virt_available=True)

# ------------------------------------------------ PE 解析判定
x64 = parse_pe_bytes(build_pe(imports=["KERNEL32.dll", "USER32.dll",
                                       "MyLib.dll"],
                              delay_imports=["WINHTTP.dll"],
                              funcs={"KERNEL32.dll": ["CreateFileW"]}),
                     "tool.exe", sibling_names=["MyLib.dll"])
check("x64 架构判定", x64.is_pe and x64.arch is ExeArch.X64 and x64.is_64bit)
check("GUI 子系统判定", x64.gui and x64.subsystem_name == "windows_gui")
check("导入 DLL 清单", x64.imports == ("KERNEL32.dll", "USER32.dll",
                                       "MyLib.dll"))
check("延迟导入单独列", x64.delay_imports == ("WINHTTP.dll",))
check("导入函数名采集", "KERNEL32.dll!CreateFileW" in x64.imported_functions)
deps = {d.name: d for d in x64.dll_dependencies}
check("DLL 依赖归类 system/bundled/unknown",
      deps["KERNEL32.dll"].source == "system"
      and deps["MyLib.dll"].source == "bundled"
      and deps["WINHTTP.dll"].delay is True)
check("版本资源三字段",
      x64.product_name == "栖境工具" and x64.file_version == "1.2.3.4"
      and x64.company_name == "Qijing")
check("全量 sha256 64 位", len(x64.sha256) == 64)
check("无证书表=unsigned", x64.signature_status == "unsigned")

x86 = parse_pe_bytes(build_pe(machine=0x14C, subsystem=3), "old.exe")
check("x86 控制台判定", x86.arch is ExeArch.X86 and x86.console
      and not x86.is_64bit)
arm = parse_pe_bytes(build_pe(machine=0xAA64), "arm.exe")
check("ARM64 判定", arm.arch is ExeArch.ARM64)
unk = parse_pe_bytes(build_pe(machine=0x1C0), "arm32.exe")
check("ARM32 无对应档按未知+警告", unk.arch is ExeArch.UNKNOWN
      and unk.arch_label == "arm" and unk.warnings)
signed = parse_pe_bytes(build_pe(cert=True), "s.exe")
check("有证书表只标 present_unverified 不冒充有效",
      signed.signed_present
      and signed.signature_status == "present_unverified")
clr = parse_pe_bytes(build_pe(clr=True, imports=["mscoree.dll"],
                              extra_strings=b"PresentationFramework"),
                     "wpf.exe")
check(".NET/WPF 特征", clr.dotnet_clr and clr.has_flag("dotnet")
      and clr.has_flag("wpf_hint"))
check("非 PE 明示 error 不抛错",
      not parse_pe_bytes(b"hello world", "a.exe").is_pe)
check("截断 PE 明示 error",
      not parse_pe_bytes(b"MZ" + b"\0" * 10, "a.exe").is_pe)
bad = bytearray(build_pe())
bad[0x80:0x84] = b"PX\0\0"
check("PE 签名损坏明示", not parse_pe_bytes(bytes(bad), "a.exe").is_pe)
big_overlay = parse_pe_bytes(build_pe(overlay=b"\0" * (2 * 1024 * 1024)),
                             "setup.exe")
check("大 overlay 标安装包特征", big_overlay.has_flag("installer_overlay")
      and big_overlay.overlay_bytes > 1024 * 1024)
dll_info = parse_pe_bytes(build_pe(dll=True), "x.dll")
check("DLL 标志判定", dll_info.is_dll)

# ------------------------------------------------ 需求推导
drv_x64 = parse_pe_bytes(build_pe(imports=["ntoskrnl.exe", "hal.dll"]),
                         "qcusbser.sys")
req = derive_requirement(drv_x64)
check("x64 .sys 确认驱动+架构定死",
      req.needs_kernel_driver and req.driver_arch is ExeArch.X64
      and drv_x64.has_flag("kernel_imports"))
usb_tool = parse_pe_bytes(
    build_pe(machine=0x14C, imports=["WINUSB.dll", "SETUPAPI.dll",
                                     "CFGMGR32.dll"],
             extra_strings=b"\\\\.\\COM3 Sahara firehose"),
    "flash.exe")
req_usb = derive_requirement(usb_tool)
check("WinUSB/COM/9008 特征→USB 直通需求",
      req_usb.needs_usb_passthrough and not req_usb.needs_kernel_driver)
sus = parse_pe_bytes(build_pe(machine=0x14C,
                              imports=["ADVAPI32.dll"],
                              funcs={"ADVAPI32.dll": ["CreateServiceW"]},
                              extra_strings=b"mydriver.sys"),
                     "tool.exe", sibling_names=["mydriver.sys"])
req_sus = derive_requirement(sus)
check("同目录 .sys+装服务=疑似不冒充确认",
      req_sus.suspected_driver and not req_sus.needs_kernel_driver)
bundled = parse_pe_bytes(build_pe(machine=0x14C), "mydriver.sys")
req_conf = derive_requirement(sus, bundled_driver=bundled)
check("解析同目录 .sys 后疑似升级确认",
      req_conf.needs_kernel_driver
      and req_conf.driver_arch is ExeArch.X86)

# ------------------------------------------------ 引擎推荐（safety 口径）
d = assess(drv_x64, req, HOST_ROOT)
check("x64 驱动绑 QEMU 不绑原生/Wine",
      d.primary_engine is Engine.QEMU_X86 and d.experimental
      and d.badge == "实验")
check("驱动候选 Wine/原生跑不了写明",
      {c.engine: c.grade for c in d.candidates}[Engine.WINE_AUX] == "跑不了"
      and {c.engine: c.grade for c in d.candidates}
      [Engine.NATIVE_ARM64_VM] == "跑不了")
drv_arm = parse_pe_bytes(build_pe(machine=0xAA64,
                                  imports=["ntoskrnl.exe"]), "a.sys")
d_arm = assess(drv_arm, derive_requirement(drv_arm), HOST)
check("ARM64 驱动无 Root 无引擎可承诺明示",
      d_arm.primary_engine is None
      and any("无引擎可跑" in w for w in d_arm.warnings))
d_arm_root = assess(drv_arm, derive_requirement(drv_arm), HOST_ROOT)
check("ARM64 驱动有 Root 绑原生",
      d_arm_root.primary_engine is Engine.NATIVE_ARM64_VM)
d_usb = assess(usb_tool, req_usb, HOST_ROOT)
check("USB 连机首选 QEMU", d_usb.primary_engine is Engine.QEMU_X86
      and any("二次确认" in w for w in d_usb.warnings))
d_x64 = assess(x64, derive_requirement(x64), HOST)
check("x64 普通软件免 Root 回退 QEMU 且标实验",
      d_x64.primary_engine is Engine.QEMU_X86 and d_x64.badge == "实验"
      and any("原生 ARM64 引擎不可用" in w for w in d_x64.warnings))
d_x64_root = assess(x64, derive_requirement(x64), HOST_ROOT)
check("x64 有 Root 首选原生转译",
      d_x64_root.primary_engine is Engine.NATIVE_ARM64_VM)
d_x86 = assess(x86, derive_requirement(x86), HOST)
check("x86 兼容优先 QEMU", d_x86.primary_engine is Engine.QEMU_X86
      and not d_x86.experimental)
d_fast = assess(x86, derive_requirement(x86), HOST, prefer_speed=True)
check("x86 优先快走 Wine", d_fast.primary_engine is Engine.WINE_AUX)
wpf_x86 = parse_pe_bytes(build_pe(machine=0x14C, clr=True,
                                  imports=["mscoree.dll"],
                                  extra_strings=b"PresentationFramework"),
                         "wpf.exe")
d_wpf = assess(wpf_x86, derive_requirement(wpf_x86), HOST,
               prefer_speed=True)
check("WPF 即使优先快也不首选 Wine",
      d_wpf.primary_engine is Engine.QEMU_X86
      and {c.engine: c.grade for c in d_wpf.candidates}
      [Engine.WINE_AUX] == "受限")
d_sus = assess(sus, req_sus, HOST_ROOT)
check("疑似驱动绑真虚拟机兜底+明示核实",
      d_sus.primary_engine is Engine.QEMU_X86
      and any("疑似带内核驱动" in w for w in d_sus.warnings))
d_setup = assess(big_overlay, derive_requirement(big_overlay), HOST)
check("安装包结论标预测+解包重测提醒",
      d_setup.confidence == "predicted"
      and any("测载荷不测外壳" in w for w in d_setup.warnings))
d_bad = assess(parse_pe_bytes(b"nope", "a.exe"),
               derive_requirement(parse_pe_bytes(b"nope", "a.exe")), HOST)
check("非 PE 无推荐不明示能跑", d_bad.primary_engine is None
      and d_bad.confidence == "unknown")
check("未知 exe 提醒口径默认焦点取消",
      d_x86.unknown_exe and d_x86.default_focus == "cancel"
      and d_x86.recommended_choice == "snapshot_first"
      and d_x86.can_still_try)

# ------------------------------------------------ safety 适配对齐
s_req = to_safety_requirement(safety, req)
s_rec = safety.recommend_engine(s_req, safety.HostCapability(
    root_available=True, hw_virt_available=True))
check("safety 适配：x64 驱动分流一致",
      s_rec.primary is safety.Engine.QEMU_X86 and s_rec.experimental)
s_req_sus = to_safety_requirement(safety, req_sus)
check("safety 适配：疑似驱动以 USB 兜底绑 QEMU",
      s_req_sus.needs_usb_passthrough
      and not s_req_sus.needs_kernel_driver)
prof = to_safety_profile(safety, signed, safety.ExeOrigin.NETWORK_DOWNLOAD,
                         first_seen=True, in_compat_list=False)
check("safety 适配：未验签按 UNKNOWN 不计因子",
      prof.signature is safety.SignatureStatus.UNKNOWN
      and "无数字签名" not in prof.risk_factors)
prof2 = to_safety_profile(safety, x64, safety.ExeOrigin.NETWORK_DOWNLOAD,
                          first_seen=True, in_compat_list=False)
check("safety 适配：无签名计因子三中弹提醒",
      safety.ReminderGate().evaluate(prof2).should_prompt)

# ------------------------------------------------ compatdb 对接
db = compat.CompatDB()
now = 1_800_000_000_000
rec = compat.CompatRecord(
    record_id="r1", software_name="栖境工具", software_version="1.2.3.4",
    arch=compat.ExeArch.X64, engine=compat.Engine.QEMU_X86,
    windows_label="Windows 10 x64", device_model="OnePlus 15",
    verdict=compat.Verdict.USABLE, exe_sha256=x64.sha256,
    exe_name="tool.exe", core_actions=("完成核心刷机动作",),
    evidence_refs=("issue#1",), tester_id="tester-a",
    tested_at_ms=now - 1000, submitted_at_ms=now - 1000)
check("compatdb 提交进待审", db.submit(rec, now).accepted)
check("compatdb 审核通过进清单",
      db.review("r1", "reviewer-b", True, now).ok)
q = build_compat_query(compat, x64, derive_requirement(x64))
check("compat 查询构造：哈希+名称版本注入",
      q.exe_sha256 == x64.sha256 and q.software_name == "栖境工具"
      and q.software_version == "1.2.3.4"
      and q.arch is compat.ExeArch.X64)
result = query_compat(db, compat, x64, derive_requirement(x64), HOST, now)
check("compat 查询命中实测清单", result.in_compat_list
      and result.recommended_engine is compat.Engine.QEMU_X86)
d_measured = assess(x64, derive_requirement(x64), HOST,
                    compat_result=result)
check("合并：实测盖预测 primary 用实测引擎",
      d_measured.primary_engine is Engine.QEMU_X86
      and d_measured.confidence == "measured"
      and d_measured.in_compat_list and not d_measured.unknown_exe
      and d_measured.compat_record_ids == ("r1",))

db2 = compat.CompatDB()
rec2 = compat.CompatRecord(
    record_id="r2", software_name="old", software_version="1.0",
    arch=compat.ExeArch.X86, engine=compat.Engine.QEMU_X86,
    windows_label="Windows 10 x86", device_model="OnePlus 15",
    verdict=compat.Verdict.UNSUPPORTED, exe_sha256=x86.sha256,
    limitations="驱动装不上已定位", evidence_refs=("issue#2",),
    tester_id="tester-a", tested_at_ms=now - 1000,
    submitted_at_ms=now - 1000)
db2.submit(rec2, now)
db2.review("r2", "reviewer-b", True, now)
result2 = query_compat(db2, compat, x86, derive_requirement(x86),
                       HOST, now)
d_unsup = assess(x86, derive_requirement(x86), HOST,
                 compat_result=result2)
check("合并：已测不支持明示但不堵死",
      d_unsup.known_unsupported and d_unsup.primary_engine is None
      and d_unsup.can_still_try and d_unsup.unknown_exe
      and d_unsup.default_focus == "cancel")
result3 = query_compat(compat.CompatDB(), compat, x86,
                       derive_requirement(x86), HOST, now)
d_unknown = assess(x86, derive_requirement(x86), HOST,
                   compat_result=result3)
check("合并：空清单维持规则预测+未知提醒口径",
      d_unknown.primary_engine is Engine.QEMU_X86
      and d_unknown.confidence == "predicted"
      and d_unknown.unknown_exe
      and d_unknown.compat_verdict_label == "未测试")
check("枚举值与 safety/compatdb 逐字对齐",
      [e.value for e in Engine]
      == [e.value for e in safety.Engine]
      == [e.value for e in compat.Engine]
      and [a.value for a in ExeArch]
      == [a.value for a in safety.ExeArch]
      == [a.value for a in compat.ExeArch])

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
