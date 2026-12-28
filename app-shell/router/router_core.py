#!/usr/bin/env python3
"""栖境Win exe 分流器核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块
一致。职责只有三件：静态解析 PE（架构/子系统/DLL 依赖/
版本信息/特征）、按 safety 分流口径推荐引擎、把解析结果
喂给 compatdb 兼容清单查询并合并结论。不运行目标程序、
不验签名真伪、不联网，未真机验证。

对应口径（2026-12-28 定，与 safety/compatdb 一致）：
- 三引擎：原生 ARM64 虚拟机（Root+硬件虚拟化）、免 Root
  QEMU x86 真 Windows、Wine 辅助（无内核/驱动层）。
  内核驱动架构定死引擎：x86/x64 驱动绑 QEMU、ARM64
  驱动绑原生，Wine 装不了任何 .sys；USB/COM 连机首选
  QEMU fd 直通+宿主代理；未知架构默认真虚拟机。
- x64 全档标「实验」展示、不作卖点。
- 未知 exe 仅提醒不隔离：不在兼容清单内只带提醒口径
  （默认焦点「取消」、先快照为推荐），分流器不拦截、
  不隔离，已测不支持也明示但不堵死用户尝试。
- 测载荷不测安装器外壳：overlay 大的安装包只给预测
  结论并明示解包后对本体重新分流。
- 签名只判「有没有证书表」：有证书不等于签名有效，
  未经平台层验签一律 present_unverified，喂 safety 时
  按 UNKNOWN（不计提醒因子、明示未核实），不冒充有效。
- 驱动需求分确认/疑似：.sys 本体、Native 子系统、内核
  导入是确认；同目录 .sys、字符串里出现 .sys、装服务
  导入只是疑似，疑似不冒充确认，但推荐仍绑真虚拟机
  并明示先核实驱动架构。

枚举值与 safety/compatdb 逐字对齐，移植 Kotlin 时共用
同一套 Arch/Engine 枚举；与两模块的对接走鸭子类型
适配函数（to_safety_* / build_compat_query），不硬 import
兄弟目录，单模块可独立搬运。
"""
from __future__ import annotations

import hashlib
import os
import re
import struct
from dataclasses import dataclass
from enum import Enum

# 未知 exe 提醒口径（与 safety/compatdb 一致）
UNKNOWN_EXE_DEFAULT_FOCUS = "cancel"
UNKNOWN_EXE_RECOMMENDED = "snapshot_first"
UI_PAGES = ("home", "settings")   # 分流结果只在首页卡/设置展示

_MACHINE_ARCH = {
    0x014C: "x86",      # IMAGE_FILE_MACHINE_I386
    0x8664: "x64",      # AMD64
    0xAA64: "arm64",    # ARM64
    0x01C0: "arm",      # ARM (32 位，栖境Win 无对应引擎档)
    0x01C4: "arm",
    0x0200: "ia64",
}
_SUBSYSTEM_NAMES = {
    0: "unknown", 1: "native", 2: "windows_gui", 3: "windows_console",
    5: "os2_console", 7: "posix_console", 9: "windows_ce_gui",
    10: "efi_application", 11: "efi_boot_service_driver",
    12: "efi_runtime_driver", 13: "efi_rom", 14: "xbox",
    16: "windows_boot_application",
}
# 常见 Windows 系统 DLL（归类用；不在表内不等于缺失，
# 可能为应用自带或较新系统组件，标 unknown 不下结论）
_SYSTEM_DLLS = {
    "kernel32.dll", "kernelbase.dll", "ntdll.dll", "user32.dll",
    "gdi32.dll", "gdi32full.dll", "advapi32.dll", "shell32.dll",
    "ole32.dll", "oleaut32.dll", "combase.dll", "rpcrt4.dll",
    "ws2_32.dll", "wininet.dll", "winhttp.dll", "crypt32.dll",
    "bcrypt.dll", "sechost.dll", "ucrtbase.dll", "msvcrt.dll",
    "setupapi.dll", "cfgmgr32.dll", "winusb.dll", "hid.dll",
    "comctl32.dll", "comdlg32.dll", "shlwapi.dll", "version.dll",
    "psapi.dll", "iphlpapi.dll", "dbghelp.dll", "winmm.dll",
    "dwmapi.dll", "uxtheme.dll", "imm32.dll", "mscoree.dll",
    "ntoskrnl.exe", "hal.dll", "wdfldr.sys", "wmilib.sys",
}
_SYSTEM_PREFIXES = ("api-ms-", "ext-ms-", "vcruntime", "msvcp",
                    "msvcr", "concrt")
_KERNEL_IMPORTS = {"ntoskrnl.exe", "hal.dll", "wdfldr.sys",
                   "wmilib.sys", "ksecdd.sys", "cng.sys"}
_MAX_IMPORT_FUNCS = 512       # 导入函数名采集上限（防畸形 PE 膨胀）
_MAX_IMPORT_DLLS = 256


class ExeArch(Enum):
    X86 = "x86"
    X64 = "x64"
    ARM64 = "arm64"
    UNKNOWN = "unknown"      # 解析不出/无对应档：默认真虚拟机


class Engine(Enum):
    NATIVE_ARM64_VM = "native_arm64_vm"
    QEMU_X86 = "qemu_x86"
    WINE_AUX = "wine_aux"


