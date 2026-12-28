#!/usr/bin/env python3
"""栖境Win 镜像管理核心逻辑原型（纯逻辑，未真机验证）。

Python 原型（纯标准库），与 app-shell 现有模块一致；无平台
调用、不下载、不碰真实文件，时间戳/文件属性由调用方注入，
移植 Kotlin 时按类/枚举 1:1 翻译（见 README 对照表）。

对应口径（2026-12-28 定）：
- Windows 镜像从微软官方拉取、不打包进 APK；官方页生成
  的直链约 24 小时过期，过期须回官方页重新生成，不缓存
  转发直链。
- 多版本目录：Win7/10/11 × x86/x64/ARM64 按官方实际
  存在组合列目录；ARM64 为推荐档，x64 标「实验」展示
  不作卖点（免 Root QEMU 模拟慢），无官方组合不列。
- 下载与导入都要校验（大小/哈希）；自备 ISO 只提醒
  来源自担、不拦截（与未知 exe 提醒不隔离同口径），
  格式不对才拦截并明示原因。
- 安装镜像（ISO，只读）与虚拟磁盘（qcow2，可写）分离
  存放、分离生命周期：删镜像不动已装系统盘，删系统盘
  不动镜像；装完可删 ISO 省空间。
- 空间预检在下载/安装前做：ISO + 系统盘 + 余量一次
  算清，不够明示差多少，不下到一半才失败。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse

_GIB = 1024 ** 3
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

# 官方直链有效期（微软下载页生成链接约 24h 过期）
DIRECT_LINK_TTL_MS = 24 * 3600 * 1000
DIRECT_LINK_EXPIRING_MS = 3600 * 1000   # 剩 <1h 提醒尽快下完/续传
# 空间预检余量：装系统临时文件+快照/更新缓冲
SPACE_HEADROOM_BYTES = 4 * _GIB
SPACE_WARN_MARGIN_BYTES = 2 * _GIB      # 够但余量薄于此值提醒
# 自备 ISO 合理大小区间（Win7 约 3GiB、Win11 约 6GiB 上下）
ISO_MIN_BYTES = 512 * 1024 ** 2
ISO_MAX_BYTES = 16 * _GIB


# ------------------------------------------------------------ 版本目录
class WindowsVersion(Enum):
    WIN7 = "win7"
    WIN10 = "win10"
    WIN11 = "win11"


class Arch(Enum):
    X86 = "x86"
    X64 = "x64"
    ARM64 = "arm64"


@dataclass(frozen=True)
class CatalogEntry:
    """目录一条：一个版本一个架构。大小为官方 ISO 量级估计，
    真实大小/哈希以官方页当次公布为准（下载校验注入）。"""
    version: WindowsVersion
    arch: Arch
    approx_iso_bytes: int
    min_disk_bytes: int          # 虚拟磁盘建议下限
    experimental: bool = False   # 实验标展示、不作卖点
    recommended: bool = False
    note: str = ""

    @property
    def label(self) -> str:
        names = {WindowsVersion.WIN7: "Windows 7",
                 WindowsVersion.WIN10: "Windows 10",
                 WindowsVersion.WIN11: "Windows 11"}
        tag = "（实验）" if self.experimental else ""
        return f"{names[self.version]} {self.arch.value}{tag}"


# 官方实际存在的组合才列：Win11 无 x86、Win7 无 ARM64。
CATALOG = (
    CatalogEntry(WindowsVersion.WIN11, Arch.ARM64, 6 * _GIB, 64 * _GIB,
                 recommended=True,
                 note="推荐档：原生虚拟机近原生性能，x86 软件靠系统转译"),
    CatalogEntry(WindowsVersion.WIN11, Arch.X64, 6 * _GIB, 64 * _GIB,
                 experimental=True,
                 note="实验：免 Root QEMU 模拟，慢；驱动兼容面最全"),
    CatalogEntry(WindowsVersion.WIN10, Arch.ARM64, 5 * _GIB, 48 * _GIB,
                 experimental=True,
                 note="实验：官方 ARM64 镜像渠道有限，优先自备导入"),
    CatalogEntry(WindowsVersion.WIN10, Arch.X64, 5 * _GIB, 48 * _GIB,
                 experimental=True,
                 note="实验：免 Root QEMU 模拟；LTSC 更轻"),
    CatalogEntry(WindowsVersion.WIN10, Arch.X86, 4 * _GIB, 32 * _GIB,
                 note="兼容档：32 位刷机工具/老驱动友好，内存上限低"),
    CatalogEntry(WindowsVersion.WIN7, Arch.X64, 3 * _GIB, 32 * _GIB,
                 experimental=True,
                 note="实验：已停止支持，老工具专用，不建议日常联网"),
    CatalogEntry(WindowsVersion.WIN7, Arch.X86, 3 * _GIB, 24 * _GIB,
                 note="兼容档：老刷机工具/老驱动专用，已停止支持"),
)


def catalog_entry(version: WindowsVersion, arch: Arch):
    """查目录；无官方组合返回 None（UI 不展示、不假装有）。"""
    for e in CATALOG:
        if e.version is version and e.arch is arch:
            return e
    return None


def recommended_entry() -> CatalogEntry:
    return next(e for e in CATALOG if e.recommended)


# ------------------------------------------------------------ 官方来源判定
class ImageSource(Enum):
    OFFICIAL_DIRECT = "official_direct"  # 微软官方直链（24h 过期）
    OFFICIAL_PAGE = "official_page"      # 微软官方下载页（去生成直链）
    THIRD_PARTY = "third_party"          # 第三方链接（提醒，不拦截）
    LOCAL_IMPORT = "local_import"        # 用户自备本地 ISO
    UNKNOWN = "unknown"


# 微软官方域名后缀（子域算官方；防 evil-microsoft.com 仿冒靠后缀点界）
_OFFICIAL_SUFFIXES = (".microsoft.com", ".microsoftonline.com")
_OFFICIAL_HOSTS = {"microsoft.com", "aka.ms", "go.microsoft.com"}


def _is_official_host(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return host in _OFFICIAL_HOSTS or host.endswith(_OFFICIAL_SUFFIXES)


def classify_source(url: str = "", *, local_path: str = "") -> ImageSource:
    """判定镜像来源。本地路径优先；URL 须 https 且官方域名
    才算官方，http 官方域名降为第三方（明文可被篡改）。"""
    if local_path:
        return ImageSource.LOCAL_IMPORT
    if not url:
        return ImageSource.UNKNOWN
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return ImageSource.UNKNOWN
    if p.scheme == "https" and _is_official_host(p.hostname):
        if p.path.lower().endswith(".iso"):
            return ImageSource.OFFICIAL_DIRECT
        return ImageSource.OFFICIAL_PAGE
    return ImageSource.THIRD_PARTY


def source_notice(source: ImageSource) -> str:
    """来源人话提示（提醒不拦截，第三方/自备风险自担写明）。"""
    return {
        ImageSource.OFFICIAL_DIRECT: "微软官方直链，约 24 小时过期",
        ImageSource.OFFICIAL_PAGE: "微软官方下载页，在页面生成直链后下载",
        ImageSource.THIRD_PARTY: "非微软官方链接，完整性与授权风险自担；"
                                 "建议改走官方页或自备校验哈希",
        ImageSource.LOCAL_IMPORT: "自备镜像，来源与授权自担",
        ImageSource.UNKNOWN: "来源不明，请确认链接或改走官方页",
    }[source]


# ------------------------------------------------------------ 24h 直链过期
class LinkState(Enum):
    VALID = "valid"
    EXPIRING = "expiring"    # 剩 <1h：尽快下完，断了回官方页重生成
    EXPIRED = "expired"      # 过期：不可再下，须重新生成


@dataclass(frozen=True)
class DirectLink:
    url: str
    issued_at_ms: int                 # 生成时刻，调用方注入
    ttl_ms: int = DIRECT_LINK_TTL_MS

    def __post_init__(self):
        if classify_source(self.url) is not ImageSource.OFFICIAL_DIRECT:
            raise ValueError("直链须为微软官方 https ISO 链接")
        if self.ttl_ms <= 0:
            raise ValueError("ttl 须为正")

    @property
    def expires_at_ms(self) -> int:
        return self.issued_at_ms + self.ttl_ms

    def state(self, now_ms: int) -> LinkState:
        remain = self.expires_at_ms - now_ms
        if remain <= 0:
            return LinkState.EXPIRED
        if remain < DIRECT_LINK_EXPIRING_MS:
            return LinkState.EXPIRING
        return LinkState.VALID

    def remaining_ms(self, now_ms: int) -> int:
        return max(0, self.expires_at_ms - now_ms)

    def can_start_download(self, now_ms: int) -> tuple:
        """(能不能开下, 人话原因)。过期不开下，明示回官方页。"""
        st = self.state(now_ms)
        if st is LinkState.EXPIRED:
            return False, "官方直链已过期（约 24 小时），回微软官方页重新生成"
        if st is LinkState.EXPIRING:
            return True, "直链即将过期，尽快下完；中断后需回官方页重新生成"
        return True, "直链有效"


# ------------------------------------------------------------ 下载/导入校验
@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    reasons: tuple = ()       # 不通过原因（人话，逐条明示）
    warnings: tuple = ()      # 通过但提醒（如无哈希可比对）

    @property
    def summary(self) -> str:
        if self.ok:
            return "校验通过" + ("；" + "；".join(self.warnings)
                                if self.warnings else "")
        return "校验失败：" + "；".join(self.reasons)


def _norm_hash(h: str) -> str:
    return (h or "").strip().lower()


def verify_download(*, expected_bytes: int = 0, actual_bytes: int = 0,
                    expected_sha256: str = "",
                    actual_sha256: str = "") -> VerifyResult:
    """下载完成校验：大小须与官方公布一致（给了才比），
    哈希给了须一致；没给哈希只提醒不判失败（官方页
    未必公布），大小为零/未下完判失败。"""
    reasons, warnings = [], []
    if actual_bytes <= 0:
        reasons.append("文件为空或未下载")
    elif expected_bytes > 0 and actual_bytes != expected_bytes:
        reasons.append(
            f"大小不一致：官方 {expected_bytes} 字节，实际 {actual_bytes} 字节"
            "（可能未下完或链接已换版）")
    elif expected_bytes <= 0:
        warnings.append("无官方大小可比对，仅按哈希/格式判定")
    exp, act = _norm_hash(expected_sha256), _norm_hash(actual_sha256)
    if exp:
        if not _SHA256_RE.match(exp):
            reasons.append("官方哈希格式异常，无法校验")
        elif not act:
            reasons.append("未计算本地哈希，校验未完成")
        elif act != exp:
            reasons.append("SHA-256 不一致，文件损坏或被篡改，勿安装")
    else:
        warnings.append("无官方哈希可比对，完整性未经哈希确认")
    return VerifyResult(ok=not reasons, reasons=tuple(reasons),
                        warnings=tuple(warnings))


def download_progress(downloaded_bytes: int, total_bytes: int) -> tuple:
    """(百分比 0-100 整数, 是否下完)。总量未知返回 (-1, False)。"""
    if total_bytes <= 0:
        return -1, False
    done = max(0, min(downloaded_bytes, total_bytes))
    return done * 100 // total_bytes, downloaded_bytes >= total_bytes


def verify_import(*, filename: str, size_bytes: int,
                  is_iso9660: bool = None, volume_label: str = "",
                  expected_sha256: str = "",
                  actual_sha256: str = "") -> VerifyResult:
    """自备 ISO 导入校验：扩展名/大小/ISO9660 格式不对拦截；
    卷标为空只提醒；给了哈希须一致。来源本身不拦截。"""
    reasons, warnings = [], []
    if not (filename or "").lower().endswith(".iso"):
        reasons.append("不是 .iso 文件，请选 Windows 安装镜像")
    if size_bytes < ISO_MIN_BYTES:
        reasons.append("文件太小，不像完整 Windows 镜像（可能选错文件）")
    elif size_bytes > ISO_MAX_BYTES:
        reasons.append("文件过大，超出 Windows 镜像合理范围，请核对")
    if is_iso9660 is False:
        reasons.append("不是 ISO9660 镜像格式，无法挂载安装")
    elif is_iso9660 is None:
        warnings.append("未做 ISO9660 格式探测，挂载时再确认")
    if not volume_label:
        warnings.append("无卷标，版本/架构需安装时确认")
    exp, act = _norm_hash(expected_sha256), _norm_hash(actual_sha256)
    if exp and act and exp != act:
        reasons.append("SHA-256 与所填不一致，文件可能损坏")
    elif exp and not act:
        warnings.append("填了哈希但未计算本地哈希，未比对")
    return VerifyResult(ok=not reasons, reasons=tuple(reasons),
                        warnings=tuple(warnings))


# ------------------------------------------------------------ 空间预检
class SpaceVerdict(Enum):
    OK = "ok"
    TIGHT = "tight"      # 够但余量薄，提醒
    BLOCKED = "blocked"  # 不够，拦截并明示差多少


@dataclass(frozen=True)
class SpacePrecheck:
    verdict: SpaceVerdict
    needed_bytes: int
    free_bytes: int
    message: str

    @property
    def shortfall_bytes(self) -> int:
        return max(0, self.needed_bytes - self.free_bytes)


def precheck_space(entry: CatalogEntry, *, free_bytes: int,
                   disk_bytes: int = 0, iso_already_local: bool = False,
                   headroom_bytes: int = SPACE_HEADROOM_BYTES
                   ) -> SpacePrecheck:
    """下载+安装前空间预检：ISO（已本地则不算）+ 虚拟磁盘
    （默认取目录下限）+ 余量，一次算清。"""
    disk = disk_bytes or entry.min_disk_bytes
    if disk < entry.min_disk_bytes:
        return SpacePrecheck(
            SpaceVerdict.BLOCKED, entry.min_disk_bytes, free_bytes,
            f"虚拟磁盘 {disk // _GIB}GiB 小于该版本下限 "
            f"{entry.min_disk_bytes // _GIB}GiB，请调大")
    needed = disk + headroom_bytes + (0 if iso_already_local
                                      else entry.approx_iso_bytes)
    if free_bytes < needed:
        return SpacePrecheck(
            SpaceVerdict.BLOCKED, needed, free_bytes,
            f"空间不足：需约 {needed / _GIB:.1f}GiB，剩余 "
            f"{free_bytes / _GIB:.1f}GiB，还差 "
            f"{(needed - free_bytes) / _GIB:.1f}GiB；清理后再试")
    if free_bytes - needed < SPACE_WARN_MARGIN_BYTES:
        return SpacePrecheck(
            SpaceVerdict.TIGHT, needed, free_bytes,
            "空间刚够，装完余量很薄，快照/更新可能受限")
    return SpacePrecheck(SpaceVerdict.OK, needed, free_bytes, "空间充足")


# ------------------------------------------------------------ 镜像/磁盘分离
class ImageState(Enum):
    DOWNLOADING = "downloading"
    VERIFYING = "verifying"
    READY = "ready"          # 校验通过，可安装
    FAILED = "failed"        # 校验失败，勿安装，可删重下
    EXPIRED_LINK = "expired_link"


@dataclass
class ImageRecord:
    """安装镜像（ISO，只读）：与虚拟磁盘分离存放/删除。"""
    image_id: str
    entry: CatalogEntry
    source: ImageSource
    path: str                       # images/ 目录下
    size_bytes: int = 0
    sha256: str = ""
    state: ImageState = ImageState.DOWNLOADING

    def mark_verified(self, result: VerifyResult) -> ImageState:
        self.state = (ImageState.READY if result.ok
                      else ImageState.FAILED)
        return self.state

    @property
    def installable(self) -> bool:
        return self.state is ImageState.READY


@dataclass
class VirtualDiskRecord:
    """虚拟磁盘（qcow2，可写）：装好的系统在这，删 ISO 不影响。"""
    disk_id: str
    path: str                       # disks/ 目录下，与 images/ 分开
    capacity_bytes: int
    installed_from_image_id: str = ""   # 溯源，可空（导入的现成盘）
    installed: bool = False         # Windows 是否已装完


def validate_separation(image: ImageRecord,
                        disk: VirtualDiskRecord) -> VerifyResult:
    """分离校验：路径不同、目录分开（images/ vs disks/）、
    扩展名各归各（.iso vs .qcow2），防误删/写坏镜像。"""
    reasons = []
    ip, dp = image.path.replace("\\", "/"), disk.path.replace("\\", "/")
    if ip == dp:
        reasons.append("镜像与虚拟磁盘同路径，会互相覆盖")
    if "/images/" not in ip and not ip.startswith("images/"):
        reasons.append("镜像不在 images/ 目录")
    if "/disks/" not in dp and not dp.startswith("disks/"):
        reasons.append("虚拟磁盘不在 disks/ 目录")
    if not ip.lower().endswith(".iso"):
        reasons.append("镜像文件不是 .iso")
    if not dp.lower().endswith(".qcow2"):
        reasons.append("虚拟磁盘不是 .qcow2")
    if disk.installed_from_image_id and \
            disk.installed_from_image_id != image.image_id:
        reasons.append("磁盘溯源镜像与所给镜像不一致")
    return VerifyResult(ok=not reasons, reasons=tuple(reasons))


def plan_delete_image(image: ImageRecord,
                      disks: list) -> tuple:
    """删 ISO 计划：(可否删, 人话)。已装系统盘不受影响；
    有未装完的盘正用它安装则拦截。"""
    installing = [d for d in disks
                  if d.installed_from_image_id == image.image_id
                  and not d.installed]
    if installing:
        return False, "有系统正在用此镜像安装，装完或取消安装后再删"
    return True, (f"可删除镜像释放约 {image.size_bytes / _GIB:.1f}GiB，"
                  "已装好的 Windows 不受影响")


def plan_delete_disk(disk: VirtualDiskRecord) -> tuple:
    """删系统盘计划：(可否删, 人话)。删盘=删整个 Windows，
    须二次确认（平台层弹窗），镜像保留可重装。"""
    if disk.installed:
        return True, "将删除整个已装 Windows 及其中数据，须二次确认；" \
                     "安装镜像保留，可重新安装"
    return True, "删除未装完的虚拟磁盘，安装镜像保留"
