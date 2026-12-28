#!/usr/bin/env python3
"""全仓原型串联集成自测：python3 test_integration_chain.py。

把 onboarding/image/launch/unattended/basedrv/safety/compatdb/
probe/milestone 各核心按真实使用顺序串起来跑合成场景，
验证跨模块口径一致（两页 UI、输入钮只进桌面显示、x64 实验标、
未知 exe 仅提醒默认焦点取消、未核实不冒充、证据齐才判过）。
合成信号构造，未真机验证；不依赖真机/QEMU/USB/GitHub。
仓库名 LYJ-Win（私有，里程碑0后评估公开）。
"""
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
for sub in ("onboarding", "image", "launch", "unattended", "basedrv",
            "safety", "compatdb", "probe", "milestone", "feedback"):
    sys.path.insert(0, str(APP / sub))

import basedrv_core as basedrv          # noqa: E402
import compatdb_core as compat          # noqa: E402
import core_action_core as coreact      # noqa: E402
import image_core as image              # noqa: E402
import image_verify_core as imgv        # noqa: E402
import launch_core as launch            # noqa: E402
import milestone0_core as mile          # noqa: E402
import onboarding_core as onboard       # noqa: E402
import probe_core as probe              # noqa: E402
import reminder_chain_core as chain     # noqa: E402
import safety_core as safety            # noqa: E402
import unattended_core as unatt         # noqa: E402

checks = []
GIB = 1024 ** 3
NOW = 1_800_000_000_000


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


# ============ 场景一：免 Root 全链（体检→镜像→启动→桌面→输入）====
health = onboard.run_health_check(onboard.DeviceProbe(
    abi="arm64-v8a", total_ram_bytes=16 * GIB,
    free_storage_bytes=128 * GIB, root_available=False,
    hw_virt_available=False, network_available=True))
check("体检 免Root可继续 QEMU卡推荐 原生卡置灰写原因",
      health.can_proceed
      and health.card(onboard.EngineOption.QEMU_X86).enabled
      and health.card(onboard.EngineOption.QEMU_X86).recommended
      and not health.card(onboard.EngineOption.NATIVE_ARM64_VM).enabled
      and health.card(onboard.EngineOption.NATIVE_ARM64_VM).grey_reason)

flow = onboard.OnboardingFlow()
flow.complete_current()
flow.select_image(onboard.EngineOption.QEMU_X86,
                  onboard.ImageSourceChoice.DOWNLOAD_OFFICIAL,
                  "Windows 10 x86", health)
check("引导 选镜像后输入钮仍不显示", not flow.input_button_visible)

entry = image.catalog_entry(image.WindowsVersion.WIN10, image.Arch.X86)
check("镜像目录 Win10 x86 兼容档无实验标 Win11无x86组合",
      entry is not None and not entry.experimental
      and image.catalog_entry(image.WindowsVersion.WIN11,
                              image.Arch.X86) is None)
space = image.precheck_space(entry, free_bytes=128 * GIB)
check("镜像 空间预检充足放行", space.verdict is image.SpaceVerdict.OK
      if hasattr(image, "SpaceVerdict") else bool(space))

probe_iso = imgv.IsoProbe(is_iso9660=True,
                          volume_label="CCCOMA_X86FRE_ZH-CN_DV9",
                          bootable=True, boot_platforms=("x86", "efi"),
                          declared_bytes=4 * GIB)
report = imgv.assess_image(
    filename="Win10_x86.iso", size_bytes=4 * GIB, probe=probe_iso,
    sha256="b" * 64, local_path="/data/images/Win10_x86.iso",
    entry=entry)
record = image.ImageRecord(
    image_id="img1", entry=entry, source=image.ImageSource.LOCAL_IMPORT,
    path="/data/images/Win10_x86.iso")
state = imgv.apply_to_record(record, report)
check("镜像校验通过回填READY可安装 卷标架构一致无警告",
      report.installable and state is image.ImageState.READY
      and record.installable
      and not any("不一致" in w for w in report.warnings))
disk = image.VirtualDiskRecord(disk_id="d1", path="/data/disks/win10.qcow2",
                               capacity_bytes=64 * GIB,
                               installed_from_image_id="img1")
check("镜像与系统盘分离校验通过",
      image.validate_separation(record, disk).ok)

decision = launch.select_engine(
    launch.HostCapability(root_available=False, hw_virt_available=False,
                          qemu_available=True), launch.GuestArch.X86)
