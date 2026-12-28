package com.lyjandroid.windows.core.safety

/**
 * 安全提醒链状态机契约（core Kotlin 移植第二批，未真机验证）。
 *
 * 1:1 移植 Python 原型 `app-shell/safety/reminder_chain_core.py`：
 * 判定 → 弹窗规格（按钮序/默认焦点/推荐/记住勾选）→ 用户选择
 * （含键盘/返回键/点外关闭）→ 先快照计划 → 快照结果回注
 * （成功才放行、失败二次确认）→ 放行/取消指令 → 决策记录与
 * 脱敏诊断摘要；另含多程序排队与 M0-10 验收清单。
 *
 * 口径：未知 exe 仅提醒不隔离，任何状态都不产生隔离指令；
 * 默认焦点「取消」，回车/空格激活当前焦点，返回键/ESC/点弹窗外/
 * 弹窗被关闭一律等同取消零副作用；快照失败/结果未核实不自动
 * 降级直接运行，二次确认默认焦点仍取消；记住先快照下次不弹窗
 * 直接快照、失败仍二次确认；快照失败后改选仍要运行只放行这
 * 一次，不把「继续」写进记住；诊断摘要哈希只给前 12 位。
 * 本模块只做状态机与规格生成，不弹真弹窗、不打真快照、不运行 exe。
 */

enum class ChainState(val wire: String) {
    QUEUED("queued"),
    AWAITING_CHOICE("awaiting_choice"),
    SNAPSHOTTING("snapshotting"),
    SNAPSHOT_FAILED("snapshot_failed"),
    READY_TO_RUN("ready_to_run"),
    CANCELLED("cancelled"),
}

enum class SnapshotCapability(val wire: String) {
    READY("ready"),              // 已核实可用
    UNKNOWN("unknown"),          // 没探出来：可点选，失败会再问
    UNAVAILABLE("unavailable"),  // 已核实不可用：按钮禁用明示
}

enum class SnapshotOutcome(val wire: String) {
    SUCCESS("success"),
    FAILED("failed"),
    UNKNOWN("unknown"),  // 结果未核实：按失败处理
}

enum class InputEvent(val wire: String) {
    ENTER("enter"),            // 激活当前焦点
    SPACE("space"),            // 激活当前焦点
    BACK("back"),              // 返回键：等同取消
    ESCAPE("escape"),          // ESC：等同取消
    TAP_OUTSIDE("tap_outside"),// 点弹窗外：等同取消
}

val BUTTON_LABELS: Map<PromptChoice, String> = mapOf(
    PromptChoice.CANCEL to "取消",
    PromptChoice.SNAPSHOT_FIRST to "先快照再运行",
    PromptChoice.CONTINUE to "仍要运行",
)

/** 按钮序固定：取消在前，推荐的先快照居中，仍要运行在后。 */
val BUTTON_ORDER: List<PromptChoice> = listOf(
    PromptChoice.CANCEL, PromptChoice.SNAPSHOT_FIRST, PromptChoice.CONTINUE)

data class ButtonSpec(
    val choice: PromptChoice,
    val label: String,
    val recommended: Boolean = false,     // 推荐高亮（不抢默认焦点）
    val isDefaultFocus: Boolean = false,
    val enabled: Boolean = true,
    val disabledReason: String = "",      // 禁用必须明示原因
)

/** 平台层照此渲染弹窗；核心逻辑不碰 UI。 */
data class DialogSpec(
    val title: String,
    val body: String,
    val buttons: List<ButtonSpec>,
    val defaultFocus: PromptChoice = DEFAULT_FOCUS,
    val rememberOffered: Boolean = true,
    val rememberDefault: Boolean = false,  // 记住勾选默认不勾
    val warnings: List<String> = emptyList(),
) {
    fun button(choice: PromptChoice): ButtonSpec? =
        buttons.firstOrNull { it.choice == choice }
}

/** 先快照执行计划：平台层照此打快照，结果回注。 */
data class SnapshotPlan(
    val suggestedName: String,  // 含时间与哈希前缀，可回溯
    val sha256Prefix: String,
    val capability: SnapshotCapability,
    val warnings: List<String> = emptyList(),
)

/** 给平台层的当前指令；任何状态都不含隔离动作。 */
data class ChainInstruction(
    val state: ChainState,
    val action: String,  // show_dialog/take_snapshot/run/do_not_run/wait
    val notices: List<String> = emptyList(),
    val dialog: DialogSpec? = null,
    val plan: SnapshotPlan? = null,
    val choice: PromptChoice? = null,
    val rollbackSnapshotId: String? = null,
    val notice: String? = null,
)