ENGINE_DRIVER_NOTE = {
    Engine.NATIVE_ARM64_VM: "原生引擎仅承诺已实测的 ARM64 驱动",
    Engine.QEMU_X86: "完整驱动归真虚拟机（x86/x64 内核驱动可装）",
    Engine.WINE_AUX: "Wine 无内核与驱动层，不承诺任何驱动",
}


@dataclass(frozen=True)
class DllDependency:
    name: str                # 原样大小写
    source: str              # system / bundled / unknown
    delay: bool = False      # 延迟加载导入


@dataclass(frozen=True)
class PeInfo:
    """一次静态解析结果（不含文件内容本身）。"""
    file_name: str
    size: int
    sha256: str              # 全量哈希（compatdb 精确匹配用）
    is_pe: bool
    error: str = ""          # 非 PE/结构损坏的人话原因
    machine: int = 0
    arch: ExeArch = ExeArch.UNKNOWN
    arch_label: str = "unknown"   # 原始机器类型名（含 arm/ia64）
    is_dll: bool = False
    is_driver_file: bool = False  # 扩展名 .sys
    subsystem: int = 0
    subsystem_name: str = "unknown"
    is_64bit: bool = False
    dotnet_clr: bool = False
    signed_present: bool = False  # 仅证书表存在，未验真伪
    imports: tuple = ()           # 导入 DLL 名（原样，去重保序）
    delay_imports: tuple = ()
    imported_functions: tuple = ()  # "dll!Func"，上限截断
    dll_dependencies: tuple = ()    # DllDependency
    sections: tuple = ()
    overlay_bytes: int = 0
    product_name: str = ""
    file_version: str = ""
    company_name: str = ""
    flags: tuple = ()             # 命中的特征名（见 _detect_flags）
    warnings: tuple = ()          # 非致命结构异常（截断等）

    @property
    def gui(self) -> bool:
        return self.subsystem == 2

    @property
    def console(self) -> bool:
        return self.subsystem == 3

    @property
    def signature_status(self) -> str:
        """unsigned / present_unverified / unknown（非 PE）。"""
        if not self.is_pe:
            return "unknown"
        return "present_unverified" if self.signed_present else "unsigned"

    def has_flag(self, name: str) -> bool:
        return name in self.flags

    @property
    def software_name(self) -> str:
        """compatdb 查询名：版本资源 ProductName 优先，退文件名。"""
        if self.product_name.strip():
            return self.product_name.strip()
        base = self.file_name
        return base[:-4] if base.lower().endswith(
            (".exe", ".dll", ".sys")) else base


@dataclass(frozen=True)
class Requirement:
    """从 PE 特征推导的运行需求（喂 safety/compatdb 前的形态）。"""
    arch: ExeArch = ExeArch.UNKNOWN
    needs_kernel_driver: bool = False     # 已确认
    driver_arch: ExeArch | None = None    # 确认时必填
    suspected_driver: bool = False        # 疑似（未确认不冒充）
    needs_usb_passthrough: bool = False
    evidence: tuple = ()                  # 判定依据（人话）

    def __post_init__(self):
        if self.needs_kernel_driver and self.driver_arch in (
                None, ExeArch.UNKNOWN):
            raise ValueError("确认需要内核驱动时必须给出驱动架构")


@dataclass(frozen=True)
class HostCapability:
    root_available: bool = False
    hw_virt_available: bool = False
    qemu_available: bool = True
    wine_available: bool = True

    @property
    def native_vm_available(self) -> bool:
        return self.root_available and self.hw_virt_available

    def engine_available(self, engine: Engine) -> bool:
        return {Engine.NATIVE_ARM64_VM: self.native_vm_available,
                Engine.QEMU_X86: self.qemu_available,
                Engine.WINE_AUX: self.wine_available}[engine]


@dataclass(frozen=True)
class EngineCandidate:
    engine: Engine
    grade: str               # 首选 / 可跑 / 受限 / 跑不了
    reason: str
    experimental: bool = False


@dataclass(frozen=True)
class RouteDecision:
    """分流结论：推荐引擎 + 候选 + 兼容清单合并结果。

    primary_engine 为 None 只表示当前条件下无引擎可承诺
    （或已测不支持），不表示拦截：unknown/known_unsupported
    均仅提醒不隔离，用户确认后照常尝试（can_still_try）。
    """
    primary_engine: Engine | None
    candidates: tuple
    fallback_chain: tuple
    experimental: bool
    badge: str
    warnings: tuple
    driver_note: str
    confidence: str          # measured / predicted / unknown
    in_compat_list: bool = False
    known_unsupported: bool = False
    unknown_exe: bool = True
    can_still_try: bool = True
    compat_verdict_label: str = ""
    compat_record_ids: tuple = ()
    default_focus: str = UNKNOWN_EXE_DEFAULT_FOCUS
    recommended_choice: str = UNKNOWN_EXE_RECOMMENDED


# ------------------------------------------------------------ PE 解析
def _u16(data, off):
    return struct.unpack_from("<H", data, off)[0] if 0 <= off <= len(data) - 2 else None


def _u32(data, off):
    return struct.unpack_from("<I", data, off)[0] if 0 <= off <= len(data) - 4 else None


