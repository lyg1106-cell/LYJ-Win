#!/usr/bin/env python3
"""unattended_core 自测：python3 test_unattended_core.py，
全部通过退出码 0。合成配置构造，不依赖真实镜像/真机。"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from unattended_core import (ANSWER_FILE_NAME, Arch, InstallConfig,
                             InstallSession, InstallStage, RecoveryAction,
                             SessionState, StageSignals, TimeoutVerdict,
                             WindowsVersion, check_timeout, classify_stage,
                             decide_recovery, generate_answer_file,
                             plan_answer_file)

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


NS = "{urn:schemas-microsoft-com:unattend}"


def cfg(**kw):
    base = dict(version=WindowsVersion.WIN11, arch=Arch.X64)
    base.update(kw)
    return InstallConfig(**base)


# ---- 配置校验
check("合法配置构造", cfg().username == "QijingWin")
check("Win11 x86 无官方组合拒绝",
      raises(lambda: cfg(arch=Arch.X86)))
check("Win7 ARM64 无官方组合拒绝",
      raises(lambda: InstallConfig(WindowsVersion.WIN7, Arch.ARM64)))
check("映像序号 0 拒绝", raises(lambda: cfg(image_index=0)))
check("保留用户名拒绝", raises(lambda: cfg(username="Administrator")))
check("非法用户名拒绝", raises(lambda: cfg(username="a/b")))
check("超长计算机名拒绝", raises(lambda: cfg(computer_name="A" * 16)))
check("非法区域拒绝", raises(lambda: cfg(locale="zh_CN")))
check("非法密钥格式拒绝", raises(lambda: cfg(product_key="ABC")))
check("非法驱动路径拒绝",
      raises(lambda: cfg(driver_paths=('C:\\drv" ; evil',))))
check("磁盘过小拒绝", raises(lambda: cfg(disk_size_gib=16)))
check("x64 实验标", cfg().experimental and cfg().badge == "实验")
check("ARM64 无实验标",
      not cfg(arch=Arch.ARM64).experimental)
check("无密码明示警告", any("无密码" in w for w in cfg().warnings))
check("无密钥明示不提供", any("不提供密钥" in w for w in cfg().warnings))
check("Win7 停更警告",
      any("停止支持" in w for w in
          InstallConfig(WindowsVersion.WIN7, Arch.X86).warnings))
summary = cfg(password="s3cret!", product_key="AAAAA-BBBBB-CCCCC-DDDDD-EEEEE"
              ).redacted_summary()
check("脱敏摘要无密码密钥原文",
      "s3cret!" not in str(summary) and "AAAAA" not in str(summary)
      and summary["password_set"] and summary["product_key_set"])

# ---- 应答文件生成
xml_text = generate_answer_file(cfg(
    password="p&<ss>", driver_paths=("D:\\drivers\\virtio",)))
root = ET.fromstring(xml_text)
check("应答文件 XML 良构", root.tag == NS + "unattend")
passes = [s.get("pass") for s in root.findall(NS + "settings")]
check("三 pass 齐全", passes == ["windowsPE", "specialize", "oobeSystem"])
check("x64 架构映射 amd64", 'processorArchitecture="amd64"' in xml_text)
check("ARM64 架构映射",
      'processorArchitecture="arm64"' in generate_answer_file(
          cfg(arch=Arch.ARM64)))
check("x86 架构映射",
      'processorArchitecture="x86"' in generate_answer_file(
          InstallConfig(WindowsVersion.WIN10, Arch.X86)))
check("整盘分区 EFI/MSR/Windows",
      all(t in xml_text for t in ("<Type>EFI</Type>", "<Type>MSR</Type>",
                                  "<WillWipeDisk>true</WillWipeDisk>")))
check("不整盘则无分区段",
      "DiskConfiguration" not in generate_answer_file(cfg(wipe_disk=False)))
check("映像序号写入", "<Value>1</Value>" in xml_text
      and "/IMAGE/INDEX" in xml_text)
check("接受 EULA", "<AcceptEula>true</AcceptEula>" in xml_text)
check("无密钥不写 ProductKey", "ProductKey" not in xml_text)
check("自备密钥写入且大写",
      "<Key>AAAAA-BBBBB-CCCCC-DDDDD-EEEEE</Key>" in generate_answer_file(
          cfg(product_key="aaaaa-bbbbb-ccccc-ddddd-eeeee")))
check("驱动路径写入", "D:\\drivers\\virtio" in xml_text)
check("Win11 跳硬件检查 LabConfig",
      "LabConfig" in xml_text and "BypassTPMCheck" in xml_text
      and "BypassNRO" in xml_text)
check("关跳检查则不写 LabConfig",
      "LabConfig" not in generate_answer_file(
          cfg(bypass_win11_checks=False)))
check("Win10 不写 LabConfig",
      "LabConfig" not in generate_answer_file(
          InstallConfig(WindowsVersion.WIN10, Arch.X86)))
check("密码 XML 转义", "p&amp;&lt;ss&gt;" in xml_text
      and "p&<ss>" not in xml_text)
check("本地账户与自动登录一次",
      "<Group>Administrators</Group>" in xml_text
      and "<LogonCount>1</LogonCount>" in xml_text)
check("首次登录清理应答文件",
      "Panther\\unattend.xml" in xml_text)
check("关清理则无 FirstLogonCommands",
      "FirstLogonCommands" not in generate_answer_file(
          cfg(delete_answer_file_on_logon=False)))
check("跳 OOBE 在线账户屏",
      "<HideOnlineAccountScreens>true</HideOnlineAccountScreens>"
      in xml_text)
plan = plan_answer_file(cfg(password="s3cret!"))
check("落位计划文件名与哈希",
      plan.file_name == ANSWER_FILE_NAME and len(plan.sha256) == 64)
check("计划摘要脱敏", "s3cret!" not in str(plan.redacted_summary()))
check("计划明示不改官方 ISO", "不改官方 ISO" in plan.placement)

# ---- 阶段判定
check("全无信号 UNKNOWN 不猜",
      classify_stage(StageSignals()).stage is InstallStage.UNKNOWN)
check("仅进程活着不算进桌面",
      classify_stage(StageSignals(setup_process_alive=True)).stage
      is InstallStage.UNKNOWN)
check("介质就绪判 PREPARE",
      classify_stage(StageSignals(media_prepared=True)).stage
      is InstallStage.PREPARE)
check("最靠后信号优先",
      classify_stage(StageSignals(pe_marker_seen=True,
                                  apply_progress_seen=True)).stage
      is InstallStage.APPLY_IMAGE)
check("桌面信号判完成",
      classify_stage(StageSignals(desktop_ready=True)).stage
      is InstallStage.DESKTOP_READY)
failed = classify_stage(StageSignals(desktop_ready=True,
                                     setup_failed=True))
check("失败信号优先于桌面", failed.failed)

# ---- 超时判定
check("预算内 OK",
      check_timeout(InstallStage.APPLY_IMAGE, 3600).verdict
      is TimeoutVerdict.OK)
check("无进展先警告不杀",
      check_timeout(InstallStage.APPLY_IMAGE, 3600, 16 * 60).verdict
      is TimeoutVerdict.NO_PROGRESS_WARN)
check("超预算超时明示",
      check_timeout(InstallStage.WINDOWS_PE, 46 * 60).verdict
      is TimeoutVerdict.TIMED_OUT)
check("桌面态永不超时",
      check_timeout(InstallStage.DESKTOP_READY, 10 ** 9).verdict
      is TimeoutVerdict.OK)
check("负时间抛错", raises(lambda: check_timeout(
    InstallStage.PREPARE, -1)))

# ---- 恢复判定
check("展开失败重建盘须确认",
      decide_recovery(InstallStage.APPLY_IMAGE, 0).action
      is RecoveryAction.REBUILD_DISK
      and decide_recovery(InstallStage.APPLY_IMAGE, 0)
      .requires_confirmation)
check("首启中断从盘继续不重装",
      decide_recovery(InstallStage.SPECIALIZE_OOBE, 0).action
      is RecoveryAction.RESUME_FROM_DISK)
check("重试超上限交用户",
      decide_recovery(InstallStage.APPLY_IMAGE, 2).action
      is RecoveryAction.MANUAL_CHOICE)
check("有快照超上限可回滚须确认",
      decide_recovery(InstallStage.APPLY_IMAGE, 2, True).action
      is RecoveryAction.RESTORE_SNAPSHOT)
check("快照未核实不许当有",
      decide_recovery(InstallStage.APPLY_IMAGE, 2, None).action
      is RecoveryAction.MANUAL_CHOICE)
check("恢复永远保留 ISO",
      all(decide_recovery(s, 0).keep_iso for s in InstallStage))
check("UNKNOWN 先重探不删盘",
      decide_recovery(InstallStage.UNKNOWN, 0).action
      is RecoveryAction.RETRY_STAGE)

# ---- 会话状态机
s = InstallSession()
s.start(now=0)
check("开始进入安装", s.state is SessionState.INSTALLING
      and not s.input_button_visible)
s.observe(StageSignals(media_prepared=True), now=10)
s.observe(StageSignals(pe_marker_seen=True), now=20)
check("阶段推进到 WinPE", s.stage is InstallStage.WINDOWS_PE)
s.observe(StageSignals(), now=30)
check("UNKNOWN 信号不倒退", s.stage is InstallStage.WINDOWS_PE)
s.observe(StageSignals(media_prepared=True), now=40)
check("旧信号迟到不倒退", s.stage is InstallStage.WINDOWS_PE)
s.observe(StageSignals(apply_progress_seen=True,
                       specialize_marker_seen=True), now=50)
s.observe(StageSignals(first_logon_marker_seen=True), now=60)
check("安装中输入钮不显示", not s.input_button_visible)
s.observe(StageSignals(desktop_ready=True), now=70)
check("进桌面完成且输入钮显示", s.done and s.input_button_visible)
check("首启快照只触发一次",
      s.take_snapshot_trigger() and not s.take_snapshot_trigger())
check("桌面后不接受信号",
      raises(lambda: s.observe(StageSignals(), now=80)))

s2 = InstallSession()
s2.start(now=0)
s2.process_exited(0)
check("进桌面前退出码 0 也算失败", s2.state is SessionState.FAILED)

s3 = InstallSession()
s3.start(now=0)
report = s3.check_timeout(now=11 * 60)
check("阶段超时转失败停原地",
      report.verdict is TimeoutVerdict.TIMED_OUT
      and s3.state is SessionState.FAILED
      and "不假装进桌面" in s3.failure_reason)

s4 = InstallSession()
s4.start(now=0)
s4.observe(StageSignals(specialize_marker_seen=True), now=100)
restored = InstallSession.from_dict(s4.to_dict())
check("checkpoint 恢复保留阶段",
      restored.stage is InstallStage.SPECIALIZE_OOBE
      and restored.state is SessionState.INSTALLING)
check("损坏 checkpoint 抛错不猜",
      raises(lambda: InstallSession.from_dict({"state": "x"})))
check("桌面态阶段不一致抛错",
      raises(lambda: InstallSession.from_dict(
          {"state": "desktop", "stage": "prepare", "attempts": 0})))
check("重复开始抛错", raises(lambda: s4.start(now=200)))

passed = sum(1 for _, ok in checks if ok)
print(f"\n{passed}/{len(checks)} 通过")
sys.exit(0 if passed == len(checks) else 1)