/** 脱敏摘要：哈希前缀/因子/状态/选择，无文件名路径。 */
data class DiagnosticSummary(
    val sha256Prefix: String,
    val factors: List<String>,
    val state: ChainState,
    val finalChoice: PromptChoice?,
    val snapshotOutcome: SnapshotOutcome?,
    val hasRollbackPoint: Boolean,
    val createdAt: Long,
)

/** 由判定结果生成提醒弹窗规格（仅提醒不隔离）。 */
fun buildDialog(
    assessment: PromptAssessment,
    capability: SnapshotCapability,
): DialogSpec {
    val warnings = mutableListOf<String>()
    val buttons = BUTTON_ORDER.map { choice ->
        var enabled = true
        var reason = ""
        if (choice == PromptChoice.SNAPSHOT_FIRST) {
            when (capability) {
                SnapshotCapability.UNAVAILABLE -> {
                    enabled = false
                    reason = "当前环境快照不可用（已核实），无法先快照"
                    warnings.add("先快照暂不可用：可取消，或选仍要运行" +
                        "（无回滚点，风险自担）")
                }
                SnapshotCapability.UNKNOWN -> warnings.add(
                    "快照能力未核实：先试打快照，失败会再问你，" +
                        "不会自动直接运行")
                SnapshotCapability.READY -> Unit
            }
        }
        ButtonSpec(
            choice = choice, label = BUTTON_LABELS.getValue(choice),
            recommended = choice == RECOMMENDED_CHOICE,
            isDefaultFocus = choice == DEFAULT_FOCUS,
            enabled = enabled, disabledReason = reason)
    }
    return DialogSpec(
        title = "未知程序提醒", body = assessment.promptText,
        buttons = buttons, warnings = warnings)
}

/** 快照失败二次确认：默认焦点仍取消，不自动降级。 */
fun buildFailureDialog(outcome: SnapshotOutcome): DialogSpec {
    val body = if (outcome == SnapshotOutcome.UNKNOWN) {
        "快照结果未核实，按没成功处理：还没有回滚点。\n" +
            "栖境Win 不会自动降级直接运行；" +
            "要运行请明确选「仍要运行」。"
    } else {
        "快照没打成功：还没有回滚点。\n" +
            "栖境Win 不会自动降级直接运行；" +
            "要运行请明确选「仍要运行」，或取消稍后再试。"
    }
    val buttons = listOf(PromptChoice.CANCEL, PromptChoice.CONTINUE)
        .map { c ->
            ButtonSpec(choice = c, label = BUTTON_LABELS.getValue(c),
                isDefaultFocus = c == DEFAULT_FOCUS)
        }
    return DialogSpec(title = "快照未成功", body = body,
        buttons = buttons, rememberOffered = false)
}

/**
 * 一次未知 exe 运行请求的安全提醒链状态机。
 * start() → choose()/pressKey()/dismiss() → snapshotResult()
 * → instruction() 给平台层。决策记录在终态经 ReminderGate.resolve
 * 写入，快照没出结果前不记「已放行」。
 */