def _cstr(data, off, limit=512):
    if off is None or off < 0 or off >= len(data):
        return ""
    end = data.find(b"\0", off, min(len(data), off + limit))
    if end < 0:
        end = min(len(data), off + limit)
    return data[off:end].decode(errors="replace")


def _parse_version_resource(data, rva2off, rsrc_rva, warnings):
    """走资源目录找 RT_VERSION(16)，解析 StringFileInfo 三字段。"""
    out = {"product_name": "", "file_version": "", "company_name": ""}
    base = rva2off(rsrc_rva)
    if base is None:
        return out

    def entries(dir_off):
        if dir_off is None or dir_off + 16 > len(data):
            return []
        named = _u16(data, dir_off + 12) or 0
        ids = _u16(data, dir_off + 14) or 0
        res = []
        for i in range(min(named + ids, 64)):
            e = dir_off + 16 + i * 8
            name = _u32(data, e)
            target = _u32(data, e + 4)
            if name is None or target is None:
                break
            res.append((name & 0x7FFFFFFF, bool(name & 0x80000000),
                        target & 0x7FFFFFFF, bool(target & 0x80000000)))
        return res

    blob = None
    for name, is_named, target, is_dir in entries(base):
        if is_named or name != 16 or not is_dir:
            continue
        for _n2, _nm2, t2, d2 in entries(base + target):
            if not d2:
                continue
            for _n3, _nm3, t3, d3 in entries(base + t2):
                if d3:
                    continue
                de = base + t3
                data_rva, data_size = _u32(data, de), _u32(data, de + 4)
                off = rva2off(data_rva) if data_rva else None
                if off is not None and data_size:
                    blob = data[off:off + data_size]
                    break
            if blob:
                break
        if blob:
            break
    if not blob:
        return out
    try:
        _parse_version_blob(blob, out)
    except (struct.error, IndexError, UnicodeDecodeError):
        warnings.append("版本资源解析失败，名称/版本退回文件名")
    return out


def _align4(n):
    return (n + 3) & ~3


def _parse_version_blob(blob, out):
    """VS_VERSIONINFO → StringFileInfo → StringTable → String。"""
    def node(off, end):
        if off + 6 > end:
            return None
        length, vlen, _vtype = struct.unpack_from("<HHH", blob, off)
        if length < 6 or off + length > end + 3:
            return None
        # UTF-16 终止符须按 2 字节单元扫（find(b"\0\0") 会错位一字节）
        key_end = -1
        for p in range(off + 6, min(off + length, end) - 1, 2):
            if blob[p:p + 2] == b"\0\0":
                key_end = p
                break
        if key_end < 0:
            return None
        key = blob[off + 6:key_end].decode("utf-16-le", errors="replace")
        val_off = _align4(key_end + 2)
        return key, vlen, val_off, off + length

    root = node(0, len(blob))
    if not root or root[0] != "VS_VERSION_INFO":
        return
    # 跳过 VS_FIXEDFILEINFO（value，52 字节）到子节点
    child = _align4(root[2] + root[1])
    while child + 6 <= root[3]:
        n = node(child, root[3])
        if not n:
            break
        if n[0] == "StringFileInfo":
            table = _align4(n[2])   # StringFileInfo 无 value
            while table + 6 <= n[3]:
                t = node(table, n[3])
                if not t:
                    break
                s = _align4(t[2])
                while s + 6 <= t[3]:
                    sn = node(s, t[3])
                    if not sn:
                        break
                    key, vlen, val_off, s_end = sn
                    raw = blob[val_off:val_off + vlen * 2]
                    val = raw.decode("utf-16-le",
                                     errors="replace").rstrip("\0").strip()
                    if key == "ProductName":
                        out["product_name"] = val
                    elif key == "FileVersion":
                        out["file_version"] = val
                    elif key == "CompanyName":
                        out["company_name"] = val
                    s = _align4(s_end)
                table = _align4(t[3])
        child = _align4(n[3])


def _classify_dll(name, sibling_lower):
    low = name.lower()
    if low in sibling_lower:
        return "bundled"
    if low in _SYSTEM_DLLS or low.startswith(_SYSTEM_PREFIXES):
        return "system"
    return "unknown"


def _detect_flags(data, info_bits, imports_lower, funcs_lower,
                  sibling_lower):
    """特征检测：导入表证据优先，字符串命中只作 hint。"""
    low = data.lower()
    flags = set()
    if "winusb.dll" in imports_lower or "winusb.dll" in sibling_lower:
        flags.add("winusb")
    if any("libusb" in i for i in imports_lower) or \
            any("libusb" in s for s in sibling_lower):
        flags.add("libusb")
    if "setupapi.dll" in imports_lower:
        flags.add("setupapi")
    if "cfgmgr32.dll" in imports_lower:
        flags.add("cfgmgr32")
    if imports_lower & _KERNEL_IMPORTS:
        flags.add("kernel_imports")
    if any(f.startswith("advapi32.dll!createservice")
           for f in funcs_lower):
        flags.add("service_install")
    if any(s.endswith(".sys") for s in sibling_lower):
        flags.add("bundled_sys")
    if info_bits["dotnet_clr"] or "mscoree.dll" in imports_lower:
        flags.add("dotnet")
    # 字符串 hint（弱证据，单独命名不与导入证据混同）
    if re.search(rb"\\\\\.\\com\d|serialcomm", low):
        flags.add("com_port_hint")
    if re.search(rb"[a-z0-9_\-]+\.sys\b", low):
        flags.add("driver_sys_hint")
    if b"presentationframework" in low or b"wpfgfx" in low:
        flags.add("wpf_hint")
    if re.search(rb"qt[56][a-z]+\.dll", low):
        flags.add("qt_hint")
    if b"requireadministrator" in low:
        flags.add("admin_manifest_hint")
    if b"adbwinapi" in low or b"fastboot" in low:
        flags.add("adb_fastboot_hint")
    if b"sahara" in low or b"firehose" in low:
        flags.add("edl_hint")
    if b"preloader" in low and b"scatter" in low:
        flags.add("mtk_hint")
    if info_bits["overlay_bytes"] > 1024 * 1024:
        flags.add("installer_overlay")
    return tuple(sorted(flags))


