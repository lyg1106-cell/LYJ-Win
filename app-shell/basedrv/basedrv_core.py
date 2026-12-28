#!/usr/bin/env python3
"""栖境Win 基础驱动注入计划 + 输入就绪判定核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块一致。
本模块只做计划与判定：不下载驱动、不注入镜像、不起进程、不碰
真实文件；驱动包清单与输入通道信号由平台层注入，移植 Kotlin
时按类/枚举 1:1 翻译（见 README 移植对照表）。

对应口径（2026-12-28 定，里程碑 0 的 M0-09）：
- 驱动文案按引擎分：原生仅已测、完整归虚拟机；Wine 无内核
  不承诺任何驱动，驱动注入对它不适用、明示不假装。
- 未签名默认拦截不放行；INF-only 不是免签名，catalog 仍需
  签名；架构不符拦截（旧 x64 驱动包不进 ARM64 客户机）。
- virtio 驱动按 QEMU 实际设备按需注入、不全量塞；存储驱动
  优先且 boot 阶段必须在场，viostor/vioscsi 二选一；注入
  不成回退 IDE/SATA + e1000 等系统自带驱动，明示降级。
- 不打包分发微软/厂商驱动二进制：本模块只排计划，驱动包
  来源必须是官方渠道或我们自写 INF，来源不明不进计划。
- x64 全档实验标展示、不作卖点。
- 输入悬浮钮只进 Windows 桌面后显示，首页/设置/安装中不
  显示；输入就绪只认明确验证信号，没核实不算就绪，进程
  活着不算输入可用；外接键鼠状态如实显示、不冒充已连接。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


# ------------------------------------------------------------ 架构/引擎
class Arch(Enum):
    # 与 image.Arch / unattended.Arch 同名同值，移植时共用一份枚举
    X86 = "x86"
    X64 = "x64"
    ARM64 = "arm64"

    @property
    def experimental(self) -> bool:
        """x64 全档实验标展示、不作卖点（P0 口径）。"""
        return self is Arch.X64


class Engine(Enum):
    # 与 launch.Engine / safety.Engine 同名同值，移植时共用一份枚举
    NATIVE_ARM64_VM = "native_arm64_vm"  # Root+硬件虚拟化 Win ARM64
    QEMU_X86 = "qemu_x86"                # 免 Root QEMU 真 Windows
    WINE_AUX = "wine_aux"                # Wine 辅助，无桌面/内核


ENGINE_DRIVER_NOTE = {
    Engine.NATIVE_ARM64_VM: "原生引擎仅承诺已实测的 ARM64 驱动",
    Engine.QEMU_X86: "完整驱动归真虚拟机（x86/x64 内核驱动可装）",
    Engine.WINE_AUX: "Wine 无内核与驱动层，不承诺任何驱动",
}

# 引擎能跑的客户机架构（与 launch.select_engine 口径一致）：
# 原生只跑 ARM64；QEMU 跑 x86/x64（ARM64 客户机走原生）；
# Wine 不是进桌面引擎，驱动计划对它整体不适用。
ENGINE_ARCHS = {
    Engine.NATIVE_ARM64_VM: frozenset({Arch.ARM64}),
    Engine.QEMU_X86: frozenset({Arch.X86, Arch.X64}),
    Engine.WINE_AUX: frozenset(),
}


# ------------------------------------------------------------ 驱动包模型
class DriverCategory(Enum):
    STORAGE = "storage"          # 磁盘控制器（boot 关键）
    NETWORK = "network"          # 网卡
    DISPLAY = "display"          # 显示
    INPUT = "input"              # 键鼠/触摸（virtio-input 等）
    AUDIO = "audio"              # 声卡
    USB_CONTROLLER = "usb"       # USB 控制器（xhci 等）
    BALLOON = "balloon"          # 内存气球（可选）
    SERIAL = "serial"            # 串口/虚拟 COM 通道（可选）


# 注入顺序优先级：存储最先（装机/启动生死线），可选类最后。
CATEGORY_ORDER = {
    DriverCategory.STORAGE: 0,
    DriverCategory.USB_CONTROLLER: 1,
    DriverCategory.NETWORK: 2,
    DriverCategory.DISPLAY: 3,
    DriverCategory.INPUT: 4,
    DriverCategory.AUDIO: 5,
    DriverCategory.SERIAL: 6,
    DriverCategory.BALLOON: 7,
}

# 类别是否 boot 关键：存储驱动不在 WinPE/boot 镜像里，
# 安装器看不到磁盘、系统起不来，必须进 boot 阶段注入。
BOOT_CRITICAL = frozenset({DriverCategory.STORAGE})


class DriverSource(Enum):
    INBOX = "inbox"                    # Windows 系统自带，无需注入
    VIRTIO_OFFICIAL = "virtio"         # virtio-win 官方驱动包
    VENDOR_OFFICIAL = "vendor"         # 厂商官方渠道驱动包
    SELF_INF_ONLY = "self_inf"         # 我们自写 INF-only（绑系统驱动）
    UNKNOWN = "unknown"                # 来源不明：不进计划


class SignatureState(Enum):
    SIGNED_VERIFIED = "signed_verified"      # 签名已核实有效
    SIGNED_UNVERIFIED = "signed_unverified"  # 声称有签名、未核实
    UNSIGNED = "unsigned"                    # 无签名
    UNKNOWN = "unknown"                      # 没探出来


# 客户机内 INF 路径：盘符或 UNC，拒引号/换行/通配防注入，
# 必须以 .inf 结尾（与 unattended 驱动路径口径一致再收紧）。
_INF_PATH_RE = re.compile(r"^([A-Za-z]:\\|\\\\)[^\"<>*?|\r\n]{1,200}\.inf$",
                          re.IGNORECASE)
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+\-]{0,63}$")
_VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){0,3}$")


@dataclass(frozen=True)
class DriverPackage:
    """一个候选驱动包（平台层从官方包清单注入，不含二进制）。

    构造期只校验字段形状；能不能注入由 build_injection_plan
    按引擎/架构/签名/来源逐项判定并给出人话原因。
    """
    name: str                              # 如 viostor / NetKVM
    category: DriverCategory
    archs: frozenset                       # 包内含的架构（frozenset[Arch]）
    source: DriverSource
    signature: SignatureState
    version: str = ""                      # 空=未知，不编造
    inf_path: str = ""                     # 客户机内 INF 路径，inbox 可空
    device_present: bool | None = None     # QEMU 是否真挂了该设备；
                                           # None=没核实（不许当有）

    def __post_init__(self):
        if not _NAME_RE.match(self.name or ""):
            raise ValueError(f"驱动包名不合法: {self.name!r}")
        if not self.archs or not all(isinstance(a, Arch)
                                     for a in self.archs):
            raise ValueError("驱动包架构清单为空或类型不对")
        if self.version and not _VERSION_RE.match(self.version):
            raise ValueError(f"驱动版本格式不合法: {self.version!r}")
        if self.inf_path and not _INF_PATH_RE.match(self.inf_path):
            raise ValueError(f"INF 路径不合法: {self.inf_path!r}")
        if self.source is not DriverSource.INBOX and not self.inf_path:
            raise ValueError("非系统自带驱动必须给出 INF 路径")

    @property
    def boot_critical(self) -> bool:
        return self.category in BOOT_CRITICAL


# ------------------------------------------------------------ 注入计划
class InjectionPhase(Enum):
    WINPE_BOOT = "winpe_boot"        # WinPE/boot 镜像阶段（存储）
    OFFLINE_IMAGE = "offline"        # 离线系统镜像阶段
    FIRST_BOOT = "first_boot"        # 进桌面后在线安装
    NOT_NEEDED = "not_needed"        # 系统自带，无需注入
    BLOCKED = "blocked"              # 拦截，不注入


class PlanVerdict(Enum):
    READY = "ready"                  # 必需类别齐全可注入
    DEGRADED = "degraded"            # 靠回退设备能装能进桌面，明示降级
    BLOCKED = "blocked"              # 必需类别缺失且无回退，不能装
    NOT_APPLICABLE = "n/a"           # Wine：驱动计划不适用


# 必需类别：缺了装不上或进桌面没法用；其余缺了只降级提示。
REQUIRED_CATEGORIES = frozenset({
    DriverCategory.STORAGE, DriverCategory.NETWORK,
    DriverCategory.DISPLAY, DriverCategory.INPUT,
})

# 回退设备（系统自带驱动能驱）：注入不成时改挂这些设备，
# 性能/功能降级明示，不假装 virtio 已生效。
FALLBACK_DEVICE = {
    DriverCategory.STORAGE: "IDE/SATA 磁盘（系统自带驱动，速度降级）",
    DriverCategory.NETWORK: "e1000 网卡（系统自带驱动）",
    DriverCategory.DISPLAY: "Microsoft 基本显示适配器（分辨率档受限）",
    DriverCategory.INPUT: "PS/2 键鼠 + USB tablet（系统自带驱动）",
    DriverCategory.AUDIO: "无声卡（声音不可用，明示）",
    DriverCategory.USB_CONTROLLER: "USB 2.0 EHCI（系统自带驱动）",
}


@dataclass(frozen=True)
class PlanStep:
    package_name: str
    category: DriverCategory
    phase: InjectionPhase
    reason: str                      # 人话原因，UI/日志直接展示


@dataclass(frozen=True)
class InjectionPlan:
    engine: Engine
    arch: Arch
    verdict: PlanVerdict
    steps: tuple                     # tuple[PlanStep]，已按注入顺序排
    fallbacks: tuple                 # tuple[str] 回退设备明示
    warnings: tuple                  # tuple[str]
    experimental: bool = False       # x64 实验标
    badge: str = ""
    driver_note: str = ""

    @property
    def inject_steps(self) -> tuple:
        return tuple(s for s in self.steps
                     if s.phase in (InjectionPhase.WINPE_BOOT,
                                    InjectionPhase.OFFLINE_IMAGE,
                                    InjectionPhase.FIRST_BOOT))

    def summary(self) -> dict:
        """诊断包用脱敏摘要：只给判定与计数，不带路径。"""
        return {
            "engine": self.engine.value,
            "arch": self.arch.value,
            "verdict": self.verdict.value,
            "experimental": self.experimental,
            "inject": len(self.inject_steps),
            "blocked": sum(1 for s in self.steps
                           if s.phase is InjectionPhase.BLOCKED),
            "fallbacks": list(self.fallbacks),
        }


def _package_block_reason(pkg: DriverPackage, engine: Engine,
                          arch: Arch) -> str | None:
    """逐项拦截判定；返回 None 表示可注入。顺序即优先级。"""
    if pkg.source is DriverSource.UNKNOWN:
        return "来源不明，不进注入计划（只认官方渠道或自写 INF）"
    if arch not in pkg.archs:
        have = "/".join(sorted(a.value for a in pkg.archs))
        return f"架构不符：包内只有 {have}，客户机是 {arch.value}，拦截"
    if engine is Engine.NATIVE_ARM64_VM and arch is not Arch.ARM64:
        return "原生引擎只承诺已实测的 ARM64 驱动，完整驱动归虚拟机"
    if pkg.source is DriverSource.INBOX:
        return None  # 系统自带，签名由微软保证，不走注入
    if pkg.signature is SignatureState.UNSIGNED:
        if pkg.source is DriverSource.SELF_INF_ONLY:
            return ("INF-only 不是免签名：catalog 未签名，"
                    "未签名默认拦截不放行")
        return "未签名驱动默认拦截不放行"
    if pkg.signature is SignatureState.UNKNOWN:
        return "签名状态没核实，不当已签名放行"
    if pkg.signature is SignatureState.SIGNED_UNVERIFIED:
        return "签名声称存在但未核实，核实前不注入"
    if pkg.device_present is False:
        return "QEMU 未挂该设备，按需注入不全量塞，跳过"
    return None


def build_injection_plan(engine: Engine, arch: Arch,
                         packages) -> InjectionPlan:
    """按引擎/架构/签名/来源生成基础驱动注入计划。

    规则：必需类别（存储/网络/显示/输入）每类至少一个可注入
    或系统自带；存储必须进 WinPE/boot 阶段；同类多包只取
    第一个可注入的（存储 viostor/vioscsi 二选一，其余明示
    跳过不重复注入）；必需类全被拦且有回退设备判 DEGRADED，
    无回退判 BLOCKED；设备没核实（device_present=None）可
    注入但给警告，不许当已确认挂载。
    """
    warnings: list[str] = []
    if arch.experimental:
        warnings.append("x64 实验档：驱动兼容与性能均不作承诺")

    if engine is Engine.WINE_AUX:
        return InjectionPlan(
            engine, arch, PlanVerdict.NOT_APPLICABLE, (), (),
            tuple(warnings + ["Wine 无内核与驱动层，驱动注入不适用，"
                              "不承诺任何驱动"]),
            experimental=arch.experimental,
            badge="实验" if arch.experimental else "",
            driver_note=ENGINE_DRIVER_NOTE[engine])

    if arch not in ENGINE_ARCHS[engine]:
        return InjectionPlan(
            engine, arch, PlanVerdict.BLOCKED, (), (),
            tuple(warnings + [
                f"{engine.value} 跑不了 {arch.value} 客户机，"
                "不生成注入计划（不静默换引擎）"]),
            experimental=arch.experimental,
            badge="实验" if arch.experimental else "",
            driver_note=ENGINE_DRIVER_NOTE[engine])

    steps: list[PlanStep] = []
    covered: set[DriverCategory] = set()
    # 注入顺序：类别优先级，同类保持输入顺序（先到先得二选一）
    ordered = sorted(enumerate(packages),
                     key=lambda t: (CATEGORY_ORDER[t[1].category], t[0]))
    for _, pkg in ordered:
        reason = _package_block_reason(pkg, engine, arch)
        if reason is not None:
            steps.append(PlanStep(pkg.name, pkg.category,
                                  InjectionPhase.BLOCKED, reason))
            continue
        if pkg.category in covered:
            steps.append(PlanStep(
                pkg.name, pkg.category, InjectionPhase.BLOCKED,
                "同类已有可注入驱动，二选一不重复注入"))
            continue
        covered.add(pkg.category)
        if pkg.source is DriverSource.INBOX:
            steps.append(PlanStep(pkg.name, pkg.category,
                                  InjectionPhase.NOT_NEEDED,
                                  "系统自带驱动，无需注入"))
            continue
        if pkg.device_present is None:
            warnings.append(f"{pkg.name} 对应设备是否已挂载未核实，"
                            "注入后须真机确认设备出现")
        if pkg.boot_critical:
            phase = InjectionPhase.WINPE_BOOT
            why = "存储驱动 boot 关键：进 WinPE/boot 镜像，安装器才看得到磁盘"
        elif pkg.category in REQUIRED_CATEGORIES:
            phase = InjectionPhase.OFFLINE_IMAGE
            why = "必需类别：离线注入系统镜像，首启即生效"
        else:
            phase = InjectionPhase.FIRST_BOOT
            why = "可选类别：进桌面后在线安装，失败不挡进桌面"
        steps.append(PlanStep(pkg.name, pkg.category, phase, why))

    fallbacks: list[str] = []
    missing_required = [c for c in REQUIRED_CATEGORIES
                        if c not in covered]
    for cat in sorted(missing_required, key=lambda c: CATEGORY_ORDER[c]):
        if cat in FALLBACK_DEVICE:
            fallbacks.append(FALLBACK_DEVICE[cat])
    missing_optional = [c for c in DriverCategory
                        if c not in REQUIRED_CATEGORIES
                        and c not in covered]
    for cat in sorted(missing_optional, key=lambda c: CATEGORY_ORDER[c]):
        if cat in FALLBACK_DEVICE:
            warnings.append(f"{cat.value} 无可注入驱动，"
                            f"回退{FALLBACK_DEVICE[cat]}")

    if not missing_required:
        verdict = PlanVerdict.READY
    elif all(c in FALLBACK_DEVICE for c in missing_required):
        verdict = PlanVerdict.DEGRADED
        warnings.append("必需驱动未齐，靠回退设备装机进桌面，"
                        "性能/功能降级明示，不假装 virtio 已生效")
    else:
        verdict = PlanVerdict.BLOCKED
        warnings.append("必需驱动缺失且无回退设备，不能装机，停原地明示")

    return InjectionPlan(
        engine, arch, verdict, tuple(steps), tuple(fallbacks),
        tuple(warnings), experimental=arch.experimental,
        badge="实验" if arch.experimental else "",
        driver_note=ENGINE_DRIVER_NOTE[engine])


# ------------------------------------------------------------ 输入就绪判定
class ChannelState(Enum):
    VERIFIED = "verified"        # 真验过能用（点到/打字有回显）
    PRESENT_UNVERIFIED = "present"   # 通道在、没验过
    ABSENT = "absent"            # 明确没有
    UNKNOWN = "unknown"          # 没探出来，不许当可用


class InputVerdict(Enum):
    READY = "ready"              # 触摸/鼠标/键盘都验过
    DEGRADED = "degraded"        # 能操作但有通道没验过/缺失，明示
    BLOCKED = "blocked"          # 无可用指针或无键盘，进桌面也操作不了
    NOT_DESKTOP = "not_desktop"  # 还没进桌面，不判就绪


@dataclass(frozen=True)
class InputSignals:
    """平台层注入的输入通道信号；默认 UNKNOWN=没核实。"""
    desktop_reached: bool = False
    touch: ChannelState = ChannelState.UNKNOWN
    mouse: ChannelState = ChannelState.UNKNOWN
    # 键盘两后端任一验过即算键盘通（安卓软键盘/Win 触摸键盘）
    keyboard_android_ime: ChannelState = ChannelState.UNKNOWN
    keyboard_windows_touch: ChannelState = ChannelState.UNKNOWN
    external_keyboard: ChannelState = ChannelState.UNKNOWN
    external_mouse: ChannelState = ChannelState.UNKNOWN


@dataclass(frozen=True)
class InputReadiness:
    verdict: InputVerdict
    floating_button_visible: bool    # 只进桌面后显示
    pointer_ok: bool                 # 触摸或鼠标至少一路验过
    keyboard_ok: bool                # 任一键盘后端验过
    notes: tuple                     # 人话说明，逐项如实
    external_summary: tuple          # 外接键鼠状态如实显示

    def summary(self) -> dict:
        return {
            "verdict": self.verdict.value,
            "floating_button_visible": self.floating_button_visible,
            "pointer_ok": self.pointer_ok,
            "keyboard_ok": self.keyboard_ok,
            "external": list(self.external_summary),
        }


def _external_line(label: str, state: ChannelState) -> str:
    return {
        ChannelState.VERIFIED: f"{label}：已连接并验证可用",
        ChannelState.PRESENT_UNVERIFIED: f"{label}：已连接，未验证",
        ChannelState.ABSENT: f"{label}：未连接",
        ChannelState.UNKNOWN: f"{label}：状态未核实",
    }[state]


def assess_input_readiness(sig: InputSignals) -> InputReadiness:
    """输入就绪判定（M0-09：触摸/鼠标/键盘各验一次）。

    没进桌面一律 NOT_DESKTOP 且悬浮钮不显示；指针（触摸/
    鼠标）与键盘都须有 VERIFIED 才算通，PRESENT/UNKNOWN
    不冒充可用；三路全验过 READY，能操作但有未验/缺失
    DEGRADED 明示哪路，指针或键盘一路都没有 BLOCKED。
    外接键鼠不参与就绪门槛（直接触摸也要能用），只如实
    显示状态。
    """
    external = (_external_line("外接键盘", sig.external_keyboard),
                _external_line("外接鼠标", sig.external_mouse))
    if not sig.desktop_reached:
        return InputReadiness(
            InputVerdict.NOT_DESKTOP, False, False, False,
            ("还没进 Windows 桌面，输入不判就绪；"
             "输入悬浮钮只进桌面后显示，首页/设置/安装中不显示",),
            external)

    notes: list[str] = []
    pointer_ok = ChannelState.VERIFIED in (sig.touch, sig.mouse)
    keyboard_ok = ChannelState.VERIFIED in (
        sig.keyboard_android_ime, sig.keyboard_windows_touch)
    for label, state in (("触摸", sig.touch), ("鼠标", sig.mouse)):
        if state is ChannelState.VERIFIED:
            notes.append(f"{label}已验证可用")
        elif state is ChannelState.PRESENT_UNVERIFIED:
            notes.append(f"{label}通道在但未验证，不算就绪")
        elif state is ChannelState.ABSENT:
            notes.append(f"{label}明确不可用")
        else:
            notes.append(f"{label}状态未核实，不当可用")
    if keyboard_ok:
        notes.append("键盘已验证可用（安卓软键盘/Win 触摸键盘任一）")
    elif ChannelState.PRESENT_UNVERIFIED in (
            sig.keyboard_android_ime, sig.keyboard_windows_touch):
        notes.append("键盘通道在但未验证打字回显，不算就绪")
    else:
        notes.append("键盘无已验证后端，呼出键盘后须真打字验证")

    all_verified = (sig.touch is ChannelState.VERIFIED
                    and sig.mouse is ChannelState.VERIFIED
                    and keyboard_ok)
    if all_verified:
        verdict = InputVerdict.READY
    elif pointer_ok and keyboard_ok:
        verdict = InputVerdict.DEGRADED
        notes.append("能操作，但触摸/鼠标未全部验证，降级明示")
    else:
        verdict = InputVerdict.BLOCKED
        notes.append("指针或键盘缺已验证通道，进桌面也操作不了，"
                     "停原地明示不假装就绪")
    return InputReadiness(verdict, True, pointer_ok, keyboard_ok,
                          tuple(notes), external)


# ------------------------------------------------------------ 进桌面后验收清单
class CheckResult(Enum):
    UNTESTED = "untested"    # 未测试（默认，不冒充通过）
    PASSED = "passed"
    FAILED = "failed"


# M0-09 验收项：(id, 名称, 是否必需, 证据要求)
ACCEPTANCE_ITEMS = (
    ("display_resolution", "显示分辨率档", True,
     "桌面截图含分辨率档位，缩放档如实记录"),
    ("touch", "触摸点按", True, "点开一个桌面图标有响应"),
    ("mouse", "鼠标移动点击", True, "光标移动+单击有响应"),
    ("keyboard", "呼出键盘打字", True, "记事本打字有回显"),
    ("network_nat", "网络 NAT", True,
     "浏览器打开一个网页；断网须明示不假装在线"),
    ("audio_playback", "声音播放", False, "播放测试音能听到"),
    ("external_hid", "外接键鼠状态", False,
     "状态如实显示，未连接不冒充已连接"),
    ("floating_button", "输入悬浮钮", True,
     "只进桌面后出现，首页/设置不出现"),
)


@dataclass
class AcceptanceSession:
    """进桌面后逐项验收记录；未测标未测试，失败明示下一步。"""
    results: dict = field(default_factory=dict)   # id -> CheckResult
    evidence: dict = field(default_factory=dict)  # id -> 证据说明

    def record(self, item_id: str, result: CheckResult,
               evidence: str = "") -> None:
        known = {i[0] for i in ACCEPTANCE_ITEMS}
        if item_id not in known:
            raise ValueError(f"未知验收项: {item_id!r}")
        if result is CheckResult.PASSED and not evidence.strip():
            raise ValueError("标通过必须给证据说明，没证据不冒充实测")
        self.results[item_id] = result
        if evidence.strip():
            self.evidence[item_id] = evidence.strip()

    def result_of(self, item_id: str) -> CheckResult:
        return self.results.get(item_id, CheckResult.UNTESTED)

    @property
    def required_all_passed(self) -> bool:
        return all(self.result_of(i[0]) is CheckResult.PASSED
                   for i in ACCEPTANCE_ITEMS if i[2])

    def summary(self) -> dict:
        counts = {r.value: 0 for r in CheckResult}
        for item_id, _name, _req, _ev in ACCEPTANCE_ITEMS:
            counts[self.result_of(item_id).value] += 1
        failed = [i[1] for i in ACCEPTANCE_ITEMS
                  if self.result_of(i[0]) is CheckResult.FAILED]
        untested_required = [
            i[1] for i in ACCEPTANCE_ITEMS
            if i[2] and self.result_of(i[0]) is CheckResult.UNTESTED]
        return {
            "counts": counts,
            "required_all_passed": self.required_all_passed,
            "failed": failed,
            "untested_required": untested_required,
            "next_step": (
                "必需项全过，可回填兼容口径" if self.required_all_passed
                else "先处理失败项/补测未测必需项，未测不冒充通过"),
        }
