#!/usr/bin/env python3
"""launch_core 自测（纯标准库，check 列表风格与同仓一致）。"""
import sys

from launch_core import (
    PACKAGE_ID, UI_PAGES, UNKNOWN_EXE_DEFAULT_FOCUS,
    UNKNOWN_EXE_RECOMMENDED, Engine, GuestArch, HomeView, HostCapability,
    LaunchSession, LaunchState, PreflightInput, VmProfile,
    build_launch_plan, home_view, run_preflight, select_engine,
)

checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    if not cond:
        print(f"FAIL: {name}")


def host(**kw):
    base = dict(root_available=False, hw_virt_available=False,
                qemu_available=True)
    base.update(kw)
    return HostCapability(**base)


def profile(**kw):
    base = dict(vm_id="vm1", name="Windows 10", guest_arch=GuestArch.X86,
                disk_path="/data/disks/win10.qcow2")
    base.update(kw)
    return VmProfile(**base)


# ---- 引擎选择
d = select_engine(host(), GuestArch.X86)
check("x86免Root走QEMU", d.engine is Engine.QEMU_X86 and not d.experimental)
d = select_engine(host(), GuestArch.X64)
check("x64走QEMU带实验标", d.engine is Engine.QEMU_X86
      and d.experimental and d.badge == "实验")
d = select_engine(host(root_available=True, hw_virt_available=True),
                  GuestArch.ARM64)
check("ARM64齐备走原生推荐", d.engine is Engine.NATIVE_ARM64_VM
      and "推荐" in d.badge)
d = select_engine(host(), GuestArch.ARM64)
check("ARM64无Root不可用写原因", d.engine is None and "Root" in d.reason)
d = select_engine(host(root_available=None, hw_virt_available=None),
                  GuestArch.ARM64)
check("ARM64未探出不假装可用", d.engine is None and "未核实" in d.reason)
d = select_engine(host(qemu_available=False), GuestArch.X86)
check("QEMU未就绪拦截", d.engine is None and "未就绪" in d.reason)
d = select_engine(host(qemu_available=None), GuestArch.X86)
check("QEMU未探出不假装可用", d.engine is None and "未核实" in d.reason)
d = select_engine(host(), GuestArch.X86, preferred=Engine.WINE_AUX)
check("Wine不能进桌面", d.engine is None and "没有 Windows 桌面" in d.reason)
d = select_engine(host(root_available=True, hw_virt_available=True),
                  GuestArch.X86, preferred=Engine.NATIVE_ARM64_VM)
check("x86选原生被拦回退须确认", d.engine is None
      and d.fallback is Engine.QEMU_X86
      and d.fallback_requires_confirmation)
d = select_engine(host(root_available=True, hw_virt_available=True),
                  GuestArch.ARM64, preferred=Engine.QEMU_X86)
check("ARM64选QEMU被拦不静默换", d.engine is None
      and d.fallback is Engine.NATIVE_ARM64_VM
      and d.fallback_requires_confirmation)
check("驱动文案按引擎分", "仅承诺已实测" in select_engine(
    host(root_available=True, hw_virt_available=True),
    GuestArch.ARM64).driver_note
    and "完整驱动归真虚拟机" in select_engine(
        host(), GuestArch.X86).driver_note)

# ---- 配置校验
for bad in [dict(vm_id=""), dict(name=""), dict(disk_path=""),
            dict(disk_path="/data/a,b.qcow2"),
            dict(disk_path="/data/a\nb.qcow2"),
            dict(iso_path="/data/win.img"),
            dict(vcpus=0), dict(vcpus=99), dict(ram_gib=0),
            dict(display_width=100)]:
    try:
        profile(**bad)
        check(f"坏配置拒绝{bad}", False)
    except ValueError:
        check(f"坏配置拒绝{bad}", True)
check("安装模式判定", profile(iso_path="/data/win.iso").install_mode
      and not profile().install_mode)

# ---- QEMU 命令生成
plan = build_launch_plan(profile(), select_engine(host(), GuestArch.X86),
                         qmp_socket_path="/data/run/qmp.sock")
