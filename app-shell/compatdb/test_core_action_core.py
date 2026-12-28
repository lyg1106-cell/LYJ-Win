#!/usr/bin/env python3
"""core_action_core 自测：python3 test_core_action_core.py。

合成动作结果构造，真接 CompatDB 提交/审核/查询管线，
不依赖真实软件/真机。全部通过退出码 0。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from compatdb_core import (CompatDB, CompatRecord, Engine, ExeArch,
                           ExeQuery, HostCapability, RecordKind,
                           ReviewStatus, Verdict)
from core_action_core import (ACCEPTANCE_ITEMS, AcceptanceSession,
                              ActionPlan, ActionResult, AssessmentState,
                              Outcome, RunContext, SampleCategory,
                              ActionStep, assess_actions, backfill_to_db,
                              build_compat_record, matrix_cell,
                              sensitive_hits)

checks = []
NOW = 1_800_000_000_000


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def raises(fn):
    try:
        fn()
        return False
    except ValueError:
        return True


def ctx(**kw):
    base = dict(record_id="20261228-example-qemu_x86-01",
                software_name="ExampleApp", software_version="1.0.0",
                arch=ExeArch.X86, engine=Engine.QEMU_X86,
                windows_label="Windows 10 x86",
                device_model="示例机型", tester_id="tester-a",
                exe_name="ExampleApp-Setup.exe",
                exe_sha256="a" * 64)
    base.update(kw)
    return RunContext(**base)


def ok(step, detail="完成", ev=("ev-1",), ms=1000):
    return ActionResult(step, Outcome.PASSED, detail, ms, ev)


def bad(step, detail="报错", code="E1"):
    return ActionResult(step, Outcome.FAILED, detail, 500,
                        ("ev-fail",), code)


S = ActionStep
common = ActionPlan(SampleCategory.COMMON, requires_login=True,
                    requires_file=True)
full_common = (ok(S.INSTALL, "安装向导走完"), ok(S.FIRST_LAUNCH),
               ok(S.LOGIN, "扫码登录成功"), ok(S.FILE_EXCHANGE, "发送文本与文件成功"),
               ok(S.CORE_FUNCTION, "发送一条消息并收到回执"))

# ---- 计划必需步
check("常用软件必需步含登录收发核心",
      common.required_steps == (S.INSTALL, S.FIRST_LAUNCH, S.LOGIN,
                                S.FILE_EXCHANGE, S.CORE_FUNCTION))
check("M0-14 浏览器下载必需步",
      ActionPlan(SampleCategory.BROWSER_DOWNLOAD).required_steps
      == (S.DOWNLOAD, S.INSTALL, S.CORE_FUNCTION))
check("工具箱备用机口径", ActionPlan(SampleCategory.TOOLBOX).spare_device_only
      and not common.spare_device_only)
check("浅动作不在核心步", S.FIRST_LAUNCH not in common.core_steps)

# ---- 可用判定
a = assess_actions(common, full_common, ctx())
check("全过判可用 READY", a.ready and a.verdict is Verdict.USABLE)
check("核心动作串不含浅动作",
      all("首次启动" not in c for c in a.core_actions)
      and any("核心功能完成" in c for c in a.core_actions))
check("耗时汇总", a.total_duration_ms == 5000)
check("默认焦点取消", a.default_focus == "cancel"
      and a.recommended_choice == "snapshot_first")

# 只打开主界面
a = assess_actions(common, (ok(S.INSTALL), ok(S.FIRST_LAUNCH)), ctx())
check("只打开主界面证据不全",
      a.state is AssessmentState.INCOMPLETE and a.verdict is None
      and any("只打开主界面" in r for r in a.reasons))
check("缺步明示", S.CORE_FUNCTION in a.missing_steps)

# 没探出来不等于失败
res = list(full_common)
res[-1] = ActionResult(S.CORE_FUNCTION, Outcome.UNKNOWN)
a = assess_actions(common, tuple(res), ctx())
check("核心没探出来不判不支持",
      a.state is AssessmentState.INCOMPLETE and not a.failed_steps)

# 部分可用：核心过、文件失败已定位
res = list(full_common)
res[3] = bad(S.FILE_EXCHANGE, "大文件发送超时", "TIMEOUT")
a = assess_actions(common, tuple(res), ctx())
check("核心过非核心失败判部分",
      a.ready and a.verdict is Verdict.PARTIAL
      and "文件收发" in a.limitations and "TIMEOUT" in a.limitations)

# 不支持：核心失败已定位
res = list(full_common)
res[-1] = bad(S.CORE_FUNCTION, "发送即崩溃", "CRASH")
a = assess_actions(common, tuple(res), ctx())
check("核心失败定位判不支持",
      a.ready and a.verdict is Verdict.UNSUPPORTED
      and "CRASH" in a.limitations)

# 安装失败不必等其余步
a = assess_actions(common, (bad(S.INSTALL, "NSIS 校验失败", "NSIS"),), ctx())
check("安装失败定位直接不支持",
      a.ready and a.verdict is Verdict.UNSUPPORTED)

# 失败未定位不硬判
res = list(full_common)
res[-1] = ActionResult(S.CORE_FUNCTION, Outcome.FAILED)
a = assess_actions(common, tuple(res), ctx())
check("失败未定位证据不全",
      a.state is AssessmentState.INCOMPLETE
      and any("未定位" in r for r in a.reasons))
a = assess_actions(common, tuple(res), ctx(),
                   user_limitations="核心功能失败，原因未定位")
check("写明未定位可判不支持",
      a.ready and a.verdict is Verdict.UNSUPPORTED)

# 无证据不回填
res = tuple(ActionResult(r.step, r.outcome, r.detail, r.duration_ms)
            for r in full_common)
a = assess_actions(common, res, ctx())
check("无证据不判可用", a.state is AssessmentState.INCOMPLETE)
a = assess_actions(common, res, ctx(), evidence_refs=("log-1",))
check("总证据引用可补", a.ready and a.verdict is Verdict.USABLE)

# 冲突与自相矛盾
a = assess_actions(common, full_common + (bad(S.LOGIN),), ctx())
check("同一步冲突不采信", a.state is AssessmentState.INCOMPLETE)
a = assess_actions(common, (bad(S.INSTALL), ok(S.CORE_FUNCTION)), ctx())
check("前置失败后步通过矛盾",
      a.state is AssessmentState.INCOMPLETE
      and any("自相矛盾" in r for r in a.reasons))

# ---- M0-14 浏览器下载
plan14 = ActionPlan(SampleCategory.BROWSER_DOWNLOAD)
res14 = (ok(S.DOWNLOAD, "浏览器下载安装包完成"), ok(S.INSTALL),
         ok(S.CORE_FUNCTION, "完成一个核心动作"))
a = assess_actions(plan14, res14, ctx())
check("M0-14 三步全过可用", a.ready and a.verdict is Verdict.USABLE)
a = assess_actions(plan14, res14[1:], ctx())
check("M0-14 缺下载步不全", a.state is AssessmentState.INCOMPLETE)

# ---- 工具箱/驱动门禁
toolbox = ActionPlan(SampleCategory.TOOLBOX, write_is_core=True)
res_tb = (ok(S.INSTALL), ok(S.DEVICE_ENUM, "9008 枚举出现"),
          ok(S.DRIVER_WORKING, "虚拟 COM 可打开并握手"),
          ok(S.HANDSHAKE, "只读握手完成"),
          ActionResult(S.WRITE_ACTION, Outcome.SKIPPED_GATED,
                       "写入未另行确认，停在只读步"))
a = assess_actions(toolbox, res_tb, ctx(spare_device=False))
check("工具箱主力机拦截", a.state is AssessmentState.BLOCKED)
a = assess_actions(toolbox, res_tb, ctx(spare_device=True))
check("写入停步最高部分可用",
      a.ready and a.verdict is Verdict.PARTIAL
      and "写入动作未做" in a.limitations)
res_write = res_tb[:-1] + (ok(S.WRITE_ACTION, "已写入"),)
a = assess_actions(toolbox, res_write, ctx(spare_device=True))
check("未授权写入完成拦截", a.state is AssessmentState.BLOCKED)
a = assess_actions(toolbox, res_write,
                   ctx(spare_device=True, write_authorized=True))
check("已授权写入全过可用", a.ready and a.verdict is Verdict.USABLE)
# 驱动只装上不算工作：缺 DRIVER_WORKING
a = assess_actions(toolbox, (ok(S.INSTALL), ok(S.DEVICE_ENUM),
                             ok(S.HANDSHAKE)),
                   ctx(spare_device=True))
check("驱动没真正工作证据不全",
      a.state is AssessmentState.INCOMPLETE
      and S.DRIVER_WORKING in a.missing_steps)

# 引擎/驱动组合
drv = ActionPlan(SampleCategory.DRIVER_USB)
res_drv = (ok(S.DEVICE_ENUM), ok(S.DRIVER_WORKING))
a = assess_actions(drv, res_drv, ctx(spare_device=True,
                                     engine=Engine.WINE_AUX,
                                     needs_kernel_driver=True,
                                     driver_arch=ExeArch.X86))
check("Wine 报驱动拦截", a.state is AssessmentState.BLOCKED)
a = assess_actions(drv, res_drv, ctx(spare_device=True,
                                     engine=Engine.NATIVE_ARM64_VM,
                                     windows_label="Windows 11 ARM64",
                                     needs_kernel_driver=True,
                                     driver_arch=ExeArch.X64))
check("x64 驱动原生引擎拦截", a.state is AssessmentState.BLOCKED)
a = assess_actions(drv, res_drv, ctx(spare_device=True,
                                     needs_kernel_driver=True,
                                     driver_arch=ExeArch.X64))
check("x64 驱动 QEMU 可判", a.ready)

# 脱敏拦截
check("敏感模式识别", "密码赋值" in sensitive_hits("密码: hunter2")
      and sensitive_hits("登录成功") == ())
res = list(full_common)
res[2] = ok(S.LOGIN, "账号: 123456 登录成功")
a = assess_actions(common, tuple(res), ctx())
check("账号进详情拦截回填", a.state is AssessmentState.BLOCKED
      and "123456" not in " ".join(a.reasons))

# x64 实验标
a = assess_actions(common, full_common,
                   ctx(arch=ExeArch.X64, windows_label="Windows 11 x64"))
check("x64 实验标", a.experimental
      and any("实验" in r for r in a.reasons))

# ---- 回填 compatdb 真管线
db = CompatDB()
bf = backfill_to_db(db, common, full_common, ctx(),
                    tested_at_ms=NOW, submitted_at_ms=NOW)
check("回填进待审不自动通过", bf.pending_review
      and db.status_of(ctx().record_id) is ReviewStatus.PENDING)
q = ExeQuery(software_name="ExampleApp", software_version="1.0.0",
             exe_sha256="a" * 64, arch=ExeArch.X86)
host = HostCapability()
r = db.query(q, host, NOW)
check("待审期间仍未知提醒", r.unknown_exe and not r.in_compat_list
      and r.default_focus == "cancel")
rec, a = build_compat_record(common, full_common, ctx(),
                             tested_at_ms=NOW, submitted_at_ms=NOW)
check("矩阵待审不填格", "待审" in matrix_cell(rec, ReviewStatus.PENDING, NOW))
rv = db.review(ctx().record_id, "reviewer-b", True, NOW)
check("他人审核通过", rv.ok and rv.status is ReviewStatus.APPROVED)
r = db.query(q, host, NOW)
check("审核后进兼容清单", r.in_compat_list and not r.unknown_exe
      and r.verdict_label == "已测可用")
check("矩阵已测可用格",
      matrix_cell(rec, ReviewStatus.APPROVED, NOW)
      == f"已测可用（{ctx().record_id}）")
check("矩阵无记录未测试", matrix_cell(None, None, NOW) == "未测试")
pred = CompatRecord(record_id="p1", software_name="ExampleApp",
                    software_version="2.0.0", arch=ExeArch.X86,
                    engine=Engine.QEMU_X86,
                    windows_label="Windows 10 x86",
                    device_model="示例机型", verdict=Verdict.USABLE,
                    kind=RecordKind.PREDICTED,
                    prediction_basis="架构推断", tester_id="t",
                    submitted_at_ms=NOW)
check("预测不进矩阵", "不进矩阵" in matrix_cell(pred, ReviewStatus.APPROVED, NOW))
check("过期转待复测格",
      "待复测" in matrix_cell(rec, ReviewStatus.APPROVED,
                               NOW + 91 * 24 * 3600 * 1000))
x64rec, _ = build_compat_record(
    common, full_common,
    ctx(record_id="x64-1", arch=ExeArch.X64,
        windows_label="Windows 11 x64"),
    tested_at_ms=NOW, submitted_at_ms=NOW)
check("矩阵 x64 实验格",
      matrix_cell(x64rec, ReviewStatus.APPROVED, NOW).endswith("（实验）"))

# 未 READY 不提交不建记录
db2 = CompatDB()
bf = backfill_to_db(db2, common, (ok(S.FIRST_LAUNCH),), ctx(),
                    tested_at_ms=NOW, submitted_at_ms=NOW)
check("证据不全不回填", bf.submit is None
      and db2.status_of(ctx().record_id) is None
      and db2.pending_queue() == ())

# 部分可用回填带限制过 compatdb 校验
db3 = CompatDB()
res = list(full_common)
res[3] = bad(S.FILE_EXCHANGE, "大文件发送超时", "TIMEOUT")
bf = backfill_to_db(db3, common, tuple(res), ctx(record_id="partial-1"),
                    tested_at_ms=NOW, submitted_at_ms=NOW)
check("部分可用回填进待审", bf.pending_review
      and bf.assessment.verdict is Verdict.PARTIAL)

# 不支持回填（核心动作串可空、限制必填）
db4 = CompatDB()
bf = backfill_to_db(db4, common, (bad(S.INSTALL, "NSIS 校验失败", "NSIS"),),
                    ctx(record_id="unsup-1"),
                    tested_at_ms=NOW, submitted_at_ms=NOW)
check("不支持回填进待审", bf.pending_review
      and bf.assessment.verdict is Verdict.UNSUPPORTED)

# ---- 验收清单
acc = AcceptanceSession()
check("验收默认全未测", len(acc.summary()["untested"]) == len(ACCEPTANCE_ITEMS)
      and not acc.summary()["all_passed"])
check("标通过须证据", raises(lambda: acc.mark("install_done", True)))
check("未知验收项拒绝", raises(lambda: acc.mark("nope", True, "ev")))
for key, _ in ACCEPTANCE_ITEMS:
    acc.mark(key, True, "ev-" + key)
check("八项全过", acc.summary()["all_passed"])
check("非法耗时拒绝",
      raises(lambda: ActionResult(S.INSTALL, Outcome.PASSED, "", -2)))

failed = [n for n, c in checks if not c]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