profile = launch.VmProfile(vm_id="vm1", name="Windows 10",
                           guest_arch=launch.GuestArch.X86,
                           disk_path="/data/disks/win10.qcow2",
                           iso_path="/data/images/Win10_x86.iso")
plan = launch.build_launch_plan(profile, decision,
                                qmp_socket_path="/data/run/qmp.sock")
check("启动计划 x86 QEMU argv元组 USB只预留xhci不写死设备",
      plan.argv[0] == "qemu-system-i386"
      and isinstance(plan.argv, tuple)
      and "qemu-xhci,id=xhci" in plan.argv
      and not any("usb-host" in a for a in plan.argv))
pre_unverified = launch.run_preflight(
    profile, decision, launch.PreflightInput(
        disk_exists=True, host_ram_gib=16, free_storage_gib=64))
check("启动前检查 镜像未核实拦截不假装能启动",
      not pre_unverified.can_launch
      and "未核实" in pre_unverified.grey_reason)
pre = launch.run_preflight(profile, decision, launch.PreflightInput(
    disk_exists=True, iso_exists=record.installable,
    host_ram_gib=16, free_storage_gib=64))
check("启动前检查 镜像校验结论注入后可启动",
      pre.can_launch and not pre.blockers)

session = launch.LaunchSession()
home = launch.home_view(profile, decision, pre, session)
check("首页 两页无刷机入口 输入钮不显示",
      tuple(home.pages) == ("home", "settings")
      and not home.input_button_visible)
session.begin_preflight()
session.process_started(pid=4242, now=1000.0)
session.boot_screen_seen()
check("启动中 输入钮不显示", not session.input_button_visible)
stage = unatt.classify_stage(unatt.StageSignals(
    media_prepared=True, setup_process_alive=True))
check("无人值守 进程活着不算进桌面",
      stage.stage is not unatt.InstallStage.DESKTOP_READY)
session.desktop_reached()
stage = unatt.classify_stage(unatt.StageSignals(desktop_ready=True))
check("进桌面 输入钮显示 阶段判桌面就绪",
      session.input_button_visible
      and stage.stage is unatt.InstallStage.DESKTOP_READY)
ready = basedrv.assess_input_readiness(basedrv.InputSignals(
    desktop_reached=True, touch=basedrv.ChannelState.VERIFIED,
    mouse=basedrv.ChannelState.VERIFIED,
    keyboard_windows_touch=basedrv.ChannelState.VERIFIED,
    external_keyboard=basedrv.ChannelState.ABSENT,
    external_mouse=basedrv.ChannelState.ABSENT))
check("输入就绪 全验READY 悬浮钮显示 外接未连接如实",
      ready.verdict is basedrv.InputVerdict.READY
      and ready.floating_button_visible
      and all("未连接" in line for line in ready.external_summary))
while not flow.done:
    flow.complete_current()
check("引导走完 进桌面后输入钮显示",
      flow.done and flow.input_button_visible)

# ============ 场景二：x64 实验标全链一致 ============
entry64 = image.catalog_entry(image.WindowsVersion.WIN11, image.Arch.X64)
dec64 = launch.select_engine(
    launch.HostCapability(root_available=False, hw_virt_available=False,
                          qemu_available=True), launch.GuestArch.X64)
plan64 = launch.build_launch_plan(
    launch.VmProfile(vm_id="vm2", name="Windows 11",
                     guest_arch=launch.GuestArch.X64,
                     disk_path="/data/disks/win11.qcow2"), dec64)
check("x64 目录/引擎/计划三处实验标",
      entry64.experimental and dec64.experimental
      and dec64.badge == "实验" and plan64.experimental)
check("x64 驱动文案按引擎分 完整归虚拟机",
      "完整驱动归真虚拟机" in dec64.driver_note)

# ============ 场景三：未知 exe 提醒链 → 兼容回填闭环 ============
gate = safety.ReminderGate()
risky = safety.ExeProfile(
    sha256="a" * 64, signature=safety.SignatureStatus.UNSIGNED,
    origin=safety.ExeOrigin.NETWORK_DOWNLOAD, first_seen=True)
sess = chain.ChainSession(gate, risky, chain.SnapshotCapability.READY,
                          timestamp=100)
