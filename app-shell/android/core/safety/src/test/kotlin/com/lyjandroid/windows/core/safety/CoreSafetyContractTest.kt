package com.lyjandroid.windows.core.safety

/**
 * core/safety 契约自测（零依赖断言 main，未接 JUnit，未真机）。
 * 与 Python 原型 safety_core/reminder_chain_core 同输入同判定：
 * 三因子门槛、默认焦点取消、快照失败不降级、排队合并、M0-10。
 */

private var passed = 0
private var failed = 0

private fun check(name: String, cond: Boolean) {
    if (cond) passed++ else { failed++; println("FAIL  $name") }
}

private fun throws(block: () -> Unit): Boolean =
    try { block(); false } catch (e: IllegalArgumentException) { true }

private val HASH_A = "a".repeat(64)
private val HASH_B = "b".repeat(64)
private val HASH_C = "c".repeat(64)

private fun risky(hash: String = HASH_A) = ExeProfile(
    sha256 = hash, signature = SignatureStatus.UNSIGNED,
    origin = ExeOrigin.NETWORK_DOWNLOAD, firstSeen = true)

fun main() {
    // ---- ReminderGate：三因子门槛
    val gate = ReminderGate()
    check("三因子全中弹提醒", gate.evaluate(risky()).shouldPrompt)
    check("因子人话齐", gate.evaluate(risky()).factors ==
        listOf("无数字签名", "来自网络下载", "本机首次运行"))
    val single = ExeProfile(HASH_B, SignatureStatus.UNSIGNED)
    check("单因子不打扰", !gate.evaluate(single).shouldPrompt &&
        gate.evaluate(single).autoAction == PromptChoice.CONTINUE)
    val two = ExeProfile(HASH_B, SignatureStatus.INVALID,
        ExeOrigin.NETWORK_DOWNLOAD)
    check("两因子弹且无效签名计因子", gate.evaluate(two).shouldPrompt &&
        gate.evaluate(two).factors.first() == "数字签名无效")
    val unknownSig = ExeProfile(HASH_B, SignatureStatus.UNKNOWN,
        ExeOrigin.NETWORK_DOWNLOAD, firstSeen = true)
    check("签名未核实不计因子", gate.evaluate(unknownSig).factors.size == 2)
    check("兼容清单不弹", !gate.evaluate(
        risky().copy(inCompatList = true)).shouldPrompt)
    check("默认焦点取消推荐先快照",
        DEFAULT_FOCUS == PromptChoice.CANCEL &&
            RECOMMENDED_CHOICE == PromptChoice.SNAPSHOT_FIRST &&
            gate.evaluate(risky()).defaultFocus == PromptChoice.CANCEL)
    check("弹窗正文仅提醒不隔离",
        gate.evaluate(risky()).promptText.contains("不隔离、不拦截"))
    check("哈希格式校验", throws { ExeProfile("xyz") })
    check("大写哈希归一", ExeProfile("A".repeat(64)).normalizedSha256 == HASH_A)

    // ---- 记住/取消不记住/哈希变重弹
    val g2 = ReminderGate()
    val ins = g2.resolve(risky(), PromptChoice.SNAPSHOT_FIRST,
        remember = true, timestamp = 100)
    check("先快照指令", ins.action == "snapshot_then_run" &&
        ins.snapshotRequired && ins.remembered)
    check("记住同哈希不弹", !g2.evaluate(risky()).shouldPrompt &&
        g2.evaluate(risky()).autoAction == PromptChoice.SNAPSHOT_FIRST &&
        g2.evaluate(risky()).remembered)
    check("哈希变重新提醒", g2.evaluate(risky(HASH_B)).shouldPrompt)
    check("清除记住后重弹", g2.clearRemembered(HASH_A) &&
        g2.evaluate(risky()).shouldPrompt)
    val g3 = ReminderGate()
    val cancelIns = g3.resolve(risky(), PromptChoice.CANCEL, remember = true)
    check("取消不记住", cancelIns.action == "do_not_run" &&
        !cancelIns.remembered && g3.evaluate(risky()).shouldPrompt)
    check("已弹必须给选择", throws { ReminderGate().resolve(risky(), null) })
    check("记录只含哈希因子选择", g3.history.size == 1 &&
        g3.history[0].sha256 == HASH_A && g3.history[0].prompted)

    // ---- 弹窗规格：按钮序/禁用明示/未核实警告
    val dialog = buildDialog(gate.evaluate(risky()), SnapshotCapability.READY)
    check("按钮序固定", dialog.buttons.map { it.choice } == BUTTON_ORDER)
    check("推荐高亮非默认焦点",
        dialog.button(PromptChoice.SNAPSHOT_FIRST)!!.recommended &&
            !dialog.button(PromptChoice.SNAPSHOT_FIRST)!!.isDefaultFocus &&
            dialog.button(PromptChoice.CANCEL)!!.isDefaultFocus)
    check("记住默认不勾", dialog.rememberOffered && !dialog.rememberDefault)
    val noSnap = buildDialog(gate.evaluate(risky()),
        SnapshotCapability.UNAVAILABLE)
    check("快照不可用禁用明示不消失",
        noSnap.buttons.size == 3 &&
            !noSnap.button(PromptChoice.SNAPSHOT_FIRST)!!.enabled &&
            noSnap.button(PromptChoice.SNAPSHOT_FIRST)!!
                .disabledReason.isNotEmpty() && noSnap.warnings.isNotEmpty())
    val unkSnap = buildDialog(gate.evaluate(risky()),
        SnapshotCapability.UNKNOWN)
    check("快照未核实警告可点选",
        unkSnap.button(PromptChoice.SNAPSHOT_FIRST)!!.enabled &&
            unkSnap.warnings.any { it.contains("未核实") })

    // ---- 提醒链：回车/返回键/点外/关闭一律取消零副作用
    for (event in listOf(InputEvent.ENTER, InputEvent.SPACE,
            InputEvent.BACK, InputEvent.ESCAPE, InputEvent.TAP_OUTSIDE)) {
        val s = ChainSession(ReminderGate(), risky(),
            SnapshotCapability.READY)
        val start = s.start()
        check("弹窗指令 ${event.wire}", start.action == "show_dialog" &&
            s.focused == PromptChoice.CANCEL)
        val out = s.pressKey(event)
        check("默认焦点取消 ${event.wire}", out.action == "do_not_run" &&
            s.state == ChainState.CANCELLED)
    }
    val dismissed = ChainSession(ReminderGate(), risky())
    dismissed.start()
    check("弹窗关闭等同取消", dismissed.dismiss().action == "do_not_run")
    val moved = ChainSession(ReminderGate(), risky(),
        SnapshotCapability.READY)
    moved.start(); moved.moveFocus(PromptChoice.CONTINUE)
    check("主动移焦点回车才放行",
        moved.pressKey(InputEvent.ENTER).action == "run" &&
            moved.state == ChainState.READY_TO_RUN)

    // ---- 先快照：成功须 id、失败二次确认不降级
    val snapOk = ChainSession(ReminderGate(), risky(),
        SnapshotCapability.READY)
    snapOk.start()
    val planIns = snapOk.choose(PromptChoice.SNAPSHOT_FIRST,
        remember = true, timestamp = 42)
    check("快照计划名含时间哈希前缀", planIns.action == "take_snapshot" &&
        planIns.plan!!.suggestedName == "pre-run-42-aaaaaaaa" &&
        planIns.plan.sha256Prefix == "a".repeat(12))
    check("快照成功无 id 不放行", throws {
        snapOk.snapshotResult(SnapshotOutcome.SUCCESS, null) })
    val runIns = snapOk.snapshotResult(SnapshotOutcome.SUCCESS, " snap-1 ")
    check("快照成功放行带回滚点", runIns.action == "run" &&
        runIns.rollbackSnapshotId == "snap-1" &&
        snapOk.gate.rememberedChoice(HASH_A) == PromptChoice.SNAPSHOT_FIRST)

    val snapFail = ChainSession(ReminderGate(), risky(),
        SnapshotCapability.READY)
    snapFail.start()
    snapFail.choose(PromptChoice.SNAPSHOT_FIRST, remember = true)
    val failIns = snapFail.snapshotResult(SnapshotOutcome.FAILED)
    check("快照失败二次确认默认取消不降级",
        failIns.action == "show_dialog" &&
            snapFail.state == ChainState.SNAPSHOT_FAILED &&
            snapFail.focused == PromptChoice.CANCEL &&
            failIns.dialog!!.buttons.map { it.choice } ==
                listOf(PromptChoice.CANCEL, PromptChoice.CONTINUE) &&
            !failIns.dialog.rememberOffered)
    check("失败后不能再选先快照", throws {
        snapFail.choose(PromptChoice.SNAPSHOT_FIRST) })
    val stillRun = snapFail.choose(PromptChoice.CONTINUE)
    check("失败后明确仍要运行只放行一次不记住",
        stillRun.action == "run" &&
            snapFail.gate.rememberedChoice(HASH_A) == null &&
            snapFail.notices.any { it.contains("只放行这一次") })

    val snapUnknown = ChainSession(ReminderGate(), risky())
    snapUnknown.start()
    snapUnknown.choose(PromptChoice.SNAPSHOT_FIRST)
    val unkIns = snapUnknown.snapshotResult(SnapshotOutcome.UNKNOWN)
    check("快照结果未核实按失败", unkIns.dialog!!.body.contains("未核实") &&
        snapUnknown.pressKey(InputEvent.ENTER).action == "do_not_run")

    // ---- 记住先快照不弹窗、失败仍二次确认；兼容清单直通
    val g4 = ReminderGate()
    g4.resolve(risky(), PromptChoice.SNAPSHOT_FIRST, remember = true)
    val rememberedSnap = ChainSession(g4, risky(), SnapshotCapability.READY)
    check("记住先快照不弹窗直接快照",
        rememberedSnap.start().action == "take_snapshot")
    rememberedSnap.snapshotResult(SnapshotOutcome.FAILED)
    check("记住先快照失败仍二次确认",
        rememberedSnap.state == ChainState.SNAPSHOT_FAILED)
    val compat = ChainSession(ReminderGate(),
        risky().copy(inCompatList = true))
    check("兼容清单直接运行", compat.start().action == "run")

    // ---- 排队：同哈希合并、FIFO、排队取消
    val queue = ReminderQueue(ReminderGate())
    val (s1, new1) = queue.submit(risky(HASH_A), SnapshotCapability.READY)
    val (sDup, newDup) = queue.submit(risky(HASH_A))
    val (s2, new2) = queue.submit(risky(HASH_B))
    check("同哈希合并", new1 && !newDup && sDup === s1 && new2 &&
        queue.pendingCount == 1 && s2.state == ChainState.QUEUED)
    check("活跃未终态不 promote", queue.promote() == null)
    s1.choose(PromptChoice.CANCEL)
    check("终态后 promote 下一个", queue.promote() === s2 &&
        s2.state == ChainState.AWAITING_CHOICE)
    val queue2 = ReminderQueue(ReminderGate())
    queue2.submit(risky(HASH_A)); queue2.submit(risky(HASH_C))
    check("排队可取消", queue2.cancelPending(HASH_C.uppercase()) &&
        queue2.pendingCount == 0 && !queue2.cancelPending(HASH_C))

    // ---- 脱敏摘要与 M0-10 验收
    val summary = snapOk.diagnosticSummary()
    check("诊断摘要哈希前缀无路径", summary.sha256Prefix == "a".repeat(12) &&
        summary.hasRollbackPoint &&
        summary.finalChoice == PromptChoice.SNAPSHOT_FIRST)
    val acc = AcceptanceSession()
    check("验收默认未测", acc.summary().counts[CheckResult.UNTESTED] == 8 &&
        !acc.requiredAllPassed)
    check("标通过须证据", throws {
        acc.record("prompt_factors", CheckResult.PASSED) })
    check("未知验收项拒绝", throws {
        acc.record("bogus", CheckResult.FAILED) })
    for (item in ACCEPTANCE_ITEMS.filter { it.required }) {
        acc.record(item.id, CheckResult.PASSED, "证据样本")
    }
    check("必需全过可回填", acc.requiredAllPassed &&
        acc.summary().nextStep.contains("M0-10"))

    println("core/safety 契约自测: $passed 通过, $failed 失败")
    if (failed > 0) kotlin.system.exitProcess(1)
}