check("x86二进制与TCG", plan.argv[0] == "qemu-system-i386"
      and "tcg,thread=multi" in plan.argv and "qemu32" in plan.argv)
check("系统盘IDE qcow2", any("file=/data/disks/win10.qcow2" in a
      and "format=qcow2" in a and "if=ide" in a for a in plan.argv))
check("默认从硬盘启动", "order=c,menu=off" in plan.argv)
check("NAT默认开", "user,id=net0" in plan.argv)
check("USB只预留xhci不写死设备", "qemu-xhci,id=xhci" in plan.argv
      and not any("usb-host" in a for a in plan.argv))
check("QMP socket入参", any(a.startswith("unix:/data/run/qmp.sock")
      for a in plan.argv))
check("argv为元组不经shell", isinstance(plan.argv, tuple)
      and "qemu-system-i386" in plan.shell_preview())

plan = build_launch_plan(
    profile(guest_arch=GuestArch.X64, iso_path="/data/win11.iso",
            network_nat=False, audio=False, usb_passthrough=False),
    select_engine(host(), GuestArch.X64))
check("x64二进制实验标", plan.argv[0] == "qemu-system-x86_64"
      and plan.experimental and any("实验档" in w for w in plan.warnings))
check("安装模式挂ISO从光盘启动", any("media=cdrom" in a for a in plan.argv)
      and "order=d,menu=off" in plan.argv)
check("断网无网卡并明示", "user,id=net0" not in plan.argv
      and any("断网" in w for w in plan.warnings))
check("关音频USB不生成对应参数", "ich9-intel-hda" not in plan.argv
      and "qemu-xhci,id=xhci" not in plan.argv)

plan = build_launch_plan(
    profile(guest_arch=GuestArch.ARM64),
    select_engine(host(root_available=True, hw_virt_available=True),
                  GuestArch.ARM64))
check("原生KVM host cpu", plan.argv[0] == "qemu-system-aarch64"
      and "kvm" in plan.argv and "host" in plan.argv)
try:
    build_launch_plan(profile(), select_engine(host(), GuestArch.ARM64))
    check("引擎不可用拒绝生成命令", False)
except ValueError:
    check("引擎不可用拒绝生成命令", True)
try:
    build_launch_plan(profile(), select_engine(host(), GuestArch.X86),
                      qmp_socket_path="/data/a,b.sock")
    check("QMP路径非法拒绝", False)
except ValueError:
    check("QMP路径非法拒绝", True)

# ---- 启动前检查
dec = select_engine(host(), GuestArch.X86)
r = run_preflight(profile(), dec,
                  PreflightInput(disk_exists=True, host_ram_gib=16,
                                 free_storage_gib=64))
check("条件齐备可启动", r.can_launch and not r.blockers)
r = run_preflight(profile(), dec, PreflightInput(disk_exists=None))
check("系统盘未核实拦截", not r.can_launch and "未核实" in r.grey_reason)
r = run_preflight(profile(), dec, PreflightInput(disk_exists=False))
check("系统盘不存在拦截写下一步", not r.can_launch
      and r.blockers[0].action)
r = run_preflight(profile(iso_path="/data/win.iso"), dec,
                  PreflightInput(disk_exists=True, iso_exists=False))
check("安装镜像缺失拦截", not r.can_launch)
r = run_preflight(profile(ram_gib=8), dec,
                  PreflightInput(disk_exists=True, host_ram_gib=8))
check("内存超额度拦截", not r.can_launch and "留 4 GiB" in r.grey_reason)
r = run_preflight(profile(), dec,
                  PreflightInput(disk_exists=True, host_ram_gib=16,
                                 free_storage_gib=1))
check("空间不足拦截", not r.can_launch)
r = run_preflight(profile(), select_engine(host(), GuestArch.ARM64),
                  PreflightInput(disk_exists=True))
check("引擎不可用进拦截清单", not r.can_launch and "Root" in r.grey_reason)

# ---- 状态机
s = LaunchSession()
check("初始首页无悬浮钮", s.state is LaunchState.IDLE
      and s.surface == "home" and not s.input_button_visible)
