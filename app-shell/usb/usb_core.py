#!/usr/bin/env python3
"""栖境Win USB/驱动编排核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块一致，
先把设备模式表判定、授权与绑定、模式迁移重枚举状态机跑通
自测；无平台调用、时间戳由调用方注入，移植 Kotlin 时按
类/枚举 1:1 翻译（见 README 移植对照表）。

对应口径（2026-12-28 定）：
- UI 只留「首页」「设置」两页，无刷机页/工具箱入口；本模块
  只做底层驱动/USB/COM 支持的判定，用户进 Windows 后自己
  在浏览器下载工具使用，状态只在首页卡/设置里展示。
- 驱动文案按引擎分：原生 ARM64 仅已测、完整驱动归真
  虚拟机（QEMU x86）、Wine 不承诺驱动。
- 未知 exe 仅提醒不隔离，默认焦点「取消」、先快照为推荐
  （与 safety/、compatdb/ 同口径，本模块只引用常量）。
- 路线三档：adb/fastboot/Odin 等 WinUSB 型走 WinUSB 直通
  （ARM64 INF-only 绑系统 WinUSB）；MTK 先抓描述符判 CDC
  ACM 合规，合规走虚拟 COM、不合规转宿主代理；9008 走
  宿主代理（客户机侧呈现虚拟 COM，qcusbser 无 ARM64）。
- mode-table：VID/PID 十六进制字符串，verification 四档
  unverified/descriptor-only/handshake/flash-tested；
  未实测的条目不许对外宣称「可用」，只能说「识别到疑似」。
- 绑定按物理端口+模式，记住归属可清除；模式迁移（刷机
  中途设备换 VID/PID 重枚举）按预期迁移自动重绑，不重复
  弹授权；非预期拔出不假装还在。

本模块只做判定与状态机，不枚举真实 USB、不申请权限、不传
fd、不碰驱动文件，未真机验证；VID/PID、描述符、端口路径
由平台层（host-agent/usb-probe 等）采集后注入。种子表条目
均为公开常识值、verification 一律 unverified，真机抓描述符
核对后才可逐档升级。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

# 与 safety/、compatdb/ 同口径的引用常量（不在本模块另立标准）
UI_PAGES = ("home", "settings")        # 只留首页+设置，无刷机入口
UNKNOWN_EXE_DEFAULT_FOCUS = "cancel"   # 未知 exe 默认焦点取消（零副作用）
UNKNOWN_EXE_RECOMMENDED = "snapshot_first"  # 先快照为推荐，非默认焦点

_HEX4_RE = re.compile(r"^[0-9a-f]{4}$")

# 模式迁移时等设备重枚举的窗口（设计值，未真机调参；MTK 时序最苛刻）
REENUMERATION_WINDOW_MS = 30_000


def normalize_hex4(value: str, field_name: str = "vid/pid") -> str:
    """VID/PID 归一：接受 0x 前缀/大小写，存四位小写十六进制。"""
    v = (value or "").strip().lower()
    if v.startswith("0x"):
        v = v[2:]
    if not _HEX4_RE.match(v):
        raise ValueError(f"{field_name} 须为四位十六进制: {value!r}")
    return v


# ------------------------------------------------------------ 模式与路线
class DeviceMode(Enum):
    ADB = "adb"
    FASTBOOT = "fastboot"
    EDL_9008 = "edl_9008"            # 高通 9008 紧急下载
    MTK_BROM = "mtk_brom"            # 联发科 BROM
    MTK_PRELOADER = "mtk_preloader"  # 联发科 Preloader
    ODIN = "odin"                    # 三星 Download/Odin
    FLASHMODE = "flashmode"          # 索尼 Flashmode 等
    UNKNOWN = "unknown"


class Route(Enum):
    WINUSB_PASSTHROUGH = "winusb"    # WinUSB 直通（INF 绑系统 WinUSB）
    VIRTUAL_COM = "virtual_com"      # 虚拟 COM（CDC ACM 合规时）
    HOST_PROXY = "host_proxy"        # 宿主代理（客户机侧虚拟 COM 呈现）
    PENDING = "pending"              # 未判定，不绑定不直通


class Verification(Enum):
    UNVERIFIED = "unverified"              # 只有表里有，没抓过描述符
    DESCRIPTOR_ONLY = "descriptor-only"    # 抓过描述符对上，没握手
    HANDSHAKE = "handshake"                # 协议握手通过，没真刷
    FLASH_TESTED = "flash-tested"          # 真机刷机全流程实测过

    @property
    def can_claim_usable(self) -> bool:
        """只有握手及以上才许对外说「可用」；以下只能说识别到疑似。"""
        return self in (Verification.HANDSHAKE, Verification.FLASH_TESTED)


class Engine(Enum):
    # 三引擎统一口径：与 safety/launch/compatdb/router/basedrv 同名同值
    NATIVE_ARM64_VM = "native_arm64_vm"  # Root+硬件虚拟化 Win ARM64
    QEMU_X86 = "qemu_x86"                # 免 Root QEMU 真 Windows（x64 实验标）
    WINE_AUX = "wine_aux"                # Wine 辅助，无内核/驱动层


# 驱动文案按引擎分（与 safety/ 同口径，UI 直接引用不另写一份）
DRIVER_COPY = {
    Engine.NATIVE_ARM64_VM: "原生引擎仅支持已实测的 ARM64 驱动，未测设备不承诺。",
    Engine.QEMU_X86: "完整驱动归真虚拟机：x86/x64 内核驱动在此引擎安装。",
    Engine.WINE_AUX: "Wine 辅助不承诺驱动，刷机类工具请进真 Windows 使用。",
}


@dataclass(frozen=True)
class ModeEntry:
    """mode-table 一条：一个 VID/PID 一个模式一条路线一档验证。"""
    vid: str
    pid: str
    mode: DeviceMode
    route: Route
    verification: Verification = Verification.UNVERIFIED
    vendor_label: str = ""                 # 人话厂商/设备名（展示用）
    transitions: tuple = ()                # 刷机中可能迁移到的模式
    notes: str = ""

    def __post_init__(self):
        object.__setattr__(self, "vid", normalize_hex4(self.vid, "vid"))
        object.__setattr__(self, "pid", normalize_hex4(self.pid, "pid"))
        if self.mode is DeviceMode.UNKNOWN:
            raise ValueError("模式表条目不许登记 unknown，未知设备不入表")
        if self.route is Route.PENDING:
            raise ValueError("模式表条目路线不许 pending，判定不了先不登记")

    @property
    def key(self) -> tuple:
        return (self.vid, self.pid)


# 种子表：公开常识 VID/PID，verification 一律 unverified，
# 真机抓描述符核对前不许宣称可用（见模块头）。
SEED_ENTRIES = (
    ModeEntry("18d1", "4ee1", DeviceMode.ADB, Route.WINUSB_PASSTHROUGH,
              vendor_label="Google/Pixel adb",
              transitions=(DeviceMode.FASTBOOT,)),
    ModeEntry("18d1", "4ee0", DeviceMode.FASTBOOT, Route.WINUSB_PASSTHROUGH,
              vendor_label="Google/Pixel fastboot",
              transitions=(DeviceMode.ADB,)),
    ModeEntry("05c6", "9008", DeviceMode.EDL_9008, Route.HOST_PROXY,
              vendor_label="高通 9008 EDL",
              notes="qcusbser 无 ARM64，走宿主代理+虚拟 COM 呈现"),
    ModeEntry("0e8d", "0003", DeviceMode.MTK_BROM, Route.HOST_PROXY,
              vendor_label="联发科 BROM",
              transitions=(DeviceMode.MTK_PRELOADER,),
              notes="先抓描述符判 CDC ACM 合规，合规改虚拟 COM"),
    ModeEntry("0e8d", "2000", DeviceMode.MTK_PRELOADER, Route.HOST_PROXY,
              vendor_label="联发科 Preloader",
              transitions=(DeviceMode.MTK_BROM,),
              notes="先抓描述符判 CDC ACM 合规，合规改虚拟 COM"),
    ModeEntry("04e8", "685d", DeviceMode.ODIN, Route.WINUSB_PASSTHROUGH,
              vendor_label="三星 Download/Odin",
              notes="与 Heimdall 同接口互斥，同一时刻只绑一个"),
    ModeEntry("0fce", "adde", DeviceMode.FLASHMODE, Route.WINUSB_PASSTHROUGH,
              vendor_label="索尼 Flashmode"),
    ModeEntry("0fce", "b00b", DeviceMode.FASTBOOT, Route.WINUSB_PASSTHROUGH,
              vendor_label="索尼 fastboot",
              transitions=(DeviceMode.FLASHMODE,)),
)


@dataclass(frozen=True)
class DescriptorHints:
    """平台层抓到的描述符线索（只含判定字段，不含序列号）。"""
    interface_classes: tuple = ()   # 接口类代码，如 (0x02, 0x0a) 为 CDC
    cdc_acm_compliant: bool | None = None  # None=还没判，不假装合规

    @property
    def looks_like_cdc(self) -> bool:
        return 0x02 in self.interface_classes or 0x0a in self.interface_classes


@dataclass(frozen=True)
class ModeAssessment:
    """一次模式判定：模式、路线、验证档、人话结论与下一步。"""
    known: bool
    mode: DeviceMode
    route: Route
    verification: Verification
    claim: str                 # 对外可说的话（受 verification 约束）
    next_step: str
    entry: ModeEntry | None = None

    @property
    def bindable(self) -> bool:
        """未知/待判定不绑定；已知模式才进授权与绑定流程。"""
        return self.known and self.route is not Route.PENDING


class ModeTable:
    """设备模式表：登记防冲突、查询出判定，升级验证档要留痕。"""

    def __init__(self, entries=SEED_ENTRIES):
        self._by_key: dict = {}
        for e in entries:
            self.register(e)

    def register(self, entry: ModeEntry) -> None:
        old = self._by_key.get(entry.key)
        if old is not None and old != entry:
            raise ValueError(
                f"VID/PID {entry.vid}:{entry.pid} 已登记为 "
                f"{old.mode.value}/{old.route.value}，冲突条目拒绝登记")
        self._by_key[entry.key] = entry

    def __len__(self) -> int:
        return len(self._by_key)

    def assess(self, vid: str, pid: str,
               hints: DescriptorHints | None = None) -> ModeAssessment:
        vid = normalize_hex4(vid, "vid")
        pid = normalize_hex4(pid, "pid")
        entry = self._by_key.get((vid, pid))
        if entry is None:
            return ModeAssessment(
                known=False, mode=DeviceMode.UNKNOWN, route=Route.PENDING,
                verification=Verification.UNVERIFIED,
                claim=f"识别到未知 USB 设备 {vid}:{pid}，未判定不直通。",
                next_step="抓描述符后登记模式表，或在 Windows 里自行处理。")
        route = entry.route
        next_step = "按路线进授权与绑定。"
        # MTK：描述符判 CDC ACM 合规才走虚拟 COM，否则宿主代理
        if entry.mode in (DeviceMode.MTK_BROM, DeviceMode.MTK_PRELOADER):
            if hints is not None and hints.cdc_acm_compliant:
                route = Route.VIRTUAL_COM
                next_step = "CDC ACM 合规，走虚拟 COM。"
            elif hints is not None and hints.cdc_acm_compliant is False:
                route = Route.HOST_PROXY
                next_step = "CDC ACM 不合规，转宿主代理。"
            else:
                next_step = "先抓描述符判 CDC ACM 合规，再定虚拟 COM/宿主代理。"
        if entry.verification.can_claim_usable:
            claim = f"{entry.vendor_label or entry.mode.value} 已实测可用。"
        else:
            claim = (f"识别到疑似{entry.vendor_label or entry.mode.value}"
                     f"（{entry.verification.value}），未实测不承诺可用。")
        return ModeAssessment(
            known=True, mode=entry.mode, route=route,
            verification=entry.verification, claim=claim,
            next_step=next_step, entry=entry)

    def upgrade_verification(self, vid: str, pid: str,
                             level: Verification) -> ModeEntry:
        """验证档只许逐档升、不许跳档不许降（防灌水，与 compatdb 同精神）。"""
        key = (normalize_hex4(vid, "vid"), normalize_hex4(pid, "pid"))
        entry = self._by_key.get(key)
        if entry is None:
            raise ValueError(f"{key[0]}:{key[1]} 未登记，不能升级验证档")
        order = list(Verification)
        if order.index(level) != order.index(entry.verification) + 1:
            raise ValueError(
                f"验证档须逐档升：当前 {entry.verification.value}，"
                f"不能直接到 {level.value}")
        upgraded = ModeEntry(
            entry.vid, entry.pid, entry.mode, entry.route, level,
            entry.vendor_label, entry.transitions, entry.notes)
        self._by_key[key] = upgraded
        return upgraded


def route_allowed_on_engine(route: Route, engine: Engine) -> tuple:
    """路线×引擎可用性：(是否可用, 人话原因)。驱动文案按引擎分。"""
    if route is Route.PENDING:
        return False, "设备未判定路线，不绑定。"
    if engine is Engine.WINE_AUX:
        return False, DRIVER_COPY[engine]
    if engine is Engine.NATIVE_ARM64_VM and route is Route.HOST_PROXY:
        # 宿主代理本身与引擎无关，但客户机侧虚拟 COM 驱动须已测
        return True, "宿主代理可用；原生引擎仅已测 ARM64 驱动，未测不承诺。"
    return True, DRIVER_COPY[engine]


# ------------------------------------------------------------ 授权与绑定
class AuthDecision(Enum):
    AUTO = "auto"    # 自动授权，不弹框
    ASK = "ask"      # 弹授权让用户确认
    DENY = "deny"    # 不授权（未知设备/路线待判定）


@dataclass(frozen=True)
class AuthAssessment:
    decision: AuthDecision
    reason: str
    guide_set_default: bool = False  # 是否引导设为默认处理应用


def decide_authorization(assessment: ModeAssessment,
                         remembered_owner: str | None,
                         current_owner: str,
                         is_default_handler: bool) -> AuthAssessment:
    """自动授权判定：记住归属+默认处理应用才自动，其余问用户。

    未知设备永不自动授权；归属记的是别的环境时必须问（防抢设备）。
    """
    if not assessment.bindable:
        return AuthAssessment(AuthDecision.DENY,
                              "未知设备/路线待判定，不授权不直通。")
    if remembered_owner is not None and remembered_owner != current_owner:
        return AuthAssessment(
            AuthDecision.ASK,
            f"该端口设备此前归属「{remembered_owner}」，换环境须确认。")
    if remembered_owner == current_owner and is_default_handler:
        return AuthAssessment(AuthDecision.AUTO,
                              "已记住归属且为默认处理应用，自动授权。")
    if remembered_owner == current_owner:
        return AuthAssessment(
            AuthDecision.ASK, "已记住归属，但还不是默认处理应用。",
            guide_set_default=True)
    return AuthAssessment(AuthDecision.ASK, "首次接入该端口设备，请确认授权。")


@dataclass
class Binding:
    """记住的归属：按物理端口记，模式迁移时同端口沿用。"""
    port_id: str               # 物理端口路径（平台层注入，如 usb 路径）
    owner: str                 # 归属环境 id
    last_mode: DeviceMode
    remembered_at_ms: int


class BindingStore:
    """归属记忆：记住可清除（设置里清，UI 两页口径不新增入口）。"""

    def __init__(self):
        self._by_port: dict = {}

    def remember(self, port_id: str, owner: str, mode: DeviceMode,
                 now_ms: int) -> Binding:
        if not port_id:
            raise ValueError("port_id 不能为空（绑定按物理端口）")
        b = Binding(port_id, owner, mode, now_ms)
        self._by_port[port_id] = b
        return b

    def owner_of(self, port_id: str) -> str | None:
        b = self._by_port.get(port_id)
        return b.owner if b else None

    def get(self, port_id: str) -> Binding | None:
        return self._by_port.get(port_id)

    def clear(self, port_id: str) -> bool:
        """清除单个端口归属；不存在返回 False 不报错。"""
        return self._by_port.pop(port_id, None) is not None

    def clear_all(self) -> int:
        n = len(self._by_port)
        self._by_port.clear()
        return n

    def __len__(self) -> int:
        return len(self._by_port)


# ------------------------------------------------------------ 迁移状态机
class SessionState(Enum):
    DETACHED = "detached"                    # 无设备
    ATTACHED = "attached"                    # 已接入未授权
    AUTHORIZED = "authorized"                # 已授权未绑定客户机
    BOUND = "bound"                          # 已绑定客户机使用中
    REENUMERATING = "reenumerating"          # 预期模式迁移，等重枚举


@dataclass(frozen=True)
class TransitionResult:
    ok: bool
    state: SessionState
    reason: str
    auto_rebind: bool = False   # 重枚举后是否免弹授权自动重绑


class DeviceSession:
    """单物理端口的设备会话：接入→授权→绑定，迁移重枚举自动重绑。

    刷机中途设备换模式会先断开再以新 VID/PID 出现：绑定中
    调用 expect_migration 标记预期，窗口内同端口重接入且新
    模式在预期清单（或模式表 transitions）内 → 自动重绑不
    重复弹授权；超时或非预期拔出 → 回 DETACHED 明示，不
    假装还在。归属记忆在 BindingStore 里独立保留。
    """

    def __init__(self, port_id: str, table: ModeTable,
                 store: BindingStore, owner: str):
        if not port_id:
            raise ValueError("port_id 不能为空（会话按物理端口）")
        self.port_id = port_id
        self.table = table
        self.store = store
        self.owner = owner
        self.state = SessionState.DETACHED
        self.assessment: ModeAssessment | None = None
        self._expected_modes: tuple = ()
        self._migration_deadline_ms: int | None = None

    def _fail(self, reason: str) -> TransitionResult:
        return TransitionResult(False, self.state, reason)

    def attach(self, vid: str, pid: str, now_ms: int,
               hints: DescriptorHints | None = None,
               is_default_handler: bool = False) -> TransitionResult:
        if self.state is SessionState.REENUMERATING:
            return self._reattach(vid, pid, now_ms, hints)
        if self.state is not SessionState.DETACHED:
            return self._fail(f"当前状态 {self.state.value}，不能重复接入。")
        self.assessment = self.table.assess(vid, pid, hints)
        if not self.assessment.bindable:
            self.state = SessionState.ATTACHED
            return TransitionResult(
                True, self.state,
                self.assessment.claim + self.assessment.next_step)
        auth = decide_authorization(
            self.assessment, self.store.owner_of(self.port_id),
            self.owner, is_default_handler)
        if auth.decision is AuthDecision.AUTO:
            self.state = SessionState.AUTHORIZED
            return TransitionResult(True, self.state, auth.reason)
        self.state = SessionState.ATTACHED
        return TransitionResult(True, self.state, auth.reason)

    def authorize(self, granted: bool, now_ms: int,
                  remember: bool = True) -> TransitionResult:
        if self.state is not SessionState.ATTACHED:
            return self._fail(f"当前状态 {self.state.value}，无待授权设备。")
        if self.assessment is None or not self.assessment.bindable:
            return self._fail("未知设备不授权不直通。")
        if not granted:
            self.state = SessionState.DETACHED
            self.assessment = None
            return TransitionResult(True, self.state, "用户拒绝授权，已断开。")
        if remember:
            self.store.remember(self.port_id, self.owner,
                                self.assessment.mode, now_ms)
        self.state = SessionState.AUTHORIZED
        return TransitionResult(True, self.state, "已授权。")

    def bind(self) -> TransitionResult:
        if self.state is not SessionState.AUTHORIZED:
            return self._fail(f"当前状态 {self.state.value}，未授权不能绑定。")
        self.state = SessionState.BOUND
        return TransitionResult(
            True, self.state,
            f"已按 {self.assessment.route.value} 路线绑定客户机。")

    def expect_migration(self, now_ms: int,
                         expected_modes: tuple = ()) -> TransitionResult:
        """刷机工具将触发模式切换前调用：标记预期断开与目标模式。"""
        if self.state is not SessionState.BOUND:
            return self._fail(f"当前状态 {self.state.value}，不在绑定中使用。")
        modes = tuple(expected_modes)
        if not modes and self.assessment.entry is not None:
            modes = self.assessment.entry.transitions
        self._expected_modes = modes
        self._migration_deadline_ms = now_ms + REENUMERATION_WINDOW_MS
        self.state = SessionState.REENUMERATING
        return TransitionResult(
            True, self.state,
            "预期模式迁移，等设备重枚举（窗口内自动重绑）。")

    def _reattach(self, vid: str, pid: str, now_ms: int,
                  hints: DescriptorHints | None) -> TransitionResult:
        if (self._migration_deadline_ms is not None
                and now_ms > self._migration_deadline_ms):
            self.state = SessionState.DETACHED
            self.assessment = None
            self._expected_modes = ()
            return TransitionResult(
                False, self.state,
                "重枚举超时，设备未回来；归属记忆保留，重新接入再授权。")
        new = self.table.assess(vid, pid, hints)
        if not new.bindable:
            return self._fail(new.claim + "仍在等预期设备重枚举。")
        if self._expected_modes and new.mode not in self._expected_modes:
            return self._fail(
                f"重枚举为 {new.mode.value}，不在预期迁移清单内，不自动重绑。")
        self.assessment = new
        self._expected_modes = ()
        self._migration_deadline_ms = None
        self.store.remember(self.port_id, self.owner, new.mode, now_ms)
        self.state = SessionState.BOUND
        return TransitionResult(
            True, self.state,
            f"模式迁移到 {new.mode.value}，同端口自动重绑。",
            auto_rebind=True)

    def detach(self, now_ms: int) -> TransitionResult:
        """非预期拔出：明示断开，不假装还在；归属记忆保留。"""
        if self.state is SessionState.DETACHED:
            return self._fail("本来就没有设备接入。")
        was = self.state
        self.state = SessionState.DETACHED
        self.assessment = None
        self._expected_modes = ()
        self._migration_deadline_ms = None
        note = "迁移等待中拔出" if was is SessionState.REENUMERATING else "设备已拔出"
        return TransitionResult(True, self.state, note + "，归属记忆保留。")

    def diagnostic_summary(self) -> dict:
        """诊断包字段：只记 VID/PID/模式/路线/验证档，不记序列号。"""
        a = self.assessment
        return {
            "port_id": self.port_id,
            "state": self.state.value,
            "mode": a.mode.value if a else None,
            "route": a.route.value if a else None,
            "verification": a.verification.value if a else None,
            "vid_pid": (f"{a.entry.vid}:{a.entry.pid}"
                        if a and a.entry else None),
        }
