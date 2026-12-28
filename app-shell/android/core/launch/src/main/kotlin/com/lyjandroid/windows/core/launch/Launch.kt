package com.lyjandroid.windows.core.launch

import com.lyjandroid.windows.core.model.Engine
import com.lyjandroid.windows.core.model.EngineDecision
import com.lyjandroid.windows.core.model.GuestArch
import com.lyjandroid.windows.core.model.HomeView
import com.lyjandroid.windows.core.model.LaunchState
import com.lyjandroid.windows.core.model.ShellPage
import com.lyjandroid.windows.core.model.ShellSurface
import com.lyjandroid.windows.core.model.TriState

/**
 * 两页壳最小启动链契约（第三批移植）：与 Python 原型
 * `app-shell/launch/launch_core.py` 同输入同判定，对应里程碑 0 的 M0-06。
 *
 * 口径（2026-12-28 定）：
 * - UI 只留「首页」「设置」两页，无刷机页/软件页/工具箱入口；
 *   底层驱动/USB/COM 支持照常做，需要的人进 Windows 后自己下载工具。
 * - 输入控制悬浮钮只进 Windows 桌面后显示，首页/设置/启动中都不显示。
 * - 引擎选择已在 core/model（selectEngine）：ARM64 原生须 Root+硬件
 *   虚拟化，x86/x64 免 Root QEMU 且 x64 全档实验标，Wine 无桌面；
 *   首选不可用不静默换引擎、回退须确认，驱动文案按引擎分。
 * - QEMU 命令只生成 argv 列表，不拼 shell 字符串防注入；USB 直通
 *   设备不在 argv 写死，运行时经 QMP getfd+device_add fdname 动态加。
 * - 未核实（UNKNOWN）一律拦截明示，不假装通过；进桌面前进程退出
 *   （哪怕退出码 0）算失败，不假装进桌面。
 *
 * 本层纯判定：不起进程、不探设备、不碰真实文件；宿主能力/文件
 * 存在性/时间戳由平台层注入。未真机验证，超时与内存余量为设计
 * 规格、待真机调参。
 */

/** 包名已定版，发布后不可改；与 Python launch.PACKAGE_ID 一致。 */
const val PACKAGE_ID: String = "com.lyjandroid.windows"

/**
 * 启动超时（设计规格，未真机调参）：QEMU TCG 慢，桌面判据先给
 * 15 分钟上限，超时明示失败不无限转圈。与 Python 同值。
 */
const val BOOT_TIMEOUT_SECONDS: Long = 900

/** 客户机架构对应的 QEMU 二进制名；与 Python QEMU_BINARY 一致。 */
val GuestArch.qemuBinary: String
    get() = when (this) {
        GuestArch.X86 -> "qemu-system-i386"
        GuestArch.X64 -> "qemu-system-x86_64"
        GuestArch.ARM64 -> "qemu-system-aarch64"
    }

private fun checkPath(name: String, path: String) {
    require(path.isNotBlank()) { "${name}路径不能为空" }
    // 逗号是 QEMU -drive 选项分隔符，换行会污染日志/参数，一律拒绝
    require(!path.contains(',') && !path.contains('\n') && !path.contains('\r')) {
        "${name}路径含非法字符（逗号/换行）: $path"
    }
}

/** 一台 Windows 的启动配置（首页镜像卡对应一条）；校验进 init。 */
data class VmProfile(
    val vmId: String,
    val name: String,
    val guestArch: GuestArch,
    /** qcow2 系统盘（disks/ 下）。 */
    val diskPath: String,
    /** 非空=安装模式挂官方 ISO；镜像不打包进 APK、不进仓库。 */
    val isoPath: String = "",
    val vcpus: Int = 4,
    val ramGib: Int = 4,
    val displayWidth: Int = 1920,
    val displayHeight: Int = 1080,
    /** 默认 NAT 开箱上网。 */
    val networkNat: Boolean = true,
    val audio: Boolean = true,
    /** 预留 xhci 控制器，设备运行时经 QMP 动态直通。 */
    val usbPassthrough: Boolean = true,
) {
    init {
        require(vmId.isNotBlank() && name.isNotBlank()) { "vm_id 与名称不能为空" }
        checkPath("系统盘", diskPath)
        if (isoPath.isNotEmpty()) {
            checkPath("镜像", isoPath)
            require(isoPath.lowercase().endsWith(".iso")) { "安装镜像必须是 .iso 文件" }
        }
        require(vcpus in 1..16) { "vCPU 数异常: $vcpus" }
        require(ramGib in 1..32) { "客户机内存异常: $ramGib GiB" }
        require(displayWidth in 640..3840 && displayHeight in 480..2160) {
            "显示分辨率超出支持范围"
        }
    }

    val installMode: Boolean get() = isoPath.isNotEmpty()
}

