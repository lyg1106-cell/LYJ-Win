#!/usr/bin/env python3
"""onboarding_core 自测（纯标准库，check 列表风格与同仓一致）。"""
import sys

from onboarding_core import (
    UI_PAGES, UNKNOWN_EXE_DEFAULT_FOCUS, UNKNOWN_EXE_RECOMMENDED,
    CheckItem, CheckStatus, DeviceProbe, EngineOption, ImageSourceChoice,
    OnboardingFlow, Step, run_health_check,
)

GIB = 1024 ** 3
checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    if not cond:
        print(f"FAIL: {name}")


def probe(**kw):
    base = dict(abi="arm64-v8a", total_ram_bytes=16 * GIB,
                free_storage_bytes=128 * GIB, root_available=True,
                hw_virt_available=True, network_available=True)
    base.update(kw)
    return DeviceProbe(**base)


# ---- 体检：全通
r = run_health_check(probe())
check("六项齐全", len(r.checks) == 6)
check("全通可继续", r.can_proceed and r.download_enabled and r.import_enabled)
check("原生卡启用且推荐", r.card(EngineOption.NATIVE_ARM64_VM).enabled
      and r.card(EngineOption.NATIVE_ARM64_VM).recommended)
check("QEMU卡启用带实验标", r.card(EngineOption.QEMU_X86).enabled
      and r.card(EngineOption.QEMU_X86).experimental)
check("启用卡无置灰原因", all(not c.grey_reason for c in r.cards))

# ---- 体检：免 Root 优先（无 Root/无虚拟化不拦 QEMU）
r = run_health_check(probe(root_available=False, hw_virt_available=False))
check("无Root不硬失败", r.check(CheckItem.ROOT).status is CheckStatus.WARN)
check("原生卡置灰写原因", not r.card(EngineOption.NATIVE_ARM64_VM).enabled
      and "Root" in r.card(EngineOption.NATIVE_ARM64_VM).grey_reason
      and "虚拟化" in r.card(EngineOption.NATIVE_ARM64_VM).grey_reason)
check("QEMU卡照常启用且推荐", r.card(EngineOption.QEMU_X86).enabled
      and r.card(EngineOption.QEMU_X86).recommended and r.can_proceed)

# ---- 体检：未知不假装通过
r = run_health_check(probe(root_available=None, hw_virt_available=None,
                           network_available=None))
check("未知项标UNKNOWN", r.check(CheckItem.ROOT).status is CheckStatus.UNKNOWN
      and r.check(CheckItem.HW_VIRT).status is CheckStatus.UNKNOWN)
check("未知时原生置灰QEMU可用",
      not r.card(EngineOption.NATIVE_ARM64_VM).enabled
      and r.card(EngineOption.QEMU_X86).enabled)
check("网络未知下载不启用导入可用", not r.download_enabled and r.import_enabled)

# ---- 体检：硬门槛
r = run_health_check(probe(abi="armeabi-v7a"))
check("32位架构硬失败", r.check(CheckItem.ARCH).status is CheckStatus.FAIL
      and not r.can_proceed)
check("硬失败两卡都置灰写原因", all(not c.enabled and c.grey_reason
                                   for c in r.cards))
r = run_health_check(probe(total_ram_bytes=3 * GIB))
check("内存太小硬失败", r.check(CheckItem.MEMORY).status is CheckStatus.FAIL
      and not r.can_proceed)
r = run_health_check(probe(total_ram_bytes=5 * GIB))
check("内存偏紧只警告可继续", r.check(CheckItem.MEMORY).status is CheckStatus.WARN
      and r.can_proceed)
r = run_health_check(probe(free_storage_bytes=8 * GIB))
check("空间不够硬失败带清理动作",
      r.check(CheckItem.STORAGE).status is CheckStatus.FAIL
      and "清理" in r.check(CheckItem.STORAGE).action)
r = run_health_check(probe(free_storage_bytes=24 * GIB))
check("空间偏紧只警告", r.check(CheckItem.STORAGE).status is CheckStatus.WARN
      and r.can_proceed)
r = run_health_check(probe(abi=""))
check("架构探不出不放行", r.check(CheckItem.ARCH).status is CheckStatus.UNKNOWN
      and not r.can_proceed)
r = run_health_check(probe(abi="x86_64"))
check("x86_64原生置灰QEMU可评估",
      not r.card(EngineOption.NATIVE_ARM64_VM).enabled
      and r.card(EngineOption.QEMU_X86).enabled)

# ---- 体检：无网络只置灰下载
r = run_health_check(probe(network_available=False))
check("无网下载置灰导入可用", not r.download_enabled and r.import_enabled
      and r.can_proceed)
check("无网原因明示导入", "导入" in r.check(CheckItem.NETWORK).reason)

# ---- 状态机：全程走通
health = run_health_check(probe(root_available=False, hw_virt_available=False))
f = OnboardingFlow()
check("起始在体检进度0", f.step is Step.HEALTH and f.progress_percent == 0)
check("引导中输入钮不显示", not f.input_button_visible)
f.complete_current()
check("体检后到选镜像", f.step is Step.CHOOSE_IMAGE)
try:
    f.complete_current()
    check("没选镜像不能下一步", False)