def parse_pe_bytes(data: bytes, file_name: str = "",
                   sibling_names=()) -> PeInfo:
    """静态解析 PE 字节。畸形/截断不抛错，error/warnings 明示。"""
    sha = hashlib.sha256(data).hexdigest()
    base = dict(file_name=file_name, size=len(data), sha256=sha,
                is_driver_file=file_name.lower().endswith(".sys"))
    if len(data) < 0x40 or data[:2] != b"MZ":
        return PeInfo(is_pe=False, error="不是 PE 文件（无 MZ 头）", **base)
    pe_off = _u32(data, 0x3C)
    if pe_off is None or pe_off + 24 > len(data) or \
            data[pe_off:pe_off + 4] != b"PE\0\0":
        return PeInfo(is_pe=False, error="无 PE 签名（文件损坏或非 PE）",
                      **base)
    warnings = []
    machine = _u16(data, pe_off + 4) or 0
    nsec = _u16(data, pe_off + 6) or 0
    characteristics = _u16(data, pe_off + 22) or 0
    opt_size = _u16(data, pe_off + 20) or 0
    opt = pe_off + 24
    magic = _u16(data, opt)
    if magic not in (0x10B, 0x20B):
        return PeInfo(is_pe=False, machine=machine,
                      error=f"可选头魔数异常（{magic:#x}），结构损坏",
                      **base)
    is64 = magic == 0x20B
    arch_label = _MACHINE_ARCH.get(machine, f"machine_{machine:#06x}")
    arch = {"x86": ExeArch.X86, "x64": ExeArch.X64,
            "arm64": ExeArch.ARM64}.get(arch_label, ExeArch.UNKNOWN)
    if arch is ExeArch.UNKNOWN and arch_label != "unknown":
        warnings.append(f"机器类型 {arch_label} 无对应引擎档，按未知架构处理")
    subsystem = _u16(data, opt + 68) or 0
    n_dirs = _u32(data, opt + (108 if is64 else 92)) or 0
    dd_base = opt + (112 if is64 else 96)

    def dd(i):
        if i >= n_dirs or dd_base + i * 8 + 8 > opt + opt_size:
            return (0, 0)
        rva = _u32(data, dd_base + i * 8) or 0
        size = _u32(data, dd_base + i * 8 + 4) or 0
        return (rva, size)

    sections = []
    sec_off = opt + opt_size
    for i in range(min(nsec, 96)):
        o = sec_off + i * 40
        if o + 40 > len(data):
            warnings.append("节表截断，后续节忽略")
            break
        name = data[o:o + 8].rstrip(b"\0").decode(errors="replace")
        vsize, vaddr, rawsize, rawptr = struct.unpack_from(
            "<IIII", data, o + 8)
        sections.append((name, vaddr, vsize, rawptr, rawsize))

    def rva2off(rva):
        for _name, vaddr, vsize, rawptr, rawsize in sections:
            span = max(vsize, rawsize)
            if vaddr <= rva < vaddr + span:
                off = rawptr + (rva - vaddr)
                return off if off < len(data) else None
        # RVA 落在头部区（< 首节）时按文件偏移直读
        if rva < (sections[0][1] if sections else 0) and rva < len(data):
            return rva
        return None

    imports, delay_imports, funcs = [], [], []

    def read_imports(dir_index, delay):
        rva, _size = dd(dir_index)
        if not rva:
            return
        off = rva2off(rva)
        desc_size = 32 if delay else 20
        seen = 0
        while off is not None and off + desc_size <= len(data) \
                and seen < _MAX_IMPORT_DLLS:
            if delay:
                _attrs, name_rva, _mod, iat_rva, int_rva = \
                    struct.unpack_from("<IIIII", data, off)
                oft_rva = int_rva or iat_rva
            else:
                oft_rva, _ts, _fwd, name_rva, iat_rva = \
                    struct.unpack_from("<IIIII", data, off)
                oft_rva = oft_rva or iat_rva
            if name_rva == 0:
                break
            dll = _cstr(data, rva2off(name_rva))
            if dll:
                (delay_imports if delay else imports).append(dll)
                # 导入函数名（hint/name 表），上限截断
                thunk = rva2off(oft_rva) if oft_rva else None
                step = 8 if is64 else 4
                ordinal_bit = 1 << (63 if is64 else 31)
                while thunk is not None and thunk + step <= len(data) \
                        and len(funcs) < _MAX_IMPORT_FUNCS:
                    val = struct.unpack_from(
                        "<Q" if is64 else "<I", data, thunk)[0]
                    if val == 0:
                        break
                    if not val & ordinal_bit:
                        hn = rva2off(val & 0x7FFFFFFF)
                        if hn is not None:
                            fn = _cstr(data, hn + 2)
                            if fn:
                                funcs.append(f"{dll}!{fn}")
                    thunk += step
            off += desc_size
            seen += 1
        if seen >= _MAX_IMPORT_DLLS:
            warnings.append("导入 DLL 数量异常，已截断采集")

    read_imports(1, delay=False)
    read_imports(13, delay=True)

    def dedup(seq):
        seen, out = set(), []
        for x in seq:
            if x.lower() not in seen:
                seen.add(x.lower())
                out.append(x)
        return tuple(out)

    imports, delay_imports = dedup(imports), dedup(delay_imports)
    clr_rva, _ = dd(14)
    cert_off, cert_size = dd(4)   # 证书表是文件偏移，非 RVA
    signed = cert_size > 0 and 0 < cert_off < len(data)
    last_end = max([rawptr + rawsize
                    for _n, _v, _vs, rawptr, rawsize in sections],
                   default=0)
    overlay = max(0, len(data) - last_end - (cert_size if signed else 0))
    rsrc_rva, _ = dd(2)
    ver = _parse_version_resource(data, rva2off, rsrc_rva, warnings) \
        if rsrc_rva else {"product_name": "", "file_version": "",
                          "company_name": ""}
    sibling_lower = {s.lower() for s in sibling_names}
    deps = tuple(
        DllDependency(name=d,
                      source=_classify_dll(d, sibling_lower),
                      delay=d in delay_imports)
        for d in dedup(imports + delay_imports))
    bits = {"dotnet_clr": clr_rva != 0, "overlay_bytes": overlay}
    flags = _detect_flags(
        data, bits,
        {i.lower() for i in imports + delay_imports},
        {f.lower() for f in funcs}, sibling_lower)
    return PeInfo(
        is_pe=True, machine=machine, arch=arch, arch_label=arch_label,
        is_dll=bool(characteristics & 0x2000),
        subsystem=subsystem,
        subsystem_name=_SUBSYSTEM_NAMES.get(subsystem, f"subsystem_{subsystem}"),
        is_64bit=is64, dotnet_clr=clr_rva != 0, signed_present=signed,
        imports=imports, delay_imports=delay_imports,
        imported_functions=tuple(funcs), dll_dependencies=deps,
        sections=tuple(s[0] for s in sections), overlay_bytes=overlay,
        product_name=ver["product_name"], file_version=ver["file_version"],
        company_name=ver["company_name"], flags=flags,
        warnings=tuple(warnings), **base)


