#!/usr/bin/env python3
"""栖境Win 常用软件核心动作判定与 compatdb 回填原型（未真机验证）。

对应里程碑 0 的 M0-14（浏览器下载一个工具或常用软件，装上
并完成一个核心动作，证据归档，结果按一条一版本一档位一
实测回填兼容口径）与 docs/SAMPLE-EVIDENCE-TEMPLATE.md 的
核心动作写法。纯标准库、纯逻辑：不下载、不安装、不运行
目标程序、不登录任何账号、不连 USB；每一步的结果、耗时
与证据引用由平台层/真机实测后注入，本模块只做判定与
回填构造，**未真机验证**。

判定口径（2026-12-28 定）：
- 只打开主界面不算通过：可用须完成该类别的核心动作
  （常用软件安装→登录→收发/打开文件→核心功能；M0-14
  浏览器下载→安装→核心动作；工具箱设备枚举→驱动真正
  工作→握手，只显示驱动安装成功不算）。
- 三态不混：没做/没探出来判证据不全，不冒充失败；
  失败须定位（详情或错误码），定位不了只能写未定位
  并停在证据不全，不猜原因、不硬判不支持。
- 部分可用须核心动作已完成且限制写清；核心动作或
  安装失败且已定位判不支持；写入类动作未另行确认
  只做到只读/握手步并明示停在哪，最高部分可用；
  未授权却报写入已完成一律拦截不回填。
- 刷机/驱动类样本只用备用机；证据脱敏，详情/限制
  命中账号密码、激活密钥、IMEI 等敏感模式拦截回填，
  先脱敏再投。
- 回填走 compatdb 同一提交管线（db.submit），一律
  待审、无自动通过；待审/被打回不进兼容矩阵，审核
  通过的实测才填格；预测不进矩阵、不冒充实测。
  x64 全档实验标。未知 exe 仅提醒不隔离，默认焦点
  「取消」（与 safety/compatdb 一致）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from compatdb_core import (CompatDB, CompatRecord, Engine, ExeArch,
                           RecordKind, ReviewStatus, SubmitResult,
                           Verdict)

UNKNOWN_EXE_DEFAULT_FOCUS = "cancel"
UNKNOWN_EXE_RECOMMENDED = "snapshot_first"
UI_PAGES = ("home", "settings")   # 结果只在首页卡/设置展示，不新增 Tab


class SampleCategory(Enum):
    COMMON = "common"                    # 常用软件（QQ/微信类）
    BROWSER_DOWNLOAD = "browser_download"  # M0-14：浏览器下载工具/软件
    OFFICE = "office"                    # 办公/文档
    TOOLBOX = "toolbox"                  # 工具箱/刷机工具（备用机）
    DRIVER_USB = "driver_usb"            # 驱动/USB 连机（备用机）


class ActionStep(Enum):
    DOWNLOAD = "download"                # 浏览器内下载安装包
    INSTALL = "install"                  # 安装完成
    FIRST_LAUNCH = "first_launch"        # 首次启动到主界面（浅动作）
    LOGIN = "login"                      # 登录成功（只记成败）
    CORE_FUNCTION = "core_function"      # 一个核心功能真完成
    FILE_EXCHANGE = "file_exchange"      # 收发/打开/编辑保存文件
    DEVICE_ENUM = "device_enum"          # 设备枚举出现
    MODE_REENUM = "mode_reenum"          # 模式切换后重枚举
    DRIVER_WORKING = "driver_working"    # 驱动真正工作（非只装上）
    HANDSHAKE = "handshake"              # 只读/握手步完成
    WRITE_ACTION = "write_action"        # 写入类（须另行确认）


STEP_LABEL = {
    ActionStep.DOWNLOAD: "浏览器下载",
    ActionStep.INSTALL: "安装",
    ActionStep.FIRST_LAUNCH: "首次启动",
    ActionStep.LOGIN: "登录",
    ActionStep.CORE_FUNCTION: "核心功能",
    ActionStep.FILE_EXCHANGE: "文件收发/打开编辑",
    ActionStep.DEVICE_ENUM: "设备枚举",
    ActionStep.MODE_REENUM: "模式切换重枚举",
    ActionStep.DRIVER_WORKING: "驱动真正工作",
    ActionStep.HANDSHAKE: "只读握手",
    ActionStep.WRITE_ACTION: "写入动作",
}

# 步骤前置：前置失败后后步报通过属自相矛盾，判冲突不采信
_PREREQ = {
    ActionStep.INSTALL: (ActionStep.DOWNLOAD,),
    ActionStep.FIRST_LAUNCH: (ActionStep.INSTALL,),
    ActionStep.LOGIN: (ActionStep.FIRST_LAUNCH,),
    ActionStep.CORE_FUNCTION: (ActionStep.INSTALL,),
    ActionStep.FILE_EXCHANGE: (ActionStep.INSTALL,),
    ActionStep.DRIVER_WORKING: (ActionStep.DEVICE_ENUM,),
    ActionStep.HANDSHAKE: (ActionStep.DEVICE_ENUM,),
    ActionStep.WRITE_ACTION: (ActionStep.HANDSHAKE,),
}


class Outcome(Enum):
    PASSED = "passed"
    FAILED = "failed"
    NOT_DONE = "not_done"          # 没做（不等于失败）
    UNKNOWN = "unknown"            # 没探出来（不猜、不当失败）
    SKIPPED_GATED = "skipped_gated"  # 门禁停步（如写入未确认）


@dataclass(frozen=True)
class ActionResult:
    """一步实测结果：详情写动作与结果，登录只记成败不记账号。"""
    step: ActionStep
    outcome: Outcome
    detail: str = ""
    duration_ms: int = -1          # -1 = 未记录，不编耗时
    evidence_refs: tuple = ()
    error_code: str = ""

    def __post_init__(self):
        if self.duration_ms < -1:
            raise ValueError("duration_ms 不能小于 -1（-1 表示未记录）")
        object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))

    @property
    def located(self) -> bool:
        """失败是否已定位：有详情或错误码才算，空失败不判不支持。"""
        return bool(self.detail.strip() or self.error_code.strip())


@dataclass(frozen=True)
class ActionPlan:
    """一个样本的核心动作计划：必需步全过才可能可用。"""
    category: SampleCategory
    requires_login: bool = False
    requires_file: bool = False
    requires_mode_switch: bool = False
    write_is_core: bool = False    # 写入是该工具核心目的（未授权最高部分）

    @property
    def spare_device_only(self) -> bool:
        return self.category in (SampleCategory.TOOLBOX,
                                 SampleCategory.DRIVER_USB)

    @property
    def required_steps(self) -> tuple:
        c = self.category
        if c is SampleCategory.COMMON:
            steps = [ActionStep.INSTALL, ActionStep.FIRST_LAUNCH]
            if self.requires_login:
                steps.append(ActionStep.LOGIN)
            if self.requires_file:
                steps.append(ActionStep.FILE_EXCHANGE)
            steps.append(ActionStep.CORE_FUNCTION)
            return tuple(steps)
        if c is SampleCategory.BROWSER_DOWNLOAD:
            return (ActionStep.DOWNLOAD, ActionStep.INSTALL,
                    ActionStep.CORE_FUNCTION)
        if c is SampleCategory.OFFICE:
            return (ActionStep.INSTALL, ActionStep.FILE_EXCHANGE,
                    ActionStep.CORE_FUNCTION)
        if c is SampleCategory.TOOLBOX:
            steps = [ActionStep.INSTALL, ActionStep.DEVICE_ENUM,
                     ActionStep.DRIVER_WORKING, ActionStep.HANDSHAKE]
            if self.requires_mode_switch:
                steps.append(ActionStep.MODE_REENUM)
            return tuple(steps)
        steps = [ActionStep.DEVICE_ENUM, ActionStep.DRIVER_WORKING]
        if self.requires_mode_switch:
            steps.append(ActionStep.MODE_REENUM)
        return tuple(steps)

    @property
    def core_steps(self) -> tuple:
        """决定可用/不支持的核心步（浅动作 FIRST_LAUNCH 不在内）。"""
        c = self.category
        if c in (SampleCategory.COMMON, SampleCategory.BROWSER_DOWNLOAD,
                 SampleCategory.OFFICE):
            return (ActionStep.CORE_FUNCTION,)
        return (ActionStep.DRIVER_WORKING, ActionStep.HANDSHAKE) \
            if c is SampleCategory.TOOLBOX else (ActionStep.DRIVER_WORKING,)


# 敏感模式：命中拦截回填，先脱敏（只报模式名，不回显原文）
_SENSITIVE = (
    ("激活密钥", re.compile(r"\b[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}\b")),
    ("IMEI/长数字标识", re.compile(r"\b\d{15}\b")),
    ("密码赋值", re.compile(r"(?i)(password|passwd|密码)\s*[:=：]\s*\S+")),
    ("令牌赋值", re.compile(r"(?i)(token|api[_-]?key|secret)\s*[:=：]\s*\S+")),
    ("账号赋值", re.compile(r"(账号|用户名|手机号)\s*[:=：]\s*\S+")),
)


def sensitive_hits(text: str) -> tuple:
    return tuple(name for name, pat in _SENSITIVE if pat.search(text or ""))


class AssessmentState(Enum):
    READY = "ready"                # 可回填（verdict 已定）
    INCOMPLETE = "incomplete"      # 证据不全/未定位/冲突，不回填结论
    BLOCKED = "blocked"            # 红线拦截（备用机/写入/脱敏/引擎组合）


@dataclass(frozen=True)
class ActionAssessment:
    state: AssessmentState
    verdict: Verdict | None        # READY 时为 usable/partial/unsupported
    passed_steps: tuple
    failed_steps: tuple
    missing_steps: tuple           # 必需步没做/没探出来
    core_actions: tuple            # 回填用核心动作串（通过步生成）
    limitations: str               # 合成限制（失败/停步/用户填写）
    reasons: tuple
    next_steps: tuple
    total_duration_ms: int         # 已记录耗时之和；无记录为 -1
    experimental: bool = False
    default_focus: str = UNKNOWN_EXE_DEFAULT_FOCUS
    recommended_choice: str = UNKNOWN_EXE_RECOMMENDED

    @property
    def ready(self) -> bool:
        return self.state is AssessmentState.READY


@dataclass(frozen=True)
class RunContext:
    """回填上下文：一条一版本一档位一实测的徽章组合字段。"""
    record_id: str
    software_name: str
    software_version: str
    arch: ExeArch
    engine: Engine
    windows_label: str
    device_model: str
    tester_id: str
    exe_name: str = ""
    exe_sha256: str = ""
    needs_kernel_driver: bool = False
    driver_arch: ExeArch | None = None
    spare_device: bool = False     # 刷机/驱动样本是否在备用机
    write_authorized: bool = False  # 写入类动作是否已另行确认

    @property
    def experimental(self) -> bool:
        return self.arch is ExeArch.X64 or \
            "x64" in self.windows_label.casefold()


def _core_action_strings(results: dict) -> tuple:
    out = []
    for step in ActionStep:        # 按枚举序（流程序）稳定输出
        r = results.get(step)
        if r is None or r.outcome is not Outcome.PASSED:
            continue
        if step is ActionStep.FIRST_LAUNCH:
            continue               # 浅动作不进核心动作串
        text = STEP_LABEL[step] + "完成"
        if r.detail.strip():
            text += "：" + r.detail.strip()
        if r.duration_ms >= 0:
            text += f"（耗时 {r.duration_ms}ms）"
        out.append(text)
    return tuple(out)


def assess_actions(plan: ActionPlan, results: tuple,
                   context: RunContext | None = None,
                   user_limitations: str = "",
                   evidence_refs: tuple = ()) -> ActionAssessment:
    """核心动作判定：先红线拦截，再证据完整性，最后定结论。

    context 给了才判备用机/写入授权/引擎驱动组合/实验标；
    不给则只判动作本身（回填时必须给，见 backfill_to_db）。
    """
    reasons, next_steps = [], []
    by_step: dict = {}
    conflicts = []
    for r in results:
        old = by_step.get(r.step)
        if old is not None and old.outcome is not r.outcome:
            conflicts.append(r.step)
        by_step[r.step] = r
    passed = tuple(s for s in ActionStep
                   if by_step.get(s) and by_step[s].outcome is Outcome.PASSED)
    failed = tuple(s for s in ActionStep
                   if by_step.get(s) and by_step[s].outcome is Outcome.FAILED)
    required = plan.required_steps
    missing = tuple(s for s in required
                    if s not in by_step
                    or by_step[s].outcome in (Outcome.NOT_DONE,
                                              Outcome.UNKNOWN))
    durations = [r.duration_ms for r in by_step.values()
                 if r.duration_ms >= 0]
    total = sum(durations) if durations else -1
    experimental = bool(context and context.experimental)
    if experimental:
        reasons.append("x64 档标实验展示，不作卖点；未实测不进承诺名单")

    def finish(state, verdict, limitations=""):
        return ActionAssessment(
            state=state, verdict=verdict, passed_steps=passed,
            failed_steps=failed, missing_steps=missing,
            core_actions=_core_action_strings(by_step),
            limitations=limitations, reasons=tuple(reasons),
            next_steps=tuple(next_steps), total_duration_ms=total,
            experimental=experimental)

    # ---- 红线拦截（不回填，先处理）
    texts = [user_limitations] + [r.detail for r in by_step.values()]
    hits = sorted({h for t in texts for h in sensitive_hits(t)})
    if hits:
        reasons.append("详情/限制命中敏感模式（" + "、".join(hits)
                       + "），证据须先脱敏：不记账号密码、激活密钥、"
                         "序列号、IMEI")
        next_steps.append("脱敏后重新判定回填")
        return finish(AssessmentState.BLOCKED, None)
    if context is not None:
        if plan.spare_device_only and not context.spare_device:
            reasons.append("刷机/驱动类样本只用备用机，主力机结果不回填"
                           "为兼容结论")
            next_steps.append("在备用机上重测后回填")
            return finish(AssessmentState.BLOCKED, None)
        write = by_step.get(ActionStep.WRITE_ACTION)
        if write and write.outcome is Outcome.PASSED \
                and not context.write_authorized:
            reasons.append("写入类动作未另行确认却报已完成，拦截不回填；"
                           "未确认只做到只读/握手步并写明停在哪")
            return finish(AssessmentState.BLOCKED, None)
        if context.needs_kernel_driver:
            if context.driver_arch in (None, ExeArch.UNKNOWN):
                reasons.append("需要内核驱动时必须给出驱动架构")
                return finish(AssessmentState.BLOCKED, None)
            if context.engine is Engine.WINE_AUX:
                reasons.append("Wine 无内核层，不能报驱动实测；"
                               "驱动文案按引擎分，完整驱动归真虚拟机")
                return finish(AssessmentState.BLOCKED, None)
            if context.driver_arch is ExeArch.ARM64 \
                    and context.engine is not Engine.NATIVE_ARM64_VM:
                reasons.append("ARM64 内核驱动只能在原生 ARM64 引擎实测，"
                               "原生仅承诺已实测驱动")
                return finish(AssessmentState.BLOCKED, None)
            if context.driver_arch in (ExeArch.X86, ExeArch.X64) \
                    and context.engine is not Engine.QEMU_X86:
                reasons.append("x86/x64 内核驱动只能在 QEMU 真 Windows 实测")
                return finish(AssessmentState.BLOCKED, None)

    # ---- 证据完整性（不全不下结论）
    if conflicts:
        reasons.append("同一步骤结果冲突（" + "、".join(
            STEP_LABEL[s] for s in conflicts) + "），先对账再判定")
        return finish(AssessmentState.INCOMPLETE, None)
    for step in passed:
        for pre in _PREREQ.get(step, ()):
            pr = by_step.get(pre)
            if pr and pr.outcome is Outcome.FAILED:
                reasons.append(f"{STEP_LABEL[pre]}已失败，{STEP_LABEL[step]}"
                               "却报通过，自相矛盾，先对账")
                return finish(AssessmentState.INCOMPLETE, None)
    core_passed = all(s in passed for s in plan.core_steps)
    core_failed = [s for s in plan.core_steps if s in failed]
    install_failed = ActionStep.INSTALL in failed
    unlocated = [s for s in failed if not by_step[s].located]
    if unlocated and not user_limitations.strip():
        reasons.append("失败未定位（" + "、".join(
            STEP_LABEL[s] for s in unlocated)
            + "）：写清失败步、错误码/报错原文（脱敏）或未定位，"
              "不猜原因")
        next_steps.append("补失败定位后再判定")
        return finish(AssessmentState.INCOMPLETE, None)
    # 核心/安装已定位失败可直接判不支持，不必等其余步做完
    decisive_fail = bool(core_failed or install_failed)
    if missing and not decisive_fail:
        shallow_only = bool(passed) and not any(
            s in passed for s in plan.core_steps) and all(
            s in (ActionStep.DOWNLOAD, ActionStep.INSTALL,
                  ActionStep.FIRST_LAUNCH) for s in passed)
        reasons.append(("只打开主界面不算完成核心动作；" if shallow_only
                        else "")
                       + "必需步未完成/没探出来（" + "、".join(
                           STEP_LABEL[s] for s in missing)
                       + "），证据不全不下结论，未测不标不支持")
        next_steps.append("补做必需步并留证据后重新判定")
        return finish(AssessmentState.INCOMPLETE, None)
    all_evidence = tuple(evidence_refs) + tuple(
        e for r in by_step.values() for e in r.evidence_refs)
    if not all_evidence:
        reasons.append("无证据引用（日志/截图/录屏/Issue）：动作证据"
                       "归档后才回填，无链接按未测试处理")
        next_steps.append("补证据引用（先脱敏）后重新判定")
        return finish(AssessmentState.INCOMPLETE, None)
    if core_passed and not any(
            by_step[s].evidence_refs for s in plan.core_steps
            if s in by_step) and not evidence_refs:
        reasons.append("核心动作步无自身证据且无总证据引用，"
                       "不能凭口头结论判可用")
        return finish(AssessmentState.INCOMPLETE, None)

    # ---- 定结论
    limit_parts = []
    if user_limitations.strip():
        limit_parts.append(user_limitations.strip())
    for s in failed:
        r = by_step[s]
        limit_parts.append(f"{STEP_LABEL[s]}失败"
                           + (f"（{r.error_code.strip()}）"
                              if r.error_code.strip() else "")
                           + (f"：{r.detail.strip()}"
                              if r.detail.strip() else ""))
    gated = [s for s in ActionStep if by_step.get(s)
             and by_step[s].outcome is Outcome.SKIPPED_GATED]
    for s in gated:
        limit_parts.append(f"{STEP_LABEL[s]}未做（门禁停步"
                           + (f"：{by_step[s].detail.strip()}"
                              if by_step[s].detail.strip() else "")
                           + "）")
    limitations = "；".join(limit_parts)

    if decisive_fail:
        reasons.append("核心动作/安装已定位失败，判不支持；"
                       "限制里写清失败步与原因")
        return finish(AssessmentState.READY, Verdict.UNSUPPORTED,
                      limitations or "失败原因未定位")
    if not core_passed:
        reasons.append("核心动作未完成且未定位失败，证据不全不下结论")
        return finish(AssessmentState.INCOMPLETE, None)
    required_failed = [s for s in required if s in failed]
    write_gated = ActionStep.WRITE_ACTION in gated and plan.write_is_core
    if required_failed or failed or gated:
        if not limitations:
            reasons.append("部分可用须写清限制，当前无限制说明")
            return finish(AssessmentState.INCOMPLETE, None)
        reasons.append("核心动作完成但有失败/停步，判部分可用，"
                       "限制已写清")
        if write_gated:
            reasons.append("写入是核心目的但未确认只做到只读步，"
                           "最高部分可用")
        return finish(AssessmentState.READY, Verdict.PARTIAL, limitations)
    reasons.append("必需步与核心动作全过且证据在档，判已测可用")
    return finish(AssessmentState.READY, Verdict.USABLE, limitations)


def build_compat_record(plan: ActionPlan, results: tuple,
                        context: RunContext, *, tested_at_ms: int,
                        submitted_at_ms: int,
                        user_limitations: str = "",
                        evidence_refs: tuple = ()):
    """判定 READY 才构造实测 CompatRecord；否则返回 (None, 判定)。"""
    a = assess_actions(plan, results, context, user_limitations,
                       evidence_refs)
    if not a.ready:
        return None, a
    all_evidence = tuple(evidence_refs) + tuple(
        e for r in results for e in r.evidence_refs)
    # 去重保序
    seen, ev = set(), []
    for e in all_evidence:
        if e not in seen:
            seen.add(e)
            ev.append(e)
    record = CompatRecord(
        record_id=context.record_id,
        software_name=context.software_name,
        software_version=context.software_version,
        arch=context.arch, engine=context.engine,
        windows_label=context.windows_label,
        device_model=context.device_model,
        verdict=a.verdict, kind=RecordKind.MEASURED,
        exe_sha256=context.exe_sha256, exe_name=context.exe_name,
        core_actions=a.core_actions, limitations=a.limitations,
        evidence_refs=tuple(ev), tester_id=context.tester_id,
        tested_at_ms=tested_at_ms, submitted_at_ms=submitted_at_ms,
        needs_kernel_driver=context.needs_kernel_driver,
        driver_arch=context.driver_arch)
    return record, a


@dataclass(frozen=True)
class BackfillResult:
    assessment: ActionAssessment
    submit: SubmitResult | None    # None = 判定未 READY，未提交
    record_id: str

    @property
    def pending_review(self) -> bool:
        return bool(self.submit and self.submit.accepted)


def backfill_to_db(db: CompatDB, plan: ActionPlan, results: tuple,
                   context: RunContext, *, tested_at_ms: int,
                   submitted_at_ms: int, user_limitations: str = "",
                   evidence_refs: tuple = ()) -> BackfillResult:
    """回填 compatdb：走同一提交管线，一律待审、无自动通过。

    待审期间查询仍按未知 exe 提醒（默认焦点取消），审核
    通过后才进兼容清单/矩阵；判定未 READY 不提交、不建
    记录（未测不建记录，只在矩阵标未测试）。
    """
    record, a = build_compat_record(
        plan, results, context, tested_at_ms=tested_at_ms,
        submitted_at_ms=submitted_at_ms,
        user_limitations=user_limitations, evidence_refs=evidence_refs)
    if record is None:
        return BackfillResult(a, None, context.record_id)
    return BackfillResult(a, db.submit(record, submitted_at_ms),
                          context.record_id)


def matrix_cell(record: CompatRecord | None,
                status: ReviewStatus | None, now_ms: int,
                conflict: bool = False) -> str:
    """兼容矩阵格子文案：一格 = 一条已审核实测的展示。

    无记录/待审/被打回/预测一律不填结论格（未测试或
    待审明示）；过期/冲突转待复测；x64 带实验标。
    """
    if record is None:
        return "未测试"
    if record.kind is RecordKind.PREDICTED:
        return "未测试（仅预测，不进矩阵）"
    if status is ReviewStatus.PENDING:
        return f"待审（{record.record_id}，不进矩阵）"
    if status is not ReviewStatus.APPROVED:
        return "未测试"
    label = record.display_verdict(now_ms, conflict=conflict)
    cell = f"{label}（{record.record_id}）"
    if record.experimental:
        cell += "（实验）"
    return cell


# ------------------------------------------------------------ M0-14 验收
ACCEPTANCE_ITEMS = (
    ("download_in_browser", "浏览器内下载工具/常用软件安装包"),
    ("install_done", "安装完成（版本精确记录）"),
    ("core_action_done", "一个核心动作真完成（非只打开主界面）"),
    ("evidence_archived", "动作证据（截图/日志）归档且已脱敏"),
    ("backfill_pending", "结果回填 compatdb 进待审（不绕审核）"),
    ("approved_in_matrix", "审核通过后进兼容清单/矩阵格"),
    ("prediction_not_measured", "预测不冒充实测、未测只标未测试"),
    ("spare_and_write_gate", "刷机/驱动样本备用机、写入未确认停只读步"),
)


class AcceptanceSession:
    """M0-14 验收清单：默认未测，标通过须证据，不冒充。"""

    def __init__(self):
        self._items = {k: ("untested", "") for k, _ in ACCEPTANCE_ITEMS}

    def mark(self, key: str, passed: bool, evidence: str = ""):
        if key not in self._items:
            raise ValueError(f"未知验收项 {key}")
        if passed and not evidence.strip():
            raise ValueError("标通过须附证据引用")
        self._items[key] = ("passed" if passed else "failed",
                            evidence.strip())

    def summary(self) -> dict:
        passed = [k for k, (s, _) in self._items.items() if s == "passed"]
        return {
            "passed": tuple(passed),
            "untested": tuple(k for k, (s, _) in self._items.items()
                              if s == "untested"),
            "failed": tuple(k for k, (s, _) in self._items.items()
                            if s == "failed"),
            "all_passed": len(passed) == len(ACCEPTANCE_ITEMS),
        }