ins = sess.start(timestamp=100)
dlg = ins["dialog"]
check("未知exe 弹窗默认焦点取消 先快照推荐非默认 文案不隔离",
      ins["action"] == "show_dialog"
      and dlg.default_focus is safety.PromptChoice.CANCEL
      and dlg.button(safety.PromptChoice.SNAPSHOT_FIRST).recommended
      and not dlg.button(safety.PromptChoice.SNAPSHOT_FIRST)
      .is_default_focus
      and "不隔离" in dlg.body)
ins = sess.press_key(chain.InputEvent.ENTER, timestamp=101)
check("未知exe 回车等同取消零副作用不放行",
      ins["action"] == "do_not_run")

db = compat.CompatDB()
q = compat.ExeQuery(software_name="ExampleApp", software_version="1.0.0",
                    exe_sha256="a" * 64, arch=compat.ExeArch.X86)
r = db.query(q, compat.HostCapability(), NOW)
check("兼容库 未回填时未知提醒 默认焦点cancel",
      r.unknown_exe and not r.in_compat_list
      and r.default_focus == "cancel")
plan_act = coreact.ActionPlan(coreact.SampleCategory.COMMON,
                              requires_login=True, requires_file=True)
S = coreact.ActionStep
full = tuple(coreact.ActionResult(s, coreact.Outcome.PASSED, "完成",
                                  1000, ("ev-1",))
             for s in plan_act.required_steps)
ctx = coreact.RunContext(
    record_id="20261228-example-qemu_x86-01", software_name="ExampleApp",
    software_version="1.0.0", arch=compat.ExeArch.X86,
    engine=compat.Engine.QEMU_X86, windows_label="Windows 10 x86",
    device_model="示例机型", tester_id="tester-a",
    exe_name="ExampleApp-Setup.exe", exe_sha256="a" * 64)
bf = coreact.backfill_to_db(db, plan_act, full, ctx,
                            tested_at_ms=NOW, submitted_at_ms=NOW)
check("核心动作回填 进待审不自动通过",
      bf.pending_review
      and db.status_of(ctx.record_id) is compat.ReviewStatus.PENDING)
r = db.query(q, compat.HostCapability(), NOW)
check("待审期间仍未知提醒不进清单",
      r.unknown_exe and not r.in_compat_list)
rv = db.review(ctx.record_id, "reviewer-b", True, NOW)
r = db.query(q, compat.HostCapability(), NOW)
check("审核通过后进兼容清单 已测可用",
      rv.ok and r.in_compat_list and not r.unknown_exe
      and r.verdict_label == "已测可用")

# ============ 场景四：探针全过 → 里程碑0出口（合成证据）============
V, F, U = probe.TriState.VERIFIED, probe.TriState.FAILED, \
    probe.TriState.UNKNOWN
gates1 = {
    probe.Gate.G0: probe.G0Evidence(
        greeting=V, capabilities_ok=V, guest_xhci_ok=V,
        transport=probe.QmpTransport.UNIX_SOCKET),
    probe.Gate.G1: probe.G1Evidence(
        dialog_count=1, fd_value=42, vid_pid_match=V,
        adb_interface_present=V),
    probe.Gate.G2: probe.G2Evidence(
        fdname="usbprobe0", getfd_success=V,
        fd_counts=probe.FdCounts(baseline=20, after_getfd=21)),
    probe.Gate.G3: probe.G3Evidence(
        device_add_success=V, appear_seconds=2.0, hardware_id_match=V,
        winusb_bound=V, driver_code=0, info_usb_visible=V,
        unknown_device=F, fdname_patch_present=V,
        error_kind=probe.G3ErrorKind.NONE),
    probe.Gate.G4: probe.G4Evidence(
        adb_state=probe.AdbState.DEVICE, shell_echo_match=V,
        push_bytes=probe.PUSH_BYTES, push_hash_match=V),
    probe.Gate.G5: probe.G5Evidence(
        device_del_success=V, device_gone=V,
        fd_counts=probe.FdCounts(20, 21, 21, 20),
        closefd_result=probe.CloseFdResult.EXPECTED_FAILURE,
        second_round_pass=V, fdname_reused_same=V,
        duplicate_name_error=F, unplug_explicit_error=V,
        unplug_crashed=F),
}
gates2 = {g: gates1[g] for g in (probe.Gate.G1, probe.Gate.G2,
                                 probe.Gate.G3, probe.Gate.G4)}
pa = probe.assess_probe(
    probe.RoundEvidence(1, gates1, probe.ALL_EVIDENCE),
    probe.RoundEvidence(2, gates2, probe.ALL_EVIDENCE))