def parse_pe_file(path: str) -> PeInfo:
    """读文件解析；同目录文件名作 bundled 判定依据（不读其内容）。"""
    with open(path, "rb") as fh:
        data = fh.read()
    folder = os.path.dirname(os.path.abspath(path))
    try:
        siblings = os.listdir(folder)
    except OSError:
        siblings = []
    return parse_pe_bytes(data, file_name=os.path.basename(path),
                          sibling_names=siblings)


# ------------------------------------------------------------ 需求推导
def derive_requirement(info: PeInfo,
                       bundled_driver: PeInfo | None = None) -> Requirement:
    """PE 特征 → 运行需求。确认/疑似分开，依据逐条留痕。

    bundled_driver：同目录 .sys 已单独解析时传入，可把
    疑似升级为确认并定死驱动架构。
    """
    evidence = []
    confirmed = False
    driver_arch = None
    if info.is_driver_file:
        confirmed, driver_arch = True, info.arch
        evidence.append(".sys 本体即内核驱动")
    if info.subsystem == 1:
        confirmed, driver_arch = True, info.arch
        evidence.append("Native 子系统（驱动/启动程序）")
    if info.has_flag("kernel_imports"):
        confirmed, driver_arch = True, info.arch
        evidence.append("导入内核模块（ntoskrnl/hal 等）")
    if bundled_driver is not None and bundled_driver.is_pe:
        confirmed, driver_arch = True, bundled_driver.arch
        evidence.append(
            f"同目录驱动 {bundled_driver.file_name}"
            f"（{bundled_driver.arch.value}）已解析确认")
    if confirmed and driver_arch is ExeArch.UNKNOWN:
        # 驱动架构定不死：降为疑似，明示先核实，不硬绑错引擎
        confirmed, driver_arch = False, None
        evidence.append("驱动架构未解析出，降为疑似待核实")
    suspected = False
    if not confirmed:
        if info.has_flag("bundled_sys"):
            suspected = True
            evidence.append("同目录有 .sys 文件（未解析其架构）")
        if info.has_flag("driver_sys_hint"):
            suspected = True
            evidence.append("字符串出现 .sys 名（弱证据）")
        if info.has_flag("service_install"):
            suspected = True
            evidence.append("导入 CreateService（可能装驱动服务）")
    usb = False
    for flag, why in (("winusb", "WinUSB 导入/同目录"),
                      ("libusb", "libusb 导入/同目录"),
                      ("com_port_hint", "COM 口字符串"),
                      ("adb_fastboot_hint", "adb/fastboot 特征"),
                      ("edl_hint", "9008 Sahara/Firehose 特征"),
                      ("mtk_hint", "MTK preloader/scatter 特征")):
        if info.has_flag(flag):
            usb = True
            evidence.append(why)
    if info.has_flag("setupapi") and info.has_flag("cfgmgr32"):
        usb = True
        evidence.append("SetupAPI+CfgMgr 设备枚举导入")
    return Requirement(
        arch=info.arch, needs_kernel_driver=confirmed,
        driver_arch=driver_arch if confirmed else None,
        suspected_driver=suspected, needs_usb_passthrough=usb,
        evidence=tuple(evidence))


