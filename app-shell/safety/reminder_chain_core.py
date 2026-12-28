#!/usr/bin/env python3
"""栖境Win 安全提醒链核心逻辑原型（纯逻辑，未真机验证）。

在 safety_core.ReminderGate（弹不弹判定）之上补齐整条链：
判定 → 弹窗规格（按钮序/默认焦点/推荐/记住勾选）→ 用户
选择（含键盘/返回键/点外关闭）→ 先快照执行计划 → 快照
结果回注（成功才放行、失败二次确认）→ 放行/取消指令 →
决策记录与脱敏诊断摘要；另含多程序排队与 M0-10 验收清单。

对应口径（2026-12-28 定）：
- 未知 exe 仅提醒不隔离（主人拍板）：确认后照常运行，
  本链任何状态都不产生隔离/拦截指令，取消只是本次不运行。
- 默认焦点「取消」（零副作用，7455Muse 裁决）：弹窗打开
  时焦点在取消，回车/空格激活的是当前焦点，返回键/ESC/
  点弹窗外一律等同取消；「先快照再运行」是推荐按钮
  （高亮）但非默认焦点，须用户主动点选才放行。
- 按钮序固定：取消 / 先快照再运行（推荐）/ 仍要运行。
- 快照失败不自动降级直接运行：停在二次确认，默认焦点
  仍是取消，用户明确选「仍要运行」才放行；快照结果
  未核实按失败处理，不假装成功。
- 记住选择只记继续/先快照；取消不记住；快照失败后
  改选仍要运行只放行这一次，不把「继续」写进记住。
- 记录只记哈希/因子/选择/快照结果/时间，不记文件名、
  路径与内容；诊断摘要哈希只给前 12 位。

本模块只做状态机与规格生成，不弹真弹窗、不打真快照、
不运行 exe，未真机验证；弹窗渲染、快照执行、放行执行
由平台层按 instruction() 指令做，结果回注本模块。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from safety_core import (DEFAULT_FOCUS, RECOMMENDED_CHOICE, ExeProfile,
                         PromptAssessment, PromptChoice, ReminderGate)


class ChainState(Enum):
    QUEUED = "queued"                      # 排队等前一个弹窗处理完
    AWAITING_CHOICE = "awaiting_choice"    # 提醒弹窗已出，等用户选
    SNAPSHOTTING = "snapshotting"          # 已选先快照，等快照结果
    SNAPSHOT_FAILED = "snapshot_failed"    # 快照失败，等二次确认
    READY_TO_RUN = "ready_to_run"          # 已放行，平台层可运行
    CANCELLED = "cancelled"                # 本次不运行（终态）


class SnapshotCapability(Enum):
    READY = "ready"              # 快照能力已核实可用
    UNKNOWN = "unknown"          # 没探出来：可点选，失败会再问
    UNAVAILABLE = "unavailable"  # 已核实不可用：按钮禁用明示


class SnapshotOutcome(Enum):
    SUCCESS = "success"
    FAILED = "failed"
    UNKNOWN = "unknown"          # 结果未核实：按失败处理


class InputEvent(Enum):
    ENTER = "enter"              # 激活当前焦点
    SPACE = "space"              # 激活当前焦点
    BACK = "back"                # 返回键：等同取消
    ESCAPE = "escape"            # ESC：等同取消
    TAP_OUTSIDE = "tap_outside"  # 点弹窗外：等同取消


BUTTON_LABELS = {
    PromptChoice.CANCEL: "取消",
    PromptChoice.SNAPSHOT_FIRST: "先快照再运行",
    PromptChoice.CONTINUE: "仍要运行",
}
# 按钮序固定（7455Muse 安全提醒验收清单）：取消在前，
# 推荐的先快照居中，仍要运行在后。
BUTTON_ORDER = (PromptChoice.CANCEL, PromptChoice.SNAPSHOT_FIRST,
                PromptChoice.CONTINUE)


@dataclass(frozen=True)
class ButtonSpec:
    choice: PromptChoice
    label: str
    recommended: bool = False     # 推荐高亮（不抢默认焦点）
    is_default_focus: bool = False
    enabled: bool = True
    disabled_reason: str = ""     # 禁用必须明示原因，不静默消失


@dataclass(frozen=True)
class DialogSpec:
    """平台层照此渲染弹窗；核心逻辑不碰 UI。"""
    title: str
    body: str
    buttons: tuple                # ButtonSpec，序同 BUTTON_ORDER 子集
    default_focus: PromptChoice = DEFAULT_FOCUS
    remember_offered: bool = True
    remember_default: bool = False   # 记住勾选默认不勾
    warnings: tuple = ()

    def button(self, choice: PromptChoice):
        for b in self.buttons:
            if b.choice is choice:
                return b
        return None


@dataclass(frozen=True)
class SnapshotPlan:
    """先快照执行计划：平台层照此打快照，结果回注。"""
    suggested_name: str           # 含时间与哈希前缀，可回溯
    sha256_prefix: str
    capability: SnapshotCapability
    warnings: tuple = ()


def build_dialog(assessment: PromptAssessment,
                 capability: SnapshotCapability) -> DialogSpec:
    """由判定结果生成提醒弹窗规格（仅提醒不隔离）。"""
    warnings = []
    buttons = []
    for choice in BUTTON_ORDER:
        enabled, reason = True, ""
        if choice is PromptChoice.SNAPSHOT_FIRST:
            if capability is SnapshotCapability.UNAVAILABLE:
                enabled = False
                reason = "当前环境快照不可用（已核实），无法先快照"
                warnings.append(
                    "先快照暂不可用：可取消，或选仍要运行"
                    "（无回滚点，风险自担）")
            elif capability is SnapshotCapability.UNKNOWN:
                warnings.append(
                    "快照能力未核实：先试打快照，失败会再问你，"
                    "不会自动直接运行")
        buttons.append(ButtonSpec(
            choice=choice, label=BUTTON_LABELS[choice],
            recommended=choice is RECOMMENDED_CHOICE,
            is_default_focus=choice is DEFAULT_FOCUS,
            enabled=enabled, disabled_reason=reason))
    return DialogSpec(
        title="未知程序提醒",
        body=assessment.prompt_text,
        buttons=tuple(buttons),
        warnings=tuple(warnings))


def build_failure_dialog(outcome: SnapshotOutcome) -> DialogSpec:
    """快照失败二次确认：默认焦点仍取消，不自动降级。"""
    if outcome is SnapshotOutcome.UNKNOWN:
        body = ("快照结果未核实，按没成功处理：还没有回滚点。\n"
                "栖境Win 不会自动降级直接运行；"
                "要运行请明确选「仍要运行」。")
    else:
        body = ("快照没打成功：还没有回滚点。\n"
                "栖境Win 不会自动降级直接运行；"
                "要运行请明确选「仍要运行」，或取消稍后再试。")
    buttons = tuple(ButtonSpec(
        choice=c, label=BUTTON_LABELS[c],
        is_default_focus=c is DEFAULT_FOCUS)
        for c in (PromptChoice.CANCEL, PromptChoice.CONTINUE))
    return DialogSpec(title="快照未成功", body=body, buttons=buttons,
                      remember_offered=False)


class ChainSession:
    """一次未知 exe 运行请求的安全提醒链状态机。

    用法：start() →（弹窗）choose()/press_key()/dismiss()
    →（选先快照）snapshot_result() → instruction() 给平台层。
    决策记录在终态选择落定时经 ReminderGate.resolve 写入，
    快照没出结果前不记「已放行」，避免假记录。
    """

    def __init__(self, gate: ReminderGate, profile: ExeProfile,
                 capability: SnapshotCapability = SnapshotCapability.UNKNOWN,
                 timestamp: int = 0):
        self.gate = gate
        self.profile = profile
        self.capability = capability
        self.created_at = timestamp
        self.state = ChainState.QUEUED
        self.assessment: PromptAssessment | None = None
        self.dialog: DialogSpec | None = None
        self.focused: PromptChoice = DEFAULT_FOCUS
        self.snapshot_plan: SnapshotPlan | None = None
        self.snapshot_id: str | None = None
        self.snapshot_outcome: SnapshotOutcome | None = None
        self.final_choice: PromptChoice | None = None
        self.notices: list = []
        self._pending_remember = False
        self._resolved = False

    # ---- 启动与判定
    def start(self, timestamp: int = 0) -> dict:
        if self.state is not ChainState.QUEUED:
            raise ValueError(f"会话已启动，当前状态 {self.state.value}")
        self.assessment = self.gate.evaluate(self.profile)
        if self.assessment.should_prompt:
            self.dialog = build_dialog(self.assessment, self.capability)
            self.focused = self.dialog.default_focus
            self.state = ChainState.AWAITING_CHOICE
            return self.instruction()
        auto = self.assessment.auto_action
        if auto is PromptChoice.SNAPSHOT_FIRST:
            # 记住的选择是先快照：不弹窗，但快照照打，
            # 失败仍二次确认（记住不绕过失败处理）。
            self.notices.append("已记住先快照，直接打快照不弹窗")
            self._begin_snapshot(timestamp, remember=False)
            return self.instruction()
        self._finish(PromptChoice.CONTINUE, remember=False,
                     timestamp=timestamp)
        return self.instruction()

    # ---- 弹窗交互
    def move_focus(self, choice: PromptChoice) -> None:
        """用户主动移焦点（方向键/点选前）；默认焦点不变。"""
        self._require_dialog()
        if self.dialog.button(choice) is None:
            raise ValueError(f"当前弹窗无此选项: {choice.value}")
        self.focused = choice

    def press_key(self, event: InputEvent, remember: bool = False,
                  timestamp: int = 0) -> dict:
        """键盘/返回键/点外：回车空格激活焦点，其余等同取消。"""
        self._require_dialog()
        if event in (InputEvent.BACK, InputEvent.ESCAPE,
                     InputEvent.TAP_OUTSIDE):
            return self.choose(PromptChoice.CANCEL, timestamp=timestamp)
        btn = self.dialog.button(self.focused)
        if btn is not None and not btn.enabled:
            self.notices.append(
                f"「{btn.label}」不可用：{btn.disabled_reason}")
            return self.instruction()
        return self.choose(self.focused, remember=remember,
                           timestamp=timestamp)

    def dismiss(self, timestamp: int = 0) -> dict:
        """弹窗被系统关闭/进程被杀恢复：等同取消，零副作用。"""
        self._require_dialog()
        self.notices.append("弹窗已关闭，按取消处理，本次不运行")
        return self.choose(PromptChoice.CANCEL, timestamp=timestamp)

    def choose(self, choice: PromptChoice, remember: bool = False,
               timestamp: int = 0) -> dict:
        if self.state is ChainState.AWAITING_CHOICE:
            btn = self.dialog.button(choice)
            if btn is None:
                raise ValueError(f"当前弹窗无此选项: {choice.value}")
            if not btn.enabled:
                raise ValueError(
                    f"「{btn.label}」不可用：{btn.disabled_reason}")
            if choice is PromptChoice.CANCEL:
                if remember:
                    self.notices.append(
                        "取消不记住：下次运行会再次提醒")
                self._finish(choice, remember=False, timestamp=timestamp)
            elif choice is PromptChoice.SNAPSHOT_FIRST:
                self._begin_snapshot(timestamp, remember=remember)
            else:
                self._finish(choice, remember=remember,
                             timestamp=timestamp)
            return self.instruction()
        if self.state is ChainState.SNAPSHOT_FAILED:
            if choice is PromptChoice.SNAPSHOT_FIRST:
                raise ValueError("快照已失败：只能取消或仍要运行，"
                                 "重试快照请重新发起运行")
            if choice is PromptChoice.CANCEL:
                self._finish(choice, remember=False, timestamp=timestamp)
            else:
                if self._pending_remember:
                    self.notices.append(
                        "本次仍要运行只放行这一次，"
                        "不把「继续」写进记住的选择")
                self._finish(choice, remember=False, timestamp=timestamp)
            return self.instruction()
        raise ValueError(f"当前状态 {self.state.value} 不能选择")

    # ---- 快照
    def _begin_snapshot(self, timestamp: int, remember: bool) -> None:
        self._pending_remember = remember
        warnings = []
        if self.capability is SnapshotCapability.UNKNOWN:
            warnings.append("快照能力未核实，失败会二次确认")
        elif self.capability is SnapshotCapability.UNAVAILABLE:
            warnings.append("快照已核实不可用，平台层应直接回报失败")
        self.snapshot_plan = SnapshotPlan(
            suggested_name=f"pre-run-{timestamp}-"
                           f"{self.profile.sha256[:8]}",
            sha256_prefix=self.profile.sha256[:12],
            capability=self.capability,
            warnings=tuple(warnings))
        self.dialog = None
        self.state = ChainState.SNAPSHOTTING

    def snapshot_result(self, outcome: SnapshotOutcome,
                        snapshot_id: str | None = None,
                        timestamp: int = 0) -> dict:
        if self.state is not ChainState.SNAPSHOTTING:
            raise ValueError(f"当前状态 {self.state.value} "
                             f"不在等快照结果")
        self.snapshot_outcome = outcome
        if outcome is SnapshotOutcome.SUCCESS:
            if not snapshot_id or not snapshot_id.strip():
                raise ValueError("快照成功必须给 snapshot_id，"
                                 "没回滚点标识不放行")
            self.snapshot_id = snapshot_id.strip()
            self._finish(PromptChoice.SNAPSHOT_FIRST,
                         remember=self._pending_remember,
                         timestamp=timestamp)
            return self.instruction()
        # 失败/未核实：二次确认，默认焦点取消，不自动降级。
        self.dialog = build_failure_dialog(outcome)
        self.focused = self.dialog.default_focus
        self.state = ChainState.SNAPSHOT_FAILED
        return self.instruction()

    # ---- 终态与指令
    def _finish(self, choice: PromptChoice, remember: bool,
                timestamp: int) -> None:
        if not self._resolved:
            self.gate.resolve(self.profile, choice, remember=remember,
                              timestamp=timestamp)
            self._resolved = True
        self.final_choice = choice
        self.dialog = None
        self.state = (ChainState.CANCELLED
                      if choice is PromptChoice.CANCEL
                      else ChainState.READY_TO_RUN)

    def instruction(self) -> dict:
        """给平台层的当前指令；任何状态都不含隔离动作。"""
        base = {"state": self.state.value,
                "notices": tuple(self.notices)}
        if self.state is ChainState.AWAITING_CHOICE:
            return {**base, "action": "show_dialog",
                    "dialog": self.dialog}
        if self.state is ChainState.SNAPSHOTTING:
            return {**base, "action": "take_snapshot",
                    "plan": self.snapshot_plan}
        if self.state is ChainState.SNAPSHOT_FAILED:
            return {**base, "action": "show_dialog",
                    "dialog": self.dialog}
        if self.state is ChainState.READY_TO_RUN:
            out = {**base, "action": "run",
                   "choice": self.final_choice.value}
            if self.snapshot_id:
                out["rollback_snapshot_id"] = self.snapshot_id
                out["notice"] = "已先打快照，出问题可回滚到运行前"
            else:
                out["notice"] = "照常运行（仅提醒不隔离）"
            return out
        if self.state is ChainState.CANCELLED:
            return {**base, "action": "do_not_run",
                    "notice": "已取消，本次不运行；下次运行会再次提醒"}
        return {**base, "action": "wait"}

    def diagnostic_summary(self) -> dict:
        """脱敏摘要：哈希前缀/因子/状态/选择，无文件名路径。"""
        return {
            "sha256_prefix": self.profile.sha256[:12],
            "factors": self.assessment.factors
            if self.assessment else self.profile.risk_factors,
            "state": self.state.value,
            "final_choice": self.final_choice.value
            if self.final_choice else None,
            "snapshot_outcome": self.snapshot_outcome.value
            if self.snapshot_outcome else None,
            "has_rollback_point": self.snapshot_id is not None,
            "created_at": self.created_at,
        }

    def _require_dialog(self) -> None:
        if self.state not in (ChainState.AWAITING_CHOICE,
                              ChainState.SNAPSHOT_FAILED) \
                or self.dialog is None:
            raise ValueError(f"当前状态 {self.state.value} 无弹窗")


class ReminderQueue:
    """多程序同时请求运行：弹窗一次只出一个，FIFO 排队。

    同哈希重复请求合并到已有会话（不重复弹窗）；前一个
    会话到终态后 promote() 才启动下一个。排队中的会话
    可取消（等同取消，不记记住）。
    """

    def __init__(self, gate: ReminderGate):
        self.gate = gate
        self.active: ChainSession | None = None
        self._pending: list = []     # ChainSession（QUEUED）

    def submit(self, profile: ExeProfile,
               capability: SnapshotCapability =
               SnapshotCapability.UNKNOWN,
               timestamp: int = 0) -> tuple:
        """返回 (session, 是否新建)；同哈希已有会话直接复用。"""
        for s in ([self.active] if self.active else []) + self._pending:
            if s.profile.sha256 == profile.sha256 and s.state not in (
                    ChainState.READY_TO_RUN, ChainState.CANCELLED):
                s.notices.append("同程序已有提醒在处理，合并请求")
                return s, False
        session = ChainSession(self.gate, profile, capability, timestamp)
        if self.active is None or self.active.state in (
                ChainState.READY_TO_RUN, ChainState.CANCELLED):
            self.active = session
            session.start(timestamp=timestamp)
        else:
            self._pending.append(session)
        return session, True

    def promote(self, timestamp: int = 0):
        """活跃会话终态后启动下一个排队会话；无则返回 None。"""
        if self.active is not None and self.active.state not in (
                ChainState.READY_TO_RUN, ChainState.CANCELLED):
            return None
        if not self._pending:
            self.active = None
            return None
        self.active = self._pending.pop(0)
        self.active.start(timestamp=timestamp)
        return self.active

    def cancel_pending(self, sha256: str, timestamp: int = 0) -> bool:
        for s in list(self._pending):
            if s.profile.sha256 == sha256.lower():
                self._pending.remove(s)
                s.state = ChainState.CANCELLED
                s.final_choice = PromptChoice.CANCEL
                s.notices.append("排队中取消，本次不运行")
                return True
        return False

    @property
    def pending_count(self) -> int:
        return len(self._pending)


# ------------------------------------------------------------ M0-10 验收
class CheckResult(Enum):
    UNTESTED = "untested"
    PASSED = "passed"
    FAILED = "failed"


# (id, 名称, 是否必需, 证据要求)；对应里程碑0 M0-10。
ACCEPTANCE_ITEMS = (
    ("prompt_factors", "三因子满足其二弹提醒、单因子不打扰", True,
     "两种画像的弹窗/不弹窗记录"),
    ("default_focus_cancel", "默认焦点取消，回车/返回键不放行", True,
     "弹窗打开直接回车与返回键的录像/日志"),
    ("snapshot_first_rollback", "选先快照再运行有回滚点可回滚", True,
     "snapshot_id 与回滚后状态记录"),
    ("snapshot_fail_no_downgrade", "快照失败不自动降级、二次确认", True,
     "注入快照失败后的弹窗与选择记录"),
    ("compat_list_quiet", "兼容清单内软件不打扰", True,
     "清单内软件直接运行记录"),
    ("remember_and_hash_change", "记住同哈希不弹、哈希变重新提醒", True,
     "同文件两次与改文件后各一次记录"),
    ("cancel_not_remembered", "取消不记住、下次再提醒", True,
     "取消后再次运行弹窗记录"),
    ("record_redacted", "决策记录只含哈希因子选择、无文件名", False,
     "诊断摘要导出样本"),
)


@dataclass
class AcceptanceSession:
    """M0-10 逐项验收记录；未测标未测试，标通过须证据。"""
    results: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)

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
                "必需项全过，可回填里程碑0 M0-10"
                if self.required_all_passed
                else "先处理失败项/补测未测必需项，未测不冒充通过"),
        }
