package com.lyjandroid.windows.core.model

/**
 * 三引擎契约：与 Python 原型 safety/launch/router/display/storage 的
 * Engine/EngineKind 同名同值（wire 字符串一致），全仓只留这一份枚举，
 * 各模块移植时引用此处，禁止再抄一份。
 *
 * 口径（2026-12-28 定）：
 * - 免 Root 优先：x86/x64 客户机走 QEMU 真虚拟机，x64 全档标「实验」。
 * - ARM64 原生虚拟机须 Root + 硬件虚拟化，缺一不可用并写原因。
 * - Wine 是用户态兼容层，无 Windows 桌面、无内核，不承诺驱动，
 *   不承担「进入桌面」。
 * - 驱动文案按引擎分：原生仅已测、完整归真虚拟机、Wine 不承诺。
 * - 首选引擎不可用不静默换引擎，明示原因、回退须用户确认。
 */
enum class Engine(
    val wire: String,
    /** 驱动文案按引擎分，首页/设置/诊断共用这一句，不许各写各的。 */
    val driverNote: String,
    /** 是否有真 Windows 桌面（Wine 没有，不能进桌面）。 */
    val hasWindowsDesktop: Boolean,
    val requiresRoot: Boolean,
    val requiresHwVirt: Boolean,
) {
    NATIVE_ARM64_VM(
        wire = "native_arm64_vm",
        driverNote = "原生引擎仅承诺已实测的 ARM64 驱动",
        hasWindowsDesktop = true,
        requiresRoot = true,
        requiresHwVirt = true,
    ),
    QEMU_X86(
        wire = "qemu_x86",
        driverNote = "完整驱动归真虚拟机（x86/x64 内核驱动可装）",
        hasWindowsDesktop = true,
        requiresRoot = false,
        requiresHwVirt = false,
    ),
    WINE_AUX(
        wire = "wine_aux",
        driverNote = "Wine 无内核与驱动层，不承诺任何驱动",
        hasWindowsDesktop = false,
        requiresRoot = false,
        requiresHwVirt = false,
    ),
    ;

    companion object {
        /** 落盘/诊断包字符串回读；认不出返回 null，不猜引擎。 */
        fun fromWire(wire: String?): Engine? =
            entries.firstOrNull { it.wire == wire }
    }
}

/** 客户机架构；wire 与 Python launch.GuestArch 一致。 */
enum class GuestArch(val wire: String) {
    X86("x86"),
    X64("x64"),
    ARM64("arm64"),
    ;

    /** x64 全档实验标展示、不作卖点（P0 拍板），三处 UI 共用此判定。 */
    val experimental: Boolean get() = this == X64

    /** 首页卡徽章文案；空串=不展示。 */
    val badge: String get() = if (experimental) "实验" else ""

    companion object {
        fun fromWire(wire: String?): GuestArch? =
            entries.firstOrNull { it.wire == wire }
    }
}

/**
 * 平台层探测注入；UNKNOWN=没探出来，不许当可用。
 * 与 Python launch.HostCapability 的 bool|None 一一对应，
 * Kotlin 侧统一用 [TriState]，禁止再用 Boolean? 散落各模块。
 */
data class HostCapability(
    val rootAvailable: TriState = TriState.UNKNOWN,
    val hwVirtAvailable: TriState = TriState.UNKNOWN,
    val qemuAvailable: TriState = TriState.UNKNOWN,
) {
    /** 原生引擎齐备判定：两项都明确 YES 才算可用。 */
    val nativeVmAvailable: TriState get() = rootAvailable and hwVirtAvailable
}

/**
 * 「进入桌面」的引擎选择结果；与 Python launch.EngineDecision 对齐。
 * [engine] 为 null=当前条件无引擎可进桌面，[reason] 必须写人话原因。
 */