class ChainSession(
    val gate: ReminderGate,
    val profile: ExeProfile,
    val capability: SnapshotCapability = SnapshotCapability.UNKNOWN,
    val createdAt: Long = 0,
) {
    var state: ChainState = ChainState.QUEUED
        private set
    var assessment: PromptAssessment? = null
        private set
    var dialog: DialogSpec? = null
        private set
    var focused: PromptChoice = DEFAULT_FOCUS
        private set
    var snapshotPlan: SnapshotPlan? = null
        private set
    var snapshotId: String? = null
        private set
    var snapshotOutcome: SnapshotOutcome? = null
        private set
    var finalChoice: PromptChoice? = null
        private set
    private val noticeList = mutableListOf<String>()
    val notices: List<String> get() = noticeList.toList()
    private var pendingRemember = false
    private var resolved = false

    fun start(timestamp: Long = 0): ChainInstruction {
        require(state == ChainState.QUEUED) {
            "会话已启动，当前状态 ${state.wire}"
        }
        val a = gate.evaluate(profile)
        assessment = a
        if (a.shouldPrompt) {
            val d = buildDialog(a, capability)
            dialog = d
            focused = d.defaultFocus
            state = ChainState.AWAITING_CHOICE
            return instruction()
        }
        if (a.autoAction == PromptChoice.SNAPSHOT_FIRST) {
            // 记住先快照：不弹窗但快照照打，失败仍二次确认。
            noticeList.add("已记住先快照，直接打快照不弹窗")
            beginSnapshot(timestamp, remember = false)
            return instruction()
        }
        finish(PromptChoice.CONTINUE, remember = false, timestamp)
        return instruction()
    }

    /** 用户主动移焦点；默认焦点不变。 */
    fun moveFocus(choice: PromptChoice) {
        requireDialog()
        require(dialog!!.button(choice) != null) {
            "当前弹窗无此选项: ${choice.wire}"
        }
        focused = choice
    }

    /** 键盘/返回键/点外：回车空格激活焦点，其余等同取消。 */
    fun pressKey(
        event: InputEvent,
        remember: Boolean = false,
        timestamp: Long = 0,
    ): ChainInstruction {
        requireDialog()
        if (event == InputEvent.BACK || event == InputEvent.ESCAPE ||
            event == InputEvent.TAP_OUTSIDE) {
            return choose(PromptChoice.CANCEL, timestamp = timestamp)
        }
        val btn = dialog!!.button(focused)
        if (btn != null && !btn.enabled) {
            noticeList.add("「${btn.label}」不可用：${btn.disabledReason}")
            return instruction()
        }
        return choose(focused, remember = remember, timestamp = timestamp)
    }

    /** 弹窗被系统关闭/进程被杀恢复：等同取消，零副作用。 */
    fun dismiss(timestamp: Long = 0): ChainInstruction {
        requireDialog()
        noticeList.add("弹窗已关闭，按取消处理，本次不运行")
        return choose(PromptChoice.CANCEL, timestamp = timestamp)
    }

    fun choose(
        choice: PromptChoice,
        remember: Boolean = false,
        timestamp: Long = 0,
    ): ChainInstruction {
        when (state) {
            ChainState.AWAITING_CHOICE -> {
                val btn = dialog!!.button(choice)
                require(btn != null) { "当前弹窗无此选项: ${choice.wire}" }
                require(btn.enabled) {
                    "「${btn.label}」不可用：${btn.disabledReason}"
                }
                when (choice) {
                    PromptChoice.CANCEL -> {
                        if (remember) noticeList.add(
                            "取消不记住：下次运行会再次提醒")
                        finish(choice, remember = false, timestamp)
                    }
                    PromptChoice.SNAPSHOT_FIRST ->
                        beginSnapshot(timestamp, remember)
                    PromptChoice.CONTINUE ->
                        finish(choice, remember, timestamp)
                }
                return instruction()
            }
            ChainState.SNAPSHOT_FAILED -> {
                require(choice != PromptChoice.SNAPSHOT_FIRST) {
                    "快照已失败：只能取消或仍要运行，" +
                        "重试快照请重新发起运行"
                }
                if (choice == PromptChoice.CONTINUE && pendingRemember) {
                    noticeList.add("本次仍要运行只放行这一次，" +
                        "不把「继续」写进记住的选择")
                }
                finish(choice, remember = false, timestamp)
                return instruction()
            }
            else -> throw IllegalArgumentException(
                "当前状态 ${state.wire} 不能选择")
        }
    }

    private fun beginSnapshot(timestamp: Long, remember: Boolean) {
        pendingRemember = remember
        val warnings = mutableListOf<String>()
        when (capability) {
            SnapshotCapability.UNKNOWN ->
                warnings.add("快照能力未核实，失败会二次确认")
            SnapshotCapability.UNAVAILABLE ->
                warnings.add("快照已核实不可用，平台层应直接回报失败")
            SnapshotCapability.READY -> Unit
        }
        snapshotPlan = SnapshotPlan(
            suggestedName = "pre-run-$timestamp-" +
                profile.normalizedSha256.take(8),
            sha256Prefix = profile.normalizedSha256.take(12),
            capability = capability, warnings = warnings)
        dialog = null
        state = ChainState.SNAPSHOTTING
    }

    fun snapshotResult(
        outcome: SnapshotOutcome,
        snapshotId: String? = null,
        timestamp: Long = 0,
    ): ChainInstruction {
        require(state == ChainState.SNAPSHOTTING) {
            "当前状态 ${state.wire} 不在等快照结果"
        }
        snapshotOutcome = outcome
        if (outcome == SnapshotOutcome.SUCCESS) {
            require(!snapshotId.isNullOrBlank()) {
                "快照成功必须给 snapshot_id，没回滚点标识不放行"
            }
            this.snapshotId = snapshotId.trim()
            finish(PromptChoice.SNAPSHOT_FIRST, pendingRemember, timestamp)
            return instruction()
        }
        // 失败/未核实：二次确认，默认焦点取消，不自动降级。
        val d = buildFailureDialog(outcome)
        dialog = d
        focused = d.defaultFocus
        state = ChainState.SNAPSHOT_FAILED
        return instruction()
    }

    private fun finish(
        choice: PromptChoice,
        remember: Boolean,
        timestamp: Long,
    ) {
        if (!resolved) {
            gate.resolve(profile, choice, remember, timestamp)
            resolved = true
        }
        finalChoice = choice
        dialog = null
        state = if (choice == PromptChoice.CANCEL) ChainState.CANCELLED
            else ChainState.READY_TO_RUN
    }

    /** 排队取消专用（ReminderQueue 调用）：终态取消不记记住。 */
    internal fun cancelQueued() {
        state = ChainState.CANCELLED
        finalChoice = PromptChoice.CANCEL
        noticeList.add("排队中取消，本次不运行")
    }

    internal fun addNotice(text: String) {
        noticeList.add(text)
    }

    fun instruction(): ChainInstruction = when (state) {
        ChainState.AWAITING_CHOICE, ChainState.SNAPSHOT_FAILED ->
            ChainInstruction(state, "show_dialog", notices, dialog = dialog)
        ChainState.SNAPSHOTTING ->
            ChainInstruction(state, "take_snapshot", notices,
                plan = snapshotPlan)
        ChainState.READY_TO_RUN -> ChainInstruction(
            state, "run", notices, choice = finalChoice,
            rollbackSnapshotId = snapshotId,
            notice = if (snapshotId != null)
                "已先打快照，出问题可回滚到运行前"
            else "照常运行（仅提醒不隔离）")
        ChainState.CANCELLED -> ChainInstruction(
            state, "do_not_run", notices,
            notice = "已取消，本次不运行；下次运行会再次提醒")
        ChainState.QUEUED -> ChainInstruction(state, "wait", notices)
    }

    fun diagnosticSummary(): DiagnosticSummary = DiagnosticSummary(
        sha256Prefix = profile.normalizedSha256.take(12),
        factors = assessment?.factors ?: profile.riskFactors,
        state = state, finalChoice = finalChoice,
        snapshotOutcome = snapshotOutcome,
        hasRollbackPoint = snapshotId != null, createdAt = createdAt)

    private fun requireDialog() {
        require((state == ChainState.AWAITING_CHOICE ||
            state == ChainState.SNAPSHOT_FAILED) && dialog != null) {
            "当前状态 ${state.wire} 无弹窗"
        }
    }
}