check("探针 六门全过+第二轮复现+证据齐 PASS", pa.passed)

MV = mile.TriState.VERIFIED
ev = mile.MilestoneEvidence(
    desktop=mile.DesktopEvidence(
        no_root=MV, entered_desktop=MV, screenshot_archived=MV,
        log_archived=MV, guest_arch="x86"),
    input=mile.InputEvidence(
        button_only_after_desktop=MV, touch_verified=MV,
        mouse_verified=MV, keyboard_verified=MV,
        external_status_honest=MV),
    probe=mile.ProbeEvidence(
        gates_passed=frozenset(mile.PROBE_GATES), second_round_passed=MV,
        evidence_kinds=frozenset(mile.PROBE_EVIDENCE_KINDS),
        fd_counts_archived=MV),
    core_action=mile.CoreActionEvidence(
        completed=MV, evidence_archived=MV, compat_backfilled=MV,
        measured_not_prediction=MV, sample_on_spare_device=MV),
    tasks=tuple(mile.TaskEvidence(t, mile.TaskStatus.PASS,
                                  (f"evidence/{t}.md",))
                for t in mile.REQUIRED_TASKS))
pre_pub = mile.PrePublicChecks(
    repo_name="LYJ-Win", repo_visibility=mile.RepoVisibility.PRIVATE,
    secret_scan=mile.SecretScan(scanned=MV, finding_count=0),
    forbidden_tracked_count=0, license_gpl_dco=MV,
    third_party_notice=MV, trademark_assessed=MV,
    trademark_risk=mile.RiskLevel.MEDIUM, rename_trigger_plan=MV,
    package_risk_acknowledged=MV,
    known_limits=("TCG 性能约为原生一到三成", "x64 为实验档",
                  "USB 直通只覆盖已测模式", "驱动只承诺已实测范围"),
    readme_positioning_honest=MV, x64_labeled_experimental=MV,
    driver_wording_by_engine=MV, feedback_entry_in_settings=MV,
    microsoft_files_absent=MV,
    owner_public_confirmation=mile.TriState.UNKNOWN)
a = mile.assess_exit(ev, pre_pub)
check("里程碑0 合成全过达成 未确认只进评估不自动公开",
      a.reached
      and a.public_decision
      is mile.PublicDecision.EVALUATE_ONLY_AWAIT_CONFIRMATION)
a_empty = mile.assess_exit(mile.MilestoneEvidence(),
                           mile.PrePublicChecks())
check("里程碑0 空证据未达成不公开 缺证据不冒充",
      not a_empty.reached
      and a_empty.public_decision is mile.PublicDecision.DO_NOT_PUBLIC)

# ============ 场景五：失败链不假成功 ============
bad_health = onboard.run_health_check(onboard.DeviceProbe(
    abi="armeabi-v7a", total_ram_bytes=16 * GIB,
    free_storage_bytes=128 * GIB, root_available=False,
    hw_virt_available=False, network_available=True))
check("失败链 32位体检硬失败两卡置灰",
      not bad_health.can_proceed
      and all(not c.enabled and c.grey_reason for c in bad_health.cards))
bad_report = imgv.assess_image(
    filename="bad.iso", size_bytes=4 * GIB,
    probe=imgv.IsoProbe(is_iso9660=False, errors=("非ISO9660",)),
    local_path="/data/images/bad.iso", entry=entry)
check("失败链 非ISO镜像校验不过不可安装", not bad_report.installable)
s2 = launch.LaunchSession()
s2.begin_preflight()
s2.process_started(pid=7, now=0.0)
s2.process_exited(0)
check("失败链 进桌面前退出算失败不假装成功",
      s2.state is launch.LaunchState.FAILED
      and not s2.input_button_visible)
gates_bad = dict(gates1)
gates_bad[probe.Gate.G3] = probe.G3Evidence(
    device_add_success=F, fdname_patch_present=F,
    error_kind=probe.G3ErrorKind.NONE)
pa_bad = probe.assess_probe(
    probe.RoundEvidence(1, gates_bad, probe.ALL_EVIDENCE),
    probe.RoundEvidence(2, gates2, probe.ALL_EVIDENCE))
check("失败链 探针G3不过总判定不PASS", not pa_bad.passed)

print()
failed = [n for n, ok in checks if not ok]
print(f"集成自测 {len(checks) - len(failed)}/{len(checks)} 通过"
      "（合成信号，未真机验证）")
sys.exit(1 if failed else 0)
