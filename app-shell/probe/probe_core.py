#!/usr/bin/env python3
"""栖境Win USB fd 直通探针 G0–G5 证据判定核心（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块一致。
本模块只做证据判定：不枚举 USB、不申请授权、不连 QMP、不传
fd、不起进程、不碰真实文件；探针日志/QMP 返回/fd 数/客户机
状态由平台层（host-agent/usb-probe 真机执行后）采集注入，
移植 Kotlin 时按类/枚举 1:1 翻译（见 README 移植对照表）。

门定义以 host-agent/usb-probe/README.md 为准，本模块不改门
标准（里程碑 0 的 M0-11 G0–G2、M0-12 G3、M0-13 G4–G5）：
- 六道门逐门判定，前门不过不进后门；执行序是按钮一先过
  G1，按钮二再连做 G0 握手→G2 getfd→G3 device_add，
  然后 G4 客户机 adb、G5 清理复现。门号不等于执行序。
- 证据四样：探针日志、QMP 记录、设备管理器截图、adb
  输出。缺证据只判「证据不全」，不冒充通过；没探出来的
  信号一律 UNKNOWN，不猜、不当成功。
- G2 防假成功：QMP 返回成功且 QEMU 进程 fd 数恰好 +1
  才算 fd 真带上 ancillary data；成功但 fd 没增加是
  最常见假成功，判失败。
- G3 两种「失败」要分开：没打 fdname 补丁时报属性不
  存在是预期失败、不是探针 bug；客户机未知设备是 INF
  没覆盖、单独记录，不算补丁失败。两者都不算通过，
  后门照样不进。
- G5 泄漏判定不看 closefd（同名必然失败属预期，命名
  fd 已被 device_add 消费），看 fd 数四时点：基线 /
  getfd 后 +1 / device_add 后不回落 / device_del 后
  回基线，不回基线才算泄漏。
- 总判定：G0–G5 全过且第二轮 G1–G4 复现成功才算探针
  通过；任何一门失败记录门号与原因，修完从该门重跑
  不跳门。探针通过只证明 fd 直通闭环，不证明模式
  切换、MTK 时序、自动授权。
- 诊断摘要只记门号/判定/VID-PID 级信息，不记设备
  序列号、IMEI、socket 路径与文件路径。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


# ------------------------------------------------------------ 基础枚举
class TriState(Enum):
    """单项信号三态：没探出来就是 UNKNOWN，不许当成功。"""
    VERIFIED = "verified"    # 已核实成立
    FAILED = "failed"        # 已核实不成立
    UNKNOWN = "unknown"      # 没探出来/没记录


class Gate(Enum):
    G0 = "G0"  # QMP 握手前置
    G1 = "G1"  # USB 授权打开
    G2 = "G2"  # getfd 传 fd
    G3 = "G3"  # device_add 直通进客户机
    G4 = "G4"  # 客户机 adb 连通
    G5 = "G5"  # 清理与第二轮复现


# 执行序（探针按钮流）：按钮一 G1 → 按钮二 G0+G2+G3 → G4 → G5。
# 门号是定义编号，前置关系按执行序判定。
EXECUTION_ORDER = (Gate.G1, Gate.G0, Gate.G2, Gate.G3, Gate.G4, Gate.G5)

# 第二轮复现范围（探针 README 原文：整套 G1–G4 重跑第二轮）；
# G0 握手含在按钮二里，第二轮给了 G0 证据则必须一并通过。
SECOND_ROUND_GATES = (Gate.G1, Gate.G2, Gate.G3, Gate.G4)


class GateVerdict(Enum):
    PASS = "pass"
    FAIL = "fail"
    INCOMPLETE = "incomplete"          # 证据缺失/信号未核实，不能判过
    BLOCKED = "blocked"                # 前门未过，本门不进、不判定
    EXPECTED_FAIL = "expected_fail"    # 预期失败（如 G3 无补丁），非 bug
    INCONCLUSIVE = "inconclusive"      # 单独记录（如未知设备），非补丁失败


class EvidenceKind(Enum):
    """证据四样（探针 README）：缺一总判定不算通过。"""
    PROBE_LOG = "probe_log"                    # 探针日志
    QMP_RECORD = "qmp_record"                  # QMP 记录
    DEVICE_MANAGER_SHOT = "device_manager"     # 设备管理器截图
    ADB_OUTPUT = "adb_output"                  # adb 输出


ALL_EVIDENCE = frozenset(EvidenceKind)


@dataclass(frozen=True)
class GateSpec:
    gate: Gate
    title: str
    milestone: str                    # 里程碑 0 对应单号
    criteria: str                     # 通过标准（与探针 README 对齐）
    evidence: frozenset               # 本门至少要留的证据


GATE_SPECS = {
    Gate.G0: GateSpec(
        Gate.G0, "QMP 握手前置", "M0-11",
        "greeting 出现且 qmp_capabilities 成功、客户机 xHCI 无叹号；"
        "QMP 必须是 Unix socket（TCP 带不了 SCM_RIGHTS）",
        frozenset({EvidenceKind.PROBE_LOG, EvidenceKind.QMP_RECORD})),
    Gate.G1: GateSpec(
        Gate.G1, "USB 授权打开", "M0-11",
        "授权弹窗只出现一次、fd>0 且 VID/PID 一致、接口含 FF/42/01",
        frozenset({EvidenceKind.PROBE_LOG})),
    Gate.G2: GateSpec(
        Gate.G2, "getfd 传 fd", "M0-11",
        "QMP 返回成功且 QEMU 进程 fd 数恰好 +1（防假成功）；"
        "fdname 字母开头",
        frozenset({EvidenceKind.PROBE_LOG, EvidenceKind.QMP_RECORD})),
    Gate.G3: GateSpec(
        Gate.G3, "device_add 直通进客户机", "M0-12",
        "QMP 成功、客户机 5 秒内出现设备、硬件 ID 一致、"
        "WinUSB 绑定无 Code 28/52、info usb 可见；"
        "未知设备单独记录不算补丁失败",
        frozenset({EvidenceKind.PROBE_LOG, EvidenceKind.QMP_RECORD,
                   EvidenceKind.DEVICE_MANAGER_SHOT})),
    Gate.G4: GateSpec(
        Gate.G4, "客户机 adb 连通", "M0-13",
        "adb devices 为 device、shell 回显一致、push 10MB 哈希一致",
        frozenset({EvidenceKind.ADB_OUTPUT})),
    Gate.G5: GateSpec(
        Gate.G5, "清理与第二轮复现", "M0-13",
        "device_del 后设备消失、fd 数回基线（closefd 同名失败属"
        "预期不算泄漏）；第二轮 G1–G4 全过；拔线明确报错不崩溃",
        frozenset({EvidenceKind.PROBE_LOG, EvidenceKind.QMP_RECORD,
                   EvidenceKind.ADB_OUTPUT})),
}


# ------------------------------------------------------------ fdname 校验
# monitor_add_fd 拒绝数字开头名（与裸 fd 语法冲突），探针
# getFd/deviceAdd/closeFd 均先校验、数字开头直接抛错不发命令。
_FDNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]{0,63}$")
DEFAULT_FDNAME = "usbprobe0"


def validate_fdname(fdname) -> bool:
    """fdname 合法性：字母开头、字母数字与 _.-、长度 1–64。"""
    return isinstance(fdname, str) and bool(_FDNAME_RE.match(fdname))


# ------------------------------------------------------------ fd 数四时点
@dataclass(frozen=True)
class FdCounts:
    """QEMU 进程 fd 数四时点（宿主侧 ls /proc/<pid>/fd | wc -l）。

    None = 该时点没记录，不许拿别的时点冒充。
    """
    baseline: int | None = None          # getfd 前基线
    after_getfd: int | None = None       # getfd 后，应为基线 +1
    after_device_add: int | None = None  # device_add 后，不回落
    after_device_del: int | None = None  # device_del 后，应回基线

    def __post_init__(self):
        for name in ("baseline", "after_getfd",
                     "after_device_add", "after_device_del"):
            v = getattr(self, name)
            if v is not None and (not isinstance(v, int)
                                  or isinstance(v, bool) or v < 0):
                raise ValueError(f"fd 数 {name} 必须是非负整数或 None: {v!r}")


@dataclass(frozen=True)
class FdAssessment:
    getfd_delta: int | None        # after_getfd - baseline，没记录为 None
    add_held: TriState             # device_add 后 fd 是否仍被持有（不回落）
    back_to_baseline: TriState     # device_del 后是否回基线
    leak: TriState                 # VERIFIED=确认泄漏，FAILED=确认没泄漏
    reasons: tuple = ()


def assess_fd_counts(counts: FdCounts) -> FdAssessment:
    """fd 四时点判定：泄漏只看 device_del 后回不回基线。"""
    reasons = []
    delta = None
    if counts.baseline is not None and counts.after_getfd is not None:
        delta = counts.after_getfd - counts.baseline
    if counts.baseline is None or counts.after_device_add is None:
        add_held = TriState.UNKNOWN
    elif counts.after_device_add > counts.baseline:
        add_held = TriState.VERIFIED
    else:
        add_held = TriState.FAILED
        reasons.append("device_add 后 fd 数回落到基线，fd 没被 wrap 持有")
    if counts.baseline is None or counts.after_device_del is None:
        back = TriState.UNKNOWN
        leak = TriState.UNKNOWN
    elif counts.after_device_del == counts.baseline:
        back = TriState.VERIFIED
        leak = TriState.FAILED
    elif counts.after_device_del > counts.baseline:
        back = TriState.FAILED
        leak = TriState.VERIFIED
        reasons.append(
            f"device_del 后 fd 数 {counts.after_device_del} 未回基线 "
            f"{counts.baseline}，判定泄漏")
    else:
        # 低于基线：期间有别的 fd 被关，四时点不可比，不能判泄漏与否
        back = TriState.UNKNOWN
        leak = TriState.UNKNOWN
        reasons.append("device_del 后 fd 数低于基线，四时点不可比，"
                       "须在无其他 fd 变动时重测")
    return FdAssessment(delta, add_held, back, leak, tuple(reasons))


# ------------------------------------------------------------ 各门证据
class QmpTransport(Enum):
    UNIX_SOCKET = "unix"
    TCP = "tcp"            # TCP 带不了 SCM_RIGHTS，G2 必然传不了 fd
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class G0Evidence:
    greeting: TriState = TriState.UNKNOWN
    capabilities_ok: TriState = TriState.UNKNOWN
    guest_xhci_ok: TriState = TriState.UNKNOWN   # 客户机 xHCI 无叹号
    transport: QmpTransport = QmpTransport.UNKNOWN


@dataclass(frozen=True)
class G1Evidence:
    dialog_count: int | None = None       # 授权弹窗次数，应恰好 1
    fd_value: int | None = None           # openDevice 拿到的 fd，应 >0
    vid_pid_match: TriState = TriState.UNKNOWN
    adb_interface_present: TriState = TriState.UNKNOWN  # 接口含 FF/42/01

    def __post_init__(self):
        if self.dialog_count is not None and self.dialog_count < 0:
            raise ValueError("弹窗次数不能为负")
        if self.fd_value is not None and not isinstance(self.fd_value, int):
            raise ValueError("fd 值必须是整数或 None")


@dataclass(frozen=True)
class G2Evidence:
    fdname: str = DEFAULT_FDNAME
    getfd_success: TriState = TriState.UNKNOWN
    fd_counts: FdCounts = field(default_factory=FdCounts)


class G3ErrorKind(Enum):
    NONE = "none"
    PROPERTY_MISSING = "property_missing"  # fdname 属性不存在（无补丁）
    DRIVER_MISSING = "driver_missing"      # usb-host 驱动不存在（libusb 没开）
    OTHER = "other"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class G3Evidence:
    device_add_success: TriState = TriState.UNKNOWN
    appear_seconds: float | None = None    # 客户机出现设备耗时，应 ≤5
    hardware_id_match: TriState = TriState.UNKNOWN
    winusb_bound: TriState = TriState.UNKNOWN
    driver_code: int | None = None         # 设备管理器 Code，28/52 为失败
    info_usb_visible: TriState = TriState.UNKNOWN
    unknown_device: TriState = TriState.UNKNOWN  # 未知设备（INF 没覆盖）
    fdname_patch_present: TriState = TriState.UNKNOWN
    error_kind: G3ErrorKind = G3ErrorKind.UNKNOWN

    def __post_init__(self):
        if self.appear_seconds is not None and self.appear_seconds < 0:
            raise ValueError("设备出现耗时不能为负")
        if self.driver_code is not None and self.driver_code < 0:
            raise ValueError("驱动 Code 不能为负")


class AdbState(Enum):
    DEVICE = "device"
    UNAUTHORIZED = "unauthorized"
    OFFLINE = "offline"
    NOT_FOUND = "not_found"
    UNKNOWN = "unknown"


# G4 push 样本大小：探针 README 定 10MB，证据须按规格留。
PUSH_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class G4Evidence:
    adb_state: AdbState = AdbState.UNKNOWN
    shell_echo_match: TriState = TriState.UNKNOWN
    push_bytes: int | None = None
    push_hash_match: TriState = TriState.UNKNOWN

    def __post_init__(self):
        if self.push_bytes is not None and self.push_bytes < 0:
            raise ValueError("push 字节数不能为负")


class CloseFdResult(Enum):
    SUCCESS = "success"
    EXPECTED_FAILURE = "expected_failure"  # 同名已被消费，属预期
    OTHER_FAILURE = "other_failure"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class G5Evidence:
    device_del_success: TriState = TriState.UNKNOWN
    device_gone: TriState = TriState.UNKNOWN
    fd_counts: FdCounts = field(default_factory=FdCounts)
    closefd_result: CloseFdResult = CloseFdResult.UNKNOWN
    second_round_pass: TriState = TriState.UNKNOWN  # 第二轮 G1–G4（总判定复核）
    fdname_reused_same: TriState = TriState.UNKNOWN  # 第二轮复用同名不换名绕过
    duplicate_name_error: TriState = TriState.UNKNOWN
    unplug_explicit_error: TriState = TriState.UNKNOWN  # 拔线明确报错
    unplug_crashed: TriState = TriState.UNKNOWN         # VERIFIED=崩溃（失败）


_EVIDENCE_TYPES = {
    Gate.G0: G0Evidence, Gate.G1: G1Evidence, Gate.G2: G2Evidence,
    Gate.G3: G3Evidence, Gate.G4: G4Evidence, Gate.G5: G5Evidence,
}


# ------------------------------------------------------------ 单门判定
@dataclass(frozen=True)
class GateResult:
    gate: Gate
    verdict: GateVerdict
    reasons: tuple = ()       # 判定依据（人话）
    missing: tuple = ()       # 缺失/未核实的信号名
    next_steps: tuple = ()    # 失败/不全时的下一步（探针 README 排障口径）
    blocked_by: Gate | None = None

    @property
    def passed(self) -> bool:
        return self.verdict is GateVerdict.PASS


def _combine(gate, required, reasons, next_steps):
    """required: [(信号名, TriState)]。有 FAILED 判失败，
    有 UNKNOWN 判证据不全，全 VERIFIED 才通过。"""
    failed = [n for n, s in required if s is TriState.FAILED]
    missing = tuple(n for n, s in required if s is TriState.UNKNOWN)
    if failed:
        return GateResult(gate, GateVerdict.FAIL,
                          tuple(reasons) + (f"未成立：{'、'.join(failed)}",),
                          missing, tuple(next_steps))
    if missing:
        return GateResult(gate, GateVerdict.INCOMPLETE, tuple(reasons),
                          missing,
                          tuple(next_steps) + ("补齐未核实信号后重判，"
                                                "不许拿推测冒充",))
    return GateResult(gate, GateVerdict.PASS, tuple(reasons), (),
                      tuple(next_steps))


def _assess_g0(ev: G0Evidence) -> GateResult:
    reasons, steps = [], []
    if ev.transport is QmpTransport.TCP:
        return GateResult(
            Gate.G0, GateVerdict.FAIL,
            ("QMP 走 TCP，带不了 SCM_RIGHTS，fd 传不进去",), (),
            ("QMP 改 Unix socket（-qmp unix:<path>,server,nowait），"
             "路径须 PRoot 内外都可见",))
    if ev.transport is QmpTransport.UNKNOWN:
        reasons.append("QMP 传输方式未记录")
    if ev.greeting is TriState.FAILED or ev.capabilities_ok is TriState.FAILED:
        steps.append("连不上查 socket 路径 PRoot 内外可见性和 SELinux")
    if ev.guest_xhci_ok is TriState.FAILED:
        steps.append("客户机 xHCI 有叹号先修启动参数 "
                     "-device qemu-xhci,id=xhci0 与驱动")
    required = [("greeting", ev.greeting),
                ("qmp_capabilities", ev.capabilities_ok),
                ("客户机xHCI无叹号", ev.guest_xhci_ok),
                ("QMP为Unix socket",
                 TriState.VERIFIED if ev.transport is QmpTransport.UNIX_SOCKET
                 else TriState.UNKNOWN)]
    return _combine(Gate.G0, required, reasons, steps)


def _assess_g1(ev: G1Evidence) -> GateResult:
    reasons, steps = [], []
    if ev.dialog_count is None:
        dialog = TriState.UNKNOWN
    elif ev.dialog_count == 1:
        dialog = TriState.VERIFIED
    else:
        dialog = TriState.FAILED
        if ev.dialog_count == 0:
            steps.append("弹窗不出现查 device_filter 与默认处理应用")
        else:
            steps.append("弹窗出现多次查默认处理应用与记住归属，"
                         "同设备应只弹一次")
    if ev.fd_value is None:
        fd_ok = TriState.UNKNOWN
    elif ev.fd_value > 0:
        fd_ok = TriState.VERIFIED
    else:
        fd_ok = TriState.FAILED
        steps.append("fd 为负先修 App 层；openDevice 空多为占用或形态不对")
    if ev.adb_interface_present is TriState.FAILED:
        steps.append("接口列表无 FF/42/01，确认目标设备已开 USB 调试、"
                     "形态是否为 adb")
    required = [("弹窗只出现一次", dialog), ("fd>0", fd_ok),
                ("VID/PID一致", ev.vid_pid_match),
                ("接口含FF/42/01", ev.adb_interface_present)]
    return _combine(Gate.G1, required, reasons, steps)


def _assess_g2(ev: G2Evidence) -> GateResult:
    if not validate_fdname(ev.fdname):
        return GateResult(
            Gate.G2, GateVerdict.FAIL,
            (f"fdname 不合法（须字母开头）：{ev.fdname!r}，"
             "探针应在发命令前抛错",), (),
            ("fdname 改字母开头（如 usbprobe0）后从 G2 重跑",))
    fd = assess_fd_counts(ev.fd_counts)
    reasons = list(fd.reasons)
    steps = []
    if fd.getfd_delta is None:
        delta_state = TriState.UNKNOWN
        steps.append("补记 getfd 前后 QEMU 进程 fd 数"
                     "（ls /proc/<qemu-pid>/fd | wc -l）")
    elif fd.getfd_delta == 1:
        delta_state = TriState.VERIFIED
    elif fd.getfd_delta == 0:
        delta_state = TriState.FAILED
        if ev.getfd_success is TriState.VERIFIED:
            reasons.append("QMP 成功但 fd 数没增加，ancillary data "
                           "没真带上，判定假成功")
        steps.append("查 LocalSocket.setFileDescriptorsForSend 是否真带 "
                     "SCM_RIGHTS、QMP 是否 Unix socket")
    elif fd.getfd_delta > 1:
        delta_state = TriState.UNKNOWN
        reasons.append(f"fd 数增加 {fd.getfd_delta} 不止 1，期间可能有"
                       "其他 fd 变动，四时点不可比")
        steps.append("在无其他 fd 变动时重测 getfd 前后 fd 数")
    else:
        delta_state = TriState.FAILED
        reasons.append("getfd 后 fd 数反而减少，记录不可信或 fd 已被关")
    required = [("getfd QMP成功", ev.getfd_success),
                ("QEMU进程fd数+1", delta_state)]
    return _combine(Gate.G2, required, reasons, steps)


def _assess_g3(ev: G3Evidence) -> GateResult:
    # 预期失败优先识别：无补丁 + 属性不存在，不是探针 bug。
    if ev.error_kind is G3ErrorKind.PROPERTY_MISSING:
        if ev.fdname_patch_present is TriState.FAILED:
            return GateResult(
                Gate.G3, GateVerdict.EXPECTED_FAIL,
                ("QEMU 未打 fdname 补丁，usb-host 无 fdname 属性，"
                 "G3 失败属预期、不是探针 bug",), (),
                ("补丁落地编译后再从 G3 重跑；不跳门先做编排层",))
        return GateResult(
            Gate.G3, GateVerdict.FAIL,
            ("报 fdname 属性不存在，但补丁是否在场未核实/声称在场，"
             "与预期失败对不上",), (),
            ("核对实际运行的 QEMU 二进制是否含 fdname 补丁"
             "（别拿错包/旧包）",))
    if ev.error_kind is G3ErrorKind.DRIVER_MISSING:
        return GateResult(
            Gate.G3, GateVerdict.FAIL,
            ("usb-host 驱动不存在，多为构建没开 libusb 被 auto 静默关掉",),
            (), ("构建开关 --enable-libusb 必开，不要靠 auto；"
                 "见 qemu-pack/fd-patch/build-switches.md",))
    # 未知设备：INF 没覆盖，单独记录，不算补丁失败，也不算通过。
    if ev.unknown_device is TriState.VERIFIED:
        return GateResult(
            Gate.G3, GateVerdict.INCONCLUSIVE,
            ("客户机报未知设备，属 INF 没覆盖该硬件 ID，"
             "单独记录、不算补丁失败",), (),
            ("补 INF 覆盖该 VID/PID 后从 G3 重跑；"
             "记录硬件 ID 进兼容口径",))
    reasons, steps = [], []
    if ev.appear_seconds is None:
        appear = TriState.UNKNOWN
    elif ev.appear_seconds <= 5:
        appear = TriState.VERIFIED
    else:
        appear = TriState.FAILED
        reasons.append(f"客户机 {ev.appear_seconds:g} 秒才出现设备，超 5 秒")
        steps.append("出现又消失/迟到多为 reset 或供电，换带电 Hub 复测")
    if ev.driver_code in (28, 52):
        bound = TriState.FAILED
        reasons.append(f"WinUSB 绑定报 Code {ev.driver_code}")
        steps.append("Code 28 查 INF 覆盖与驱动包，Code 52 查驱动签名")
    elif ev.driver_code == 0:
        bound = TriState.VERIFIED
    else:
        bound = ev.winusb_bound
        if ev.driver_code is not None:
            reasons.append(f"设备管理器 Code {ev.driver_code} 非 0，"
                           "绑定状态以 winusb_bound 信号为准")
    required = [("device_add QMP成功", ev.device_add_success),
                ("客户机5秒内出现设备", appear),
                ("硬件ID一致", ev.hardware_id_match),
                ("WinUSB绑定无Code28/52", bound),
                ("info usb可见", ev.info_usb_visible)]
    return _combine(Gate.G3, required, reasons, steps)


def _assess_g4(ev: G4Evidence) -> GateResult:
    reasons, steps = [], []
    if ev.adb_state is AdbState.DEVICE:
        state = TriState.VERIFIED
    elif ev.adb_state is AdbState.UNKNOWN:
        state = TriState.UNKNOWN
    else:
        state = TriState.FAILED
        if ev.adb_state is AdbState.UNAUTHORIZED:
            steps.append("unauthorized 先在目标设备点允许，"
                         "还不行查 adbkey")
        elif ev.adb_state is AdbState.OFFLINE:
            steps.append("offline 回 G3 查端点/reset，不跳门")
        else:
            steps.append("adb 看不到设备回 G3 查直通与 WinUSB 绑定")
    if ev.push_bytes is None:
        push_size = TriState.UNKNOWN
    elif ev.push_bytes == PUSH_BYTES:
        push_size = TriState.VERIFIED
    else:
        push_size = TriState.UNKNOWN
        reasons.append(f"push 样本 {ev.push_bytes} 字节不是规格 10MB，"
                       "证据不按规格")
        steps.append("按规格 push 10MB 文件并校验哈希后重判")
    if ev.push_hash_match is TriState.FAILED:
        steps.append("push 断开/哈希不一致换带电 Hub 复测再下结论")
    required = [("adb状态device", state),
                ("shell回显一致", ev.shell_echo_match),
                ("push样本10MB", push_size),
                ("push哈希一致", ev.push_hash_match)]
    return _combine(Gate.G4, required, reasons, steps)


def _assess_g5(ev: G5Evidence) -> GateResult:
    reasons, steps = [], []
    fd = assess_fd_counts(ev.fd_counts)
    reasons.extend(fd.reasons)
    if fd.leak is TriState.VERIFIED:
        steps.append("fd 泄漏先修清理路径（device_del 后 libusb_close "
                     "是否真关 wrap 的 fd），修完从 G5 重跑")
    elif fd.back_to_baseline is TriState.UNKNOWN:
        steps.append("补记 fd 数四时点，泄漏判定只看 device_del "
                     "后回不回基线")
    # closefd：同名预期失败不算失败；成功反而要留意是否没被消费。
    if ev.closefd_result is CloseFdResult.EXPECTED_FAILURE:
        reasons.append("closefd 同名失败属预期（命名 fd 已被 "
                       "device_add 消费），不算泄漏")
    elif ev.closefd_result is CloseFdResult.SUCCESS:
        reasons.append("closefd 成功与预期不符：命名 fd 可能没被 "
                       "device_add 消费，核对 G3 是否真直通")
    elif ev.closefd_result is CloseFdResult.OTHER_FAILURE:
        reasons.append("closefd 非预期失败，单独记录日志返回值")
    if ev.duplicate_name_error is TriState.VERIFIED:
        steps.append("第二轮报 fdname 重名说明上一轮 getfd 后没被 "
                     "device_add 消费，先 closefd 清理再重跑，"
                     "不要换名绕过")
    if ev.unplug_crashed is TriState.VERIFIED:
        steps.append("拔线崩溃必须修完再进编排层")
    if ev.second_round_pass is TriState.FAILED:
        steps.append("第二轮失败查 usb_host_reset_state 是否合入")
    required = [("device_del成功", ev.device_del_success),
                ("设备消失", ev.device_gone),
                ("fd数回基线", fd.back_to_baseline),
                ("第二轮G1-G4全过", ev.second_round_pass),
                ("第二轮复用同名fdname", ev.fdname_reused_same),
                ("无fdname重名错误",
                 TriState.FAILED if ev.duplicate_name_error is TriState.VERIFIED
                 else TriState.VERIFIED
                 if ev.duplicate_name_error is TriState.FAILED
                 else TriState.UNKNOWN),
                ("拔线明确报错", ev.unplug_explicit_error),
                ("拔线不崩溃",
                 TriState.FAILED if ev.unplug_crashed is TriState.VERIFIED
                 else TriState.VERIFIED
                 if ev.unplug_crashed is TriState.FAILED
                 else TriState.UNKNOWN)]
    return _combine(Gate.G5, required, reasons, steps)


_ASSESSORS = {Gate.G0: _assess_g0, Gate.G1: _assess_g1, Gate.G2: _assess_g2,
              Gate.G3: _assess_g3, Gate.G4: _assess_g4, Gate.G5: _assess_g5}


def assess_gate(gate: Gate, evidence) -> GateResult:
    """单门判定（不看前置门）。证据类型与门不符直接抛错。"""
    want = _EVIDENCE_TYPES[gate]
    if not isinstance(evidence, want):
        raise ValueError(f"{gate.value} 证据应为 {want.__name__}，"
                         f"收到 {type(evidence).__name__}")
    return _ASSESSORS[gate](evidence)


# ------------------------------------------------------------ 整轮/总判定
@dataclass(frozen=True)
class RoundEvidence:
    round_no: int                       # 1 或 2
    gates: dict = field(default_factory=dict)      # Gate -> 各门证据
    evidence_kinds: frozenset = frozenset()        # 本轮留存的证据四样

    def __post_init__(self):
        if self.round_no not in (1, 2):
            raise ValueError("轮次只认 1/2（第二轮为复现轮）")
        for gate, ev in self.gates.items():
            if not isinstance(ev, _EVIDENCE_TYPES[gate]):
                raise ValueError(f"{gate.value} 证据类型不符")
        if not set(self.evidence_kinds) <= set(EvidenceKind):
            raise ValueError("evidence_kinds 含未知证据类型")


@dataclass(frozen=True)
class RoundResult:
    round_no: int
    results: dict                 # Gate -> GateResult（含 BLOCKED）
    first_blocking: Gate | None   # 执行序上第一道未过的门
    missing_evidence: tuple       # 本轮缺的证据四样（按已判定门汇总）

    @property
    def passed_gates(self) -> tuple:
        return tuple(g for g in EXECUTION_ORDER
                     if g in self.results and self.results[g].passed)


def assess_round(rnd: RoundEvidence,
                 required_gates=EXECUTION_ORDER) -> RoundResult:
    """整轮判定：按执行序逐门，前门未过后门 BLOCKED 不判定。

    没给证据的门判 INCOMPLETE 并挡住后门（不跳门）。
    """
    results = {}
    blocking = None
    for gate in EXECUTION_ORDER:
        if gate not in required_gates and gate not in rnd.gates:
            continue
        if blocking is not None:
            results[gate] = GateResult(
                gate, GateVerdict.BLOCKED,
                (f"前门 {blocking.value} 未过，本门不进、不判定",),
                (), (f"修完从 {blocking.value} 重跑，不跳门",),
                blocked_by=blocking)
            continue
        ev = rnd.gates.get(gate)
        if ev is None:
            results[gate] = GateResult(
                gate, GateVerdict.INCOMPLETE,
                ("本门无证据记录",), ("整门证据",),
                ("真机跑本门并留证据后重判",))
        else:
            results[gate] = assess_gate(gate, ev)
        if not results[gate].passed:
            blocking = gate
    needed = set()
    for gate, res in results.items():
        if res.verdict is not GateVerdict.BLOCKED:
            needed |= set(GATE_SPECS[gate].evidence)
    missing = tuple(sorted((k.value for k in needed - set(rnd.evidence_kinds))))
    return RoundResult(rnd.round_no, results, blocking, missing)


@dataclass(frozen=True)
class ProbeAssessment:
    verdict: GateVerdict          # PASS/FAIL/INCOMPLETE/EXPECTED_FAIL/INCONCLUSIVE
    round1: RoundResult
    round2: RoundResult | None
    rerun_from: Gate | None       # 未过时从哪门重跑
    reasons: tuple = ()
    missing_evidence: tuple = ()  # 证据四样缺失（总判定口径）

    @property
    def passed(self) -> bool:
        return self.verdict is GateVerdict.PASS

    def diagnostic_summary(self) -> dict:
        """脱敏摘要：只记门号/判定/缺失证据，不记序列号与路径。"""
        def gates(rr):
            if rr is None:
                return None
            return {g.value: rr.results[g].verdict.value
                    for g in EXECUTION_ORDER if g in rr.results}
        return {
            "verdict": self.verdict.value,
            "rerun_from": self.rerun_from.value if self.rerun_from else None,
            "round1": gates(self.round1),
            "round2": gates(self.round2),
            "missing_evidence": list(self.missing_evidence),
            "note": "探针通过只证明 fd 直通闭环，不证明模式切换/"
                    "MTK 时序/自动授权",
        }


def assess_probe(round1: RoundEvidence,
                 round2: RoundEvidence | None = None) -> ProbeAssessment:
    """总判定：G0–G5 全过 + 第二轮 G1–G4 复现 + 证据四样齐。

    G5 证据里的 second_round_pass 只作记录，总判定以第二轮
    实际证据复核为准，两边对不上判证据不全不冒充。
    """
    if round1.round_no != 1:
        raise ValueError("round1 必须是第 1 轮")
    if round2 is not None and round2.round_no != 2:
        raise ValueError("round2 必须是第 2 轮")
    r1 = assess_round(round1)
    reasons = []
    if r1.first_blocking is not None:
        gate = r1.first_blocking
        verdict = r1.results[gate].verdict
        # 单门 INCOMPLETE 在总判定仍是证据不全，其余原样上抛
        return ProbeAssessment(verdict, r1, None, gate,
                               (f"第一轮卡在 {gate.value}："
                                f"{GATE_SPECS[gate].title}",),
                               r1.missing_evidence)
    # 第一轮六门全过：证据四样必须齐（G5 已含 adb，汇总即四样）
    missing = tuple(sorted(k.value for k in ALL_EVIDENCE
                           - set(round1.evidence_kinds)))
    if missing:
        return ProbeAssessment(
            GateVerdict.INCOMPLETE, r1, None, None,
            ("六门信号全过但证据四样不齐，不能判探针通过",), missing)
    if round2 is None:
        return ProbeAssessment(
            GateVerdict.INCOMPLETE, r1, None, Gate.G5,
            ("第二轮复现未跑/无证据，总判定不算通过",), ())
    r2 = assess_round(round2, required_gates=SECOND_ROUND_GATES)
    # 第二轮给了 G0 证据则已在 assess_round 内判定（含挡门）
    second_blocking = None
    for gate in EXECUTION_ORDER:
        if gate in r2.results and not r2.results[gate].passed:
            second_blocking = gate
            break
    if second_blocking is not None:
        verdict = r2.results[second_blocking].verdict
        if verdict is GateVerdict.BLOCKED:
            verdict = GateVerdict.FAIL
        return ProbeAssessment(
            verdict, r1, r2, second_blocking,
            (f"第二轮复现卡在 {second_blocking.value}，"
             "查 usb_host_reset_state 合入与 fdname 消费清理",),
            r2.missing_evidence)
    # G5 记录与第二轮实证对账
    g5_ev = round1.gates.get(Gate.G5)
    if isinstance(g5_ev, G5Evidence) and \
            g5_ev.second_round_pass is not TriState.VERIFIED:
        return ProbeAssessment(
            GateVerdict.INCOMPLETE, r1, r2, Gate.G5,
            ("第二轮实证全过，但 G5 记录未标第二轮通过，"
             "记录与实证对不上，先对账再判",), ())
    # fdname 两轮同名（G2 证据对账，不许换名绕过重名）
    g2_r1 = round1.gates.get(Gate.G2)
    g2_r2 = round2.gates.get(Gate.G2)
    if isinstance(g2_r1, G2Evidence) and isinstance(g2_r2, G2Evidence) \
            and g2_r1.fdname != g2_r2.fdname:
        return ProbeAssessment(
            GateVerdict.FAIL, r1, r2, Gate.G2,
            (f"第二轮 fdname 由 {g2_r1.fdname} 换成 {g2_r2.fdname}，"
             "换名绕过不算复现成功",), ())
    reasons.append("G0–G5 全过、第二轮 G1–G4 复现成功、证据四样齐")
    return ProbeAssessment(GateVerdict.PASS, r1, r2, None,
                           tuple(reasons), ())


# ------------------------------------------------------------ 会话状态机
class ProbeSession:
    """逐门记录会话：前门未过不许记后门；失败后从该门重跑，
    重跑清掉该门及执行序之后所有记录（不跳门、不留旧结论）。
    只管第一轮六门，第二轮复现另开 session 或走 assess_probe。
    """

    def __init__(self):
        self._results = {}

    @property
    def results(self) -> dict:
        return dict(self._results)

    @property
    def next_gate(self) -> Gate | None:
        for gate in EXECUTION_ORDER:
            res = self._results.get(gate)
            if res is None or not res.passed:
                return gate
        return None

    @property
    def all_passed(self) -> bool:
        return self.next_gate is None

    def record(self, gate: Gate, evidence) -> GateResult:
        """记录一门证据并判定。越序记录直接抛错。"""
        expect = self.next_gate
        if expect is None:
            raise ValueError("六门已全过，重跑请先 rerun_from 指定门")
        if gate is not expect:
            raise ValueError(
                f"前门未过不进后门：当前应跑 {expect.value}，"
                f"不能先记 {gate.value}")
        result = assess_gate(gate, evidence)
        self._results[gate] = result
        return result

    def rerun_from(self, gate: Gate) -> None:
        """从指定门重跑：清该门及执行序之后的全部记录。"""
        idx = EXECUTION_ORDER.index(gate)
        for g in EXECUTION_ORDER[idx:]:
            self._results.pop(g, None)
