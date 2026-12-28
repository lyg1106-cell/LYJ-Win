#!/usr/bin/env python3
"""safety_core 自测：python3 test_safety_core.py，全部通过退出码 0。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from safety_core import (CHANNEL_SPECS, Channel, ChannelManager,
                         Engine, ExeArch, ExeOrigin, ExeProfile,
                         ExeRequirement, HostCapability, PromptChoice,
                         ReminderGate, SharedFolderPolicy,
                         SignatureStatus, parse_channel,
                         recommend_engine, validate_channel_config)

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


H1 = "a" * 64
H2 = "b" * 64

# ---- 未知 exe 提醒判定：三因子满足其二
gate = ReminderGate()
risky = ExeProfile(sha256=H1, signature=SignatureStatus.UNSIGNED,
                   origin=ExeOrigin.NETWORK_DOWNLOAD, first_seen=True)
a = gate.evaluate(risky)
check("三因子全中弹提醒", a.should_prompt and len(a.factors) == 3)
check("默认焦点取消零副作用", a.default_focus is PromptChoice.CANCEL)
check("先快照是推荐非默认焦点",
      a.recommended_choice is PromptChoice.SNAPSHOT_FIRST
      and a.recommended_choice is not a.default_focus)
check("三选项齐全", a.options == (PromptChoice.CONTINUE,
                                   PromptChoice.SNAPSHOT_FIRST,
                                   PromptChoice.CANCEL))
check("提醒文案写明不隔离", "不隔离" in a.prompt_text
      and "先打快照" in a.prompt_text)
two = ExeProfile(sha256=H1, signature=SignatureStatus.UNSIGNED,
                 origin=ExeOrigin.NETWORK_DOWNLOAD)
check("两因子弹提醒", gate.evaluate(two).should_prompt)
one = ExeProfile(sha256=H1, signature=SignatureStatus.UNSIGNED)
a1 = gate.evaluate(one)
check("单因子不打扰直接运行", not a1.should_prompt
      and a1.auto_action is PromptChoice.CONTINUE)
none = ExeProfile(sha256=H1, signature=SignatureStatus.VALID,
                  origin=ExeOrigin.LOCAL_IMPORT)
check("零因子不弹", not gate.evaluate(none).should_prompt)
invalid = ExeProfile(sha256=H1, signature=SignatureStatus.INVALID,
                     first_seen=True)
check("签名无效按无签名计因子", gate.evaluate(invalid).should_prompt
      and "数字签名无效" in gate.evaluate(invalid).factors)
unknown_sig = ExeProfile(sha256=H1,
                         origin=ExeOrigin.NETWORK_DOWNLOAD,
                         first_seen=True)
check("签名未核实不计因子靠另两项触发",
      gate.evaluate(unknown_sig).should_prompt
      and len(gate.evaluate(unknown_sig).factors) == 2)
known = ExeProfile(sha256=H1, signature=SignatureStatus.UNSIGNED,
                   origin=ExeOrigin.NETWORK_DOWNLOAD, first_seen=True,
                   in_compat_list=True)
check("兼容清单内不弹", not gate.evaluate(known).should_prompt)
check("哈希格式校验", raises(lambda: ExeProfile(sha256="xyz")))
check("哈希大小写归一", ExeProfile(sha256="A" * 64).sha256 == H1)

# ---- 选择落点与记住选择
cmd = gate.resolve(risky, PromptChoice.SNAPSHOT_FIRST,
                   remember=True, timestamp=1000)
check("先快照指令要求先快照", cmd["action"] == "snapshot_then_run"
      and cmd["snapshot_required"] and cmd["remembered"])
a2 = gate.evaluate(risky)
check("记住后同哈希不弹照记住办", not a2.should_prompt
      and a2.remembered
      and a2.auto_action is PromptChoice.SNAPSHOT_FIRST)
other = ExeProfile(sha256=H2, signature=SignatureStatus.UNSIGNED,
                   origin=ExeOrigin.NETWORK_DOWNLOAD, first_seen=True)
check("哈希变了重新提醒", gate.evaluate(other).should_prompt)
cmd = gate.resolve(other, PromptChoice.CANCEL, remember=True,
                   timestamp=2000)
check("取消不运行且不记住", cmd["action"] == "do_not_run"
      and gate.remembered_choice(H2) is None
      and gate.evaluate(other).should_prompt)
cmd = gate.resolve(other, PromptChoice.CONTINUE, timestamp=3000)
check("继续照常运行", cmd["action"] == "run")
check("决策记录只记哈希因子选择",
      len(gate.history) == 3
      and gate.history[0].sha256 == H1
      and gate.history[0].choice is PromptChoice.SNAPSHOT_FIRST
      and gate.history[0].timestamp == 1000
      and not hasattr(gate.history[0], "filename"))
check("首次运行判定随决策更新", not gate.is_first_seen(H1)
      and gate.is_first_seen("c" * 64))
check("清除记住后重新提醒", gate.clear_remembered(H1)
      and gate.evaluate(risky).should_prompt
      and not gate.clear_remembered(H1))

# ---- 通道清单
check("清单七条通道", len(CHANNEL_SPECS) == 7
      and set(CHANNEL_SPECS) == set(Channel))
mgr = ChannelManager()
check("默认全开", all(mgr.snapshot().values()))
check("显示输入不可关", not CHANNEL_SPECS[Channel.DISPLAY].can_disable
      and not CHANNEL_SPECS[Channel.INPUT].can_disable)
chg = mgr.set_channel(Channel.DISPLAY, False)
check("关显示被拒绝且状态不变", not chg.applied
      and mgr.is_open(Channel.DISPLAY) and chg.notices)
chg = mgr.set_channel(Channel.CLIPBOARD, False)
check("剪贴板可关", chg.applied and not mgr.is_open(Channel.CLIPBOARD))
chg = mgr.set_channel(Channel.VSOCK, False)
check("关vsock连带关共享并明示", chg.applied
      and not mgr.is_open(Channel.SHARED_FOLDER) and chg.notices)
chg = mgr.set_channel(Channel.CLIPBOARD, True)
check("开剪贴板连带开vsock并明示", chg.applied
      and mgr.is_open(Channel.VSOCK)
      and mgr.is_open(Channel.CLIPBOARD) and chg.notices)
check("清单外通道拒绝开启", raises(lambda: parse_channel("camera"))
      and raises(lambda: parse_channel("usb_passthrough")))
check("配置校验抓清单外键",
      validate_channel_config({"camera": True}))
check("配置校验抓显示被关",
      validate_channel_config({"display": False}))
check("配置校验抓依赖断裂",
      validate_channel_config({"vsock": False, "clipboard": True}))
check("合法配置无问题",
      validate_channel_config({"nat": False, "audio": False}) == [])
check("非法覆盖构造拒绝",
      raises(lambda: ChannelManager({"display": False})))
check("设置清单一行一条", len(mgr.summary()) == 7
      and mgr.summary()[0]["channel"] == "display")

# ---- 共享目录策略
pol = SharedFolderPolicy(paths=("/sdcard/QijingShare",))
check("默认单目录只读", pol.readonly and "只读" in pol.notice)
check("多目录未确认拒绝", raises(lambda: SharedFolderPolicy(
    paths=("/a", "/b"))))
check("多目录确认后可", SharedFolderPolicy(
    paths=("/a", "/b"), multi_dir_confirmed=True).paths == ("/a", "/b"))
check("可写未确认拒绝", raises(lambda: SharedFolderPolicy(
    paths=("/a",), readonly=False)))
check("可写确认后明示", "可写" in SharedFolderPolicy(
    paths=("/a",), readonly=False, writable_confirmed=True).notice)
check("相对路径与穿越拒绝",
      raises(lambda: SharedFolderPolicy(paths=("rel/path",)))
      and raises(lambda: SharedFolderPolicy(paths=("/a/../b",))))
check("无共享明示", "看不到" in SharedFolderPolicy().notice)

# ---- 引擎分流
no_root = HostCapability()
root_hw = HostCapability(root_available=True, hw_virt_available=True)
root_only = HostCapability(root_available=True)

r = recommend_engine(ExeRequirement(arch=ExeArch.X86), no_root)
check("x86免Root首选QEMU真Windows", r.primary is Engine.QEMU_X86
      and r.fallback_chain == (Engine.QEMU_X86, Engine.WINE_AUX)
      and not r.experimental and r.badge == "")
r = recommend_engine(ExeRequirement(arch=ExeArch.X86,
                                    prefer_speed=True), no_root)
check("x86优先快走Wine辅助QEMU回退", r.primary is Engine.WINE_AUX
      and r.fallback_chain[1] is Engine.QEMU_X86)
r = recommend_engine(ExeRequirement(
    arch=ExeArch.X86, needs_kernel_driver=True,
    driver_arch=ExeArch.X86), no_root)
check("x86驱动只能QEMU无回退", r.primary is Engine.QEMU_X86
      and r.fallback_chain == (Engine.QEMU_X86,)
      and "完整驱动" in r.driver_note)
r = recommend_engine(ExeRequirement(
    arch=ExeArch.X64, needs_kernel_driver=True,
    driver_arch=ExeArch.X64), root_hw)
check("x64驱动QEMU且实验标", r.primary is Engine.QEMU_X86
      and r.experimental and r.badge == "实验")
r = recommend_engine(ExeRequirement(
    arch=ExeArch.ARM64, needs_kernel_driver=True,
    driver_arch=ExeArch.ARM64), root_hw)
check("ARM64驱动原生首选", r.primary is Engine.NATIVE_ARM64_VM
      and "已实测" in r.driver_note)
r = recommend_engine(ExeRequirement(
    arch=ExeArch.ARM64, needs_kernel_driver=True,
    driver_arch=ExeArch.ARM64), no_root)
check("ARM64驱动无Root明示无引擎", r.primary is None
      and r.fallback_chain == ()
      and any("无引擎可跑" in w for w in r.warnings))
r = recommend_engine(ExeRequirement(arch=ExeArch.ARM64), root_hw)
check("ARM64 exe原生首选Wine回退", r.primary is Engine.NATIVE_ARM64_VM
      and Engine.WINE_AUX in r.fallback_chain
      and Engine.QEMU_X86 not in r.fallback_chain)
r = recommend_engine(ExeRequirement(arch=ExeArch.ARM64), root_only)
check("只有Root无硬件虚拟化原生不可用",
      r.primary is Engine.WINE_AUX
      and any("硬件虚拟化" in w for w in r.warnings))
r = recommend_engine(ExeRequirement(arch=ExeArch.X64), root_hw)
check("x64原生转译首选实验标", r.primary is Engine.NATIVE_ARM64_VM
      and r.experimental and r.badge == "实验"
      and r.fallback_chain == (Engine.NATIVE_ARM64_VM,
                               Engine.QEMU_X86, Engine.WINE_AUX))
r = recommend_engine(ExeRequirement(arch=ExeArch.X64), no_root)
check("x64免Root QEMU首选实验标", r.primary is Engine.QEMU_X86
      and r.experimental
      and any("实验" in w for w in r.warnings))
r = recommend_engine(ExeRequirement(arch=ExeArch.UNKNOWN), no_root)
check("未知架构默认真虚拟机", r.primary is Engine.QEMU_X86)
r = recommend_engine(ExeRequirement(
    arch=ExeArch.X86, needs_usb_passthrough=True), no_root)
check("USB连机QEMU首选加二次确认提醒",
      r.primary is Engine.QEMU_X86
      and any("二次确认" in w for w in r.warnings))
r = recommend_engine(ExeRequirement(arch=ExeArch.X86),
                     HostCapability(qemu_available=False))
check("QEMU未就绪回退Wine并明示", r.primary is Engine.WINE_AUX
      and any("未就绪" in w for w in r.warnings))
check("驱动需求必须给驱动架构", raises(lambda: ExeRequirement(
    needs_kernel_driver=True)))
check("候选全列含跑不了理由", len(recommend_engine(
    ExeRequirement(arch=ExeArch.ARM64), root_hw).candidates) == 3)

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
