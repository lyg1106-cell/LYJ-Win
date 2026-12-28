package com.lyjandroid.windows.core.model

/**
 * core/model 首批契约自测（零依赖断言 main，未接 JUnit）。
 *
 * 与 Python 原型同输入同判定：launch.select_engine / home_view、
 * 三引擎同名同值、两页口径、悬浮钮只进桌面显示。
 * Gradle 侧接 JUnit 后把每组 check 迁成 @Test，断言内容不变。
 * 本地可用 kotlin-compiler-embeddable 编译 core/model 后
 * `java -cp <out>:<kotlin-stdlib> com.lyjandroid.windows.core.model.CoreModelContractTestKt`
 * 真跑；未真机、未跑 Gradle/Android 构建时如实标注。
 */

private var passed = 0
private var failed = 0

private fun check(name: String, cond: Boolean) {
    if (cond) {
        passed++
    } else {
        failed++
        println("FAIL  $name")
    }
}

fun main() {
    // ---- TriState：未知≠失败≠通过
    check("YES 通过", TriState.YES.isPass && !TriState.YES.isFail)
    check("NO 失败", TriState.NO.isFail && !TriState.NO.isPass)
    check("UNKNOWN 不通过也不失败",
        TriState.UNKNOWN.isUnknown && !TriState.UNKNOWN.isPass &&
            !TriState.UNKNOWN.isFail)
    check("of(null)=UNKNOWN", TriState.of(null) == TriState.UNKNOWN)
    check("of(true/false)", TriState.of(true) == TriState.YES &&
        TriState.of(false) == TriState.NO)
    check("and 齐备", (TriState.YES and TriState.YES) == TriState.YES)
    check("and 未知不被盖", (TriState.YES and TriState.UNKNOWN) ==
        TriState.UNKNOWN)
    check("and 任一 NO 即 NO", (TriState.UNKNOWN and TriState.NO) ==
        TriState.NO)
    check("or 任一 YES 即 YES", (TriState.NO or TriState.YES) == TriState.YES)
    check("or 未知保留", (TriState.NO or TriState.UNKNOWN) ==
        TriState.UNKNOWN)
    check("not 未知仍未知", !TriState.UNKNOWN == TriState.UNKNOWN)
    check("wire 回读", TriState.fromWire("yes") == TriState.YES &&
        TriState.fromWire("bogus") == TriState.UNKNOWN &&
        TriState.fromWire(null) == TriState.UNKNOWN)

    // ---- Engine：三引擎同名同值（对 Python 原型）
    check("三引擎 wire", Engine.entries.map { it.wire } ==
        listOf("native_arm64_vm", "qemu_x86", "wine_aux"))
    check("驱动文案按引擎分",
        Engine.NATIVE_ARM64_VM.driverNote.contains("仅承诺已实测") &&
            Engine.QEMU_X86.driverNote.contains("完整驱动归真虚拟机") &&
            Engine.WINE_AUX.driverNote.contains("不承诺任何驱动"))
    check("Wine 无桌面", !Engine.WINE_AUX.hasWindowsDesktop &&
        Engine.QEMU_X86.hasWindowsDesktop &&
        Engine.NATIVE_ARM64_VM.hasWindowsDesktop)
    check("原生须 Root+虚拟化、QEMU 免 Root",
        Engine.NATIVE_ARM64_VM.requiresRoot &&
            Engine.NATIVE_ARM64_VM.requiresHwVirt &&
            !Engine.QEMU_X86.requiresRoot)
    check("Engine fromWire 认不出不猜",
        Engine.fromWire("qemu_x86") == Engine.QEMU_X86 &&
            Engine.fromWire("bogus") == null)
    check("x64 实验标", GuestArch.X64.experimental &&
        GuestArch.X64.badge == "实验" && !GuestArch.X86.experimental &&
        GuestArch.ARM64.badge.isEmpty())

    // ---- selectEngine：与 Python launch.select_engine 同判定
    val qemuOk = HostCapability(qemuAvailable = TriState.YES)
    val dX86 = selectEngine(qemuOk, GuestArch.X86)
    check("x86 免 Root QEMU", dX86.engine == Engine.QEMU_X86 &&
        !dX86.experimental && dX86.badge.isEmpty())
    val dX64 = selectEngine(qemuOk, GuestArch.X64)
    check("x64 QEMU 带实验标", dX64.engine == Engine.QEMU_X86 &&
        dX64.experimental && dX64.badge == "实验")
    val dQemuUnknown = selectEngine(HostCapability(), GuestArch.X86)
    check("QEMU 未核实不假装可用", dQemuUnknown.engine == null &&
        dQemuUnknown.reason.contains("未核实"))
    val dQemuNo = selectEngine(
        HostCapability(qemuAvailable = TriState.NO), GuestArch.X64)
    check("QEMU 未就绪明示且保留实验标", dQemuNo.engine == null &&
        dQemuNo.experimental && dQemuNo.reason.contains("未就绪"))
    val nativeOk = HostCapability(
        rootAvailable = TriState.YES, hwVirtAvailable = TriState.YES)
    val dArm = selectEngine(nativeOk, GuestArch.ARM64)
    check("ARM64 原生推荐", dArm.engine == Engine.NATIVE_ARM64_VM &&
        dArm.badge == "原生 · 推荐")
    val dArmNoRoot = selectEngine(
        HostCapability(rootAvailable = TriState.NO,
            hwVirtAvailable = TriState.YES), GuestArch.ARM64)
    check("ARM64 无 Root 明示免 Root 路径", dArmNoRoot.engine == null &&
        dArmNoRoot.reason.contains("需要 Root"))
    val dArmUnknown = selectEngine(HostCapability(), GuestArch.ARM64)
    check("ARM64 条件未核实不假装", dArmUnknown.engine == null &&
        dArmUnknown.reason.contains("未核实"))
    val dWine = selectEngine(qemuOk, GuestArch.X86, Engine.WINE_AUX)
    check("Wine 不能进桌面", dWine.engine == null &&
        dWine.reason.contains("没有 Windows 桌面"))
    val dMismatch = selectEngine(qemuOk, GuestArch.X86,
        Engine.NATIVE_ARM64_VM)
    check("架构错配不静默换引擎", dMismatch.engine == null &&
        dMismatch.fallback == Engine.QEMU_X86 &&
        dMismatch.fallbackRequiresConfirmation)
    val dArmQemu = selectEngine(nativeOk, GuestArch.ARM64,
        Engine.QEMU_X86)
    check("ARM64 镜像不用 x86 引擎", dArmQemu.engine == null &&
        dArmQemu.fallback == Engine.NATIVE_ARM64_VM &&
        dArmQemu.fallbackRequiresConfirmation)

    // ---- 两页状态：只有首页/设置，悬浮钮只进桌面显示
    check("两页固定", ShellPage.ALL.map { it.wire } ==
        listOf("home", "settings"))
    val home = ShellState()
    check("默认首页无悬浮钮", home.page == ShellPage.HOME &&
        !home.inputButtonVisible && home.surface == ShellSurface.HOME)
    val settings = home.selectPage(ShellPage.SETTINGS)
    check("设置页无悬浮钮", settings.surface == ShellSurface.SETTINGS &&
        !settings.inputButtonVisible)
    val booting = home.withLaunchState(LaunchState.BOOTING)
    check("启动中无悬浮钮", !booting.inputButtonVisible &&
        booting.surface == ShellSurface.HOME && booting.launchState.busy)
    val desktop = settings.withLaunchState(LaunchState.DESKTOP)
    check("进桌面才显悬浮钮", desktop.inputButtonVisible &&
        desktop.surface == ShellSurface.WINDOWS_DESKTOP)
    check("切页不改启动状态",
        desktop.selectPage(ShellPage.HOME).launchState ==
            LaunchState.DESKTOP)
    check("LaunchState wire", LaunchState.entries.map { it.wire } ==
        listOf("idle", "preflight", "starting", "booting", "desktop",
            "shutting_down", "stopped", "failed"))

    // ---- homeView：置灰写原因、未核实不当通过
    val vDesktop = homeView(desktop, TriState.YES, TriState.YES)
    check("已在桌面", vDesktop.primaryLabel == "已在桌面" &&
        !vDesktop.primaryEnabled && vDesktop.inputButtonVisible &&
        vDesktop.pages == ShellPage.ALL)
    val vBusy = homeView(booting, TriState.YES, TriState.YES)
    check("启动中置灰写原因", !vBusy.primaryEnabled &&
        vBusy.greyReason.isNotEmpty() && !vBusy.inputButtonVisible)
    val vNoProfile = homeView(home, TriState.NO, TriState.NO)
    check("未安装置灰写原因", !vNoProfile.primaryEnabled &&
        vNoProfile.greyReason.contains("先选镜像") &&
        vNoProfile.statusText == "未安装")
    val vUnknownProfile = homeView(home, TriState.UNKNOWN,
        TriState.UNKNOWN)
    check("未核实不当未安装也不当通过", !vUnknownProfile.primaryEnabled &&
        vUnknownProfile.statusText == "未核实")
    val vBlocked = homeView(home, TriState.YES, TriState.NO,
        greyReason = "手机可用空间不足 2 GiB", badge = "实验")
    check("预检拦截置灰带原因与实验标", !vBlocked.primaryEnabled &&
        vBlocked.greyReason.contains("空间不足") && vBlocked.badge == "实验")
    val vFailed = homeView(home.withLaunchState(LaunchState.FAILED),
        TriState.YES, TriState.YES, failureReason = "引擎进程异常退出")
    check("失败可重试且明示原因", vFailed.primaryLabel == "重试进入桌面" &&
        vFailed.primaryEnabled && vFailed.statusText.contains("异常退出"))
    val vReady = homeView(home, TriState.YES, TriState.YES,
        readyStatusText = "Win10 就绪")
    check("就绪可进桌面", vReady.primaryEnabled &&
        vReady.primaryLabel == "进入桌面" && !vReady.inputButtonVisible)

    println("core/model 契约自测: $passed 通过, $failed 失败")
    if (failed > 0) kotlin.system.exitProcess(1)
}
