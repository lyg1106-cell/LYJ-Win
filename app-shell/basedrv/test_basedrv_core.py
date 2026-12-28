#!/usr/bin/env python3
"""basedrv_core 自测：python3 test_basedrv_core.py，
全部通过退出码 0。合成驱动包/信号构造，不依赖真实驱动/真机。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from basedrv_core import (ACCEPTANCE_ITEMS, AcceptanceSession, Arch,
                          ChannelState, CheckResult, DriverCategory,
                          DriverPackage, DriverSource, Engine,
                          InjectionPhase, InputSignals, InputVerdict,
                          PlanVerdict, SignatureState,
                          assess_input_readiness, build_injection_plan)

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


def pkg(name="viostor", category=DriverCategory.STORAGE,
        archs=frozenset({Arch.X86, Arch.X64}),
        source=DriverSource.VIRTIO_OFFICIAL,
        signature=SignatureState.SIGNED_VERIFIED,
        version="100.95.104.24000",
        inf_path=r"C:\drivers\viostor\viostor.inf",
        device_present=True):
    return DriverPackage(name, category, archs, source, signature,
                         version, inf_path, device_present)


def full_set():
    return [
        pkg(),
        pkg("NetKVM", DriverCategory.NETWORK,
            inf_path=r"C:\drivers\NetKVM\netkvm.inf"),
        pkg("qxldod", DriverCategory.DISPLAY,
            inf_path=r"C:\drivers\qxldod\qxldod.inf"),
        pkg("vioinput", DriverCategory.INPUT,
            inf_path=r"C:\drivers\vioinput\vioinput.inf"),
    ]


# ---- 驱动包构造校验
check("合法驱动包构造", pkg().boot_critical)
check("非法包名拒绝", raises(lambda: pkg(name='a";evil')))
check("空架构拒绝", raises(lambda: pkg(archs=frozenset())))
check("非法版本拒绝", raises(lambda: pkg(version="v1.2")))
check("INF 路径注入拒绝",
      raises(lambda: pkg(inf_path='C:\\drv" ; evil.inf')))
check("非 INF 结尾拒绝", raises(lambda: pkg(inf_path=r"C:\drv\a.sys")))
check("非自带无 INF 路径拒绝", raises(lambda: pkg(inf_path="")))
check("系统自带可无 INF 路径",
      pkg("e1000", DriverCategory.NETWORK,
          source=DriverSource.INBOX, inf_path="").name == "e1000")

# ---- 注入计划：齐全
plan = build_injection_plan(Engine.QEMU_X86, Arch.X86, full_set())
check("四必需齐全 READY", plan.verdict is PlanVerdict.READY)
check("存储进 WinPE/boot 阶段",
      plan.steps[0].phase is InjectionPhase.WINPE_BOOT)
check("网络/显示/输入离线注入",
      all(s.phase is InjectionPhase.OFFLINE_IMAGE
          for s in plan.steps[1:]))
check("x86 无实验标", not plan.experimental and plan.badge == "")
check("驱动文案按引擎分（QEMU）", "完整驱动归真虚拟机" in plan.driver_note)

plan64 = build_injection_plan(Engine.QEMU_X86, Arch.X64, full_set())
check("x64 实验标+警告", plan64.experimental and plan64.badge == "实验"
      and any("实验档" in w for w in plan64.warnings))

# 可选类别进首启阶段
plan_opt = build_injection_plan(
    Engine.QEMU_X86, Arch.X86,
    full_set() + [pkg("viosnd", DriverCategory.AUDIO,
                      inf_path=r"C:\drivers\viosnd\viosnd.inf")])
check("可选类别首启在线安装",
      plan_opt.steps[-1].phase is InjectionPhase.FIRST_BOOT
      and plan_opt.verdict is PlanVerdict.READY)

# 同类二选一（viostor/vioscsi）
plan_dup = build_injection_plan(
    Engine.QEMU_X86, Arch.X86,
    full_set() + [pkg("vioscsi", DriverCategory.STORAGE,
                      inf_path=r"C:\drivers\vioscsi\vioscsi.inf")])
check("存储二选一不重复注入",
      sum(1 for s in plan_dup.inject_steps
          if s.category is DriverCategory.STORAGE) == 1
      and any("二选一" in s.reason for s in plan_dup.steps))

# ---- 注入计划：拦截
unsigned = build_injection_plan(
    Engine.QEMU_X86, Arch.X86,
    [pkg(signature=SignatureState.UNSIGNED)] + full_set()[1:])
check("未签名存储拦截+回退 IDE/SATA 降级",
      unsigned.verdict is PlanVerdict.DEGRADED
      and any("IDE/SATA" in f for f in unsigned.fallbacks)
      and any(s.phase is InjectionPhase.BLOCKED
              and "未签名" in s.reason for s in unsigned.steps))

inf_only = build_injection_plan(
    Engine.NATIVE_ARM64_VM, Arch.ARM64,
    [pkg("android_winusb", DriverCategory.USB_CONTROLLER,
         archs=frozenset({Arch.ARM64}),
         source=DriverSource.SELF_INF_ONLY,
         signature=SignatureState.UNSIGNED,
         inf_path=r"C:\drivers\android_winusb_arm64.inf")])
check("INF-only 未签名拦截并明示不是免签名",
      any("不是免签名" in s.reason for s in inf_only.steps))

arch_bad = build_injection_plan(
    Engine.NATIVE_ARM64_VM, Arch.ARM64,
    [pkg(archs=frozenset({Arch.X64}))])
check("x64 驱动包不进 ARM64 客户机",
      any("架构不符" in s.reason for s in arch_bad.steps))

unknown_src = build_injection_plan(
    Engine.QEMU_X86, Arch.X86,
    [pkg(source=DriverSource.UNKNOWN)] + full_set()[1:])
check("来源不明不进计划",
      any("来源不明" in s.reason for s in unknown_src.steps)
      and unknown_src.verdict is PlanVerdict.DEGRADED)

unverified = build_injection_plan(
    Engine.QEMU_X86, Arch.X86,
    [pkg(signature=SignatureState.SIGNED_UNVERIFIED)] + full_set()[1:])
check("签名未核实不注入",
      any("未核实" in s.reason for s in unverified.steps))

sig_unknown = build_injection_plan(
    Engine.QEMU_X86, Arch.X86,
    [pkg(signature=SignatureState.UNKNOWN)] + full_set()[1:])
check("签名没探出来不当已签名",
      any("没核实" in s.reason for s in sig_unknown.steps))

no_device = build_injection_plan(
    Engine.QEMU_X86, Arch.X86,
    full_set() + [pkg("balloon", DriverCategory.BALLOON,
                      inf_path=r"C:\drivers\balloon\balloon.inf",
                      device_present=False)])
check("设备未挂按需跳过不全量塞",
      any("未挂该设备" in s.reason for s in no_device.steps)
      and no_device.verdict is PlanVerdict.READY)

unconfirmed = build_injection_plan(
    Engine.QEMU_X86, Arch.X86,
    [pkg(device_present=None)] + full_set()[1:])
check("设备未核实可注入但警告",
      unconfirmed.verdict is PlanVerdict.READY
      and any("未核实" in w for w in unconfirmed.warnings))

# 系统自带覆盖必需类
inbox_plan = build_injection_plan(Engine.QEMU_X86, Arch.X86, [
    pkg("storahci", DriverCategory.STORAGE,
        source=DriverSource.INBOX, inf_path=""),
    pkg("e1000", DriverCategory.NETWORK,
        source=DriverSource.INBOX, inf_path=""),
    pkg("basicdisplay", DriverCategory.DISPLAY,
        source=DriverSource.INBOX, inf_path=""),
    pkg("hid", DriverCategory.INPUT,
        source=DriverSource.INBOX, inf_path=""),
])
check("系统自带齐全 READY 且无需注入",
      inbox_plan.verdict is PlanVerdict.READY
      and len(inbox_plan.inject_steps) == 0
      and all(s.phase is InjectionPhase.NOT_NEEDED
              for s in inbox_plan.steps))

# 缺必需类靠回退 / 无包降级明示
empty = build_injection_plan(Engine.QEMU_X86, Arch.X86, [])
check("无驱动包靠回退降级不明示就绪",
      empty.verdict is PlanVerdict.DEGRADED
      and len(empty.fallbacks) == 4
      and any("降级明示" in w for w in empty.warnings))

# Wine 不适用 / 引擎架构不符
wine = build_injection_plan(Engine.WINE_AUX, Arch.X86, full_set())
check("Wine 驱动计划不适用明示",
      wine.verdict is PlanVerdict.NOT_APPLICABLE
      and not wine.steps
      and any("不承诺任何驱动" in w for w in wine.warnings))
mismatch = build_injection_plan(Engine.NATIVE_ARM64_VM, Arch.X86,
                                full_set())
check("原生引擎跑不了 x86 不生成计划不静默换引擎",
      mismatch.verdict is PlanVerdict.BLOCKED
      and any("不静默换引擎" in w for w in mismatch.warnings))
check("原生驱动文案仅已测",
      "仅承诺已实测" in mismatch.driver_note)

# 脱敏摘要不带路径
summ = plan.summary()
check("计划摘要脱敏无路径",
      "C:" not in str(summ) and summ["inject"] == 4)

# ---- 输入就绪判定
not_desk = assess_input_readiness(InputSignals(
    desktop_reached=False, touch=ChannelState.VERIFIED))
check("没进桌面不判就绪+悬浮钮不显示",
      not_desk.verdict is InputVerdict.NOT_DESKTOP
      and not not_desk.floating_button_visible)

ready = assess_input_readiness(InputSignals(
    desktop_reached=True, touch=ChannelState.VERIFIED,
    mouse=ChannelState.VERIFIED,
    keyboard_windows_touch=ChannelState.VERIFIED,
    external_keyboard=ChannelState.ABSENT,
    external_mouse=ChannelState.ABSENT))
check("触摸鼠标键盘全验 READY+悬浮钮显示",
      ready.verdict is InputVerdict.READY
      and ready.floating_button_visible
      and ready.pointer_ok and ready.keyboard_ok)
check("外接未连接如实显示不挡就绪",
      all("未连接" in line for line in ready.external_summary))

degraded = assess_input_readiness(InputSignals(
    desktop_reached=True, touch=ChannelState.VERIFIED,
    mouse=ChannelState.PRESENT_UNVERIFIED,
    keyboard_android_ime=ChannelState.VERIFIED))
check("鼠标未验证降级明示",
      degraded.verdict is InputVerdict.DEGRADED
      and any("未验证" in n for n in degraded.notes))

blocked_ptr = assess_input_readiness(InputSignals(
    desktop_reached=True, touch=ChannelState.UNKNOWN,
    mouse=ChannelState.ABSENT,
    keyboard_android_ime=ChannelState.VERIFIED))
check("指针无已验证通道 BLOCKED 未核实不当可用",
      blocked_ptr.verdict is InputVerdict.BLOCKED
      and not blocked_ptr.pointer_ok)

blocked_kb = assess_input_readiness(InputSignals(
    desktop_reached=True, touch=ChannelState.VERIFIED,
    mouse=ChannelState.VERIFIED))
check("键盘无已验证后端 BLOCKED",
      blocked_kb.verdict is InputVerdict.BLOCKED
      and not blocked_kb.keyboard_ok)

ext = assess_input_readiness(InputSignals(
    desktop_reached=True, touch=ChannelState.VERIFIED,
    mouse=ChannelState.VERIFIED,
    keyboard_android_ime=ChannelState.VERIFIED,
    external_keyboard=ChannelState.PRESENT_UNVERIFIED,
    external_mouse=ChannelState.VERIFIED))
check("外接状态分档如实显示",
      "已连接，未验证" in ext.external_summary[0]
      and "已连接并验证可用" in ext.external_summary[1])
check("输入摘要可诊断",
      ext.summary()["verdict"] == "ready")

# ---- 验收清单
sess = AcceptanceSession()
check("验收默认未测不冒充",
      sess.result_of("touch") is CheckResult.UNTESTED
      and not sess.required_all_passed
      and sess.summary()["counts"]["untested"] == len(ACCEPTANCE_ITEMS))
check("标通过无证据拒绝",
      raises(lambda: sess.record("touch", CheckResult.PASSED)))
check("未知验收项拒绝",
      raises(lambda: sess.record("nope", CheckResult.FAILED)))
for item_id, _name, required, _ev in ACCEPTANCE_ITEMS:
    if required:
        sess.record(item_id, CheckResult.PASSED, "真机证据记录")
check("必需项全过判定", sess.required_all_passed
      and "回填兼容口径" in sess.summary()["next_step"])
sess.record("audio_playback", CheckResult.FAILED, "无声音")
check("可选失败不挡必需全过但明示",
      sess.required_all_passed
      and sess.summary()["failed"] == ["声音播放"])
sess2 = AcceptanceSession()
sess2.record("network_nat", CheckResult.FAILED, "断网")
check("必需失败明示下一步",
      not sess2.required_all_passed
      and "网络 NAT" in sess2.summary()["failed"]
      and sess2.summary()["untested_required"])

passed = sum(1 for _, ok in checks if ok)
print(f"\n{passed}/{len(checks)} 通过")
sys.exit(0 if passed == len(checks) else 1)
