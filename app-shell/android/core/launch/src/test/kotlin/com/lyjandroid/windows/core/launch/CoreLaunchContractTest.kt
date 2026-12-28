package com.lyjandroid.windows.core.launch

import com.lyjandroid.windows.core.model.Engine
import com.lyjandroid.windows.core.model.GuestArch
import com.lyjandroid.windows.core.model.HostCapability
import com.lyjandroid.windows.core.model.LaunchState
import com.lyjandroid.windows.core.model.ShellPage
import com.lyjandroid.windows.core.model.ShellSurface
import com.lyjandroid.windows.core.model.TriState
import com.lyjandroid.windows.core.model.selectEngine

/**
 * core/launch 契约自测（零依赖断言 main，未接 JUnit，未真机）。
 * 与 Python 原型 launch_core/test_launch_core 同输入同判定：
 * 配置校验、QEMU argv、启动前检查、状态机、首页视图、口径常量。
 * 引擎选择本体在 core/model 自测覆盖，此处只验启动链消费口径。
 * 本地可用 kotlin-compiler-embeddable 编译 core/model+core/launch 后
 * `java -cp <out>:<kotlin-stdlib> com.lyjandroid.windows.core.launch.CoreLaunchContractTestKt`
 * 真跑；未真机、未跑 Gradle/Android 构建时如实标注。
 */

private var passed = 0
private var failed = 0

private fun check(name: String, cond: Boolean) {
    if (cond) passed++ else { failed++; println("FAIL  $name") }
}

private fun throws(block: () -> Unit): Boolean =
    try { block(); false } catch (e: IllegalArgumentException) { true }

private fun host(
    root: TriState = TriState.NO,
    hwVirt: TriState = TriState.NO,
    qemu: TriState = TriState.YES,
) = HostCapability(root, hwVirt, qemu)

private fun profile(
    vmId: String = "vm1",
    name: String = "Windows 10",
    guestArch: GuestArch = GuestArch.X86,
    diskPath: String = "/data/disks/win10.qcow2",
    isoPath: String = "",
    vcpus: Int = 4,
    ramGib: Int = 4,
    displayWidth: Int = 1920,
    displayHeight: Int = 1080,
    networkNat: Boolean = true,
    audio: Boolean = true,
    usbPassthrough: Boolean = true,
) = VmProfile(
    vmId, name, guestArch, diskPath, isoPath, vcpus, ramGib,
    displayWidth, displayHeight, networkNat, audio, usbPassthrough,
)

