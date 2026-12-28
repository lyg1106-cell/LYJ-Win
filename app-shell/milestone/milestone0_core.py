#!/usr/bin/env python3
"""栖境Win 里程碑 0 出口评审与公开前检查核心（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块一致。
本模块只做判定：不跑真机、不连 GitHub、不扫真实仓库、不改
仓库可见性、不推送；真机证据、探针结论、密钥扫描与商标复查
结果由平台层/评审人采集后注入，移植 Kotlin 时 1:1 翻译
（见 README 移植对照表）。

口径（docs/MILESTONE0.md 出口标准 + M0-15，docs/DECISIONS.md）：
- 里程碑 0 只证明一件事：免 Root 的 QEMU x86 真 Windows 能在
  真机进桌面，且 USB fd 直通探针 G0–G5 闭环复现。两项都过
  才算达成；任一项未过只报进度缺口，不称成品、不提前公开。
- 出口五条：真机免 Root 进桌面（M0-08）、输入钮只进桌面后
  显示且触摸/鼠标/键盘各验一次（M0-09）、G0–G5 全过加第二轮
  复现且 fd 数四时点在档（M0-11–M0-13）、一个常用软件核心
  动作完成并回填兼容口径（M0-14）、出口评审达成且公开前
  检查完成（M0-15）。本模块把前四条与 M0-01–M0-14 任务
  证据判「达成」，第五条拆成公开前检查单独判。
- 达成不等于公开：达成后只进入「评估公开」，转公开须项目
  负责人另行确认，且公开前检查（证据包、商标/包名风险、
  全仓密钥扫描、已知限制清单等）全过才可手动转公开；
  本模块永不自动公开，确认缺失一律停在评估阶段。
- 仓库名 LYJ-Win（2026-12-28 项目负责人定，原建议名作废），
  软件名「栖境Win」，包名 com.lyjandroid.windows；仓库在
  里程碑 0 达成前保持 private，提前变 public 是违规项。
- 证据缺失/没探出来只判「证据不全」，不冒充通过；预测不
  冒充实测；x64 冒烟单独标实验档，不替代 x86 主线证据；
  刷机类样本只用备用机。
- 密钥扫描只记是否扫过、命中数与类别，永不记命中原文；
  诊断摘要不记序列号、IMEI、路径与凭据。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

REPO_NAME = "LYJ-Win"
BRAND_NAME = "栖境Win"
PACKAGE_NAME = "com.lyjandroid.windows"
FALLBACK_BRAND = "栖境桌面"


# ------------------------------------------------------------ 基础枚举
class TriState(Enum):
    """单项信号三态：没探出来就是 UNKNOWN，不许当成功。"""
    VERIFIED = "verified"    # 已核实成立
    FAILED = "failed"        # 已核实不成立
    UNKNOWN = "unknown"      # 没探出来/没记录


class TaskStatus(Enum):
    PASS = "pass"
    FAIL = "fail"
    INCOMPLETE = "incomplete"    # 证据不全，不能判过
    NOT_RUN = "not_run"          # 还没跑


class Criterion(Enum):
    DESKTOP = "desktop"            # M0-08 真机免 Root 进桌面
    INPUT = "input"                # M0-09 输入钮与三路输入
    PROBE = "probe"                # M0-11–M0-13 G0–G5+第二轮
    CORE_ACTION = "core_action"    # M0-14 常用软件核心动作


class CriterionVerdict(Enum):
    PASS = "pass"
    FAIL = "fail"
    INCOMPLETE = "incomplete"


class ExitVerdict(Enum):
    NOT_REACHED = "not_reached"                    # 未达成，不公开
    REACHED_HOLD_PUBLIC = "reached_hold_public"    # 达成，公开前检查未全过
    READY_TO_EVALUATE = "ready_to_evaluate"        # 达成+检查全过，等确认
    READY_FOR_MANUAL_PUBLIC = "ready_for_manual_public"  # 已确认，可手动公开


class PublicDecision(Enum):
    DO_NOT_PUBLIC = "do_not_public"
    HOLD_FIX_CHECKS = "hold_fix_checks"
    EVALUATE_ONLY_AWAIT_CONFIRMATION = "evaluate_only_await_confirmation"
    MAY_PUBLIC_MANUALLY = "may_public_manually"    # 仍须人手动操作，不自动


class RepoVisibility(Enum):
    PRIVATE = "private"
    PUBLIC = "public"
    UNKNOWN = "unknown"


class RiskLevel(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    UNKNOWN = "unknown"


# ------------------------------------------------------------ 任务表
# M0-01–M0-15 与依赖（docs/MILESTONE0.md 任务清单原文口径）。
TASK_DEPENDENCIES = {
    "M0-01": (),
    "M0-02": ("M0-01",),
    "M0-03": (),
    "M0-04": ("M0-03",),
    "M0-05": ("M0-04",),
    "M0-06": ("M0-01",),
    "M0-07": ("M0-06",),
    "M0-08": ("M0-05", "M0-07"),
    "M0-09": ("M0-08",),
    "M0-10": ("M0-08",),
    "M0-11": ("M0-05", "M0-08"),
    "M0-12": ("M0-11",),
    "M0-13": ("M0-12",),
    "M0-14": ("M0-09", "M0-13"),
    "M0-15": ("M0-13", "M0-14"),
}
# 出口达成要求 M0-01–M0-14 全过；M0-15 是本评审本身，不自证。
REQUIRED_TASKS = tuple(f"M0-{i:02d}" for i in range(1, 15))

PROBE_GATES = ("G0", "G1", "G2", "G3", "G4", "G5")
PROBE_EVIDENCE_KINDS = ("probe_log", "qmp_record",
                        "device_manager_screenshot", "adb_output")

# 已知限制清单至少覆盖的主题（任一关键词命中算覆盖）。
KNOWN_LIMIT_TOPICS = {
    "性能/TCG": ("TCG", "性能", "慢"),
    "x64实验档": ("x64",),
    "USB范围": ("USB",),
    "驱动范围": ("驱动",),
}

_SECRET_HINT = re.compile(r"(?i)(password|passwd|token|secret|api[_-]?key|"
                          r"private[_-]?key)\s*[:=]")


def _check_refs(refs):
    for r in refs:
        if not isinstance(r, str) or not r.strip():
            raise ValueError("证据引用不能为空")
        if _SECRET_HINT.search(r):
            raise ValueError("证据引用疑似含凭据原文，须先脱敏再登记")


# ------------------------------------------------------------ 证据模型
@dataclass(frozen=True)
class TaskEvidence:
    """单项任务证据：标通过必须给证据引用，没证据不冒充。"""
    task_id: str
    status: TaskStatus
    evidence_refs: tuple = ()

    def __post_init__(self):
        if self.task_id not in TASK_DEPENDENCIES:
            raise ValueError(f"未知任务单号: {self.task_id}")
        _check_refs(self.evidence_refs)
        if self.status is TaskStatus.PASS and not self.evidence_refs:
            raise ValueError(f"{self.task_id} 标通过必须给证据引用")


@dataclass(frozen=True)
class DesktopEvidence:
    """M0-08：免 Root、x86 客户机、真机进桌面，截图+日志在档。"""
    no_root: TriState = TriState.UNKNOWN
    entered_desktop: TriState = TriState.UNKNOWN
    screenshot_archived: TriState = TriState.UNKNOWN
    log_archived: TriState = TriState.UNKNOWN
    guest_arch: str = ""           # 主线须 x86；x64 冒烟不替代
    x64_smoke_labeled_experimental: TriState = TriState.UNKNOWN


@dataclass(frozen=True)
class InputEvidence:
    """M0-09：输入钮只进桌面后显示，触摸/鼠标/键盘各验一次。"""
    button_only_after_desktop: TriState = TriState.UNKNOWN
    touch_verified: TriState = TriState.UNKNOWN
    mouse_verified: TriState = TriState.UNKNOWN
    keyboard_verified: TriState = TriState.UNKNOWN
    external_status_honest: TriState = TriState.UNKNOWN


@dataclass(frozen=True)
class ProbeEvidence:
    """M0-11–M0-13：G0–G5 全过、第二轮复现、证据四样、fd 四时点。"""
    gates_passed: frozenset = frozenset()
    second_round_passed: TriState = TriState.UNKNOWN
    evidence_kinds: frozenset = frozenset()
    fd_counts_archived: TriState = TriState.UNKNOWN

    def __post_init__(self):
        bad = set(self.gates_passed) - set(PROBE_GATES)
        if bad:
            raise ValueError(f"未知探针门号: {sorted(bad)}")
        bad = set(self.evidence_kinds) - set(PROBE_EVIDENCE_KINDS)
        if bad:
            raise ValueError(f"未知证据种类: {sorted(bad)}")


@dataclass(frozen=True)
class CoreActionEvidence:
    """M0-14：核心动作完成、证据归档、回填兼容口径、预测不冒充。"""
    completed: TriState = TriState.UNKNOWN
    evidence_archived: TriState = TriState.UNKNOWN
    compat_backfilled: TriState = TriState.UNKNOWN
    measured_not_prediction: TriState = TriState.UNKNOWN
    sample_on_spare_device: TriState = TriState.UNKNOWN


@dataclass(frozen=True)
class MilestoneEvidence:
    desktop: DesktopEvidence = field(default_factory=DesktopEvidence)
    input: InputEvidence = field(default_factory=InputEvidence)
    probe: ProbeEvidence = field(default_factory=ProbeEvidence)
    core_action: CoreActionEvidence = field(
        default_factory=CoreActionEvidence)
    tasks: tuple = ()              # tuple[TaskEvidence]

    def __post_init__(self):
        ids = [t.task_id for t in self.tasks]
        if len(ids) != len(set(ids)):
            raise ValueError("任务证据单号重复")


@dataclass(frozen=True)
class SecretScan:
    """全仓密钥扫描结果：只记命中数与类别，永不记原文。"""
    scanned: TriState = TriState.UNKNOWN
    finding_count: int = 0
    categories: tuple = ()

    def __post_init__(self):
        if self.finding_count < 0:
            raise ValueError("命中数不能为负")
        _check_refs(self.categories)


@dataclass(frozen=True)
class PrePublicChecks:
    """M0-15 公开前检查注入项；没查一律 UNKNOWN，不默认过。"""
    repo_name: str = ""
    repo_visibility: RepoVisibility = RepoVisibility.UNKNOWN
    secret_scan: SecretScan = field(default_factory=SecretScan)
    # git 跟踪的镜像/凭据/APK/exe 数；None=没查，不当 0。
    forbidden_tracked_count: int | None = None
    license_gpl_dco: TriState = TriState.UNKNOWN
    third_party_notice: TriState = TriState.UNKNOWN
    trademark_assessed: TriState = TriState.UNKNOWN
    trademark_risk: RiskLevel = RiskLevel.UNKNOWN
    rename_trigger_plan: TriState = TriState.UNKNOWN  # 触发 48h 切备选名
    package_risk_acknowledged: TriState = TriState.UNKNOWN
    known_limits: tuple = ()
    readme_positioning_honest: TriState = TriState.UNKNOWN
    x64_labeled_experimental: TriState = TriState.UNKNOWN
    driver_wording_by_engine: TriState = TriState.UNKNOWN
    feedback_entry_in_settings: TriState = TriState.UNKNOWN
    microsoft_files_absent: TriState = TriState.UNKNOWN
    owner_public_confirmation: TriState = TriState.UNKNOWN

    def __post_init__(self):
        if (self.forbidden_tracked_count is not None
                and self.forbidden_tracked_count < 0):
            raise ValueError("禁用文件计数不能为负")
        _check_refs(self.known_limits)


# ------------------------------------------------------------ 判定结果
@dataclass(frozen=True)
class CriterionResult:
    criterion: Criterion
    verdict: CriterionVerdict
    reasons: tuple = ()            # 人话原因/缺口

    @property
    def passed(self):
        return self.verdict is CriterionVerdict.PASS


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    verdict: CriterionVerdict
    reason: str = ""

    @property
    def passed(self):
        return self.verdict is CriterionVerdict.PASS


@dataclass(frozen=True)
class ExitAssessment:
    verdict: ExitVerdict
    reached: bool
    public_decision: PublicDecision
    criteria: tuple                # tuple[CriterionResult]
    task_blockers: tuple           # 任务层缺口（人话）
    prepublic: tuple               # tuple[CheckResult]
    violations: tuple              # 违规项（如提前公开）
    next_actions: tuple

    @property
    def blockers(self):
        out = []
        for c in self.criteria:
            out.extend(f"{c.criterion.value}: {r}" for r in c.reasons)
        out.extend(self.task_blockers)
        out.extend(f"公开前检查 {c.check_id}: {c.reason}"
                   for c in self.prepublic if not c.passed)
        out.extend(self.violations)
        return tuple(out)


def _tri_verdict(pairs):
    """pairs: [(人话名, TriState)] → (判定, 原因元组)。"""
    fails = [n for n, s in pairs if s is TriState.FAILED]
    unknowns = [n for n, s in pairs if s is TriState.UNKNOWN]
    if fails:
        return CriterionVerdict.FAIL, tuple(f"{n}已核实不成立" for n in fails)
    if unknowns:
        return (CriterionVerdict.INCOMPLETE,
                tuple(f"{n}未核实/证据不全" for n in unknowns))
    return CriterionVerdict.PASS, ()


def _assess_desktop(d: DesktopEvidence) -> CriterionResult:
    pairs = [("免Root", d.no_root), ("真机进桌面", d.entered_desktop),
             ("进桌面截图在档", d.screenshot_archived),
             ("进桌面日志在档", d.log_archived)]
    verdict, reasons = _tri_verdict(pairs)
    reasons = list(reasons)
    arch = (d.guest_arch or "").strip().lower()
    if not arch:
        if verdict is CriterionVerdict.PASS:
            verdict = CriterionVerdict.INCOMPLETE
        reasons.append("客户机架构未记录，主线须 x86")
    elif arch != "x86":
        verdict = CriterionVerdict.FAIL
        reasons.append(f"客户机架构 {arch} 不是 x86 主线，"
                       "x64 实验冒烟/原生档不替代里程碑0证据")
    return CriterionResult(Criterion.DESKTOP, verdict, tuple(reasons))


def _assess_input(i: InputEvidence) -> CriterionResult:
    verdict, reasons = _tri_verdict([
        ("输入钮只进桌面后显示", i.button_only_after_desktop),
        ("触摸验过", i.touch_verified),
        ("鼠标验过", i.mouse_verified),
        ("键盘验过", i.keyboard_verified),
        ("外接键鼠状态如实显示", i.external_status_honest)])
    return CriterionResult(Criterion.INPUT, verdict, reasons)


def _assess_probe(p: ProbeEvidence) -> CriterionResult:
    reasons = []
    missing_gates = [g for g in PROBE_GATES if g not in p.gates_passed]
    missing_ev = [k for k in PROBE_EVIDENCE_KINDS
                  if k not in p.evidence_kinds]
    verdict, tri_reasons = _tri_verdict([
        ("第二轮复现", p.second_round_passed),
        ("fd数四时点在档", p.fd_counts_archived)])
    reasons.extend(tri_reasons)
    if missing_gates:
        reasons.append(f"探针门未全过，缺 {','.join(missing_gates)}")
        if verdict is CriterionVerdict.PASS:
            verdict = CriterionVerdict.INCOMPLETE
    if missing_ev:
        reasons.append(f"证据四样缺 {','.join(missing_ev)}")
        if verdict is CriterionVerdict.PASS:
            verdict = CriterionVerdict.INCOMPLETE
    return CriterionResult(Criterion.PROBE, verdict, tuple(reasons))


def _assess_core_action(c: CoreActionEvidence) -> CriterionResult:
    verdict, reasons = _tri_verdict([
        ("核心动作完成", c.completed),
        ("动作证据归档", c.evidence_archived),
        ("回填兼容口径", c.compat_backfilled),
        ("实测非预测", c.measured_not_prediction),
        ("样本在备用机", c.sample_on_spare_device)])
    return CriterionResult(Criterion.CORE_ACTION, verdict, reasons)


def _task_blockers(tasks) -> tuple:
    by_id = {t.task_id: t for t in tasks}
    out = []
    for tid in REQUIRED_TASKS:
        t = by_id.get(tid)
        if t is None:
            out.append(f"{tid} 无证据记录")
        elif t.status is TaskStatus.FAIL:
            out.append(f"{tid} 已核实失败，修完从该单重跑")
        elif t.status is TaskStatus.INCOMPLETE:
            out.append(f"{tid} 证据不全")
        elif t.status is TaskStatus.NOT_RUN:
            out.append(f"{tid} 还没跑")
        else:  # PASS：依赖必须也过，否则证据自相矛盾
            for dep in TASK_DEPENDENCIES[tid]:
                d = by_id.get(dep)
                if d is None or d.status is not TaskStatus.PASS:
                    out.append(f"{tid} 标通过但依赖 {dep} 未通过，"
                               "证据不一致不采信")
    return tuple(out)


def _prepublic_checks(c: PrePublicChecks, reached: bool):
    checks = []
    violations = []

    def add(cid, verdict, reason=""):
        checks.append(CheckResult(cid, verdict, reason))

    if c.repo_name == REPO_NAME:
        add("repo_name", CriterionVerdict.PASS)
    elif not c.repo_name:
        add("repo_name", CriterionVerdict.INCOMPLETE, "仓库名未记录")
    else:
        add("repo_name", CriterionVerdict.FAIL,
            f"仓库名 {c.repo_name} 不是定版 {REPO_NAME}")

    if c.repo_visibility is RepoVisibility.PRIVATE:
        add("repo_visibility", CriterionVerdict.PASS)
    elif c.repo_visibility is RepoVisibility.PUBLIC:
        if not reached:
            violations.append("仓库在里程碑0达成前已公开，违反先私有口径")
            add("repo_visibility", CriterionVerdict.FAIL,
                "达成前已公开，须立即转回 private 并复查泄露面")
        elif c.owner_public_confirmation is not TriState.VERIFIED:
            violations.append("仓库已公开但无负责人转公开确认记录")
            add("repo_visibility", CriterionVerdict.FAIL,
                "已公开但确认记录缺失，须补记或转回 private")
        else:
            add("repo_visibility", CriterionVerdict.PASS)
    else:
        add("repo_visibility", CriterionVerdict.INCOMPLETE,
            "仓库可见性未核实")

    s = c.secret_scan
    if s.scanned is TriState.VERIFIED and s.finding_count == 0:
        add("secret_scan", CriterionVerdict.PASS)
    elif s.finding_count > 0:
        add("secret_scan", CriterionVerdict.FAIL,
            f"全仓密钥扫描命中 {s.finding_count} 处"
            f"（类别 {','.join(s.categories) or '未记'}），"
            "清理并轮换后重扫，原文不进报告")
    else:
        add("secret_scan", CriterionVerdict.INCOMPLETE,
            "全仓密钥扫描未跑/未核实")

    if c.forbidden_tracked_count is None:
        add("forbidden_tracked", CriterionVerdict.INCOMPLETE,
            "镜像/凭据/APK/exe 入库检查未跑")
    elif c.forbidden_tracked_count == 0:
        add("forbidden_tracked", CriterionVerdict.PASS)
    else:
        add("forbidden_tracked", CriterionVerdict.FAIL,
            f"git 跟踪禁用文件 {c.forbidden_tracked_count} 个，须移除")

    tri_items = [
        ("license_gpl_dco", "GPL-3.0-or-later+DCO", c.license_gpl_dco),
        ("third_party_notice", "上游署名/NOTICE", c.third_party_notice),
        ("trademark_assessed", "商标风险复查", c.trademark_assessed),
        ("rename_trigger_plan", f"触发48小时切{FALLBACK_BRAND}预案",
         c.rename_trigger_plan),
        ("package_risk", "包名商标风险已知悉", c.package_risk_acknowledged),
        ("readme_positioning", "README定位与限制如实",
         c.readme_positioning_honest),
        ("x64_experimental_label", "x64实验标展示",
         c.x64_labeled_experimental),
        ("driver_wording", "驱动文案按引擎分", c.driver_wording_by_engine),
        ("feedback_entry", "反馈入口在设置页", c.feedback_entry_in_settings),
        ("microsoft_files_absent", "无微软文件打包", c.microsoft_files_absent),
    ]
    for cid, name, state in tri_items:
        verdict, reasons = _tri_verdict([(name, state)])
        add(cid, verdict, reasons[0] if reasons else "")

    if c.trademark_risk is RiskLevel.UNKNOWN:
        add("trademark_risk_level", CriterionVerdict.INCOMPLETE,
            "商标风险等级未评")
    elif (c.trademark_risk is RiskLevel.HIGH
          and c.rename_trigger_plan is not TriState.VERIFIED):
        add("trademark_risk_level", CriterionVerdict.FAIL,
            "商标风险高且无改名预案，不公开")
    else:
        add("trademark_risk_level", CriterionVerdict.PASS)

    if not c.known_limits:
        add("known_limits", CriterionVerdict.INCOMPLETE, "已知限制清单为空")
    else:
        joined = " ".join(c.known_limits)
        missing = [topic for topic, kws in KNOWN_LIMIT_TOPICS.items()
                   if not any(kw in joined for kw in kws)]
        if missing:
            add("known_limits", CriterionVerdict.INCOMPLETE,
                f"已知限制未覆盖 {','.join(missing)}")
        else:
            add("known_limits", CriterionVerdict.PASS)

    return tuple(checks), tuple(violations)


def assess_exit(evidence: MilestoneEvidence,
                checks: PrePublicChecks) -> ExitAssessment:
    """出口总判定：达成与可公开分开判，达成永不自动公开。"""
    criteria = (_assess_desktop(evidence.desktop),
                _assess_input(evidence.input),
                _assess_probe(evidence.probe),
                _assess_core_action(evidence.core_action))
    task_blockers = _task_blockers(evidence.tasks)
    reached = all(c.passed for c in criteria) and not task_blockers

    prepublic, violations = _prepublic_checks(checks, reached)
    prepublic_ok = all(c.passed for c in prepublic) and not violations

    next_actions = []
    if not reached:
        verdict = ExitVerdict.NOT_REACHED
        decision = PublicDecision.DO_NOT_PUBLIC
        next_actions.append("未达成：只报进度缺口，仓库保持 private，"
                            "不称成品、不提前公开")
        for c in criteria:
            if not c.passed:
                next_actions.append(f"补 {c.criterion.value} 证据后重评审")
        if task_blockers:
            next_actions.append("按依赖顺序补齐/重跑未过任务单，前门不过不进后门")
    elif not prepublic_ok:
        verdict = ExitVerdict.REACHED_HOLD_PUBLIC
        decision = PublicDecision.HOLD_FIX_CHECKS
        next_actions.append("已达成但公开前检查未全过：逐项修完重查，"
                            "修完前不公开")
    elif checks.owner_public_confirmation is not TriState.VERIFIED:
        verdict = ExitVerdict.READY_TO_EVALUATE
        decision = PublicDecision.EVALUATE_ONLY_AWAIT_CONFIRMATION
        next_actions.append("达成且公开前检查全过：进入评估公开，"
                            "等项目负责人另行确认，不自动公开")
    else:
        verdict = ExitVerdict.READY_FOR_MANUAL_PUBLIC
        decision = PublicDecision.MAY_PUBLIC_MANUALLY
        next_actions.append(f"负责人已确认：可手动把 {REPO_NAME} 转公开，"
                            "转后复查可见性与首屏文案")
    if violations:
        next_actions.insert(0, "先处理违规项再谈公开")

    return ExitAssessment(verdict=verdict, reached=reached,
                          public_decision=decision, criteria=criteria,
                          task_blockers=task_blockers, prepublic=prepublic,
                          violations=violations,
                          next_actions=tuple(next_actions))


def diagnostic_summary(a: ExitAssessment) -> dict:
    """脱敏摘要：只记判定与缺口计数，不记路径/序列号/凭据。"""
    return {
        "repo": REPO_NAME,
        "verdict": a.verdict.value,
        "reached": a.reached,
        "public_decision": a.public_decision.value,
        "criteria": {c.criterion.value: c.verdict.value
                     for c in a.criteria},
        "task_blocker_count": len(a.task_blockers),
        "prepublic_failed": [c.check_id for c in a.prepublic
                             if c.verdict is CriterionVerdict.FAIL],
        "prepublic_incomplete": [c.check_id for c in a.prepublic
                                 if c.verdict is CriterionVerdict.INCOMPLETE],
        "violation_count": len(a.violations),
    }


def generate_exit_report(a: ExitAssessment) -> str:
    """出口评审报告（结论先行）；只写判定与缺口，不含证据原文。"""
    head = {
        ExitVerdict.NOT_REACHED: "结论：里程碑0未达成，不公开。",
        ExitVerdict.REACHED_HOLD_PUBLIC:
            "结论：里程碑0已达成，公开前检查未全过，暂不公开。",
        ExitVerdict.READY_TO_EVALUATE:
            "结论：里程碑0已达成且公开前检查全过，进入评估公开，"
            "等负责人确认。",
        ExitVerdict.READY_FOR_MANUAL_PUBLIC:
            "结论：里程碑0已达成、检查全过、负责人已确认，"
            "可手动转公开。",
    }[a.verdict]
    lines = [head, "", f"仓库：{REPO_NAME}（{BRAND_NAME}，{PACKAGE_NAME}）",
             "", "出口四条："]
    for c in a.criteria:
        lines.append(f"- {c.criterion.value}：{c.verdict.value}"
                     + (f"（{'; '.join(c.reasons)}）" if c.reasons else ""))
    if a.task_blockers:
        lines += ["", "任务缺口："] + [f"- {b}" for b in a.task_blockers]
    bad = [c for c in a.prepublic if not c.passed]
    if bad:
        lines += ["", "公开前检查未过："] + [
            f"- {c.check_id}：{c.verdict.value} {c.reason}" for c in bad]
    if a.violations:
        lines += ["", "违规项："] + [f"- {v}" for v in a.violations]
    lines += ["", "下一步："] + [f"- {n}" for n in a.next_actions]
    lines += ["", "注：本报告为判定层输出，未真机验证；"
              "真机证据以归档原件为准。"]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------ M0-15 验收
ACCEPTANCE_ITEMS = (
    ("evidence_pack", "证据包齐全（桌面截图日志/探针四样/核心动作）"),
    ("criteria_judged", "出口四条逐条判定，缺证据不冒充通过"),
    ("tasks_consistent", "M0-01–M0-14 全过且依赖一致"),
    ("secret_scan_clean", "全仓密钥扫描干净且无禁用文件入库"),
    ("trademark_package_risk", "商标/包名风险复查且改名预案在位"),
    ("known_limits_listed", "已知限制清单覆盖性能/x64/USB/驱动"),
    ("repo_private_until_reached", "达成前仓库保持 private 且名 LYJ-Win"),
    ("public_needs_confirmation", "转公开须负责人另行确认，不自动公开"),
)


class AcceptanceSession:
    """M0-15 验收清单：默认未测，标通过必须给证据。"""

    def __init__(self):
        self._state = {k: (TaskStatus.NOT_RUN, "")
                       for k, _ in ACCEPTANCE_ITEMS}

    def mark(self, key, status, evidence=""):
        if key not in self._state:
            raise ValueError(f"未知验收项: {key}")
        if status is TaskStatus.PASS and not evidence.strip():
            raise ValueError("标通过必须给证据")
        _check_refs((evidence,) if evidence else ())
        self._state[key] = (status, evidence)

    @property
    def all_passed(self):
        return all(s is TaskStatus.PASS for s, _ in self._state.values())

    def summary(self):
        return {k: s.value for k, (s, _) in self._state.items()}