# ------------------------------------------------------------ 引擎推荐
def _candidates(info: PeInfo, req: Requirement, prefer_speed: bool):
    """候选生成（镜像 safety 分流 + router 特征修正）。"""
    arch, x64_exp = req.arch, req.arch is ExeArch.X64
    out = []
    if req.needs_kernel_driver:
        if req.driver_arch is ExeArch.ARM64:
            out = [EngineCandidate(Engine.NATIVE_ARM64_VM, "首选",
                                   "ARM64 内核驱动只能装进原生 ARM64 Windows"),
                   EngineCandidate(Engine.QEMU_X86, "跑不了",
                                   "QEMU x86 客户机装不了 ARM64 驱动"),
                   EngineCandidate(Engine.WINE_AUX, "跑不了",
                                   "Wine 无内核，装不了任何 .sys 驱动")]
        else:
            out = [EngineCandidate(
                       Engine.QEMU_X86, "首选",
                       f"{req.driver_arch.value} 内核驱动只能装进同架构"
                       "真 Windows，免 Root QEMU 是唯一路径",
                       experimental=req.driver_arch is ExeArch.X64),
                   EngineCandidate(Engine.NATIVE_ARM64_VM, "跑不了",
                                   "原生 ARM64 Windows 装不了 x86/x64 内核驱动"),
                   EngineCandidate(Engine.WINE_AUX, "跑不了",
                                   "Wine 无内核，装不了任何 .sys 驱动")]
        return out
    if req.suspected_driver:
        # 疑似驱动：绑真虚拟机兜底，Wine 本体可跑但驱动部分跑不了
        if arch is ExeArch.ARM64:
            out = [EngineCandidate(Engine.NATIVE_ARM64_VM, "首选",
                                   "疑似带驱动，原生 ARM64 真 Windows 兜底"
                                   "（驱动架构待核实）"),
                   EngineCandidate(Engine.WINE_AUX, "受限",
                                   "Wine 本体可跑，驱动部分装不了"),
                   EngineCandidate(Engine.QEMU_X86, "跑不了",
                                   "QEMU x86 客户机跑不了 ARM64 exe")]
        else:
            out = [EngineCandidate(Engine.QEMU_X86, "首选",
                                   "疑似带驱动，绑 QEMU 真 Windows 兜底"
                                   "（驱动架构待核实）",
                                   experimental=x64_exp),
                   EngineCandidate(Engine.NATIVE_ARM64_VM, "受限",
                                   "原生引擎装不了 x86/x64 驱动"
                                   "（若驱动为 ARM64 再改判）"),
                   EngineCandidate(Engine.WINE_AUX, "受限",
                                   "Wine 本体可跑，驱动部分装不了",
                                   experimental=x64_exp)]
        return out
    if req.needs_usb_passthrough:
        return [EngineCandidate(Engine.QEMU_X86, "首选",
                                "USB/COM 连机走 QEMU fd 直通+宿主代理",
                                experimental=x64_exp),
                EngineCandidate(Engine.NATIVE_ARM64_VM, "受限",
                                "原生引擎 USB 直通未实测，仅已测设备承诺"),
                EngineCandidate(Engine.WINE_AUX, "受限",
                                "Wine 无真设备，连机功能靠宿主桥垫片",
                                experimental=x64_exp)]
    wpf = info.has_flag("wpf_hint") or \
        (info.has_flag("dotnet") and info.gui)
    if arch is ExeArch.ARM64:
        return [EngineCandidate(Engine.NATIVE_ARM64_VM, "首选",
                                "ARM64 原生运行，近原生性能"),
                EngineCandidate(Engine.WINE_AUX, "受限",
                                "ARM64 exe 在 Wine 里支持弱，作辅助兜底"),
                EngineCandidate(Engine.QEMU_X86, "跑不了",
                                "QEMU x86 客户机跑不了 ARM64 exe")]
    if arch is ExeArch.X64:
        wine_grade = "受限" if wpf else "可跑"
        wine_why = ("WPF/.NET GUI，Wine 的 .NET/WPF 支持弱，实验档"
                    if wpf else "Wine+Box64 转译，轻量软件更快，实验档")
        return [EngineCandidate(Engine.NATIVE_ARM64_VM, "首选",
                                "x64 靠 ARM64 Windows 转译（Prism），实验档",
                                experimental=True),
                EngineCandidate(Engine.QEMU_X86, "可跑",
                                "QEMU 模拟 x64 真 Windows，慢，实验档",
                                experimental=True),
                EngineCandidate(Engine.WINE_AUX, wine_grade, wine_why,
                                experimental=True)]
    if arch is ExeArch.X86:
        qemu = EngineCandidate(Engine.QEMU_X86, "首选",
                               "免 Root 真 Windows，兼容最完整"
                               "（模拟性能约原生 5-20%）")
        wine = EngineCandidate(
            Engine.WINE_AUX, "受限" if wpf else "可跑",
            "WPF/.NET GUI，Wine 界面大概率起不来" if wpf
            else "Wine+Box86 转译，轻量软件更快，兼容面窄于真 Windows")
        native = EngineCandidate(Engine.NATIVE_ARM64_VM, "受限",
                                 "ARM64 Windows 对 32 位 x86 支持有限，"
                                 "不作首选")
        if prefer_speed and not wpf:
            return [EngineCandidate(Engine.WINE_AUX, "首选", wine.reason),
                    EngineCandidate(Engine.QEMU_X86, "可跑", qemu.reason),
                    native]
        return [qemu, wine, native]
    return [EngineCandidate(Engine.QEMU_X86, "首选",
                            "架构未解析出，默认真虚拟机兼容优先"),
            EngineCandidate(Engine.NATIVE_ARM64_VM, "受限",
                            "架构不明，原生引擎可能跑不了"),
            EngineCandidate(Engine.WINE_AUX, "受限",
                            "架构不明，Wine 转译面不确定")]


