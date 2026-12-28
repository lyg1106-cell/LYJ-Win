#!/usr/bin/env python3
"""milestone0_core 自测：python3 test_milestone0_core.py，
全部通过退出码 0。合成证据构造，不依赖真机/GitHub。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from milestone0_core import (PROBE_EVIDENCE_KINDS, PROBE_GATES,
                             REQUIRED_TASKS, AcceptanceSession,
                             CoreActionEvidence, CriterionVerdict,
                             DesktopEvidence, ExitVerdict, InputEvidence,
                             MilestoneEvidence, PrePublicChecks,
                             ProbeEvidence, PublicDecision, RepoVisibility,
                             RiskLevel, SecretScan, TaskEvidence, TaskStatus,
                             TriState, assess_exit, diagnostic_summary,
                             generate_exit_report)

V, F, U = TriState.VERIFIED, TriState.FAILED, TriState.UNKNOWN
checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def raises(fn):
    try:
        fn()
        return False
    except ValueError:
        return True


def tasks(**override):
    out = []
    for tid in REQUIRED_TASKS:
        status = override.get(tid, TaskStatus.PASS)
        refs = (f"evidence/{tid}.md",) if status is TaskStatus.PASS else ()
        out.append(TaskEvidence(tid, status, refs))
    return tuple(out)


def evidence(**kw):
    base = dict(
        desktop=DesktopEvidence(no_root=V, entered_desktop=V,
                                screenshot_archived=V, log_archived=V,
                                guest_arch="x86"),
        input=InputEvidence(button_only_after_desktop=V, touch_verified=V,
                            mouse_verified=V, keyboard_verified=V,
                            external_status_honest=V),
        probe=ProbeEvidence(gates_passed=frozenset(PROBE_GATES),
                            second_round_passed=V,
                            evidence_kinds=frozenset(PROBE_EVIDENCE_KINDS),
                            fd_counts_archived=V),
        core_action=CoreActionEvidence(
            completed=V, evidence_archived=V, compat_backfilled=V,
            measured_not_prediction=V, sample_on_spare_device=V),
        tasks=tasks())
    base.update(kw)
    return MilestoneEvidence(**base)


def prepublic(**kw):
    base = dict(
        repo_name="LYJ-Win", repo_visibility=RepoVisibility.PRIVATE,
        secret_scan=SecretScan(scanned=V, finding_count=0),
        forbidden_tracked_count=0, license_gpl_dco=V,
        third_party_notice=V, trademark_assessed=V,
        trademark_risk=RiskLevel.MEDIUM, rename_trigger_plan=V,
        package_risk_acknowledged=V,
        known_limits=("TCG 性能约为原生一到三成", "x64 为实验档",
                      "USB 直通只覆盖已测模式", "驱动只承诺已实测范围"),
        readme_positioning_honest=V, x64_labeled_experimental=V,
        driver_wording_by_engine=V, feedback_entry_in_settings=V,
        microsoft_files_absent=V, owner_public_confirmation=U)
    base.update(kw)
    return PrePublicChecks(**base)


# ---- 全过路径：达成只进评估，确认后才可手动公开
a = assess_exit(evidence(), prepublic())
check("全过 达成", a.reached)
check("全过 未确认只进评估公开",
      a.verdict is ExitVerdict.READY_TO_EVALUATE
      and a.public_decision
      is PublicDecision.EVALUATE_ONLY_AWAIT_CONFIRMATION)
a2 = assess_exit(evidence(), prepublic(owner_public_confirmation=V))
check("全过+确认 可手动公开不自动",
      a2.verdict is ExitVerdict.READY_FOR_MANUAL_PUBLIC
      and a2.public_decision is PublicDecision.MAY_PUBLIC_MANUALLY)

# ---- 空证据：未达成不公开
a = assess_exit(MilestoneEvidence(), PrePublicChecks())
check("空证据 未达成", not a.reached
      and a.verdict is ExitVerdict.NOT_REACHED
      and a.public_decision is PublicDecision.DO_NOT_PUBLIC)
check("空证据 四条全不全",
      all(c.verdict is CriterionVerdict.INCOMPLETE for c in a.criteria))
check("空证据 任务缺口14项", len(a.task_blockers) == 14)

# ---- 桌面条
a = assess_exit(evidence(desktop=DesktopEvidence(
    no_root=F, entered_desktop=V, screenshot_archived=V,
    log_archived=V, guest_arch="x86")), prepublic())
check("桌面 需Root判失败未达成", not a.reached
      and a.criteria[0].verdict is CriterionVerdict.FAIL)
a = assess_exit(evidence(desktop=DesktopEvidence(
    no_root=V, entered_desktop=V, screenshot_archived=V,
    log_archived=V, guest_arch="x64")), prepublic())
check("桌面 x64不替代x86主线", not a.reached
      and a.criteria[0].verdict is CriterionVerdict.FAIL)
a = assess_exit(evidence(desktop=DesktopEvidence(
    no_root=V, entered_desktop=V, screenshot_archived=U,
    log_archived=V, guest_arch="x86")), prepublic())
check("桌面 缺截图证据不全", not a.reached
      and a.criteria[0].verdict is CriterionVerdict.INCOMPLETE)
a = assess_exit(evidence(desktop=DesktopEvidence(
    no_root=V, entered_desktop=V, screenshot_archived=V,
    log_archived=V, guest_arch="")), prepublic())
check("桌面 架构未记不全", not a.reached)

# ---- 输入条
a = assess_exit(evidence(input=InputEvidence(
    button_only_after_desktop=F, touch_verified=V, mouse_verified=V,
    keyboard_verified=V, external_status_honest=V)), prepublic())
check("输入 首页显钮判失败", not a.reached
      and a.criteria[1].verdict is CriterionVerdict.FAIL)
a = assess_exit(evidence(input=InputEvidence(
    button_only_after_desktop=V, touch_verified=V, mouse_verified=U,
    keyboard_verified=V, external_status_honest=V)), prepublic())
check("输入 鼠标未验不全", not a.reached
      and a.criteria[1].verdict is CriterionVerdict.INCOMPLETE)

# ---- 探针条
a = assess_exit(evidence(probe=ProbeEvidence(
    gates_passed=frozenset({"G0", "G1", "G2"}), second_round_passed=V,
    evidence_kinds=frozenset(PROBE_EVIDENCE_KINDS),
    fd_counts_archived=V)), prepublic())
check("探针 门未全过不全", not a.reached
      and any("G3" in r for r in a.criteria[2].reasons))
a = assess_exit(evidence(probe=ProbeEvidence(
    gates_passed=frozenset(PROBE_GATES), second_round_passed=F,
    evidence_kinds=frozenset(PROBE_EVIDENCE_KINDS),
    fd_counts_archived=V)), prepublic())
check("探针 第二轮失败判失败", not a.reached
      and a.criteria[2].verdict is CriterionVerdict.FAIL)
a = assess_exit(evidence(probe=ProbeEvidence(
    gates_passed=frozenset(PROBE_GATES), second_round_passed=V,
    evidence_kinds=frozenset({"probe_log"}), fd_counts_archived=V)),
    prepublic())
check("探针 证据四样缺不全", not a.reached)
check("探针 未知门号抛错",
      raises(lambda: ProbeEvidence(gates_passed=frozenset({"G9"}))))
check("探针 未知证据种类抛错",
      raises(lambda: ProbeEvidence(evidence_kinds=frozenset({"video"}))))

# ---- 核心动作条
a = assess_exit(evidence(core_action=CoreActionEvidence(
    completed=V, evidence_archived=V, compat_backfilled=V,
    measured_not_prediction=F, sample_on_spare_device=V)), prepublic())
check("核心动作 预测冒充实测判失败", not a.reached
      and a.criteria[3].verdict is CriterionVerdict.FAIL)
a = assess_exit(evidence(core_action=CoreActionEvidence(
    completed=V, evidence_archived=V, compat_backfilled=U,
    measured_not_prediction=V, sample_on_spare_device=V)), prepublic())
check("核心动作 未回填不全", not a.reached)

# ---- 任务层
a = assess_exit(evidence(tasks=tasks(**{"M0-08": TaskStatus.NOT_RUN})),
                prepublic())
check("任务 M0-08没跑未达成", not a.reached
      and any("M0-08" in b for b in a.task_blockers))
a = assess_exit(evidence(tasks=tasks(**{"M0-05": TaskStatus.FAIL})),
                prepublic())
check("任务 依赖失败且后单标过不一致", not a.reached
      and any("依赖" in b for b in a.task_blockers))
check("任务 标过无证据抛错",
      raises(lambda: TaskEvidence("M0-01", TaskStatus.PASS)))
check("任务 未知单号抛错",
      raises(lambda: TaskEvidence("M0-99", TaskStatus.PASS, ("x",))))
check("任务 证据含凭据原文抛错",
      raises(lambda: TaskEvidence("M0-01", TaskStatus.PASS,
                                  ("token=abc123",))))
check("任务 单号重复抛错", raises(lambda: MilestoneEvidence(
    tasks=(TaskEvidence("M0-01", TaskStatus.NOT_RUN),
           TaskEvidence("M0-01", TaskStatus.NOT_RUN)))))

# ---- 公开前检查：达成但检查未过暂不公开
a = assess_exit(evidence(), prepublic(repo_name="qijing-win"))
check("公开前 仓库名不是LYJ-Win拦截",
      a.reached and a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC
      and a.public_decision is PublicDecision.HOLD_FIX_CHECKS)
a = assess_exit(evidence(), prepublic(
    secret_scan=SecretScan(scanned=V, finding_count=2,
                           categories=("aws-key",))))
check("公开前 密钥命中拦截且不记原文",
      a.reached and a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC
      and all("abc" not in b for b in a.blockers))
a = assess_exit(evidence(), prepublic(secret_scan=SecretScan()))
check("公开前 没扫不算干净",
      a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC)
a = assess_exit(evidence(), prepublic(forbidden_tracked_count=None))
check("公开前 禁用文件没查不全",
      a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC)
a = assess_exit(evidence(), prepublic(forbidden_tracked_count=1))
check("公开前 禁用文件入库拦截",
      a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC)
a = assess_exit(evidence(), prepublic(known_limits=("有点慢",)))
check("公开前 已知限制未覆盖拦截",
      a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC)
a = assess_exit(evidence(), prepublic(
    trademark_risk=RiskLevel.HIGH, rename_trigger_plan=F))
check("公开前 商标高风险无预案拦截",
      a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC)
a = assess_exit(evidence(), prepublic(trademark_risk=RiskLevel.HIGH))
check("公开前 商标高风险有预案可评估",
      a.verdict is ExitVerdict.READY_TO_EVALUATE)
a = assess_exit(evidence(), prepublic(microsoft_files_absent=F))
check("公开前 打包微软文件拦截",
      a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC)
a = assess_exit(evidence(), prepublic(
    owner_public_confirmation=V, license_gpl_dco=U))
check("公开前 确认不能绕过检查",
      a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC)

# ---- 提前公开违规
a = assess_exit(MilestoneEvidence(),
                prepublic(repo_visibility=RepoVisibility.PUBLIC))
check("违规 达成前公开被标", len(a.violations) == 1
      and a.public_decision is PublicDecision.DO_NOT_PUBLIC)
a = assess_exit(evidence(),
                prepublic(repo_visibility=RepoVisibility.PUBLIC))
check("违规 已公开无确认记录被标", len(a.violations) == 1)
a = assess_exit(evidence(), prepublic(
    repo_visibility=RepoVisibility.PUBLIC, owner_public_confirmation=V))
check("已公开且有确认无违规", not a.violations
      and a.verdict is ExitVerdict.READY_FOR_MANUAL_PUBLIC)
a = assess_exit(evidence(),
                prepublic(repo_visibility=RepoVisibility.UNKNOWN))
check("公开前 可见性未核实拦截",
      a.verdict is ExitVerdict.REACHED_HOLD_PUBLIC)

# ---- 摘要与报告
a = assess_exit(evidence(), prepublic())
s = diagnostic_summary(a)
check("摘要 仓库名LYJ-Win", s["repo"] == "LYJ-Win"
      and s["reached"] and s["task_blocker_count"] == 0)
r = generate_exit_report(a)
check("报告 结论先行含评估公开", r.startswith("结论：")
      and "评估公开" in r and "LYJ-Win" in r)
check("报告 标注未真机", "未真机验证" in r)
r = generate_exit_report(assess_exit(MilestoneEvidence(),
                                     PrePublicChecks()))
check("报告 未达成明示不公开", "未达成" in r and "不公开" in r)

# ---- M0-15 验收清单
sess = AcceptanceSession()
check("验收 默认未测不冒充", not sess.all_passed
      and set(sess.summary().values()) == {"not_run"})
check("验收 标过须证据",
      raises(lambda: sess.mark("evidence_pack", TaskStatus.PASS)))
check("验收 未知项抛错",
      raises(lambda: sess.mark("nope", TaskStatus.PASS, "x")))
for key in list(sess.summary()):
    sess.mark(key, TaskStatus.PASS, f"evidence/{key}.md")
check("验收 八项全过", sess.all_passed)

print()
failed = [n for n, ok in checks if not ok]
print(f"{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