except ValueError:
    check("没选镜像不能下一步", True)
try:
    f.select_image(EngineOption.NATIVE_ARM64_VM,
                   ImageSourceChoice.DOWNLOAD_OFFICIAL, "Win11 arm64", health)
    check("置灰引擎拒绝选择", False)
except ValueError as e:
    check("置灰引擎拒绝选择", "置灰" in str(e))
f.select_image(EngineOption.QEMU_X86, ImageSourceChoice.DOWNLOAD_OFFICIAL,
               "Windows 11 x64（实验）", health)
f.complete_current()
check("选完到下载/导入", f.step is Step.ACQUIRE_IMAGE)
for expect in (Step.CREATE_DISK, Step.INJECT_DRIVERS, Step.FIRST_BOOT,
               Step.DESKTOP):
    f.complete_current()
    check(f"推进到{expect.value}", f.step is expect)
check("到桌面未完成前输入钮仍不显示", not f.input_button_visible and not f.done)
f.complete_current()
check("桌面完成引导结束", f.done and f.progress_percent == 100)
check("进桌面后输入钮显示", f.input_button_visible)

# ---- 状态机：无网选下载被拒、导入放行
health_off = run_health_check(probe(network_available=False))
f = OnboardingFlow(step=Step.CHOOSE_IMAGE, completed=(Step.HEALTH,))
try:
    f.select_image(EngineOption.QEMU_X86, ImageSourceChoice.DOWNLOAD_OFFICIAL,
                   "Win11 x64", health_off)
    check("无网选下载被拒", False)
except ValueError:
    check("无网选下载被拒", True)
f.select_image(EngineOption.QEMU_X86, ImageSourceChoice.IMPORT_LOCAL,
               "自备 Win10 x86 ISO", health_off)
check("无网导入放行", f.image_source is ImageSourceChoice.IMPORT_LOCAL)

# ---- 失败回退明示
f = OnboardingFlow(step=Step.CREATE_DISK,
                   completed=(Step.HEALTH, Step.CHOOSE_IMAGE,
                              Step.ACQUIRE_IMAGE))
info = f.fail_current("空间不足建盘失败")
check("失败停原地不跳步", f.step is Step.CREATE_DISK and not f.done)
check("失败回退明示删半成品保镜像", "半成品" in info.rollback
      and "镜像保留" in info.rollback)
check("重试给恢复动作", "重建" in f.retry() and f.failure is None)
info = f.fail_current("镜像校验不过", retryable=False)
try:
    f.retry()
    check("不可重试明示拒绝", False)
except ValueError:
    check("不可重试明示拒绝", True)

# ---- 回退重选
f = OnboardingFlow(step=Step.CREATE_DISK,
                   completed=(Step.HEALTH, Step.CHOOSE_IMAGE,
                              Step.ACQUIRE_IMAGE),
                   engine=EngineOption.QEMU_X86,
                   image_source=ImageSourceChoice.DOWNLOAD_OFFICIAL,
                   image_label="Win11 x64")
f.back_to(Step.CHOOSE_IMAGE)
check("回退清其后标记与选择", f.step is Step.CHOOSE_IMAGE
      and f.completed == (Step.HEALTH,) and f.engine is None)
try:
    f.back_to(Step.FIRST_BOOT)
    check("不能回退到没走到的步", False)
except ValueError:
    check("不能回退到没走到的步", True)

# ---- checkpoint 中断恢复
f = OnboardingFlow(step=Step.ACQUIRE_IMAGE,
                   completed=(Step.HEALTH, Step.CHOOSE_IMAGE),
                   engine=EngineOption.QEMU_X86,
                   image_source=ImageSourceChoice.DOWNLOAD_OFFICIAL,
                   image_label="Windows 11 x64（实验）")
g = OnboardingFlow.restore(f.checkpoint())
check("恢复到中断步保留选择", g.step is Step.ACQUIRE_IMAGE
      and g.engine is EngineOption.QEMU_X86 and g.interrupted)
check("恢复提示断点续传", "断点续传" in g.resume_hint())
for bad in ({}, {"version": 2}, {"version": 1, "step": "nope"},
            {"version": 1, "step": "create_disk",
             "completed": ["choose_image"]}):
    try:
        OnboardingFlow.restore(bad)
        check(f"坏checkpoint拒绝{bad}", False)
    except ValueError:
        check(f"坏checkpoint拒绝{bad}", True)
done_flow = OnboardingFlow.restore(
    {"version": 1, "step": "desktop",
     "completed": [s.value for s in Step]})
check("已完成checkpoint恢复不标中断", done_flow.done
      and not done_flow.interrupted and done_flow.input_button_visible)

# ---- 口径一致性常量
check("两页UI", UI_PAGES == ("home", "settings"))
check("未知exe默认焦点取消", UNKNOWN_EXE_DEFAULT_FOCUS == "cancel"
      and UNKNOWN_EXE_RECOMMENDED == "snapshot_first")
check("引导挂首页无新Tab", "首页" in OnboardingFlow().surface_hint())

passed = sum(1 for _, c in checks if c)
print(f"\n{passed}/{len(checks)} 通过")
sys.exit(0 if passed == len(checks) else 1)
