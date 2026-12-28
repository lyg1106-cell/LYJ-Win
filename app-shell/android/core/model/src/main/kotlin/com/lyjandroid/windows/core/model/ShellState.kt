package com.lyjandroid.windows.core.model

/**
 * 两页壳状态契约：UI 只留「首页」「设置」两页（2026-12-28 定），
 * 无刷机页/软件页/工具箱入口；底层驱动/USB/COM 支持照常做，
 * 需要的人进 Windows 后自己用浏览器下载工具。
 *
 * 输入控制悬浮钮只在 Windows 桌面画面显示，首页/设置/启动中都不显示；
 * 菜单含触摸/鼠标切换、呼出/收起键盘、外接键鼠状态，
 * 底部小项回首页/设置（下载/刷机中隐藏「回首页」防误触，见 UI 规范）。
 *
 * 与 Python 原型对齐：launch.UI_PAGES=("home","settings")、
 * launch.LaunchState、launch.HomeView/home_view。
 */

/** 壳内页面：只有两页，新增页面须先改口径文档，不许悄悄加 Tab。 */
enum class ShellPage(val wire: String, val label: String) {
    HOME("home", "首页"),
    SETTINGS("settings", "设置"),
    ;

    companion object {
        /** 两页固定顺序，导航渲染与自测共用。 */
        val ALL: List<ShellPage> = listOf(HOME, SETTINGS)

        fun fromWire(wire: String?): ShellPage? =
            entries.firstOrNull { it.wire == wire }
    }
}

/** 启动状态机状态；wire 与 Python launch.LaunchState 一致。 */
enum class LaunchState(val wire: String) {
    IDLE("idle"),                   // 首页，未启动
    PREFLIGHT("preflight"),         // 启动前检查中
    STARTING("starting"),           // 进程已拉起，未见画面
    BOOTING("booting"),             // Windows 启动中
    DESKTOP("desktop"),             // 已进桌面
    SHUTTING_DOWN("shutting_down"), // 关机中
    STOPPED("stopped"),             // 已停止（正常关机/进程退出）
    FAILED("failed"),               // 失败停原地明示
    ;

    /** 处理中：首页主按钮置灰并写「正在处理，请稍等」。 */
    val busy: Boolean
        get() = this == PREFLIGHT || this == STARTING ||
            this == BOOTING || this == SHUTTING_DOWN

    companion object {
        fun fromWire(wire: String?): LaunchState? =
            entries.firstOrNull { it.wire == wire }
    }
}

/** 当前画面：桌面内为 WINDOWS_DESKTOP，其余回所选两页之一。 */
enum class ShellSurface(val wire: String) {
    HOME("home"),
    SETTINGS("settings"),
    WINDOWS_DESKTOP("windows_desktop"),
}

/**
 * 两页壳的最小状态：选了哪页 + 启动走到哪一步。
 * 状态流转的合法性（非法跳转抛错）归 core/launch 移植，
 * 本契约只管展示判定，避免 UI 层各写一份显隐逻辑。
 */
data class ShellState(
    val page: ShellPage = ShellPage.HOME,
    val launchState: LaunchState = LaunchState.IDLE,
) {
    /** 输入悬浮钮只进 Windows 桌面后显示，首页/设置/启动中都不显示。 */
    val inputButtonVisible: Boolean
        get() = launchState == LaunchState.DESKTOP

    /** 当前画面：已进桌面显示桌面画面，否则显示所选页。 */
    val surface: ShellSurface
        get() = if (launchState == LaunchState.DESKTOP) {
            ShellSurface.WINDOWS_DESKTOP
        } else {
            when (page) {
                ShellPage.HOME -> ShellSurface.HOME
                ShellPage.SETTINGS -> ShellSurface.SETTINGS
            }
        }

    /** 切页不改变启动状态；桌面内经悬浮钮菜单回首页/设置同此入口。 */
    fun selectPage(next: ShellPage): ShellState = copy(page = next)

    fun withLaunchState(next: LaunchState): ShellState =
        copy(launchState = next)
}

/**
 * 首页视图模型：主按钮与状态文案；与 Python launch.HomeView 对齐。
 * 置灰必须写原因（[greyReason]），不许只灰不说。
 */
data class HomeView(
    val pages: List<ShellPage> = ShellPage.ALL,
    val primaryLabel: String = "进入桌面",
    val primaryEnabled: Boolean = false,
    val greyReason: String = "",
    /** x64 实验标等徽章文案，空串=不展示。 */
    val badge: String = "",
    val statusText: String = "",
    val inputButtonVisible: Boolean = false,
)

/**
 * 首页主按钮判定（首批契约版）：输入为已算好的信号，
 * 镜像/预检的完整判定归 core/image、core/launch 后续移植，
 * 此处只保证两页/悬浮钮/置灰写原因三条口径不被 UI 层写散。
 *
 * @param hasProfile 是否已有可启动的 Windows 配置；UNKNOWN=未核实。
 * @param canLaunch 启动前检查是否通过；UNKNOWN=未核实，不许当通过。
 * @param greyReason 预检给出的置灰原因（canLaunch 非 YES 时展示）。
 * @param failureReason 启动失败原因（FAILED 时展示，不假装成功）。
 * @param badge 引擎卡徽章（如 x64「实验」），来自 [EngineDecision.badge]。
 * @param readyStatusText 就绪时状态文案（如「Win10 就绪」）。
 */
fun homeView(
    shell: ShellState,
    hasProfile: TriState,
    canLaunch: TriState,
    greyReason: String = "",
    failureReason: String = "",
    badge: String = "",
    readyStatusText: String = "",
): HomeView {
    if (shell.launchState == LaunchState.DESKTOP) {
        return HomeView(
            primaryLabel = "已在桌面",
            primaryEnabled = false,
            statusText = "Windows 运行中",
            inputButtonVisible = true,
        )
    }
    if (shell.launchState.busy) {
        val label = when (shell.launchState) {
            LaunchState.PREFLIGHT -> "检查中…"
            LaunchState.STARTING -> "启动中…"
            LaunchState.BOOTING -> "Windows 启动中…"
            LaunchState.SHUTTING_DOWN -> "关机中…"
            else -> "处理中…"
        }
        return HomeView(
            primaryLabel = label,
            primaryEnabled = false,
            greyReason = "正在处理，请稍等",
            statusText = label,
        )
    }
    if (!hasProfile.isPass) {
        return HomeView(
            primaryEnabled = false,
            greyReason = if (hasProfile.isUnknown) {
                "Windows 配置未核实，先完成体检"
            } else {
                "还没有 Windows，先选镜像安装"
            },
            statusText = if (hasProfile.isUnknown) "未核实" else "未安装",
        )
    }
    if (shell.launchState == LaunchState.FAILED) {
        return HomeView(
            primaryLabel = "重试进入桌面",
            primaryEnabled = canLaunch.isPass,
            greyReason = if (canLaunch.isPass) "" else greyReason,
            badge = badge,
            statusText = failureReason,
        )
    }
    if (!canLaunch.isPass) {
        return HomeView(
            primaryEnabled = false,
            greyReason = greyReason.ifEmpty { "启动条件未核实" },
            badge = badge,
            statusText = "暂不能启动",
        )
    }
    return HomeView(
        primaryEnabled = true,
        badge = badge,
        statusText = readyStatusText,
    )
}
