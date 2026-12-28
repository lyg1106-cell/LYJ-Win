package com.lyjandroid.windows.core.safety

/**
 * 未知 exe 提醒判定契约（core Kotlin 移植第二批，未真机验证）。
 *
 * 1:1 移植 Python 原型 `app-shell/safety/safety_core.py` 的提醒部分
 * （ReminderGate）；通道清单/共享目录/引擎分流不在本批，引擎已在
 * core/model。判定口径（2026-12-28 定）：
 * - 未知 exe 仅提醒不隔离：无签名 / 网络下载 / 首次运行三因子
 *   满足其二才弹提醒，确认后照常运行，取消只是本次不运行。
 * - 默认焦点「取消」（零副作用）；「先快照再运行」是推荐按钮
 *   高亮但非默认焦点，须用户主动点选。
 * - 记住选择只记继续/先快照，同哈希不再弹；取消不记住；
 *   哈希变了视为新程序重新判定。
 * - 决策记录只记哈希/因子/选择/时间，不记文件名与内容。
 * 签名状态/来源由平台层解析后注入，本模块不验签名、不解析 PE。
 */

enum class SignatureStatus(val wire: String) {
    VALID("valid"),
    UNSIGNED("unsigned"),
    INVALID("invalid"),   // 签名损坏/不匹配（按无签名计因子）
    UNKNOWN("unknown"),   // 平台层没查出来（不计因子，明示未核实）
}

enum class ExeOrigin(val wire: String) {
    NETWORK_DOWNLOAD("network_download"),
    SHARED_FOLDER("shared_folder"),
    LOCAL_IMPORT("local_import"),
    PREINSTALLED("preinstalled"),
    UNKNOWN("unknown"),   // 来源不明（不计下载因子）
}

enum class PromptChoice(val wire: String) {
    CONTINUE("continue"),
    SNAPSHOT_FIRST("snapshot_first"),  // 推荐按钮，非默认焦点
    CANCEL("cancel"),                  // 默认焦点，零副作用
}

/** 提醒触发门槛：三因子满足其二（单因子不打扰用户）。 */
const val PROMPT_FACTOR_THRESHOLD = 2

/** 默认焦点统一「取消」：误触回车/确认零副作用。 */
val DEFAULT_FOCUS: PromptChoice = PromptChoice.CANCEL

/** 推荐按钮只高亮，不抢默认焦点。 */
val RECOMMENDED_CHOICE: PromptChoice = PromptChoice.SNAPSHOT_FIRST

private val SHA256_RE = Regex("^[0-9a-fA-F]{64}$")

/** 平台层解析出的 exe 画像（只含判定字段，不含文件内容）。 */
data class ExeProfile(
    val sha256: String,
    val signature: SignatureStatus = SignatureStatus.UNKNOWN,
    val origin: ExeOrigin = ExeOrigin.UNKNOWN,
    val firstSeen: Boolean = false,
    val inCompatList: Boolean = false,
) {
    init {
        require(SHA256_RE.matches(sha256)) { "sha256 须为 64 位十六进制: $sha256" }
    }

    /** 归一小写哈希（与 Python 原型落盘口径一致）。 */
    val normalizedSha256: String get() = sha256.lowercase()

    /** 命中的提醒因子（人话，提醒弹窗逐条展示）。 */
    val riskFactors: List<String>
        get() {
            val out = mutableListOf<String>()
            when (signature) {
                SignatureStatus.UNSIGNED -> out.add("无数字签名")
                SignatureStatus.INVALID -> out.add("数字签名无效")
                else -> Unit
            }
            if (origin == ExeOrigin.NETWORK_DOWNLOAD) out.add("来自网络下载")
            if (firstSeen) out.add("本机首次运行")
            return out
        }
}

/** 一次判定结果：弹不弹、为什么、默认/推荐选项、免弹动作。 */
data class PromptAssessment(
    val shouldPrompt: Boolean,
    val factors: List<String>,
    val reason: String,
    val defaultFocus: PromptChoice = DEFAULT_FOCUS,
    val recommendedChoice: PromptChoice = RECOMMENDED_CHOICE,
    val options: List<PromptChoice> = listOf(
        PromptChoice.CONTINUE, PromptChoice.SNAPSHOT_FIRST, PromptChoice.CANCEL),
    val autoAction: PromptChoice? = null,  // 不弹时直接执行的动作
    val remembered: Boolean = false,
) {
    /** 提醒弹窗正文（仅提醒不隔离，风险自担写明）。 */
    val promptText: String
        get() {
            val lines = mutableListOf(
                "这个程序未经验证：" + factors.joinToString("、") + "。")
            if (factors.isNotEmpty()) {
                lines.add("栖境Win 不隔离、不拦截，确认后照常运行；" +
                    "建议先打快照，出问题可回滚。")
            }
            return lines.joinToString("\n")
        }
}