fun main() {
    // ---- 配置校验（坏配置逐项拒绝，防 QEMU 参数注入）
    check("坏配置 vmId 空", throws { profile(vmId = "") })
    check("坏配置名称空", throws { profile(name = "") })
    check("坏配置系统盘空", throws { profile(diskPath = "") })
    check("坏配置系统盘逗号", throws { profile(diskPath = "/data/a,b.qcow2") })
    check("坏配置系统盘换行", throws { profile(diskPath = "/data/a\nb.qcow2") })
    check("坏配置镜像非 iso", throws { profile(isoPath = "/data/win.img") })
    check("坏配置 vcpus 0", throws { profile(vcpus = 0) })
    check("坏配置 vcpus 99", throws { profile(vcpus = 99) })
    check("坏配置内存 0", throws { profile(ramGib = 0) })
    check("坏配置分辨率过小", throws { profile(displayWidth = 100) })
    check("安装模式判定", profile(isoPath = "/data/win.iso").installMode &&
        !profile().installMode)

    // ---- QEMU 命令生成
    var plan = buildLaunchPlan(
        profile(), selectEngine(host(), GuestArch.X86),
        qmpSocketPath = "/data/run/qmp.sock",
    )
    check("x86 二进制与 TCG", plan.argv[0] == "qemu-system-i386" &&
        "tcg,thread=multi" in plan.argv && "qemu32" in plan.argv)
    check("系统盘 IDE qcow2", plan.argv.any {
        "file=/data/disks/win10.qcow2" in it && "format=qcow2" in it && "if=ide" in it
    })
    check("默认从硬盘启动", "order=c,menu=off" in plan.argv)
    check("NAT 默认开", "user,id=net0" in plan.argv)
    check("USB 只预留 xhci 不写死设备", "qemu-xhci,id=xhci" in plan.argv &&
        plan.argv.none { "usb-host" in it })
    check("QMP socket 入参", plan.argv.any { it.startsWith("unix:/data/run/qmp.sock") })
    check("argv 列表不经 shell", "qemu-system-i386" in plan.shellPreview() &&
        plan.qmpSocketPath == "/data/run/qmp.sock")
    check("显示后端占位明示", plan.argv.takeLast(2) == listOf("-display", "none"))

    plan = buildLaunchPlan(
        profile(
            guestArch = GuestArch.X64, isoPath = "/data/win11.iso",
            networkNat = false, audio = false, usbPassthrough = false,
        ),
        selectEngine(host(), GuestArch.X64),
    )
    check("x64 二进制实验标", plan.argv[0] == "qemu-system-x86_64" &&
        plan.experimental && plan.warnings.any { "实验档" in it })
    check("安装模式挂 ISO 从光盘启动", plan.argv.any { "media=cdrom" in it } &&
        "order=d,menu=off" in plan.argv)
    check("断网无网卡并明示", "user,id=net0" !in plan.argv &&
        plan.warnings.any { "断网" in it })
    check("关音频 USB 不生成对应参数", "ich9-intel-hda" !in plan.argv &&
        "qemu-xhci,id=xhci" !in plan.argv)

    plan = buildLaunchPlan(
        profile(guestArch = GuestArch.ARM64),
        selectEngine(host(TriState.YES, TriState.YES), GuestArch.ARM64),
    )
    check("原生 KVM host cpu", plan.argv[0] == "qemu-system-aarch64" &&
        "kvm" in plan.argv && "host" in plan.argv)
    check("引擎不可用拒绝生成命令", throws {
        buildLaunchPlan(profile(), selectEngine(host(), GuestArch.ARM64))
    })
    check("Wine 拒绝生成桌面命令", throws {
        buildLaunchPlan(
            profile(),
            selectEngine(host(), GuestArch.X86, preferred = Engine.WINE_AUX)
                .copy(engine = Engine.WINE_AUX),
        )
    })
    check("QMP 路径非法拒绝", throws {
        buildLaunchPlan(
            profile(), selectEngine(host(), GuestArch.X86),
            qmpSocketPath = "/data/a,b.sock",
        )
    })

    // ---- 启动前检查（未核实拦截、置灰写原因与下一步）
    val dec = selectEngine(host(), GuestArch.X86)
    var r = runPreflight(
        profile(), dec,
        PreflightInput(TriState.YES, hostRamGib = 16, freeStorageGib = 64),
    )
    check("条件齐备可启动", r.canLaunch && r.blockers.isEmpty())
    r = runPreflight(profile(), dec, PreflightInput(diskExists = TriState.UNKNOWN))
    check("系统盘未核实拦截", !r.canLaunch && "未核实" in r.greyReason)
    r = runPreflight(profile(), dec, PreflightInput(diskExists = TriState.NO))
    check("系统盘不存在拦截写下一步", !r.canLaunch &&
        r.blockers[0].action.isNotEmpty())
    r = runPreflight(
        profile(isoPath = "/data/win.iso"), dec,
        PreflightInput(TriState.YES, isoExists = TriState.NO),
    )
    check("安装镜像缺失拦截", !r.canLaunch)
    r = runPreflight(
        profile(isoPath = "/data/win.iso"), dec,
        PreflightInput(TriState.YES, isoExists = TriState.UNKNOWN),
    )
    check("安装镜像未核实拦截", !r.canLaunch && "未核实" in r.greyReason)
    r = runPreflight(
        profile(ramGib = 8), dec,
        PreflightInput(TriState.YES, hostRamGib = 8),
    )
    check("内存超额度拦截", !r.canLaunch && "留 4 GiB" in r.greyReason)
    r = runPreflight(
        profile(), dec,
        PreflightInput(TriState.YES, hostRamGib = 16, freeStorageGib = 1),
    )
    check("空间不足拦截", !r.canLaunch)
    r = runPreflight(
        profile(), selectEngine(host(), GuestArch.ARM64),
        PreflightInput(diskExists = TriState.YES),
    )
    check("引擎不可用进拦截清单", !r.canLaunch && "Root" in r.greyReason)
    r = runPreflight(profile(), dec, PreflightInput(diskExists = TriState.YES))
    check("内存未核实只警告不拦截", r.canLaunch &&
        r.warnings.any { "内存未核实" in it })

    // ---- 状态机（悬浮钮只进桌面、进桌面前退出算失败、超时明示）
    var s = LaunchSession()
    check("初始首页无悬浮钮", s.state == LaunchState.IDLE &&
        s.surface == ShellSurface.HOME && !s.inputButtonVisible)
    s.beginPreflight()
    check("检查中忙碌无悬浮钮", s.busy && !s.inputButtonVisible)
    s.processStarted(pid = 1234, nowSeconds = 1000.0)
    s.bootScreenSeen()
    check("启动中仍在首页无悬浮钮", s.state == LaunchState.BOOTING &&
        s.surface == ShellSurface.HOME && !s.inputButtonVisible)
    s.desktopReached()
    check("进桌面才显悬浮钮", s.inputButtonVisible &&
        s.surface == ShellSurface.WINDOWS_DESKTOP)
    s.requestShutdown()
    s.processExited(0)
    check("正常关机停止", s.state == LaunchState.STOPPED && !s.inputButtonVisible)
    s.beginPreflight()
    check("停止后可再启动", s.state == LaunchState.PREFLIGHT)
    s.preflightFailed("系统盘不存在")
    check("检查失败停原地明示", s.state == LaunchState.FAILED &&
        s.failureReason == "系统盘不存在")
    s.reset()
    check("失败可重置回首页", s.state == LaunchState.IDLE)

    s = LaunchSession(bootTimeoutSeconds = 60)
    s.beginPreflight(); s.processStarted(pid = 7, nowSeconds = 0.0)
    check("未超时不误判", !s.checkTimeout(30.0))
    check("超时转失败明示", s.checkTimeout(61.0) &&
        s.state == LaunchState.FAILED && "还没进桌面" in s.failureReason)

    s = LaunchSession()
    s.beginPreflight(); s.processStarted(pid = 7, nowSeconds = 0.0)
    s.processExited(0)
    check("进桌面前退出算失败不假装", s.state == LaunchState.FAILED)
    s = LaunchSession()
    s.beginPreflight(); s.processStarted(pid = 7, nowSeconds = 0.0)
    s.desktopReached(); s.processExited(1)
    check("桌面中异常退出算失败", s.state == LaunchState.FAILED &&
        "退出码 1" in s.failureReason)
    check("非法跳转拒绝 进桌面", throws { LaunchSession().desktopReached() })
    check("非法跳转拒绝 进程拉起", throws { LaunchSession().processStarted(1, 0.0) })
    check("非法跳转拒绝 关机", throws { LaunchSession().requestShutdown() })
    check("pid 异常拒绝", throws {
        val x = LaunchSession(); x.beginPreflight(); x.processStarted(0, 0.0)
    })
    check("超时参数非正拒绝", throws { LaunchSession(bootTimeoutSeconds = 0) })

    // ---- 首页视图模型（两页、置灰写原因、实验标、悬浮钮）
    s = LaunchSession()
    var v = homeView(null, null, null, s)
    check("无镜像置灰写原因", !v.primaryEnabled && "先选镜像" in v.greyReason)
    val dec64 = selectEngine(host(), GuestArch.X64)
    val ok = runPreflight(
        profile(guestArch = GuestArch.X64), dec64,
        PreflightInput(TriState.YES, hostRamGib = 16, freeStorageGib = 64),
    )
    v = homeView(profile(guestArch = GuestArch.X64), dec64, ok, s)
    check("就绪可进入桌面带实验标", v.primaryEnabled &&
        v.primaryLabel == "进入桌面" && v.badge == "实验" &&
        !v.inputButtonVisible)
    val bad = runPreflight(
        profile(), dec64, PreflightInput(diskExists = TriState.NO),
    )
    v = homeView(profile(), dec64, bad, s)
    check("拦截时置灰写原因", !v.primaryEnabled && v.greyReason.isNotEmpty())
    v = homeView(profile(), dec64, null, s)
    check("预检缺失置灰未核实", !v.primaryEnabled &&
        v.greyReason == "启动条件未核实")
    s.beginPreflight(); s.processStarted(pid = 9, nowSeconds = 0.0)
    v = homeView(profile(), dec64, ok, s)
    check("启动中按钮禁用无悬浮钮", !v.primaryEnabled && !v.inputButtonVisible)
    s.desktopReached()
    v = homeView(profile(), dec64, ok, s)
    check("桌面中显悬浮钮", v.inputButtonVisible && v.primaryLabel == "已在桌面")
    check("首页视图只有两页", v.pages == listOf(ShellPage.HOME, ShellPage.SETTINGS))

    s = LaunchSession()
    s.beginPreflight(); s.preflightFailed("系统盘不存在")
    v = homeView(profile(), dec, ok, s)
    check("失败给重试入口", v.primaryLabel == "重试进入桌面" && v.primaryEnabled &&
        v.statusText == "系统盘不存在")

    // ---- 口径一致性常量
    check("两页 UI", UI_PAGES == listOf(ShellPage.HOME, ShellPage.SETTINGS))
    check("包名", PACKAGE_ID == "com.lyjandroid.windows")
    check("启动超时 15 分钟", BOOT_TIMEOUT_SECONDS == 900L)
    check("QEMU 二进制三架构", GuestArch.X86.qemuBinary == "qemu-system-i386" &&
        GuestArch.X64.qemuBinary == "qemu-system-x86_64" &&
        GuestArch.ARM64.qemuBinary == "qemu-system-aarch64")

    println("core/launch 契约自测: $passed 通过, $failed 失败")
    if (failed > 0) kotlin.system.exitProcess(1)
}