def recommend(info: PeInfo, req: Requirement, host: HostCapability,
              prefer_speed: bool = False) -> RouteDecision:
    """纯规则推荐（未查兼容清单）：结论一律 predicted。"""
    if not info.is_pe:
        return RouteDecision(
            primary_engine=None, candidates=(), fallback_chain=(),
            experimental=False, badge="",
            warnings=(info.error or "不是 PE 文件",
                      "无法分流，明示不假装能跑"),
            driver_note="无可用引擎，不承诺驱动",
            confidence="unknown", unknown_exe=True)
    candidates = tuple(_candidates(info, req, prefer_speed))
    warnings = list(info.warnings)
    chain = []
    for cand in candidates:
        if cand.grade == "跑不了":
            continue
        if not host.engine_available(cand.engine):
            if cand.engine is Engine.NATIVE_ARM64_VM:
                missing = [n for n, ok in
                           (("Root", host.root_available),
                            ("硬件虚拟化", host.hw_virt_available))
                           if not ok]
                warnings.append("原生 ARM64 引擎不可用：缺"
                                + "与".join(missing)
                                + "（免 Root 优先，不强求）")
            else:
                warnings.append(f"{cand.engine.value} 引擎包未就绪，已跳过")
            continue
        chain.append(cand.engine)
    primary = chain[0] if chain else None
    if primary is None:
        warnings.append("当前宿主条件下无引擎可跑此程序，已明示"
                        "不假装能跑；可尝试开启 Root+硬件虚拟化"
                        "或换同架构驱动版本")
    experimental = req.arch is ExeArch.X64 or (
        req.needs_kernel_driver and req.driver_arch is ExeArch.X64)
    if experimental:
        warnings.append("x64 档为实验展示，不作卖点，性能与兼容不承诺")
    if req.suspected_driver:
        warnings.append("疑似带内核驱动未确认：先核实 .sys 架构"
                        "再定版分流，当前按真虚拟机兜底")
    if req.needs_usb_passthrough and not req.needs_kernel_driver:
        warnings.append("连机走宿主代理+fd 直通，刷机写入仍须宿主二次确认")
    if info.has_flag("installer_overlay"):
        warnings.append("疑似安装包（overlay 大）：测载荷不测外壳，"
                        "解包后对本体重新分流，本结论仅预测")
    return RouteDecision(
        primary_engine=primary, candidates=candidates,
        fallback_chain=tuple(chain), experimental=experimental,
        badge="实验" if experimental else "",
        warnings=tuple(warnings),
        driver_note=ENGINE_DRIVER_NOTE[primary] if primary
        else "无可用引擎，不承诺驱动",
        confidence="predicted", unknown_exe=True)


# ------------------------------------------------------------ 跨模块适配
def _enum_by_value(enum_cls, value):
    for member in enum_cls:
        if member.value == value:
            return member
    raise ValueError(f"{enum_cls.__name__} 无值 {value!r}，口径已漂移")


def to_safety_requirement(safety_module, req: Requirement,
                          prefer_speed: bool = False):
    """Requirement → safety.ExeRequirement（鸭子类型注入模块）。

    疑似驱动架构未定死时 safety 构造不收（needs_kernel_driver
    须带架构）：以 needs_usb_passthrough=True 兜底绑 QEMU，
    调用方须同时明示疑似（recommend 的 warnings 已含）。
    """
    arch = _enum_by_value(safety_module.ExeArch, req.arch.value)
    if req.needs_kernel_driver:
        return safety_module.ExeRequirement(
            arch=arch, needs_kernel_driver=True,
            driver_arch=_enum_by_value(safety_module.ExeArch,
                                       req.driver_arch.value),
            needs_usb_passthrough=req.needs_usb_passthrough,
            prefer_speed=prefer_speed)
    return safety_module.ExeRequirement(
        arch=arch, needs_kernel_driver=False,
        needs_usb_passthrough=req.needs_usb_passthrough
        or req.suspected_driver,
        prefer_speed=prefer_speed)


