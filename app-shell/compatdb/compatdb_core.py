#!/usr/bin/env python3
"""栖境Win 兼容数据库核心逻辑原型（纯逻辑，未真机验证）。

Python 原型（纯标准库），与 app-shell 现有模块一致；无平台
调用、不联网、不碰真实文件，时间戳由调用方注入，移植
Kotlin 时按类/枚举 1:1 翻译（见 README 对照表）。枚举值
与 safety/safety_core.py 对齐（引擎/架构同名同值），但本
模块不跨目录 import，移植时两边共用同一套枚举定义。

对应口径（2026-12-28 定，docs/COMPATIBILITY.md）：
- 一条记录 = 一个软件 × 一个版本 × 一个引擎档位 × 一次
  实测；徽章组合另含机型与 Windows 版本，必填机型、
  引擎、Win 版本、结论、限制、日期、证据。
- 预测与实测分开存、分开显示，实测永远优先：预测再新、
  结论再好，也不能盖过任何一条已审核实测；实测回填
  后同组合预测自动标被取代。未测试只标未测试，不显示
  不支持、不推测成结论。
- 已测可用须完成核心动作（只打开主界面不算）；部分
  可用须写清限制；不支持须定位原因。超过 90 天、同
  组合结论冲突的实测转「待复测」，不继续当可用承诺。
- x64 标「实验」展示、不作卖点、未实测不进承诺名单；
  驱动文案按引擎分（原生仅已测、完整归真虚拟机、
  Wine 不承诺驱动），内核驱动架构定死引擎。
- 未知 exe（不在兼容清单内）仅提醒不隔离，默认焦点
  「取消」（零副作用，7455Muse 裁决 2026-12-28），
  「先快照」是推荐按钮非默认焦点；运行结果可回填
  兼容表，审核通过后才进兼容清单。
- 审核防灌水：提交一律进待审、无自动通过；审核人
  不是测试人；同指纹去重；同组合异结论标冲突待
  复测，不静默覆盖；降级/取代保留历史不删记录。

本模块只做记录、查询判定与审核状态机，不解析 PE、
不算哈希、不起引擎；exe 哈希/架构/驱动需求由平台层
（router/exe_router.py 等）解析后注入。未真机验证。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_DAY_MS = 24 * 3600 * 1000

# 实测保鲜期：超过转待复测（docs/COMPATIBILITY.md 90 天）
STALE_AFTER_MS = 90 * _DAY_MS
# 防灌水限额（单测试人）：待审上限与 24h 提交上限
MAX_PENDING_PER_TESTER = 5
MAX_SUBMISSIONS_PER_DAY = 10
# 未知 exe 提醒口径（与 safety 一致）：默认焦点取消、
# 先快照为推荐非默认焦点、仅提醒不隔离
UNKNOWN_EXE_DEFAULT_FOCUS = "cancel"
UNKNOWN_EXE_RECOMMENDED = "snapshot_first"
UI_PAGES = ("home", "settings")   # 兼容结果只在首页卡/设置里展示，不新增 Tab

_PLACEHOLDERS = {"", "unknown", "test", "xxx", "待定", "未知", "无", "none", "n/a"}
# 只打开主界面不算完成核心动作（docs 口径），命中即打回
_SHALLOW_ACTIONS = ("打开主界面", "能打开", "启动成功", "打开成功", "能启动")


class ExeArch(Enum):
    X86 = "x86"
    X64 = "x64"
    ARM64 = "arm64"
    UNKNOWN = "unknown"      # 解析不出架构：默认真虚拟机（同 safety）


class Engine(Enum):
    NATIVE_ARM64_VM = "native_arm64_vm"  # Root+硬件虚拟化 Win ARM64
    QEMU_X86 = "qemu_x86"                # 免 Root QEMU 真 Windows
    WINE_AUX = "wine_aux"                # Wine 辅助，无内核/驱动层


ENGINE_DRIVER_NOTE = {
    Engine.NATIVE_ARM64_VM: "原生引擎仅承诺已实测的 ARM64 驱动",
    Engine.QEMU_X86: "完整驱动归真虚拟机（x86/x64 内核驱动可装）",
    Engine.WINE_AUX: "Wine 无内核与驱动层，不承诺任何驱动",
}


class Verdict(Enum):
    USABLE = "usable"            # 已测可用：核心动作完成
    PARTIAL = "partial"          # 部分可用：限制写清
    UNSUPPORTED = "unsupported"  # 不支持：实测失败且定位原因
    UNTESTED = "untested"        # 未测试：只标未测试，不推测


class RecordKind(Enum):
    MEASURED = "measured"    # 真机实测（回填/提交均属此类）
    PREDICTED = "predicted"  # 规则/经验预测，未实测，永不盖实测


class ReviewStatus(Enum):
    PENDING = "pending"        # 待审（提交一律先到这里，无自动通过）
    APPROVED = "approved"      # 审核通过，进查询/兼容清单
    REJECTED = "rejected"      # 打回，保留指纹防原样重投
    SUPERSEDED = "superseded"  # 被新实测取代/降级，保留历史不删


class MatchLevel(Enum):
    HASH = "hash"                  # exe 哈希精确命中（最强）
    NAME_VERSION = "name_version"  # 名称+版本+架构命中
    NAME_ONLY = "name_only"        # 只有名称对上（异版本，仅参考）
    ARCH_ONLY = "arch_only"        # 无记录，纯架构规则预测
    NONE = "none"


def normalize_name(name: str) -> str:
    """软件名归一：去 .exe、折叠空白、小写，供匹配与去重。"""
    n = (name or "").strip().casefold()
    if n.endswith(".exe"):
        n = n[:-4]
    return re.sub(r"\s+", " ", n).strip()


def normalize_version(version: str) -> str:
    v = (version or "").strip().casefold()
    return v[1:] if v.startswith("v") and len(v) > 1 and v[1].isdigit() else v


# ------------------------------------------------------------ 记录模型
@dataclass(frozen=True)
class CompatRecord:
    """一条 = 一个软件一个版本一个引擎档位一次实测（或一次预测）。

    构造期只查结构硬错误（哈希格式、必填为空、审核人=
    测试人）；内容质量（核心动作够不够、证据真不真）走
    validate_submission + 人工审核，不在构造期假装能判。
    """
    record_id: str
    software_name: str
    software_version: str
    arch: ExeArch
    engine: Engine
    windows_label: str            # 如 "Windows 11 ARM64" / "Windows 10 x64"
    device_model: str             # 宿主机型（徽章组合必填）
    verdict: Verdict
    kind: RecordKind = RecordKind.MEASURED
    exe_sha256: str = ""          # 有则精确匹配；无则按名称+版本
    exe_name: str = ""
    core_actions: tuple = ()      # 完成的核心动作（可用/部分必填）
    limitations: str = ""         # 限制/失败原因（部分/不支持必填）
    evidence_refs: tuple = ()     # 日志/截图/录屏/Issue 引用（实测必填）
    prediction_basis: str = ""    # 预测依据（预测必填，实测应为空）
    tester_id: str = ""
    reviewer_id: str = ""         # 审核时填；与测试人不得相同
    tested_at_ms: int = 0         # 实测日期（调用方注入）
    submitted_at_ms: int = 0
    needs_kernel_driver: bool = False
    driver_arch: ExeArch | None = None

    def __post_init__(self):
        if not (self.record_id or "").strip():
            raise ValueError("record_id 不能为空")
        if normalize_name(self.software_name) in _PLACEHOLDERS:
            raise ValueError("software_name 不能是占位符")
        if normalize_version(self.software_version) in _PLACEHOLDERS:
            raise ValueError("software_version 不能是占位符")
        if self.exe_sha256:
            if not _SHA256_RE.match(self.exe_sha256):
                raise ValueError("exe_sha256 须为 64 位十六进制或为空")
            object.__setattr__(self, "exe_sha256", self.exe_sha256.lower())
        if self.reviewer_id and self.reviewer_id == self.tester_id:
            raise ValueError("审核人不能是测试人")
        if self.needs_kernel_driver and self.driver_arch in (None, ExeArch.UNKNOWN):
            raise ValueError("需要内核驱动时必须给出驱动架构")
        object.__setattr__(self, "core_actions", tuple(self.core_actions))
        object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))

    @property
    def name_key(self) -> str:
        return normalize_name(self.software_name)

    @property
    def version_key(self) -> str:
        return normalize_version(self.software_version)

    @property
    def combo_key(self) -> tuple:
        """徽章组合：机型 × 引擎 × Win 版本 × 软件版本。"""
        return (self.name_key, self.version_key, self.engine,
                self.windows_label.strip().casefold(),
                self.device_model.strip().casefold())

    @property
    def fingerprint(self) -> str:
        """去重指纹：同测试人同组合同结论同证据原样重投即重复。

        不含 record_id/提交时间/审核人——换个 id 重投也算重复。
        """
        parts = [self.name_key, self.version_key, self.exe_sha256,
                 self.arch.value, self.engine.value,
                 self.windows_label.strip().casefold(),
                 self.device_model.strip().casefold(),
                 self.verdict.value, self.kind.value,
                 "|".join(a.strip() for a in self.core_actions),
                 self.limitations.strip(),
                 "|".join(e.strip() for e in self.evidence_refs),
                 self.tester_id, str(self.tested_at_ms)]
        return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()

    @property
    def experimental(self) -> bool:
        """x64 全档实验标（exe x64 或 Win x64），展示不作卖点。"""
        return self.arch is ExeArch.X64 or "x64" in self.windows_label.casefold()

    def is_stale(self, now_ms: int) -> bool:
        """实测超 90 天转待复测；预测不谈保鲜（本就未实测）。"""
        return (self.kind is RecordKind.MEASURED and self.tested_at_ms > 0
                and now_ms - self.tested_at_ms > STALE_AFTER_MS)

    def display_verdict(self, now_ms: int, conflict: bool = False) -> str:
        """展示结论：预测带「预测」前缀，过期/冲突转待复测。"""
        if self.kind is RecordKind.PREDICTED:
            label = {Verdict.USABLE: "预测可用", Verdict.PARTIAL: "预测部分可用",
                     Verdict.UNSUPPORTED: "预测不支持",
                     Verdict.UNTESTED: "未测试"}[self.verdict]
            return label + "（未实测）" if self.verdict is not Verdict.UNTESTED else label
        if conflict:
            return "待复测（同组合结论冲突）"
        if self.is_stale(now_ms):
            return "待复测（实测超 90 天）"
        return {Verdict.USABLE: "已测可用", Verdict.PARTIAL: "部分可用",
                Verdict.UNSUPPORTED: "不支持", Verdict.UNTESTED: "未测试"}[self.verdict]


# ------------------------------------------------------------ 提交校验
@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    errors: tuple = ()
    warnings: tuple = ()


def validate_submission(record: CompatRecord, now_ms: int) -> ValidationResult:
    """提交内容校验（防灌水第一道）：不过不进待审队列。

    只判结构与口径硬线，不判证据真伪——那是审核人的活；
    校验通过也只是进待审，永不自动通过。
    """
    errors, warnings = [], []
    if record.device_model.strip().casefold() in _PLACEHOLDERS:
        errors.append("机型必填（徽章组合），不能是占位符")
    if record.windows_label.strip().casefold() in _PLACEHOLDERS:
        errors.append("Windows 版本必填，不能是占位符")
    if record.tester_id.strip().casefold() in _PLACEHOLDERS:
        errors.append("测试人必填（审核人须与之不同）")
    if record.submitted_at_ms <= 0:
        errors.append("提交时间必填（调用方注入）")
    # 内核驱动架构定死引擎，填错组合直接打回（同 safety 分流）
    if record.needs_kernel_driver:
        if record.driver_arch is ExeArch.ARM64 and record.engine is not Engine.NATIVE_ARM64_VM:
            errors.append("ARM64 内核驱动只能在原生 ARM64 引擎实测")
        if record.driver_arch in (ExeArch.X86, ExeArch.X64) and record.engine is not Engine.QEMU_X86:
            errors.append("x86/x64 内核驱动只能在 QEMU 真 Windows 实测")
    if record.engine is Engine.WINE_AUX and record.needs_kernel_driver:
        errors.append("Wine 无内核层，不能报驱动实测")

    if record.kind is RecordKind.MEASURED:
        if record.verdict is Verdict.UNTESTED:
            errors.append("实测记录结论不能是未测试（未测不建记录）")
        if record.tested_at_ms <= 0:
            errors.append("实测日期必填")
        elif record.tested_at_ms > now_ms:
            errors.append("实测日期不能在未来")
        if not record.evidence_refs:
            errors.append("实测须附证据（日志/截图/录屏/Issue 引用）")
        if record.verdict in (Verdict.USABLE, Verdict.PARTIAL):
            actions = [a.strip() for a in record.core_actions if a.strip()]
            if not actions:
                errors.append("可用/部分可用须写完成的核心动作")
            elif all(any(s in a for s in _SHALLOW_ACTIONS) and len(a) <= 12
                     for a in actions):
                errors.append("只打开主界面不算完成核心动作")
        if record.verdict in (Verdict.PARTIAL, Verdict.UNSUPPORTED) \
                and not record.limitations.strip():
            errors.append("部分可用须写限制，不支持须定位原因")
        if record.prediction_basis.strip():
            warnings.append("实测记录不应带预测依据，已忽略其预测含义")
        if not record.exe_sha256:
            warnings.append("未附 exe 哈希，只能按名称+版本匹配（同名异包可能误配）")
    else:  # PREDICTED
        if not record.prediction_basis.strip():
            errors.append("预测须写依据（架构/驱动/上游资料），无依据不收")
        if record.evidence_refs:
            warnings.append("预测附了证据引用仍按未实测展示，真测过请改走实测提交")
    return ValidationResult(ok=not errors, errors=tuple(errors),
                            warnings=tuple(warnings))


# ------------------------------------------------------------ 查询判定
@dataclass(frozen=True)
class ExeQuery:
    """一次查询：平台层解析出的 exe 画像（不含文件内容）。"""
    software_name: str = ""
    software_version: str = ""
    exe_sha256: str = ""
    arch: ExeArch = ExeArch.UNKNOWN
    needs_kernel_driver: bool = False
    driver_arch: ExeArch | None = None
    needs_usb_passthrough: bool = False
    prefer_speed: bool = False

    def __post_init__(self):
        if self.exe_sha256:
            if not _SHA256_RE.match(self.exe_sha256):
                raise ValueError("exe_sha256 须为 64 位十六进制或为空")
            object.__setattr__(self, "exe_sha256", self.exe_sha256.lower())
        if self.needs_kernel_driver and self.driver_arch in (None, ExeArch.UNKNOWN):
            raise ValueError("需要内核驱动时必须给出驱动架构")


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
class QueryResult:
    match_level: MatchLevel
    verdict_label: str            # 展示结论（实测/预测/未测试/待复测）
    recommended_engine: Engine | None
    experimental: bool            # x64 实验徽章
    badge: str                    # "" = 不展示徽章
    in_compat_list: bool          # safety 消费：True 才免未知 exe 提醒
    known_unsupported: bool       # 已实测不支持（明示，不假装能跑）
    conflict: bool
    record_ids: tuple             # 依据记录（可追溯到证据）
    reasons: tuple
    driver_note: str
    unknown_exe: bool             # 不在兼容清单内 → 仅提醒不隔离
    default_focus: str = UNKNOWN_EXE_DEFAULT_FOCUS
    recommended_choice: str = UNKNOWN_EXE_RECOMMENDED


def _rule_predict_engine(q: ExeQuery, host: HostCapability):
    """无实测时的规则预测（镜像 safety 分流简化版，标注未实测）。

    返回 (engine|None, basis)。驱动架构定死、USB 连机首选
    QEMU、ARM64 原生首选、x86 兼容优先 QEMU（优先快时
    Wine）、x64 实验、未知架构默认真虚拟机。
    """
    if q.needs_kernel_driver:
        want = (Engine.NATIVE_ARM64_VM if q.driver_arch is ExeArch.ARM64
                else Engine.QEMU_X86)
        basis = f"{q.driver_arch.value} 内核驱动定死引擎"
        return (want if host.engine_available(want) else None), basis
    if q.needs_usb_passthrough:
        want, basis = Engine.QEMU_X86, "USB/COM 连机首选 QEMU fd 直通+宿主代理"
    elif q.arch is ExeArch.ARM64:
        want, basis = Engine.NATIVE_ARM64_VM, "ARM64 exe 原生首选"
        if not host.engine_available(want) and host.wine_available:
            return Engine.WINE_AUX, basis + "，原生不可用 Wine 受限回退"
    elif q.arch is ExeArch.X86 and q.prefer_speed:
        want, basis = Engine.WINE_AUX, "x86 轻量软件优先快，Wine 辅助"
    elif q.arch in (ExeArch.X86, ExeArch.X64):
        want, basis = Engine.QEMU_X86, f"{q.arch.value} exe 兼容优先真 Windows"
    else:
        want, basis = Engine.QEMU_X86, "未知架构默认真虚拟机"
    return (want if host.engine_available(want) else None), basis


_VERDICT_RANK = {Verdict.USABLE: 0, Verdict.PARTIAL: 1,
                 Verdict.UNSUPPORTED: 2, Verdict.UNTESTED: 3}


# ------------------------------------------------------------ 数据库与审核
@dataclass(frozen=True)
class SubmitResult:
    accepted: bool                # 进了待审队列
    status: str                   # pending/duplicate/rejected_validation/rate_limited
    record_id: str
    errors: tuple = ()
    warnings: tuple = ()
    duplicate_of: str = ""
    conflict_with: tuple = ()     # 同组合已通过实测异结论的记录 id


@dataclass(frozen=True)
class ReviewResult:
    ok: bool
    record_id: str
    status: ReviewStatus | None
    reason: str
    superseded_ids: tuple = ()    # 本次审核顺带取代的旧记录


@dataclass(frozen=True)
class AuditEvent:
    action: str                   # submit/approve/reject/supersede/conflict
    record_id: str
    actor_id: str
    at_ms: int
    note: str = ""


class CompatDB:
    """内存版兼容库：提交→待审→审核→查询，历史只增不删。

    持久化/同步由平台层落文件或仓库数据文件；本类只管
    判定与状态机。所有时间由调用方注入（可测）。
    """

    def __init__(self):
        self._records: dict = {}        # record_id -> CompatRecord
        self._status: dict = {}         # record_id -> ReviewStatus
        self._fingerprints: dict = {}   # fingerprint -> record_id
        self.audit: list = []

    # ---- 内部
    def _approved(self, kind: RecordKind | None = None):
        return [r for rid, r in self._records.items()
                if self._status[rid] is ReviewStatus.APPROVED
                and (kind is None or r.kind is kind)]

    def status_of(self, record_id: str) -> ReviewStatus | None:
        return self._status.get(record_id)

    def pending_queue(self) -> tuple:
        return tuple(r for rid, r in self._records.items()
                     if self._status[rid] is ReviewStatus.PENDING)

    def _conflicts_for(self, record: CompatRecord) -> tuple:
        """同徽章组合、已通过实测、结论不同 → 冲突（待复测）。"""
        if record.kind is not RecordKind.MEASURED:
            return ()
        return tuple(r.record_id for r in self._approved(RecordKind.MEASURED)
                     if r.record_id != record.record_id
                     and r.combo_key == record.combo_key
                     and r.verdict is not record.verdict)

    def combo_in_conflict(self, combo_key: tuple) -> bool:
        verdicts = {r.verdict for r in self._approved(RecordKind.MEASURED)
                    if r.combo_key == combo_key}
        return len(verdicts) > 1

    # ---- 提交（防灌水：校验→去重→限额→待审，永不自动通过）
    def submit(self, record: CompatRecord, now_ms: int) -> SubmitResult:
        if record.record_id in self._records:
            return SubmitResult(False, "duplicate", record.record_id,
                                errors=("record_id 已存在",),
                                duplicate_of=record.record_id)
        v = validate_submission(record, now_ms)
        if not v.ok:
            return SubmitResult(False, "rejected_validation",
                                record.record_id, errors=v.errors,
                                warnings=v.warnings)
        dup = self._fingerprints.get(record.fingerprint)
        if dup:
            return SubmitResult(False, "duplicate", record.record_id,
                                errors=("与已有记录指纹相同，原样重投不收",),
                                warnings=v.warnings, duplicate_of=dup)
        mine = [r for r in self._records.values()
                if r.tester_id == record.tester_id]
        pending = sum(1 for r in mine
                      if self._status[r.record_id] is ReviewStatus.PENDING)
        if pending >= MAX_PENDING_PER_TESTER:
            return SubmitResult(False, "rate_limited", record.record_id,
                                errors=(f"待审已达上限 {MAX_PENDING_PER_TESTER}，"
                                        "等审核完再投",), warnings=v.warnings)
        recent = sum(1 for r in mine
                     if now_ms - r.submitted_at_ms < _DAY_MS)
        if recent >= MAX_SUBMISSIONS_PER_DAY:
            return SubmitResult(False, "rate_limited", record.record_id,
                                errors=(f"24 小时提交已达上限 "
                                        f"{MAX_SUBMISSIONS_PER_DAY}",),
                                warnings=v.warnings)
        warnings = list(v.warnings)
        # 同证据刷多个软件：疑似灌水，只警告并留给审核人核
        ev = set(record.evidence_refs)
        if ev and any(r.tester_id == record.tester_id
                      and r.name_key != record.name_key
                      and ev & set(r.evidence_refs) for r in mine):
            warnings.append("同一证据被用于多个软件，疑似灌水，审核须核证据")
        conflicts = self._conflicts_for(record)
        if conflicts:
            warnings.append("同组合已有异结论实测，审核通过后该组合转待复测，"
                            "不静默覆盖旧结论")
        self._records[record.record_id] = record
        self._status[record.record_id] = ReviewStatus.PENDING
        self._fingerprints[record.fingerprint] = record.record_id
        self.audit.append(AuditEvent("submit", record.record_id,
                                     record.tester_id, now_ms))
        return SubmitResult(True, "pending", record.record_id,
                            warnings=tuple(warnings), conflict_with=conflicts)

    # ---- 审核（审核人≠测试人；通过实测顺带取代同组合预测）
    def review(self, record_id: str, reviewer_id: str, approve: bool,
               now_ms: int, note: str = "",
               supersedes: tuple = ()) -> ReviewResult:
        record = self._records.get(record_id)
        if record is None:
            return ReviewResult(False, record_id, None, "记录不存在")
        if self._status[record_id] is not ReviewStatus.PENDING:
            return ReviewResult(False, record_id, self._status[record_id],
                                "不在待审队列，不能重复审核")
        if not reviewer_id.strip() or reviewer_id == record.tester_id:
            return ReviewResult(False, record_id, ReviewStatus.PENDING,
                                "审核人不能是测试人")
        if not approve:
            self._status[record_id] = ReviewStatus.REJECTED
            self.audit.append(AuditEvent("reject", record_id, reviewer_id,
                                         now_ms, note))
            return ReviewResult(True, record_id, ReviewStatus.REJECTED,
                                note or "已打回，保留指纹防原样重投")
        # 取代须显式点名且同软件同版本，防审核顺手抹掉异组合历史
        for sid in supersedes:
            old = self._records.get(sid)
            if old is None or self._status[sid] is not ReviewStatus.APPROVED:
                return ReviewResult(False, record_id, ReviewStatus.PENDING,
                                    f"要取代的 {sid} 不是已通过记录")
            if (old.name_key, old.version_key) != (record.name_key,
                                                   record.version_key):
                return ReviewResult(False, record_id, ReviewStatus.PENDING,
                                    "只能取代同软件同版本的旧记录")
        self._status[record_id] = ReviewStatus.APPROVED
        superseded = list(supersedes)
        # 实测回填闭环：同软件同版本同引擎的预测自动被取代
        if record.kind is RecordKind.MEASURED:
            for r in self._approved(RecordKind.PREDICTED):
                if (r.name_key, r.version_key, r.engine) == \
                        (record.name_key, record.version_key, record.engine):
                    superseded.append(r.record_id)
        for sid in superseded:
            self._status[sid] = ReviewStatus.SUPERSEDED
            self.audit.append(AuditEvent("supersede", sid, reviewer_id,
                                         now_ms, f"被 {record_id} 取代"))
        self.audit.append(AuditEvent("approve", record_id, reviewer_id,
                                     now_ms, note))
        conflict = self.combo_in_conflict(record.combo_key)
        reason = ("已通过；同组合结论冲突，该组合转待复测"
                  if conflict else "已通过，进兼容清单")
        return ReviewResult(True, record_id, ReviewStatus.APPROVED,
                            reason, superseded_ids=tuple(superseded))

    # ---- 回填：未知 exe 运行结果 → 实测提交（审核后才进清单）
    def backfill_run_result(self, *, record_id: str, software_name: str,
                            software_version: str, exe_sha256: str,
                            arch: ExeArch, engine: Engine,
                            windows_label: str, device_model: str,
                            verdict: Verdict, core_actions: tuple,
                            limitations: str, evidence_refs: tuple,
                            tester_id: str, now_ms: int) -> SubmitResult:
        """运行结果回填闭环入口：构造实测记录走同一提交管线。

        回填不绕审核：提交后仍是待审，审核通过前查询仍按
        未知 exe 提醒（默认焦点取消），通过后才免提醒。
        """
        record = CompatRecord(
            record_id=record_id, software_name=software_name,
            software_version=software_version, arch=arch, engine=engine,
            windows_label=windows_label, device_model=device_model,
            verdict=verdict, kind=RecordKind.MEASURED,
            exe_sha256=exe_sha256, core_actions=tuple(core_actions),
            limitations=limitations, evidence_refs=tuple(evidence_refs),
            tester_id=tester_id, tested_at_ms=now_ms,
            submitted_at_ms=now_ms)
        return self.submit(record, now_ms)

    # ---- 查询：实测优先，预测垫底，未测不推测
    def query(self, q: ExeQuery, host: HostCapability,
              now_ms: int) -> QueryResult:
        approved = self._approved()
        name_key = normalize_name(q.software_name)
        version_key = normalize_version(q.software_version)

        def level_of(r: CompatRecord) -> MatchLevel | None:
            if q.exe_sha256 and r.exe_sha256 == q.exe_sha256:
                return MatchLevel.HASH
            if name_key and r.name_key == name_key:
                if version_key and r.version_key == version_key \
                        and (q.arch is ExeArch.UNKNOWN or r.arch is q.arch):
                    return MatchLevel.NAME_VERSION
                return MatchLevel.NAME_ONLY
            return None

        matched = [(level_of(r), r) for r in approved]
        matched = [(lv, r) for lv, r in matched if lv is not None]
        level_rank = {MatchLevel.HASH: 0, MatchLevel.NAME_VERSION: 1,
                      MatchLevel.NAME_ONLY: 2}
        # 实测优先于预测；同级内结论好、更新的靠前
        matched.sort(key=lambda t: (0 if t[1].kind is RecordKind.MEASURED else 1,
                                    level_rank[t[0]],
                                    _VERDICT_RANK[t[1].verdict],
                                    -t[1].tested_at_ms))
        exact = [(lv, r) for lv, r in matched
                 if lv in (MatchLevel.HASH, MatchLevel.NAME_VERSION)]
        measured_exact = [r for _, r in exact if r.kind is RecordKind.MEASURED]

        reasons = []
        conflict = any(self.combo_in_conflict(r.combo_key)
                       for r in measured_exact)
        fresh = [r for r in measured_exact if not r.is_stale(now_ms)]
        usable = [r for r in fresh if r.verdict in (Verdict.USABLE, Verdict.PARTIAL)]
        # 当前宿主真能跑的实测引擎优先推荐；驱动定死时不乱推
        driver_engine = None
        if q.needs_kernel_driver:
            driver_engine = (Engine.NATIVE_ARM64_VM
                             if q.driver_arch is ExeArch.ARM64
                             else Engine.QEMU_X86)
        recommended = None
        best = None
        for r in usable:
            if driver_engine and r.engine is not driver_engine:
                continue
            if host.engine_available(r.engine):
                best, recommended = r, r.engine
                break
        if best is None and usable:
            best = usable[0]
            reasons.append(f"实测可用引擎 {best.engine.value} 当前宿主不可用"
                           "（缺 Root/硬件虚拟化或引擎包未就绪），不假装能跑")
        known_unsupported = bool(fresh) and not usable and not conflict
        in_list = bool(best is not None and recommended is not None
                       and not conflict)
        if in_list:
            reasons.append(f"{best.display_verdict(now_ms)}：{best.software_name} "
                           f"{best.software_version} 在 {best.engine.value} "
                           f"完成核心动作（{best.device_model}，证据 "
                           f"{len(best.evidence_refs)} 条）")
            if best.limitations.strip():
                reasons.append("限制：" + best.limitations.strip())
            verdict_label = best.display_verdict(now_ms)
            match_level = next(lv for lv, r in exact if r is best)
            record_ids = (best.record_id,)
        elif measured_exact:
            top = measured_exact[0]
            verdict_label = top.display_verdict(now_ms, conflict=conflict)
            match_level = next(lv for lv, r in exact if r is top)
            record_ids = tuple(r.record_id for r in measured_exact)
            if conflict:
                reasons.append("同组合实测结论冲突，转待复测；复测回填并"
                               "审核取代旧记录后才恢复承诺")
            elif known_unsupported:
                reasons.append("已实测不支持：" + (top.limitations.strip()
                                                   or "见证据记录"))
            elif top.is_stale(now_ms):
                reasons.append("实测超 90 天转待复测，旧结论只作参考")
            if recommended is None:
                recommended, basis = _rule_predict_engine(q, host)
                if recommended:
                    reasons.append(f"回退预测引擎（未实测）：{basis}")
        else:
            # 无精确实测：预测记录/异版本记录只作参考，结论未测试
            ref = matched[0][1] if matched else None
            verdict_label = "未测试"
            match_level = matched[0][0] if matched else MatchLevel.ARCH_ONLY
            record_ids = (ref.record_id,) if ref else ()
            if ref is not None:
                reasons.append(f"仅有参考记录（{ref.display_verdict(now_ms)}，"
                               f"{ref.software_version}/{ref.engine.value}），"
                               "不等于本版本已测")
            predicted = [r for _, r in exact if r.kind is RecordKind.PREDICTED]
            if predicted and (not driver_engine
                              or predicted[0].engine is driver_engine) \
                    and host.engine_available(predicted[0].engine):
                recommended = predicted[0].engine
                reasons.append("预测推荐引擎（未实测）："
                               + predicted[0].prediction_basis.strip())
            else:
                recommended, basis = _rule_predict_engine(q, host)
                if recommended:
                    reasons.append(f"规则预测引擎（未实测）：{basis}")
            if recommended is None:
                reasons.append("当前宿主条件下无引擎可跑，已明示不假装能跑")
        experimental = q.arch is ExeArch.X64 or bool(
            best and best.experimental) or bool(
            measured_exact and measured_exact[0].experimental)
        badge = "实验" if experimental else ""
        if experimental:
            reasons.append("x64 档标实验展示，不作卖点；未实测不进承诺名单")
        unknown = not in_list
        if unknown and not known_unsupported:
            reasons.append("不在兼容清单内：仅提醒不隔离，默认焦点取消，"
                           "先快照为推荐；运行结果可回填兼容表")
        return QueryResult(
            match_level=match_level, verdict_label=verdict_label,
            recommended_engine=recommended, experimental=experimental,
            badge=badge, in_compat_list=in_list,
            known_unsupported=known_unsupported, conflict=conflict,
            record_ids=record_ids, reasons=tuple(reasons),
            driver_note=ENGINE_DRIVER_NOTE.get(recommended, "")
            if recommended else "",
            unknown_exe=unknown)
