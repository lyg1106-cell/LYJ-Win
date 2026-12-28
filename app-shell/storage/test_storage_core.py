#!/usr/bin/env python3
"""storage_core 自测：python3 test_storage_core.py，全部通过退出码 0。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from storage_core import (GIB, Allocation, AutoSnapshotTrigger,
                          BackupManifest, CacheMode, DamageLevel,
                          DiskController, EngineKind, HostSpec, ImageSpec,
                          PerfTier, RecoveryAction, SnapshotChain,
                          SnapshotKind, SpaceLevel, ThermalController,
                          ThermalState, VerifyState, allocate,
                          apply_power_policy, assess_recovery, assess_space,
                          can_write, format_bytes, qemu_drive_args,
                          qemu_img_check_args, qemu_img_create_args,
                          qemu_img_resize_args, qemu_perf_args,
                          recommend_tier, should_auto_snapshot,
                          thermal_from_android_status)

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


# ---- 镜像规格与参数生成
spec = ImageSpec(path="/data/win11.qcow2")
check("默认64GiB稀疏不压缩virtio-blk",
      (spec.virtual_size_gib, spec.preallocation, spec.compression,
       spec.controller)
      == (64, False, False, DiskController.VIRTIO_BLK))
args = qemu_img_create_args(spec)
check("qemu-img create参数含稀疏与容量",
      args[:4] == ["qemu-img", "create", "-f", "qcow2"]
      and "preallocation=off" in args[5]
      and "cluster_size=65536" in args[5]
      and args[-2:] == ["/data/win11.qcow2", "64G"])
ov = qemu_img_create_args(ImageSpec(path="/data/win11.ov1.qcow2"),
                          backing_path="/data/win11.qcow2")
check("overlay参数带backing不带容量",
      "-b" in ov and "/data/win11.qcow2" in ov and "64G" not in ov)
drv = qemu_drive_args(spec)
check("drive参数virtio-blk+discard+保守缓存",
      "cache=writethrough" in drv[1] and "discard=unmap" in drv[1]
      and drv[2:] == ["-device", "virtio-blk-pci,drive=drive0"])
check("drive参数可指当前可写层",
      "file=/data/win11.ov2.qcow2" in
      qemu_drive_args(spec, active_path="/data/win11.ov2.qcow2")[1])
nvme = qemu_drive_args(ImageSpec(path="/d/w.qcow2",
                                 controller=DiskController.NVME))
check("NVMe回退参数", nvme[3].startswith("nvme,drive=drive0"))
sata = qemu_drive_args(ImageSpec(path="/d/w.qcow2",
                                 controller=DiskController.SATA))
check("SATA回退参数ahci+ide-hd",
      "ahci,id=ahci0" in sata and any("ide-hd" in a for a in sata))
check("扩容参数", qemu_img_resize_args(spec, 128)
      == ["qemu-img", "resize", "/data/win11.qcow2", "128G"])
check("缩容拒绝", raises(lambda: qemu_img_resize_args(spec, 32)))
check("过小容量拒绝",
      raises(lambda: ImageSpec(path="/d/w.qcow2", virtual_size_gib=8)))
check("非qcow2路径拒绝", raises(lambda: ImageSpec(path="/d/w.img")))
check("非法cluster拒绝",
      raises(lambda: ImageSpec(path="/d/w.qcow2", cluster_size_kib=100)))
check("大小格式化", format_bytes(64 * GIB) == "64.0 GiB"
      and format_bytes(512 * 1024) == "512 KiB")

# ---- 空间阈值判定与拦截
ok = assess_space(free_bytes=100 * GIB, virtual_bytes=64 * GIB,
                  actual_bytes=20 * GIB)
check("空间充足OK可写", ok.level is SpaceLevel.OK and can_write(ok))
check("双显示文案含实际/虚拟/剩余",
      "已占 20.0 GiB" in ok.display and "虚拟 64.0 GiB" in ok.display)
warn = assess_space(free_bytes=5 * GIB, virtual_bytes=64 * GIB,
                    actual_bytes=20 * GIB)
check("剩余偏低WARN不拦截",
      warn.level is SpaceLevel.WARN and can_write(warn) and warn.notices)
block = assess_space(free_bytes=1 * GIB, virtual_bytes=64 * GIB,
                     actual_bytes=20 * GIB)
check("剩余不足BLOCK拦截明示",
      block.level is SpaceLevel.BLOCK and not can_write(block)
      and "拦截" in block.notices[0])
pending = assess_space(free_bytes=10 * GIB, virtual_bytes=64 * GIB,
                       actual_bytes=20 * GIB,
                       pending_write_bytes=9 * GIB)
check("大写入后低于红线提前拦截", pending.level is SpaceLevel.BLOCK)
over = assess_space(free_bytes=30 * GIB, virtual_bytes=128 * GIB,
                    actual_bytes=20 * GIB)
check("稀疏超额承诺WARN明示",
      over.level is SpaceLevel.WARN
      and any("稀疏" in n for n in over.notices))
full = assess_space(free_bytes=100 * GIB, virtual_bytes=64 * GIB,
                    actual_bytes=60 * GIB)
check("盘内九成WARN", full.level is SpaceLevel.WARN)
check("负数拒绝", raises(lambda: assess_space(-1, 1, 1)))

# ---- 快照链增删与回滚
chain = SnapshotChain("/data/win11.qcow2")
check("初始链深1当前层为base",
      chain.depth == 1 and chain.current_path == "/data/win11.qcow2")
s1, a1 = chain.create_snapshot("装好系统", SnapshotKind.MANUAL, 1000.0)
check("打快照冻结base新建overlay",
      s1.frozen_path == "/data/win11.qcow2"
      and chain.current_path == "/data/win11.ov1.qcow2"
      and "-b" in a1)
s2, _ = chain.create_snapshot("更新前", SnapshotKind.AUTO, 2000.0)
s3, _ = chain.create_snapshot("装驱动前", SnapshotKind.AUTO, 3000.0)
check("链深与backing清单",
      chain.depth == 4
      and chain.backing_chain() == ["/data/win11.qcow2",
                                    "/data/win11.ov1.qcow2",
                                    "/data/win11.ov2.qcow2",
                                    "/data/win11.ov3.qcow2"])
plan = chain.rollback_plan(s1.snap_id)
check("回滚计划丢弃范围含其后快照与当前层",
      [s.snap_id for s in plan.discard_snapshots] == [s2.snap_id, s3.snap_id]
      and plan.discard_files[-1] == "/data/win11.ov3.qcow2"
      and plan.requires_confirmation and "丢弃" in plan.notice)
check("未确认回滚拒绝",
      raises(lambda: chain.apply_rollback(plan, confirmed=False)))
rb_args = chain.apply_rollback(plan, confirmed=True)
check("回滚后链截断新可写层挂目标层",
      chain.depth == 2 and len(chain.snapshots) == 1
      and s1.frozen_path in rb_args)
check("不存在快照拒绝", raises(lambda: chain.rollback_plan("nope")))
check("空快照名拒绝",
      raises(lambda: chain.create_snapshot(" ", SnapshotKind.MANUAL, 1.0)))

# 自动快照滚动保留：手动永不动
chain2 = SnapshotChain("/d/w.qcow2")
m1, _ = chain2.create_snapshot("手动点", SnapshotKind.MANUAL, 1.0)
autos = [chain2.create_snapshot(f"自动{i}", SnapshotKind.AUTO, float(i))[0]
         for i in range(5)]
prune = chain2.prune_auto_plan(keep=3)
check("滚动保留3个删最旧2个自动",
      [s.snap_id for s in prune.to_delete]
      == [autos[0].snap_id, autos[1].snap_id]
      and prune.requires_merge)
check("手动快照不在清理名单",
      all(s.snap_id != m1.snap_id for s in prune.to_delete))
check("未确认清理拒绝",
      raises(lambda: chain2.apply_prune(prune, confirmed=False)))
chain2.apply_prune(prune, confirmed=True)
check("清理后剩手动+3自动", len(chain2.snapshots) == 4)
check("未超保留数不清理",
      chain2.prune_auto_plan(keep=3).to_delete == ())
check("熔断触发自动快照开关",
      should_auto_snapshot(AutoSnapshotTrigger.DRIVER_UPDATE)
      and not should_auto_snapshot(AutoSnapshotTrigger.SYSTEM_UPDATE,
                                   enabled=False))

# 链层上限与合并建议
chain3 = SnapshotChain("/d/w.qcow2")
for i in range(7):
    chain3.create_snapshot(f"s{i}", SnapshotKind.AUTO, float(i))
check("链深到顶合并建议明示",
      chain3.depth == 8 and "合并" in chain3.merge_advice())
check("到顶再打快照拒绝",
      raises(lambda: chain3.create_snapshot("x", SnapshotKind.AUTO, 9.0)))
chain4 = SnapshotChain("/d/w.qcow2")
for i in range(5):
    chain4.create_snapshot(f"s{i}", SnapshotKind.AUTO, float(i))
check("链偏长提醒合并", "建议合并" in chain4.merge_advice())
check("短链无合并建议",
      SnapshotChain("/d/w.qcow2").merge_advice() == "")

# ---- 备份清单与校验状态机
mf = BackupManifest(backup_id="b1", created_at=1000.0,
                    app_version="0.1.0", virtual_size_gib=64,
                    actual_bytes=20 * GIB)
check("未校验备份不可信",
      mf.verify_state is VerifyState.UNVERIFIED and not mf.is_trusted)
check("无校验和不能标记校验",
      raises(lambda: mf.mark_verified(True, 1100.0)))
mf.sha256 = "a" * 64
mf.mark_verified(True, 1100.0)
check("校验通过后可信",
      mf.verify_state is VerifyState.PASSED and mf.is_trusted
      and mf.verified_at == 1100.0)
mf.mark_verified(False, 1200.0)
check("复验失败落账不可信",
      mf.verify_state is VerifyState.FAILED and not mf.is_trusted)
d = mf.to_dict()
mf2 = BackupManifest.from_dict(d)
check("清单dict往返一致", mf2.to_dict() == d)
check("非法校验和拒绝",
      raises(lambda: BackupManifest("b", 1.0, "0.1", 64, 1, sha256="xyz")))
check("check参数修复版",
      qemu_img_check_args("/d/w.qcow2", repair=True)
      == ["qemu-img", "check", "-r", "leaks", "/d/w.qcow2"])
check("check参数只读版",
      qemu_img_check_args("/d/w.qcow2")
      == ["qemu-img", "check", "/d/w.qcow2"])

# ---- 损坏三级恢复决策表
r0 = assess_recovery(DamageLevel.NONE, False, False)
check("无损坏不动作", r0.level == 0 and r0.action is RecoveryAction.NONE)
r1 = assess_recovery(DamageLevel.METADATA, True, True)
check("一级元数据修复先留底",
      r1.level == 1 and r1.action is RecoveryAction.REPAIR_IN_PLACE
      and "留底" in r1.steps[0] and r1.requires_confirmation)
r2 = assess_recovery(DamageLevel.FILESYSTEM, True, True)
check("二级有快照先回滚不还原",
      r2.level == 2 and r2.action is RecoveryAction.ROLLBACK_SNAPSHOT
      and "丢失" in r2.data_loss_notice)
r3 = assess_recovery(DamageLevel.TOTAL, False, True)
check("三级可信备份还原",
      r3.level == 3 and r3.action is RecoveryAction.RESTORE_BACKUP)
r3u = assess_recovery(DamageLevel.FILESYSTEM, False, False,
                      has_unverified_backup=True)
check("只有未验备份冒险明示",
      r3u.action is RecoveryAction.RESTORE_UNVERIFIED
      and "未校验" in r3u.data_loss_notice)
r_re = assess_recovery(DamageLevel.TOTAL, False, False)
check("无快照无备份明示重装不可恢复",
      r_re.action is RecoveryAction.REINSTALL
      and "不可恢复" in r_re.data_loss_notice
      and any("不自动删除" in s for s in r_re.steps))

# ---- 性能档位分配
host = HostSpec(cpu_cores=8, ram_gib=16)
saver = allocate(host, PerfTier.POWER_SAVER)
bal = allocate(host, PerfTier.BALANCED)
perf = allocate(host, PerfTier.PERFORMANCE)
check("8核16G三档核数递增",
      (saver.vcpus, bal.vcpus, perf.vcpus) == (2, 4, 6))
check("8核16G三档内存递增且留宿主余量",
      (saver.ram_gib, bal.ram_gib, perf.ram_gib) == (4, 6, 8)
      and perf.host_reserve_ram_gib == 4)
small = allocate(HostSpec(4, 8), PerfTier.PERFORMANCE)
check("小内存性能档封顶明示",
      small.ram_gib <= 4 and small.notices)
check("推荐档小机器省电",
      recommend_tier(HostSpec(4, 8), EngineKind.NATIVE_ARM64_VM)
      is PerfTier.POWER_SAVER)
check("推荐档模拟引擎不默认性能",
      recommend_tier(host, EngineKind.QEMU_X86) is PerfTier.BALANCED)
check("推荐档大内存原生性能",
      recommend_tier(host, EngineKind.NATIVE_ARM64_VM) is PerfTier.PERFORMANCE)
check("QEMU性能参数原生kvm",
      qemu_perf_args(bal, EngineKind.NATIVE_ARM64_VM)
      == ["-smp", "4", "-m", "6G", "-accel", "kvm", "-cpu", "host"])
check("QEMU性能参数模拟tcg多线程",
      "tcg,thread=multi" in qemu_perf_args(bal, EngineKind.QEMU_X86))
emu_perf = allocate(host, PerfTier.PERFORMANCE, EngineKind.QEMU_X86)
check("模拟性能档发热明示", any("发热" in n for n in emu_perf.notices))
tier, notice = apply_power_policy(PerfTier.PERFORMANCE,
                                  battery_saver=True, charging=False)
check("省电未充电降均衡明示",
      tier is PerfTier.BALANCED and "省电" in notice)
tier2, notice2 = apply_power_policy(PerfTier.PERFORMANCE,
                                    battery_saver=True, charging=True)
check("充电中省电不降档", tier2 is PerfTier.PERFORMANCE and notice2 == "")
check("三引擎口径同名同值", [(e.name, e.value) for e in EngineKind] == [
    ("NATIVE_ARM64_VM", "native_arm64_vm"), ("QEMU_X86", "qemu_x86"),
    ("WINE_AUX", "wine_aux")])
check("Wine推荐均衡且分配明示无虚拟机",
      recommend_tier(host, EngineKind.WINE_AUX) is PerfTier.BALANCED
      and any("无虚拟机" in n for n in
              allocate(host, PerfTier.BALANCED, EngineKind.WINE_AUX).notices))
check("Wine不生成QEMU参数拒绝",
      raises(lambda: qemu_perf_args(bal, EngineKind.WINE_AUX)))
check("宿主规格异常拒绝", raises(lambda: HostSpec(1, 16)))

# ---- 温控降档状态机
check("安卓热状态映射",
      thermal_from_android_status(0) is ThermalState.NORMAL
      and thermal_from_android_status(2) is ThermalState.WARM
      and thermal_from_android_status(3) is ThermalState.HOT
      and thermal_from_android_status(5) is ThermalState.CRITICAL)
tc = ThermalController(PerfTier.PERFORMANCE)
out = tc.update(ThermalState.WARM)
check("微热限CPU不降档",
      out["effective_tier"] == "performance"
      and out["cpu_cap_percent"] == 75 and out["changed"])
out = tc.update(ThermalState.HOT)
check("发热立即降一档明示",
      out["effective_tier"] == "balanced" and "降一档" in out["notice"])
out = tc.update(ThermalState.CRITICAL)
check("过热直降省电提示保存",
      out["effective_tier"] == "power_saver"
      and out["cpu_cap_percent"] == 40 and "保存" in out["notice"])
out = tc.update(ThermalState.NORMAL)
check("降温一次不立即升档防抖",
      out["thermal_state"] == "critical" and not out["changed"])
out = tc.update(ThermalState.NORMAL)
check("连续两次降温升一格",
      out["thermal_state"] == "hot" and out["changed"])
for _ in range(4):
    out = tc.update(ThermalState.NORMAL)
check("持续降温逐步还原性能档",
      out["thermal_state"] == "normal"
      and out["effective_tier"] == "performance"
      and out["cpu_cap_percent"] == 100)
tc2 = ThermalController(PerfTier.POWER_SAVER)
out = tc2.update(ThermalState.HOT)
check("省电档发热不再下穿", out["effective_tier"] == "power_saver")

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
