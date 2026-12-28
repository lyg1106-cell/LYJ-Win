#!/usr/bin/env python3
"""栖境Win 官方镜像校验核心逻辑原型（纯逻辑，未真机验证）。

补齐 image_core 的平台注入缺口中可纯逻辑实现的部分：
ISO9660/Joliet/UDF 卷描述符探测、卷标、El Torito 可启动
探测、SHA-256 流式计算，并与 image_core 的官方来源判定 /
下载校验 / 导入校验对接成一份校验报告。

口径（2026-12-28 定，与 image_core 一致）：
- 镜像从微软官方拉取、不打包进 APK；官方直链约 24 小时
  过期。来源判定复用 image_core.classify_source，不另立
  一套：https + 微软官方域名 + .iso 才算官方直链，第三方/
  自备只提醒风险自担、不拦截，格式/哈希不对才拦截。
- 卷标推断（架构/语言/版本）只是启发式提示，未实测，
  永不作为拦截依据；与目录条目冲突只提醒人工核对。
- 哈希未算完（取消/读错）绝不报校验通过。
- x64 档标「实验」展示不作卖点（报告里明示）。

纯标准库；文件读取只读描述符扇区 + 流式哈希，不写文件、
不下载、不碰真实镜像之外的东西。移植 Kotlin 时按类/枚举
1:1 翻译（见 README 对照表）；真机上文件 IO 走平台层
（SAF/ContentResolver），核心只吃字节与流。
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field

from image_core import (Arch, CatalogEntry, ImageRecord, ImageSource,
                        VerifyResult, WindowsVersion, classify_source,
                        source_notice, verify_download, verify_import)

SECTOR_BYTES = 2048
FIRST_DESCRIPTOR_SECTOR = 16      # ISO9660 卷描述符从扇区 16 起
MAX_DESCRIPTOR_SECTORS = 64       # 扫描上限，防畸形文件无限读
MAX_BOOT_ENTRIES = 64             # El Torito 目录条目扫描上限
HASH_CHUNK_BYTES = 1024 * 1024    # 流式哈希块大小（1MiB）

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_UDF_IDS = (b"BEA01", b"NSR02", b"NSR03", b"TEA01")
_JOLIET_ESCAPES = (b"%/@", b"%/C", b"%/E")   # UCS-2 level 1/2/3


# ------------------------------------------------------------ 卷描述符探测
@dataclass(frozen=True)
class IsoProbe:
    """ISO 探测结果。is_iso9660=False 时其余字段多为空，
    errors 明示原因；探测本身永不抛错（畸形输入也一样）。"""
    is_iso9660: bool
    volume_label: str = ""        # PVD 卷标（大写 ASCII）
    joliet_label: str = ""        # Joliet 卷标（UCS-2 解码）
    system_id: str = ""
    application_id: str = ""
    logical_block_size: int = 0
    volume_space_sectors: int = 0
    declared_bytes: int = 0       # 卷声明大小（扇区数×块大小）
    bootable: bool = False        # El Torito 可启动
    boot_platforms: tuple = ()    # 如 ("efi",) / ("x86", "efi")
    has_udf: bool = False         # UDF 桥（Win 镜像常见）
    errors: tuple = ()

    @property
    def display_label(self) -> str:
        return self.joliet_label or self.volume_label


def _both16(b: bytes) -> int:
    return int.from_bytes(b[:2], "little") if len(b) >= 2 else 0


def _both32(b: bytes) -> int:
    return int.from_bytes(b[:4], "little") if len(b) >= 4 else 0


def _ascii(b: bytes) -> str:
    return b.decode("ascii", "replace").strip(" \x00")


def _parse_descriptors(sectors: list) -> dict:
    """sectors: 从扇区 16 起的扇区字节列表。返回探测中间结果。"""
    out = {"pvd": None, "joliet_label": "", "boot_catalog_lba": None,
           "has_udf": False, "saw_descriptor": False}
    for sec in sectors:
        if len(sec) < SECTOR_BYTES:
            break
        ident = sec[1:6]
        if ident in _UDF_IDS:
            out["has_udf"] = True
            out["saw_descriptor"] = True
            continue
        if ident != b"CD001":
            # 既不是 ISO9660 也不是 UDF 识别序列：停止扫描
            break
        out["saw_descriptor"] = True
        dtype = sec[0]
        if dtype == 255:            # 终止符
            break
        if dtype == 1 and out["pvd"] is None:          # 主卷描述符
            out["pvd"] = sec
        elif dtype == 2:                               # 补充卷描述符
            esc = sec[88:120]
            if any(e in esc for e in _JOLIET_ESCAPES):
                raw = sec[40:72]
                try:
                    out["joliet_label"] = raw.decode(
                        "utf-16-be").strip(" \x00")
                except UnicodeDecodeError:
                    pass
        elif dtype == 0:                               # 启动记录
            if _ascii(sec[7:39]).startswith("EL TORITO"):
                out["boot_catalog_lba"] = int.from_bytes(
                    sec[71:75], "little")
    return out


def _parse_boot_catalog(data: bytes) -> tuple:
    """解析 El Torito 启动目录，返回可启动平台元组。
    校验条目（header=1、0x55AA、字校验和为 0）不过则
    视为不可启动，不猜。"""
    platforms = []
    if len(data) < 64:
        return ()
    val = data[:32]
    if val[0] != 1 or val[30] != 0x55 or val[31] != 0xAA:
        return ()
    words = [int.from_bytes(val[i:i + 2], "little")
             for i in range(0, 32, 2)]
    if sum(words) & 0xFFFF != 0:
        return ()

    def platform_name(p: int) -> str:
        return {0x00: "x86", 0xEF: "efi", 0x01: "ppc",
                0x02: "mac"}.get(p, f"platform-{p:#04x}")

    current = val[1]
    for i in range(1, min(len(data) // 32, MAX_BOOT_ENTRIES)):
        e = data[i * 32:(i + 1) * 32]
        if e[0] in (0x90, 0x91):        # 分节头：切换平台
            current = e[1]
            continue
        if e[0] == 0x88:                # 可启动条目
            name = platform_name(current)
            if name not in platforms:
                platforms.append(name)
        elif not any(e):                # 全零：目录结束
            break
    return tuple(platforms)


def _probe_from(sectors: list, boot_catalog: bytes = b"") -> IsoProbe:
    d = _parse_descriptors(sectors)
    pvd = d["pvd"]
    if pvd is None:
        if d["has_udf"] and not d["saw_descriptor"]:
            err = "只有 UDF 识别序列、无 ISO9660 主卷描述符"
        elif sectors and len(sectors[0]) >= SECTOR_BYTES:
            err = "扇区 16 不是 ISO9660 卷描述符（CD001）"
        else:
            err = "文件太小，读不到 ISO9660 卷描述符（扇区 16）"
        return IsoProbe(is_iso9660=False, has_udf=d["has_udf"],
                        errors=(err,))
    block = _both16(pvd[128:132]) or SECTOR_BYTES
    space = _both32(pvd[80:88])
    platforms = ()
    if d["boot_catalog_lba"] is not None and boot_catalog:
        platforms = _parse_boot_catalog(boot_catalog)
    return IsoProbe(
        is_iso9660=True,
        volume_label=_ascii(pvd[40:72]),
        joliet_label=d["joliet_label"],
        system_id=_ascii(pvd[8:40]),
        application_id=_ascii(pvd[574:702]),
        logical_block_size=block,
        volume_space_sectors=space,
        declared_bytes=space * block,
        bootable=bool(platforms),
        boot_platforms=platforms,
        has_udf=d["has_udf"],
    )


def probe_iso_bytes(data: bytes) -> IsoProbe:
    """从内存字节探测（data 至少含扇区 16 起的描述符区；
    启动目录若在 data 范围内一并解析）。畸形不抛错。"""
    start = FIRST_DESCRIPTOR_SECTOR * SECTOR_BYTES
    if len(data) <= start:
        return IsoProbe(is_iso9660=False,
                        errors=("文件太小，读不到 ISO9660 卷描述符"
                                "（扇区 16）",))
    sectors = []
    for i in range(MAX_DESCRIPTOR_SECTORS):
        off = start + i * SECTOR_BYTES
        sec = data[off:off + SECTOR_BYTES]
        if len(sec) < SECTOR_BYTES:
            break
        sectors.append(sec)
        if sec[0] == 255 and sec[1:6] == b"CD001":
            break
    # 启动目录可能在描述符区之外，data 够长时顺带取
    d = _parse_descriptors(sectors)
    catalog = b""
    if d["boot_catalog_lba"] is not None:
        off = d["boot_catalog_lba"] * SECTOR_BYTES
        catalog = data[off:off + SECTOR_BYTES]
    return _probe_from(sectors, catalog)


def probe_iso_file(path: str) -> IsoProbe:
    """从文件探测：只 seek 读描述符扇区与启动目录扇区，
    不整文件读入。读不到文件返回 errors 明示，不抛错。"""
    try:
        with open(path, "rb") as f:
            f.seek(FIRST_DESCRIPTOR_SECTOR * SECTOR_BYTES)
            sectors = []
            for _ in range(MAX_DESCRIPTOR_SECTORS):
                sec = f.read(SECTOR_BYTES)
                if len(sec) < SECTOR_BYTES:
                    break
                sectors.append(sec)
                if sec[0] == 255 and sec[1:6] == b"CD001":
                    break
            d = _parse_descriptors(sectors)
            catalog = b""
            if d["boot_catalog_lba"] is not None:
                f.seek(d["boot_catalog_lba"] * SECTOR_BYTES)
                catalog = f.read(SECTOR_BYTES)
            return _probe_from(sectors, catalog)
    except OSError as e:
        return IsoProbe(is_iso9660=False,
                        errors=(f"读不到镜像文件：{e.strerror or e}",))


# ------------------------------------------------------------ 卷标启发式推断
@dataclass(frozen=True)
class LabelHints:
    """卷标推断（启发式、未实测）：只作提示，不作拦截依据。"""
    arch: Arch = None
    language: str = ""            # 如 zh-cn / en-us，推不出为空
    version: WindowsVersion = None


_LANG_RE = re.compile(r"(?<![A-Z])(ZH-CN|ZH-TW|EN-US|EN-GB|JA-JP|"
                      r"KO-KR|DE-DE|FR-FR|ES-ES|RU-RU)(?![A-Z])")


def label_hints(label: str) -> LabelHints:
    """从卷标猜架构/语言/版本。常见微软卷标形如
    CCCOMA_X64FRE_ZH-CN_DV9、Win11_23H2_Chinese_Simplified_x64
    （规格推断，未真机核对全量卷标）。猜不出返回 None/空，
    不硬凑。"""
    up = (label or "").upper()
    arch = None
    if "ARM64" in up:
        arch = Arch.ARM64
    elif "X64" in up or "AMD64" in up:
        arch = Arch.X64
    elif "X86" in up or "I386" in up:
        arch = Arch.X86
    m = _LANG_RE.search(up)
    language = m.group(1).lower() if m else ""
    if not language and "CHINESE_SIMPLIFIED" in up:
        language = "zh-cn"
    version = None
    if "WIN11" in up or "WINDOWS 11" in up:
        version = WindowsVersion.WIN11
    elif "WIN10" in up or "WINDOWS 10" in up:
        version = WindowsVersion.WIN10
    elif "WIN7" in up or "WINDOWS 7" in up:
        version = WindowsVersion.WIN7
    return LabelHints(arch=arch, language=language, version=version)


# ------------------------------------------------------------ SHA-256 流式计算
@dataclass(frozen=True)
class HashResult:
    digest: str = ""              # 小写 hex；未算完为空
    bytes_hashed: int = 0
    complete: bool = False        # False=取消/读错，勿当校验通过
    error: str = ""


def sha256_bytes(data: bytes) -> HashResult:
    return HashResult(digest=hashlib.sha256(data).hexdigest(),
                      bytes_hashed=len(data), complete=True)


def sha256_file(path: str, *, chunk_bytes: int = HASH_CHUNK_BYTES,
                progress=None) -> HashResult:
    """流式算 SHA-256。progress(done, total) 可选回调，
    返回 False 表示用户取消（结果 complete=False、digest
    为空）；total 读不到为 -1。读错不抛错、明示 error。"""
    if chunk_bytes <= 0:
        raise ValueError("chunk_bytes 须为正")
    try:
        total = os.path.getsize(path)
    except OSError:
        total = -1
    h = hashlib.sha256()
    done = 0
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(chunk_bytes)
                if not chunk:
                    break
                h.update(chunk)
                done += len(chunk)
                if progress is not None and \
                        progress(done, total) is False:
                    return HashResult(bytes_hashed=done,
                                      complete=False,
                                      error="用户取消哈希计算")
    except OSError as e:
        return HashResult(bytes_hashed=done, complete=False,
                          error=f"读文件失败：{e.strerror or e}")
    return HashResult(digest=h.hexdigest(), bytes_hashed=done,
                      complete=True)


def hash_matches(expected: str, actual: str) -> bool:
    """哈希比对：格式不对或任一为空一律 False，不猜。"""
    exp = (expected or "").strip().lower()
    act = (actual or "").strip().lower()
    return bool(_SHA256_RE.match(exp)) and exp == act


# ------------------------------------------------------------ 综合校验（对接 image）
@dataclass(frozen=True)
class ImageVerifyReport:
    """一份镜像的完整校验报告：来源 + 探测 + 哈希 + 结论。
    installable 只在结论通过时为 True。"""
    source: ImageSource
    notice: str                   # 来源人话提示（image_core）
    probe: IsoProbe
    hints: LabelHints
    size_bytes: int
    sha256: str
    result: VerifyResult
    warnings: tuple = field(default=())   # 报告级提醒（不拦截）

    @property
    def installable(self) -> bool:
        return self.result.ok

    @property
    def summary(self) -> str:
        bits = [self.notice]
        if self.probe.display_label:
            bits.append(f"卷标 {self.probe.display_label}")
        bits.append(self.result.summary)
        if self.warnings:
            bits.append("提醒：" + "；".join(self.warnings))
        return "；".join(bits)


def assess_image(*, filename: str, size_bytes: int, probe: IsoProbe,
                 sha256: str = "", hash_complete: bool = True,
                 source_url: str = "", local_path: str = "",
                 expected_sha256: str = "", expected_bytes: int = 0,
                 entry: CatalogEntry = None) -> ImageVerifyReport:
    """纯逻辑综合校验：来源判定与下载/导入校验复用
    image_core，本层补探测结果注入、哈希完整性、目录
    条目对照提醒。官方直链/官方页走下载校验口径，
    本地导入/第三方/不明走导入校验口径（来源只提醒）。"""
    source = classify_source(source_url, local_path=local_path)
    warnings = []
    if source in (ImageSource.THIRD_PARTY, ImageSource.UNKNOWN):
        warnings.append(source_notice(source))
    if not hash_complete:
        warnings.append("哈希未算完（取消或读错），完整性未确认")
        sha256 = ""               # 未算完的哈希不参与比对
    hints = label_hints(probe.display_label)
    if entry is not None:
        if entry.experimental:
            warnings.append(f"{entry.label} 为实验档，模拟运行较慢")
        if hints.arch is not None and hints.arch is not entry.arch:
            warnings.append(
                f"卷标推断架构 {hints.arch.value} 与所选 "
                f"{entry.arch.value} 不一致（推断未实测，请人工核对）")
        if hints.version is not None and \
                hints.version is not entry.version:
            warnings.append(
                f"卷标推断版本 {hints.version.value} 与所选 "
                f"{entry.version.value} 不一致（推断未实测，请人工核对）")
    if probe.is_iso9660 and not probe.bootable:
        warnings.append("未探测到 El Torito 可启动记录，"
                        "可能无法从此镜像启动安装")
    if probe.declared_bytes and size_bytes and \
            size_bytes < probe.declared_bytes:
        warnings.append("文件大小小于卷声明大小，可能未下完/已截断")

    if source in (ImageSource.OFFICIAL_DIRECT,
                  ImageSource.OFFICIAL_PAGE):
        result = verify_download(
            expected_bytes=expected_bytes, actual_bytes=size_bytes,
            expected_sha256=expected_sha256, actual_sha256=sha256)
        extra = []
        if not probe.is_iso9660:
            extra.append("不是 ISO9660 镜像格式，无法挂载安装"
                         + ("（" + "；".join(probe.errors) + "）"
                            if probe.errors else ""))
        if extra:
            result = VerifyResult(
                ok=False, reasons=tuple(extra) + result.reasons,
                warnings=result.warnings)
    else:
        result = verify_import(
            filename=filename or local_path, size_bytes=size_bytes,
            is_iso9660=probe.is_iso9660,
            volume_label=probe.display_label,
            expected_sha256=expected_sha256, actual_sha256=sha256)
    if not hash_complete and expected_sha256:
        # 填了期望哈希却没算完：不能报通过
        result = VerifyResult(
            ok=False,
            reasons=result.reasons + ("哈希未算完，无法与期望哈希比对",),
            warnings=result.warnings)
    return ImageVerifyReport(
        source=source, notice=source_notice(source), probe=probe,
        hints=hints, size_bytes=size_bytes, sha256=sha256,
        result=result, warnings=tuple(warnings))


def verify_image_file(path: str, *, source_url: str = "",
                      expected_sha256: str = "",
                      expected_bytes: int = 0,
                      entry: CatalogEntry = None,
                      progress=None) -> ImageVerifyReport:
    """文件版综合校验：探测 + 流式哈希 + assess_image。
    source_url 给官方直链时按下载口径，否则按本地导入
    口径。progress 透传 sha256_file（False 取消）。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    probe = probe_iso_file(path)
    hashed = sha256_file(path, progress=progress) \
        if size > 0 else HashResult(complete=False, error="文件为空")
    return assess_image(
        filename=os.path.basename(path), size_bytes=size, probe=probe,
        sha256=hashed.digest, hash_complete=hashed.complete,
        source_url=source_url,
        local_path="" if source_url else path,
        expected_sha256=expected_sha256, expected_bytes=expected_bytes,
        entry=entry)


def apply_to_record(record: ImageRecord,
                    report: ImageVerifyReport):
    """把校验报告回填镜像记录：大小/哈希落记录，状态按
    结论转 READY/FAILED（复用 image_core 状态机）。"""
    record.size_bytes = report.size_bytes
    if report.sha256:
        record.sha256 = report.sha256
    return record.mark_verified(report.result)