/** 可直接 exec 的启动计划（argv 列表，不经 shell）。 */
data class LaunchPlan(
    val engine: Engine,
    val argv: List<String>,
    val experimental: Boolean,
    val warnings: List<String> = emptyList(),
    val qmpSocketPath: String = "",
) {
    /** 仅供日志/诊断展示，执行必须用 [argv] 本身。 */
    fun shellPreview(): String = argv.joinToString(" ") { shellQuote(it) }
}

/** 等价 Python shlex.quote 的最小实现：安全字符不加引号，其余单引号包裹。 */
private fun shellQuote(arg: String): String {
    if (arg.isEmpty()) return "''"
    val safe = arg.all { it.isLetterOrDigit() || it in "_@%+=:,./-" }
    return if (safe) arg else "'" + arg.replace("'", "'\"'\"'") + "'"
}

/**
 * 按引擎生成 QEMU argv；引擎不可用时拒绝生成，不给假命令。
 * 显示后端/QMP socket 路径由平台层注入；当前 `-display none`
 * 为占位，画面渲染通道未定（平台层缺口，未真机）。
 */
fun buildLaunchPlan(
    profile: VmProfile,
    decision: EngineDecision,
    qmpSocketPath: String = "",
    displayBackend: String = "none",
): LaunchPlan {
    val engine = decision.engine
        ?: throw IllegalArgumentException("引擎不可用，不能生成启动命令: " + decision.reason)
    require(engine != Engine.WINE_AUX) { "Wine 无桌面，不生成进入桌面命令" }
    if (qmpSocketPath.isNotEmpty()) checkPath("QMP socket", qmpSocketPath)
    val warnings = mutableListOf<String>()
    val argv = mutableListOf(profile.guestArch.qemuBinary)
    if (engine == Engine.NATIVE_ARM64_VM) {
        argv += listOf("-machine", "virt", "-accel", "kvm", "-cpu", "host")
    } else {
        argv += listOf(
            "-machine", "q35", "-accel", "tcg,thread=multi",
            "-cpu", if (profile.guestArch == GuestArch.X64) "qemu64" else "qemu32",
        )
        warnings += "QEMU 软件模拟明显慢于真机，属预期表现"
        if (decision.experimental) warnings += "x64 实验档：兼容与性能均不作承诺"
    }
    argv += listOf("-smp", profile.vcpus.toString(), "-m", "${profile.ramGib}G")
    // 存储走 IDE 兼容路径：virtio 盘要先注入驱动，属后续优化，
    // 最小启动链先保证官方镜像无人值守能装（storage 口径）。
    argv += listOf(
        "-drive",
        "file=${profile.diskPath},format=qcow2,if=ide,index=0,media=disk",
    )
    if (profile.installMode) {
        argv += listOf(
            "-drive",
            "file=${profile.isoPath},format=raw,if=ide,index=2,media=cdrom,readonly=on",
            "-boot", "order=d,menu=off",
        )
        warnings += "安装模式：从官方镜像启动，装完请移除镜像再进桌面"
    } else {
        argv += listOf("-boot", "order=c,menu=off")
    }
    argv += listOf("-vga", "std", "-device", "usb-tablet,id=input-tablet")
    if (profile.usbPassthrough) {
        // 只预留控制器；真机设备运行时经 QMP getfd+device_add
        // fdname 直通动态加入，不在 argv 写死（usb 口径）。
        argv += listOf("-device", "qemu-xhci,id=xhci")
    }
    if (profile.networkNat) {
        argv += listOf("-netdev", "user,id=net0", "-device", "e1000,netdev=net0")
    } else {
        warnings += "已选择断网：Windows 内无网络"
    }
    if (profile.audio) {
        argv += listOf(
            "-audiodev", "none,id=snd0",
            "-device", "ich9-intel-hda",
            "-device", "hda-output,audiodev=snd0",
        )
    }
    if (qmpSocketPath.isNotEmpty()) {
        argv += listOf("-qmp", "unix:$qmpSocketPath,server=on,wait=off")
    }
    argv += listOf("-display", displayBackend)
    return LaunchPlan(
        engine = engine,
        argv = argv.toList(),
        experimental = decision.experimental,
        warnings = warnings.toList(),
        qmpSocketPath = qmpSocketPath,
    )
}

/** 平台层注入的事实；UNKNOWN=没探出来，不许当通过。 */
data class PreflightInput(
    val diskExists: TriState = TriState.UNKNOWN,
    val isoExists: TriState = TriState.UNKNOWN,
    /** 0=未核实。 */
    val hostRamGib: Int = 0,
    /** 0=未核实（不拦截，只在探到不足时拦）。 */
    val freeStorageGib: Int = 0,
)