/**
 * 多程序同时请求运行：弹窗一次只出一个，FIFO 排队。
 * 同哈希重复请求合并到已有会话；排队中的会话可取消。
 */
class ReminderQueue(val gate: ReminderGate) {
    var active: ChainSession? = null
        private set
    private val pending = mutableListOf<ChainSession>()
    val pendingCount: Int get() = pending.size

    /** 返回 (session, 是否新建)；同哈希已有会话直接复用。 */
    fun submit(
        profile: ExeProfile,
        capability: SnapshotCapability = SnapshotCapability.UNKNOWN,
        timestamp: Long = 0,
    ): Pair<ChainSession, Boolean> {
        val existing = (listOfNotNull(active) + pending).firstOrNull {
            it.profile.normalizedSha256 == profile.normalizedSha256 &&
                it.state != ChainState.READY_TO_RUN &&
                it.state != ChainState.CANCELLED
        }
        if (existing != null) {
            existing.addNotice("同程序已有提醒在处理，合并请求")
            return existing to false
        }
        val session = ChainSession(gate, profile, capability, timestamp)
        val cur = active
        if (cur == null || cur.state == ChainState.READY_TO_RUN ||
            cur.state == ChainState.CANCELLED) {
            active = session
            session.start(timestamp)
        } else {
            pending.add(session)
        }
        return session to true
    }