def to_safety_profile(safety_module, info: PeInfo, origin,
                      first_seen: bool, in_compat_list: bool):
    """PeInfo → safety.ExeProfile。证书表存在≠签名有效：
    present_unverified 按 UNKNOWN 注入（不计因子、明示未核实），
    平台层真验签通过后才可改传 VALID（不在本模块冒充）。"""
    status = {"unsigned": safety_module.SignatureStatus.UNSIGNED,
              "present_unverified": safety_module.SignatureStatus.UNKNOWN,
              "unknown": safety_module.SignatureStatus.UNKNOWN
              }[info.signature_status]
    return safety_module.ExeProfile(
        sha256=info.sha256, signature=status, origin=origin,
        first_seen=first_seen, in_compat_list=in_compat_list)


def build_compat_query(compat_module, info: PeInfo, req: Requirement,
                       prefer_speed: bool = False,
                       software_name: str = "",
                       software_version: str = ""):
    """PeInfo+Requirement → compatdb.ExeQuery（哈希精确匹配优先）。"""
    return compat_module.ExeQuery(
        software_name=software_name or info.software_name,
        software_version=software_version or info.file_version,
        exe_sha256=info.sha256 if info.is_pe else "",
        arch=_enum_by_value(compat_module.ExeArch, req.arch.value),
        needs_kernel_driver=req.needs_kernel_driver,
        driver_arch=(_enum_by_value(compat_module.ExeArch,
                                    req.driver_arch.value)
                     if req.needs_kernel_driver else None),
        needs_usb_passthrough=req.needs_usb_passthrough
        or req.suspected_driver,
        prefer_speed=prefer_speed)


def query_compat(db, compat_module, info: PeInfo, req: Requirement,
                 host: HostCapability, now_ms: int,
                 prefer_speed: bool = False, **name_kw):
    """查兼容清单：构造 compatdb HostCapability 后调 db.query。"""
    compat_host = compat_module.HostCapability(
        root_available=host.root_available,
        hw_virt_available=host.hw_virt_available,
        qemu_available=host.qemu_available,
        wine_available=host.wine_available)
    query = build_compat_query(compat_module, info, req,
                               prefer_speed=prefer_speed, **name_kw)
    return db.query(query, compat_host, now_ms)


def assess(info: PeInfo, req: Requirement, host: HostCapability,
           compat_result=None, prefer_speed: bool = False) -> RouteDecision:
    """规则推荐 + 兼容清单合并：实测盖预测，未知仅提醒。

    compat_result 为 compatdb.QueryResult（鸭子类型读字段）。
    清单内实测可用 → primary 用实测引擎、confidence=measured、
    unknown_exe=False（safety 免提醒）；已测不支持 → primary
    置 None 明示，但 can_still_try 不堵死；其余维持规则
    预测并带清单结论标签，unknown_exe=True 走提醒口径。
    """
    base = recommend(info, req, host, prefer_speed=prefer_speed)
    if compat_result is None or not info.is_pe:
        return base
    warnings = list(base.warnings)
    for reason in getattr(compat_result, "reasons", ()):
        if reason not in warnings:
            warnings.append(reason)
    experimental = base.experimental or bool(
        getattr(compat_result, "experimental", False))
    common = dict(
        candidates=base.candidates, experimental=experimental,
        badge="实验" if experimental else "",
        compat_verdict_label=getattr(compat_result, "verdict_label", ""),
        compat_record_ids=tuple(getattr(compat_result, "record_ids", ())),
        default_focus=getattr(compat_result, "default_focus",
                              UNKNOWN_EXE_DEFAULT_FOCUS),
        recommended_choice=getattr(compat_result, "recommended_choice",
                                   UNKNOWN_EXE_RECOMMENDED))
    if getattr(compat_result, "in_compat_list", False) and \
            getattr(compat_result, "recommended_engine", None) is not None:
        primary = _enum_by_value(
            Engine, compat_result.recommended_engine.value)
        chain = (primary,) + tuple(
            e for e in base.fallback_chain if e is not primary)
        return RouteDecision(
            primary_engine=primary, fallback_chain=chain,
            warnings=tuple(warnings),
            driver_note=ENGINE_DRIVER_NOTE[primary],
            confidence="measured", in_compat_list=True,
            known_unsupported=False, unknown_exe=False, **common)
    if getattr(compat_result, "known_unsupported", False):
        warnings.append("已实测不支持：仅提醒不隔离，用户确认后"
                        "仍可尝试，结果回填兼容表")
        return RouteDecision(
            primary_engine=None, fallback_chain=base.fallback_chain,
            warnings=tuple(warnings),
            driver_note=getattr(compat_result, "driver_note", "")
            or base.driver_note,
            confidence="measured", in_compat_list=False,
            known_unsupported=True, unknown_exe=True,
            can_still_try=True, **common)
    return RouteDecision(
        primary_engine=base.primary_engine,
        fallback_chain=base.fallback_chain, warnings=tuple(warnings),
        driver_note=base.driver_note, confidence=base.confidence,
        in_compat_list=False, known_unsupported=False,
        unknown_exe=True, **common)