s.begin_preflight()
check("检查中忙碌无悬浮钮", s.busy and not s.input_button_visible)
s.process_started(pid=1234, now=1000.0)
s.boot_screen_seen()
check("启动中仍在首页无悬浮钮", s.state is LaunchState.BOOTING
      and s.surface == "home" and not s.input_button_visible)
s.desktop_reached()
check("进桌面才显悬浮钮", s.input_button_visible
      and s.surface == "windows_desktop")
s.request_shutdown()
s.process_exited(0)
check("正常关机停止", s.state is LaunchState.STOPPED
      and not s.input_button_visible)
s.begin_preflight()
check("停止后可再启动", s.state is LaunchState.PREFLIGHT)
s.preflight_failed("系统盘不存在")
check("检查失败停原地明示", s.state is LaunchState.FAILED
      and s.failure_reason == "系统盘不存在")
s.reset()
check("失败可重置回首页", s.state is LaunchState.IDLE)

s = LaunchSession(boot_timeout_seconds=60)
s.begin_preflight(); s.process_started(pid=7, now=0.0)
check("未超时不误判", not s.check_timeout(30.0))
check("超时转失败明示", s.check_timeout(61.0)
      and s.state is LaunchState.FAILED and "还没进桌面" in s.failure_reason)

s = LaunchSession()
s.begin_preflight(); s.process_started(pid=7, now=0.0)
s.process_exited(0)
check("进桌面前退出算失败不假装", s.state is LaunchState.FAILED)
s = LaunchSession()
s.begin_preflight(); s.process_started(pid=7, now=0.0); s.desktop_reached()
s.process_exited(1)
check("桌面中异常退出算失败", s.state is LaunchState.FAILED
      and "退出码 1" in s.failure_reason)
for fn in [lambda: LaunchSession().desktop_reached(),
           lambda: LaunchSession().process_started(1, 0.0),
           lambda: LaunchSession().request_shutdown()]:
    try:
        fn(); check("非法跳转拒绝", False)
    except ValueError:
        check("非法跳转拒绝", True)
try:
    s = LaunchSession(); s.begin_preflight(); s.process_started(0, 0.0)
    check("pid异常拒绝", False)
except ValueError:
    check("pid异常拒绝", True)

# ---- 首页视图模型
s = LaunchSession()
v = home_view(None, None, None, s)
check("无镜像置灰写原因", not v.primary_enabled and "先选镜像" in v.grey_reason)
dec = select_engine(host(), GuestArch.X64)
ok = run_preflight(profile(guest_arch=GuestArch.X64), dec,
                   PreflightInput(disk_exists=True, host_ram_gib=16,
                                  free_storage_gib=64))
v = home_view(profile(guest_arch=GuestArch.X64), dec, ok, s)
check("就绪可进入桌面带实验标", v.primary_enabled
      and v.primary_label == "进入桌面" and v.badge == "实验"
      and not v.input_button_visible)
bad = run_preflight(profile(), dec, PreflightInput(disk_exists=False))
v = home_view(profile(), dec, bad, s)
check("拦截时置灰写原因", not v.primary_enabled and v.grey_reason)
s.begin_preflight(); s.process_started(pid=9, now=0.0)
v = home_view(profile(), dec, ok, s)
check("启动中按钮禁用无悬浮钮", not v.primary_enabled
      and not v.input_button_visible)
s.desktop_reached()
v = home_view(profile(), dec, ok, s)
check("桌面中显悬浮钮", v.input_button_visible
      and v.primary_label == "已在桌面")
check("首页视图只有两页", v.pages == ("home", "settings"))

# ---- 口径一致性常量
check("两页UI", UI_PAGES == ("home", "settings"))
check("包名", PACKAGE_ID == "com.lyjandroid.windows")
check("未知exe默认焦点取消", UNKNOWN_EXE_DEFAULT_FOCUS == "cancel"
      and UNKNOWN_EXE_RECOMMENDED == "snapshot_first")

passed = sum(1 for _, c in checks if c)
print(f"\n{passed}/{len(checks)} 通过")
sys.exit(0 if passed == len(checks) else 1)