    /** 活跃会话终态后启动下一个排队会话；无则返回 null。 */
    fun promote(timestamp: Long = 0): ChainSession? {
        val cur = active
        if (cur != null && cur.state != ChainState.READY_TO_RUN &&
            cur.state != ChainState.CANCELLED) return null
        if (pending.isEmpty()) {
            active = null
            return null
        }
        val next = pending.removeAt(0)
        active = next
        next.start(timestamp)
        return next
    }

    fun cancelPending(sha256: String, timestamp: Long = 0): Boolean {
        val target = pending.firstOrNull {
            it.profile.normalizedSha256 == sha256.lowercase()
        } ?: return false
        pending.remove(target)
        target.cancelQueued()
        return true
    }
}

// ------------------------------------------------------------ M0-10 验收
enum class CheckResult(val wire: String) {
    UNTESTED("untested"),
    PASSED("passed"),
    FAILED("failed"),
}

data class AcceptanceItem(
    val id: String,
    val name: String,
    val required: Boolean,
    val evidenceRequirement: String,
)

/** M0-10 八项验收（与 Python 原型 ACCEPTANCE_ITEMS 一致）。 */
val ACCEPTANCE_ITEMS: List<AcceptanceItem> = listOf(
    AcceptanceItem("prompt_factors", "三因子满足其二弹提醒、单因子不打扰",
        true, "两种画像的弹窗/不弹窗记录"),
    AcceptanceItem("default_focus_cancel", "默认焦点取消，回车/返回键不放行",
        true, "弹窗打开直接回车与返回键的录像/日志"),
    AcceptanceItem("snapshot_first_rollback", "选先快照再运行有回滚点可回滚",
        true, "snapshot_id 与回滚后状态记录"),
    AcceptanceItem("snapshot_fail_no_downgrade", "快照失败不自动降级、二次确认",
        true, "注入快照失败后的弹窗与选择记录"),
    AcceptanceItem("compat_list_quiet", "兼容清单内软件不打扰",
        true, "清单内软件直接运行记录"),
    AcceptanceItem("remember_and_hash_change", "记住同哈希不弹、哈希变重新提醒",
        true, "同文件两次与改文件后各一次记录"),
    AcceptanceItem("cancel_not_remembered", "取消不记住、下次再提醒",
        true, "取消后再次运行弹窗记录"),
    AcceptanceItem("record_redacted", "决策记录只含哈希因子选择、无文件名",
        false, "诊断摘要导出样本"),
)

data class AcceptanceSummary(
    val counts: Map<CheckResult, Int>,
    val requiredAllPassed: Boolean,
    val failed: List<String>,
    val untestedRequired: List<String>,
    val nextStep: String,
)

/** M0-10 逐项验收记录；未测标未测试，标通过须证据。 */
class AcceptanceSession {
    private val results = mutableMapOf<String, CheckResult>()
    private val evidenceMap = mutableMapOf<String, String>()
    val evidence: Map<String, String> get() = evidenceMap.toMap()

    fun record(itemId: String, result: CheckResult, evidence: String = "") {
        require(ACCEPTANCE_ITEMS.any { it.id == itemId }) {
            "未知验收项: $itemId"
        }
        require(!(result == CheckResult.PASSED && evidence.isBlank())) {
            "标通过必须给证据说明，没证据不冒充实测"
        }
        results[itemId] = result
        if (evidence.isNotBlank()) evidenceMap[itemId] = evidence.trim()
    }

    fun resultOf(itemId: String): CheckResult =
        results[itemId] ?: CheckResult.UNTESTED

    val requiredAllPassed: Boolean
        get() = ACCEPTANCE_ITEMS.filter { it.required }
            .all { resultOf(it.id) == CheckResult.PASSED }

    fun summary(): AcceptanceSummary {
        val counts = CheckResult.entries.associateWith { r ->
            ACCEPTANCE_ITEMS.count { resultOf(it.id) == r }
        }
        return AcceptanceSummary(
            counts = counts,
            requiredAllPassed = requiredAllPassed,
            failed = ACCEPTANCE_ITEMS
                .filter { resultOf(it.id) == CheckResult.FAILED }
                .map { it.name },
            untestedRequired = ACCEPTANCE_ITEMS
                .filter { it.required &&
                    resultOf(it.id) == CheckResult.UNTESTED }
                .map { it.name },
            nextStep = if (requiredAllPassed)
                "必需项全过，可回填里程碑0 M0-10"
            else "先处理失败项/补测未测必需项，未测不冒充通过")
    }
}