/** 启动前拦截项：人话原因 + 用户下一步，首页置灰直接展示。 */
data class Blocker(
    val reason: String,
    val action: String,
)

data class PreflightReport(
    val canLaunch: Boolean,
    val blockers: List<Blocker> = emptyList(),
    val warnings: List<String> = emptyList(),
) {
    /** 首页置灰原因取第一条拦截；无拦截为空串。 */
    val greyReason: String get() = blockers.firstOrNull()?.reason ?: ""
}

/**
 * 启动前检查：引擎/系统盘/安装镜像未核实一律拦截不假装通过；
 * 客户机内存须给宿主留 4 GiB，可用空间 <2 GiB 拦截。
 */
fun runPreflight(
    profile: VmProfile,
    decision: EngineDecision,
    facts: PreflightInput,
): PreflightReport {
    val blockers = mutableListOf<Blocker>()
    val warnings = mutableListOf<String>()
    if (decision.engine == null) {
        blockers += Blocker(decision.reason, "按提示换镜像或补齐引擎条件")
    }
    if (!facts.diskExists.isPass) {
        blockers += Blocker(
            if (facts.diskExists.isUnknown) {
                "系统盘未核实（没探出来），不假装能启动"
            } else {
                "系统盘文件不存在"
            },
            "在首页重新创建或导入系统盘",
        )
    }
    if (profile.installMode && !facts.isoExists.isPass) {
        blockers += Blocker(
            if (facts.isoExists.isUnknown) {
                "安装镜像未核实（没探出来），不假装能启动"
            } else {
                "安装镜像文件不存在"
            },
            "从微软官方重新下载或导入镜像",
        )
    }
    if (facts.hostRamGib > 0) {
        // 宿主至少留 4 GiB（storage 口径），不够就拦下明示
        if (profile.ramGib > facts.hostRamGib - 4) {
            blockers += Blocker(
                "客户机内存 ${profile.ramGib} GiB 超出可用额度" +
                    "（手机 ${facts.hostRamGib} GiB 须给系统留 4 GiB）",
                "在设置里调低客户机内存或关掉后台大应用",
            )
        }
    } else {
        warnings += "手机内存未核实，启动后可能被系统杀进程"
    }
    if (facts.freeStorageGib != 0 && facts.freeStorageGib < 2) {
        blockers += Blocker(
            "手机可用空间不足 2 GiB，Windows 写入会失败",
            "先清理空间再进入桌面",
        )
    }
    if (decision.experimental) warnings += decision.reason
    return PreflightReport(
        canLaunch = blockers.isEmpty(),
        blockers = blockers.toList(),
        warnings = warnings.toList(),
    )
}

/**
 * 一次「进入桌面」会话状态机；非法跳转抛错，不静默吞状态。
 * 进程拉起/退出、桌面到达信号由平台层喂入（平台层未接，未真机）。
 * 时间戳由调用方注入（秒），本层不读时钟，便于契约自测。
 */