/** 决策记录：只记哈希/因子/选择/时间，不记文件名与内容。 */
data class DecisionRecord(
    val sha256: String,
    val factors: List<String>,
    val choice: PromptChoice,
    val remembered: Boolean,
    val timestamp: Long,   // 调用方注入（毫秒）
    val prompted: Boolean, // 是否真的弹过提醒
)

/** resolve 给平台层的指令；任何指令都不含隔离动作。 */
data class ResolveInstruction(
    val action: String,    // do_not_run / snapshot_then_run / run
    val remembered: Boolean,
    val notice: String,
    val snapshotRequired: Boolean = false,
)

/**
 * 未知 exe 提醒状态机：判定 → 用户选择 → 记住/记录。
 * 兼容清单内不弹直接继续；记住过同哈希不弹；取消不记住。
 */
class ReminderGate {
    private val rememberedMap = mutableMapOf<String, PromptChoice>()
    private val seen = mutableSetOf<String>()
    private val historyList = mutableListOf<DecisionRecord>()

    /** 决策记录只增不改，对外只读快照。 */
    val history: List<DecisionRecord> get() = historyList.toList()

    fun isFirstSeen(sha256: String): Boolean =
        sha256.lowercase() !in seen

    fun rememberedChoice(sha256: String): PromptChoice? =
        rememberedMap[sha256.lowercase()]

    fun evaluate(profile: ExeProfile): PromptAssessment {
        val factors = profile.riskFactors
        if (profile.inCompatList) {
            return PromptAssessment(
                shouldPrompt = false, factors = factors,
                reason = "已在兼容清单验证，不提醒",
                autoAction = PromptChoice.CONTINUE)
        }
        val remembered = rememberedMap[profile.normalizedSha256]
        if (remembered != null) {
            return PromptAssessment(
                shouldPrompt = false, factors = factors,
                reason = "已记住对此程序的选择，不再提醒",
                autoAction = remembered, remembered = true)
        }
        if (factors.size >= PROMPT_FACTOR_THRESHOLD) {
            return PromptAssessment(
                shouldPrompt = true, factors = factors,
                reason = "三因子命中 ${factors.size} 项" +
                    "（门槛 $PROMPT_FACTOR_THRESHOLD），弹提醒")
        }
        return PromptAssessment(
            shouldPrompt = false, factors = factors,
            reason = "因子不足门槛，不打扰，直接运行",
            autoAction = PromptChoice.CONTINUE)
    }

    /**
     * 落用户选择，返回平台层指令（不直接运行任何东西）。
     * snapshot_first 要求平台层先打快照、成功后再运行；
     * 快照失败由提醒链二次确认，不在本模块静默降级。
     */
    fun resolve(
        profile: ExeProfile,
        choice: PromptChoice?,
        remember: Boolean = false,
        timestamp: Long = 0,
    ): ResolveInstruction {
        val assessment = evaluate(profile)
        require(!(assessment.shouldPrompt && choice == null)) {
            "已弹提醒，必须给出用户选择"
        }
        val finalChoice = choice ?: assessment.autoAction
            ?: PromptChoice.CONTINUE
        var stored = false
        if (remember && finalChoice != PromptChoice.CANCEL) {
            rememberedMap[profile.normalizedSha256] = finalChoice
            stored = true
        }
        seen.add(profile.normalizedSha256)
        historyList.add(DecisionRecord(
            sha256 = profile.normalizedSha256, factors = assessment.factors,
            choice = finalChoice, remembered = stored,
            timestamp = timestamp, prompted = assessment.shouldPrompt))
        return when (finalChoice) {
            PromptChoice.CANCEL -> ResolveInstruction(
                action = "do_not_run", remembered = false,
                notice = "已取消，本次不运行；下次运行会再次提醒")
            PromptChoice.SNAPSHOT_FIRST -> ResolveInstruction(
                action = "snapshot_then_run", snapshotRequired = true,
                remembered = stored,
                notice = "先打快照再运行，出问题可回滚到运行前")
            PromptChoice.CONTINUE -> ResolveInstruction(
                action = "run", remembered = stored,
                notice = "照常运行（仅提醒不隔离）")
        }
    }

    /** 设置里清除记住的选择，下次运行重新提醒。 */
    fun clearRemembered(sha256: String): Boolean =
        rememberedMap.remove(sha256.lowercase()) != null
}