data class EngineDecision(
    val engine: Engine?,
    /** x64 档实验标展示。 */
    val experimental: Boolean = false,
    /** 首页卡徽章文案，空串=不展示。 */
    val badge: String = "",
    /** 人话原因，置灰/拦截时直接展示，不许只灰不说。 */
    val reason: String = "",
    val driverNote: String = "",
    /** 可回退到的引擎；回退不静默，须用户确认。 */
    val fallback: Engine? = null,
    val fallbackRequiresConfirmation: Boolean = false,
) {
    val canEnterDesktop: Boolean get() = engine != null
}

private fun nativeBlockReason(host: HostCapability): String = when {
    host.rootAvailable.isUnknown || host.hwVirtAvailable.isUnknown ->
        "原生引擎条件未核实（Root/硬件虚拟化没探出来），不假装可用"
    host.rootAvailable.isFail && host.hwVirtAvailable.isFail ->
        "原生引擎需要 Root 和硬件虚拟化，当前都没有"
    host.rootAvailable.isFail ->
        "原生引擎需要 Root，当前未开启（免 Root 请走 QEMU）"
    else ->
        "原生引擎需要硬件虚拟化，当前设备未提供"
}

/**
 * 为「进入桌面」选引擎；不可用明示原因，绝不静默换引擎。
 * 判定顺序与 Python launch.select_engine 逐条对齐，改一处同步两边
 * 并更新契约自测（core/model 自测与 launch 原型自测同输入同判定）。
 */
fun selectEngine(
    host: HostCapability,
    guestArch: GuestArch,
    preferred: Engine? = null,
): EngineDecision {
    if (preferred == Engine.WINE_AUX) {
        return EngineDecision(
            engine = null,
            reason = "Wine 是单程序兼容层，没有 Windows 桌面，不能用它进入桌面",
            driverNote = Engine.WINE_AUX.driverNote,
        )
    }
    if (guestArch == GuestArch.ARM64) {
        if (preferred == Engine.QEMU_X86) {
            return EngineDecision(
                engine = null,
                reason = "ARM64 镜像不能用 x86 引擎启动，请选原生引擎或换 x86/x64 镜像",
                fallback = if (host.nativeVmAvailable.isPass) {
                    Engine.NATIVE_ARM64_VM
                } else {
                    null
                },
                fallbackRequiresConfirmation = true,
            )
        }
        if (host.nativeVmAvailable.isPass) {
            return EngineDecision(
                engine = Engine.NATIVE_ARM64_VM,
                badge = "原生 · 推荐",
                reason = "Root+硬件虚拟化齐备，ARM64 近原生运行",
                driverNote = Engine.NATIVE_ARM64_VM.driverNote,
            )
        }
        return EngineDecision(
            engine = null,
            reason = nativeBlockReason(host) +
                "；ARM64 镜像暂无免 Root 路径，可改装 x86/x64 镜像走 QEMU",
            driverNote = Engine.NATIVE_ARM64_VM.driverNote,
        )
    }
    // x86 / x64 客户机：免 Root QEMU 真虚拟机
    val experimental = guestArch.experimental
    if (preferred == Engine.NATIVE_ARM64_VM) {
        return EngineDecision(
            engine = null,
            experimental = experimental,
            reason = "原生引擎只跑 ARM64 镜像，x86/x64 镜像请走 QEMU",
            fallback = Engine.QEMU_X86,
            fallbackRequiresConfirmation = true,
            driverNote = Engine.QEMU_X86.driverNote,
        )
    }
    if (!host.qemuAvailable.isPass) {
        val reason = if (host.qemuAvailable.isUnknown) {
            "QEMU 引擎未核实（没探出来），不假装可用"
        } else {
            "QEMU 引擎包未就绪，先在设置里完成引擎准备"
        }
        return EngineDecision(
            engine = null,
            experimental = experimental,
            reason = reason,
            driverNote = Engine.QEMU_X86.driverNote,
        )
    }
    return EngineDecision(
        engine = Engine.QEMU_X86,
        experimental = experimental,
        badge = guestArch.badge,
        reason = if (experimental) {
            "x64 客户机为实验档：能进桌面但慢，性能不作承诺"
        } else {
            "免 Root QEMU 真虚拟机，驱动完整、速度偏慢"
        },
        driverNote = Engine.QEMU_X86.driverNote,
    )
}
