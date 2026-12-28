#!/usr/bin/env python3
"""reminder_chain_core 自测：python3 test_reminder_chain_core.py。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from reminder_chain_core import (ACCEPTANCE_ITEMS, AcceptanceSession,
                                ChainSession, ChainState, CheckResult,
                                InputEvent, ReminderQueue,
                                SnapshotCapability, SnapshotOutcome,
                                build_dialog, build_failure_dialog)
from safety_core import (ExeOrigin, ExeProfile, PromptChoice,
                         ReminderGate, SignatureStatus)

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


H1, H2, H3 = "a" * 64, "b" * 64, "c" * 64


def risky(h=H1):
    return ExeProfile(sha256=h, signature=SignatureStatus.UNSIGNED,
                      origin=ExeOrigin.NETWORK_DOWNLOAD, first_seen=True)


# ---- 弹窗规格：按钮序/默认焦点/推荐/记住默认不勾
gate = ReminderGate()
s = ChainSession(gate, risky(), SnapshotCapability.READY, timestamp=100)
ins = s.start(timestamp=100)
check("三因子弹弹窗", ins["action"] == "show_dialog"
      and s.state is ChainState.AWAITING_CHOICE)
d = ins["dialog"]
check("按钮序取消/先快照/仍要运行",
      [b.choice for b in d.buttons] == [PromptChoice.CANCEL,
                                        PromptChoice.SNAPSHOT_FIRST,
                                        PromptChoice.CONTINUE])
check("默认焦点取消", d.default_focus is PromptChoice.CANCEL
      and d.button(PromptChoice.CANCEL).is_default_focus)
check("先快照推荐非默认焦点",
      d.button(PromptChoice.SNAPSHOT_FIRST).recommended
      and not d.button(PromptChoice.SNAPSHOT_FIRST).is_default_focus)
check("记住勾选默认不勾", d.remember_offered and not d.remember_default)
check("弹窗文案写明不隔离", "不隔离" in d.body)

# ---- 回车/空格激活默认焦点=取消，零副作用
ins = s.press_key(InputEvent.ENTER, timestamp=101)
check("回车等同取消不放行", ins["action"] == "do_not_run"
      and s.state is ChainState.CANCELLED)
check("取消不记住", gate.remembered_choice(H1) is None)
s = ChainSession(gate, risky(), SnapshotCapability.READY)
s.start()
check("返回键等同取消",
      s.press_key(InputEvent.BACK)["action"] == "do_not_run")
s = ChainSession(gate, risky(), SnapshotCapability.READY)
s.start()
check("点弹窗外等同取消",
      s.press_key(InputEvent.TAP_OUTSIDE)["action"] == "do_not_run")
s = ChainSession(gate, risky(), SnapshotCapability.READY)
s.start()
check("弹窗被关闭等同取消", s.dismiss()["action"] == "do_not_run")

# ---- 主动移焦点后回车才放行
s = ChainSession(gate, risky(), SnapshotCapability.READY)
s.start()
s.move_focus(PromptChoice.CONTINUE)
check("移焦点到仍要运行后回车放行",
      s.press_key(InputEvent.SPACE)["action"] == "run")

# ---- 先快照成功才放行，带回滚点
gate = ReminderGate()
s = ChainSession(gate, risky(), SnapshotCapability.READY, timestamp=200)
s.start(timestamp=200)
ins = s.choose(PromptChoice.SNAPSHOT_FIRST, remember=True, timestamp=201)
check("选先快照先进快照态不放行", ins["action"] == "take_snapshot"
      and s.state is ChainState.SNAPSHOTTING)
check("快照计划名含时间哈希前缀",
      ins["plan"].suggested_name == "pre-run-201-aaaaaaaa")
check("快照成功无id不放行", raises(
    lambda: s.snapshot_result(SnapshotOutcome.SUCCESS)))
ins = s.snapshot_result(SnapshotOutcome.SUCCESS, snapshot_id="snap-1",
                        timestamp=202)
check("快照成功放行带回滚点", ins["action"] == "run"
      and ins["rollback_snapshot_id"] == "snap-1")
check("记住先快照已落", gate.remembered_choice(H1)
      is PromptChoice.SNAPSHOT_FIRST)
check("决策记录已写", len(gate.history) == 1
      and gate.history[0].choice is PromptChoice.SNAPSHOT_FIRST)

# ---- 记住先快照：下次不弹窗直接快照，失败仍二次确认
s = ChainSession(gate, risky(), SnapshotCapability.READY)
ins = s.start()
check("记住后不弹窗直接快照", ins["action"] == "take_snapshot")
ins = s.snapshot_result(SnapshotOutcome.FAILED)
check("记住不绕过快照失败二次确认", ins["action"] == "show_dialog"
      and s.state is ChainState.SNAPSHOT_FAILED)
check("二次确认默认焦点取消",
      ins["dialog"].default_focus is PromptChoice.CANCEL)
check("二次确认回车取消不降级",
      s.press_key(InputEvent.ENTER)["action"] == "do_not_run")

# ---- 快照失败不自动降级；仍要运行只放行一次不写记住
gate = ReminderGate()
s = ChainSession(gate, risky(), SnapshotCapability.UNKNOWN)
ins = s.start()
check("快照能力未核实明示警告",
      any("未核实" in w for w in ins["dialog"].warnings))
s.choose(PromptChoice.SNAPSHOT_FIRST, remember=True)
ins = s.snapshot_result(SnapshotOutcome.UNKNOWN)
check("快照结果未核实按失败二次确认",
      s.state is ChainState.SNAPSHOT_FAILED
      and "未核实" in ins["dialog"].body)
check("失败后不能再选先快照", raises(
    lambda: s.choose(PromptChoice.SNAPSHOT_FIRST)))
ins = s.choose(PromptChoice.CONTINUE)
check("明确仍要运行才放行", ins["action"] == "run"
      and "rollback_snapshot_id" not in ins)
check("失败后继续不写记住", gate.remembered_choice(H1) is None)
check("只放行一次已明示", any("只放行这一次" in n for n in s.notices))

# ---- 快照不可用：按钮禁用明示，选它报错，仍可取消/运行
gate = ReminderGate()
s = ChainSession(gate, risky(), SnapshotCapability.UNAVAILABLE)
ins = s.start()
btn = ins["dialog"].button(PromptChoice.SNAPSHOT_FIRST)
check("快照不可用按钮禁用带原因", not btn.enabled
      and btn.disabled_reason)
check("选禁用按钮报错", raises(
    lambda: s.choose(PromptChoice.SNAPSHOT_FIRST)))
s.move_focus(PromptChoice.SNAPSHOT_FIRST)
check("焦点在禁用按钮回车不放行",
      s.press_key(InputEvent.ENTER)["action"] == "show_dialog"
      and s.state is ChainState.AWAITING_CHOICE)
check("无快照仍可明确运行",
      s.choose(PromptChoice.CONTINUE)["action"] == "run")

# ---- 不弹窗路径：单因子/兼容清单直接运行
gate = ReminderGate()
one = ExeProfile(sha256=H2, signature=SignatureStatus.UNSIGNED)
s = ChainSession(gate, one)
check("单因子不弹窗直接运行", s.start()["action"] == "run")
known = ExeProfile(sha256=H3, signature=SignatureStatus.UNSIGNED,
                   origin=ExeOrigin.NETWORK_DOWNLOAD, first_seen=True,
                   in_compat_list=True)
s = ChainSession(gate, known)
check("兼容清单内不打扰", s.start()["action"] == "run")

# ---- 记住继续后同哈希不弹，哈希变重新弹
gate = ReminderGate()
s = ChainSession(gate, risky())
s.start()
s.choose(PromptChoice.CONTINUE, remember=True)
s = ChainSession(gate, risky())
check("记住继续同哈希不弹", s.start()["action"] == "run")
s = ChainSession(gate, risky(H2))
check("哈希变了重新提醒", s.start()["action"] == "show_dialog")

# ---- 状态机非法操作报错
s = ChainSession(ReminderGate(), risky())
check("未启动不能选择", raises(lambda: s.choose(PromptChoice.CANCEL)))
s.start()
check("重复启动报错", raises(lambda: s.start()))
check("非快照态回注结果报错", raises(
    lambda: s.snapshot_result(SnapshotOutcome.SUCCESS, "x")))
s.choose(PromptChoice.CANCEL)
check("终态再选择报错", raises(lambda: s.choose(PromptChoice.CONTINUE)))

# ---- 诊断摘要脱敏
gate = ReminderGate()
s = ChainSession(gate, risky(), SnapshotCapability.READY, timestamp=300)
s.start(timestamp=300)
s.choose(PromptChoice.SNAPSHOT_FIRST)
s.snapshot_result(SnapshotOutcome.SUCCESS, snapshot_id="snap-9")
summ = s.diagnostic_summary()
check("诊断摘要哈希只给前缀", summ["sha256_prefix"] == "a" * 12
      and H1 not in str(summ))
check("诊断摘要含回滚点有无", summ["has_rollback_point"] is True
      and summ["final_choice"] == "snapshot_first")

# ---- 队列：一次一个弹窗、同哈希合并、终态后推进
gate = ReminderGate()
q = ReminderQueue(gate)
s1, new1 = q.submit(risky(H1), SnapshotCapability.READY)
s2, new2 = q.submit(risky(H2), SnapshotCapability.READY)
check("第二个排队不出弹窗", new1 and new2
      and s2.state is ChainState.QUEUED and q.pending_count == 1)
s1b, new1b = q.submit(risky(H1), SnapshotCapability.READY)
check("同哈希合并请求", s1b is s1 and not new1b)
check("活跃未终态不推进", q.promote() is None)
s1.choose(PromptChoice.CANCEL)
promoted = q.promote()
check("终态后推进下一个", promoted is s2
      and s2.state is ChainState.AWAITING_CHOICE)
s3, _ = q.submit(risky(H3), SnapshotCapability.READY)
check("排队可取消", q.cancel_pending(H3) and q.pending_count == 0
      and s3.state is ChainState.CANCELLED)

# ---- 失败弹窗规格独立校验
fd = build_failure_dialog(SnapshotOutcome.FAILED)
check("失败弹窗只有取消/仍要运行且不 offer 记住",
      [b.choice for b in fd.buttons] == [PromptChoice.CANCEL,
                                         PromptChoice.CONTINUE]
      and not fd.remember_offered)
check("失败文案明示不自动降级", "不会自动降级" in fd.body)

# ---- M0-10 验收清单
acc = AcceptanceSession()
check("验收默认未测不冒充", not acc.required_all_passed
      and acc.summary()["counts"]["untested"] == len(ACCEPTANCE_ITEMS))
check("标通过须证据", raises(
    lambda: acc.record("default_focus_cancel", CheckResult.PASSED)))
check("未知验收项报错", raises(
    lambda: acc.record("nope", CheckResult.FAILED)))
for item_id, _n, req, _e in ACCEPTANCE_ITEMS:
    if req:
        acc.record(item_id, CheckResult.PASSED, evidence="自测记录")
check("必需全过可回填", acc.required_all_passed
      and "M0-10" in acc.summary()["next_step"])

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