class LaunchSession(
    val bootTimeoutSeconds: Long = BOOT_TIMEOUT_SECONDS,
) {
    init {
        require(bootTimeoutSeconds > 0) { "启动超时必须为正数" }
    }

    var state: LaunchState = LaunchState.IDLE
        private set
    var pid: Int? = null
        private set
    var failureReason: String = ""
        private set
    private var startedAtSeconds: Double? = null

    /** 输入悬浮钮只进 Windows 桌面后显示，首页/设置/启动中都不显示。 */
    val inputButtonVisible: Boolean get() = state == LaunchState.DESKTOP

    /** 当前画面：桌面内为 WINDOWS_DESKTOP，其余回首页。 */
    val surface: ShellSurface
        get() = if (state == LaunchState.DESKTOP) {
            ShellSurface.WINDOWS_DESKTOP
        } else {
            ShellSurface.HOME
        }

    val busy: Boolean get() = state.busy

    private fun requireState(vararg states: LaunchState, action: String) {
        require(state in states) {
            "$action 时状态应为 ${states.map { it.wire }}，当前 ${state.wire}"
        }
    }

    fun beginPreflight() {
        requireState(
            LaunchState.IDLE, LaunchState.STOPPED, LaunchState.FAILED,
            action = "开始启动前检查",
        )
        state = LaunchState.PREFLIGHT
        failureReason = ""
        pid = null
    }

    fun preflightFailed(reason: String) {
        requireState(LaunchState.PREFLIGHT, action = "检查失败")
        state = LaunchState.FAILED
        failureReason = reason.ifEmpty { "启动前检查未通过" }
    }

    fun processStarted(pid: Int, nowSeconds: Double) {
        requireState(LaunchState.PREFLIGHT, action = "进程拉起")
        require(pid > 0) { "进程 pid 异常: $pid" }
        this.pid = pid
        startedAtSeconds = nowSeconds
        state = LaunchState.STARTING
    }

    fun bootScreenSeen() {
        requireState(LaunchState.STARTING, action = "见到启动画面")
        state = LaunchState.BOOTING
    }

    fun desktopReached() {
        requireState(
            LaunchState.STARTING, LaunchState.BOOTING,
            action = "进入桌面",
        )
        state = LaunchState.DESKTOP
    }

    fun requestShutdown() {
        requireState(
            LaunchState.DESKTOP, LaunchState.BOOTING, LaunchState.STARTING,
            action = "请求关机",
        )
        state = LaunchState.SHUTTING_DOWN
    }

    fun processExited(exitCode: Int) {
        requireState(
            LaunchState.STARTING, LaunchState.BOOTING,
            LaunchState.DESKTOP, LaunchState.SHUTTING_DOWN,
            action = "进程退出",
        )
        when {
            exitCode == 0 && state in
                setOf(LaunchState.DESKTOP, LaunchState.SHUTTING_DOWN) ->
                state = LaunchState.STOPPED
            exitCode == 0 -> {
                state = LaunchState.FAILED
                failureReason = "Windows 在进桌面之前就退出了，未假装成功"
            }
            else -> {
                state = LaunchState.FAILED
                failureReason = "引擎进程异常退出（退出码 $exitCode）"
            }
        }
        pid = null
    }

    fun fail(reason: String) {
        requireState(
            LaunchState.PREFLIGHT, LaunchState.STARTING, LaunchState.BOOTING,
            LaunchState.DESKTOP, LaunchState.SHUTTING_DOWN,
            action = "标记失败",
        )
        state = LaunchState.FAILED
        failureReason = reason.ifEmpty { "启动失败" }
        pid = null
    }

    /** 启动超时判定；超时转 FAILED 并返回 true，未超时/不在启动中返回 false。 */
    fun checkTimeout(nowSeconds: Double): Boolean {
        if (state !in setOf(LaunchState.STARTING, LaunchState.BOOTING)) return false
        val startedAt = startedAtSeconds ?: return false
        if (nowSeconds - startedAt > bootTimeoutSeconds) {
            state = LaunchState.FAILED
            failureReason = "超过 ${bootTimeoutSeconds / 60} 分钟还没进桌面，" +
                "已停止等待（可重试或换轻量镜像）"
            pid = null
            return true
        }
        return false
    }

    fun reset() {
        requireState(
            LaunchState.STOPPED, LaunchState.FAILED, LaunchState.IDLE,
            action = "重置会话",
        )
        state = LaunchState.IDLE
        pid = null
        failureReason = ""
        startedAtSeconds = null
    }
}

/**
 * 首页主按钮与状态文案（完整判定版）：只有首页/设置两页，无刷机
 * 入口；置灰必须写原因。core/model 的 homeView 是信号版契约，
 * 本函数吃真实 profile/decision/preflight/session，与 Python
 * launch.home_view 逐条对齐。
 */
fun homeView(
    profile: VmProfile?,
    decision: EngineDecision?,
    preflight: PreflightReport?,
    session: LaunchSession,
): HomeView {
    if (session.state == LaunchState.DESKTOP) {
        return HomeView(
            primaryLabel = "已在桌面",
            primaryEnabled = false,
            statusText = "Windows 运行中",
            inputButtonVisible = true,
        )
    }
    if (session.busy) {
        val label = when (session.state) {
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
    if (profile == null) {
        return HomeView(
            primaryEnabled = false,
            greyReason = "还没有 Windows，先选镜像安装",
            statusText = "未安装",
        )
    }
    val badge = decision?.badge ?: ""
    if (session.state == LaunchState.FAILED) {
        return HomeView(
            primaryLabel = "重试进入桌面",
            primaryEnabled = preflight?.canLaunch == true,
            greyReason = if (preflight != null && !preflight.canLaunch) {
                preflight.greyReason
            } else {
                ""
            },
            badge = badge,
            statusText = session.failureReason,
        )
    }
    if (preflight == null || !preflight.canLaunch) {
        return HomeView(
            primaryEnabled = false,
            greyReason = preflight?.greyReason ?: "启动条件未核实",
            badge = badge,
            statusText = "暂不能启动",
        )
    }
    return HomeView(
        primaryEnabled = true,
        badge = badge,
        statusText = "${profile.name} 就绪",
    )
}

/** 两页固定顺序，与 Python launch.UI_PAGES 一致；导航渲染共用。 */
val UI_PAGES: List<ShellPage> = ShellPage.ALL
