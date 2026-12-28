#!/usr/bin/env python3
"""lifecycle_core 自测：python3 test_lifecycle_core.py，全部通过退出码 0。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from lifecycle_core import (BatteryGuide, ImageManifest, ImportVerdict,
                            LifecycleEvent, LifecycleMachine, RecoveryAction,
                            SessionPhase, SessionSnapshot, TransferPhase,
                            TransferState, UpdateOutcome, UpdatePackage,
                            UpdateVerdict, assess_import, assess_rollback,
                            assess_update, battery_guide, recovery_card,
                            survival_promise)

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


GIB = 1024 ** 3
H1, H2 = "a" * 64, "b" * 64
SNAP = SessionSnapshot(image_id="img1", engine="qemu-x86",
                       started_at=1000, guest_dirty=True, has_snapshot=True)

# ---- 后台状态机：前台/后台/锁屏/被杀恢复
m = LifecycleMachine()
t = m.handle(LifecycleEvent.APP_BACKGROUND)
check("未启动切后台被拒", not t.accepted and m.phase is SessionPhase.IDLE)
t = m.handle(LifecycleEvent.START_SESSION, snapshot=SNAP)
check("启动进前台保活", t.accepted and m.phase is SessionPhase.FOREGROUND
      and t.keep_alive)
t = m.handle(LifecycleEvent.APP_BACKGROUND)
check("切后台保活", m.phase is SessionPhase.BACKGROUND and t.keep_alive)
t = m.handle(LifecycleEvent.APP_FOREGROUND)
check("回前台恢复会话", m.phase is SessionPhase.FOREGROUND
      and t.action is RecoveryAction.RESUME_SESSION)
m.handle(LifecycleEvent.SCREEN_OFF)
check("锁屏保活", m.phase is SessionPhase.SCREEN_LOCKED)
m.handle(LifecycleEvent.SCREEN_ON)
check("亮屏回后台", m.phase is SessionPhase.BACKGROUND)
t = m.handle(LifecycleEvent.PROCESS_KILLED, now=2000)
check("后台被杀弹恢复卡", m.phase is SessionPhase.KILLED
      and t.action is RecoveryAction.SHOW_RECOVERY_CARD and not t.keep_alive)
check("被杀计数", m.killed_count == 1 and m.last_killed_at == 2000)
card = recovery_card(m)
check("恢复卡展示", card.show and "恢复 Windows" in card.options)
check("脏状态提示磁盘检查", card.warn_disk_check and "未保存" in card.data_loss_note)
check("有快照给回滚选项", card.offer_snapshot_rollback
      and "回滚到快照再恢复" in card.options)
t = m.handle(LifecycleEvent.RECOVERY_ACCEPTED)
check("接受恢复", m.phase is SessionPhase.RECOVERING
      and t.action is RecoveryAction.RESTART_FROM_IMAGE)
m.handle(LifecycleEvent.START_SESSION)
check("恢复完成回前台", m.phase is SessionPhase.FOREGROUND)
t = m.handle(LifecycleEvent.SESSION_STOPPED)
check("主动关机回空闲清快照", m.phase is SessionPhase.IDLE
      and m.snapshot is None)
check("空闲不弹恢复卡", not recovery_card(m).show)

m2 = LifecycleMachine()
m2.handle(LifecycleEvent.START_SESSION, snapshot=SessionSnapshot(
    image_id="i", engine="arm64-vm", started_at=1,
    guest_dirty=False, has_snapshot=False))
m2.handle(LifecycleEvent.PROCESS_KILLED, now=5)
c2 = recovery_card(m2)
check("干净被杀不警告磁盘", not c2.warn_disk_check
      and not c2.offer_snapshot_rollback and len(c2.options) == 2)
m2.handle(LifecycleEvent.RECOVERY_DECLINED)
check("放弃恢复回空闲", m2.phase is SessionPhase.IDLE)
check("快照校验", raises(lambda: SessionSnapshot(
    image_id="", engine="e", started_at=0, guest_dirty=False,
    has_snapshot=False)))

# ---- 电池白名单引导：只引导不改设置
d = battery_guide(whitelisted=True, killed_count=5)
check("已白名单不打扰", d.guide is BatteryGuide.NONE and not d.modifies_settings)
d = battery_guide(whitelisted=False, killed_count=0)
check("没被杀不打扰", d.guide is BatteryGuide.NONE)
d = battery_guide(whitelisted=False, killed_count=1)
check("被杀一次建议", d.guide is BatteryGuide.SUGGEST
      and d.open_settings_intent and not d.modifies_settings)
d = battery_guide(whitelisted=False, killed_count=3)
check("反复被杀强提示", d.guide is BatteryGuide.STRONGLY_SUGGEST
      and "不会替你改" in d.message)
check("未实测不承诺保活", "不承诺" in survival_promise(()))
check("实测档位承诺", "30 分钟" in survival_promise((1, 10, 30)))
check("一小时档位", "1 小时" in survival_promise((1, 10, 30, 60)))

# ---- 更新判定：签名哈希拦截、保留镜像、静默覆盖判失败
pkg = UpdatePackage(version_code=10, version_name="1.0", sha256=H1,
                    size_bytes=200 * 1024 ** 2, signature_matches=True,
                    downloaded_sha256=H1)
d = assess_update(pkg, installed_version_code=9, free_bytes=10 * GIB,
                  session_running=False)
check("校验通过可更新", d.verdict is UpdateVerdict.PROCEED
      and d.preserve_images and d.preserve_settings and d.need_rollback_copy)
d = assess_update(pkg, installed_version_code=10, free_bytes=10 * GIB,
                  session_running=False)
check("已最新", d.verdict is UpdateVerdict.ALREADY_LATEST)
d = assess_update(pkg, installed_version_code=11, free_bytes=10 * GIB,
                  session_running=False)
check("降级拦截", d.verdict is UpdateVerdict.BLOCK_DOWNGRADE)
bad_sig = UpdatePackage(10, "1.0", H1, 100, signature_matches=False,
                        downloaded_sha256=H1)
d = assess_update(bad_sig, installed_version_code=9, free_bytes=10 * GIB,
                  session_running=False)
check("签名不符拦截", d.verdict is UpdateVerdict.BLOCK_SIGNATURE)
bad_hash = UpdatePackage(10, "1.0", H1, 100, signature_matches=True,
                         downloaded_sha256=H2)
d = assess_update(bad_hash, installed_version_code=9, free_bytes=10 * GIB,
                  session_running=False)
check("哈希不符拦截", d.verdict is UpdateVerdict.BLOCK_HASH)
not_dl = UpdatePackage(10, "1.0", H1, 100, signature_matches=True)
d = assess_update(not_dl, installed_version_code=9, free_bytes=10 * GIB,
                  session_running=False)
check("未下完不装", d.verdict is UpdateVerdict.BLOCK_HASH)
d = assess_update(pkg, installed_version_code=9, free_bytes=10 * GIB,
                  session_running=True)
check("会话运行中拦截", d.verdict is UpdateVerdict.BLOCK_SESSION_RUNNING)
d = assess_update(pkg, installed_version_code=9, free_bytes=100,
                  session_running=False)
check("空间不足拦截", d.verdict is UpdateVerdict.BLOCK_SPACE)
check("更新包校验", raises(lambda: UpdatePackage(
    0, "x", H1, 100, True)) and raises(lambda: UpdatePackage(
    1, "x", "zz", 100, True)))

r = assess_rollback(UpdateOutcome.SUCCESS, rollback_copy_available=True)
check("成功不回滚", not r.rollback and r.keep_images
      and not r.silent_overwrite)
r = assess_rollback(UpdateOutcome.INSTALL_FAILED,
                    rollback_copy_available=True)
check("失败回滚", r.rollback and "镜像" in r.message)
r = assess_rollback(UpdateOutcome.FIRST_LAUNCH_CRASH,
                    rollback_copy_available=False)
check("无副本明示失败不卸载", not r.rollback and "不要卸载" in r.message
      and not r.silent_overwrite)
r = assess_rollback(UpdateOutcome.DATA_CHECK_FAILED,
                    rollback_copy_available=True)
check("自检不过回滚", r.rollback)

# ---- 镜像导出/导入校验
man = ImageManifest(image_id="win11", format="qcow2",
                    virtual_bytes=64 * GIB, actual_bytes=8 * GIB,
                    sha256=H1, app_version_code=9, created_at=123)
check("清单往返", ImageManifest.from_dict(man.to_dict()) == man)
d = assess_import(man, file_bytes=8 * GIB, computed_sha256=H1,
                  free_bytes=32 * GIB)
check("导入校验通过", d.verdict is ImportVerdict.PROCEED
      and not d.silent_overwrite)
d = assess_import(man, file_bytes=8 * GIB, computed_sha256=H2,
                  free_bytes=32 * GIB)
check("导入哈希不符拦截", d.verdict is ImportVerdict.BLOCK_HASH)
d = assess_import(man, file_bytes=8 * GIB, computed_sha256=H1,
                  free_bytes=9 * GIB)
check("导入空间不足拦截", d.verdict is ImportVerdict.BLOCK_SPACE)
d = assess_import(man, file_bytes=8 * GIB, computed_sha256=H1,
                  free_bytes=32 * GIB, existing_image_ids=("win11",))
check("同id不静默覆盖", d.verdict is ImportVerdict.BLOCK_ID_CONFLICT
      and not d.silent_overwrite)
d = assess_import(man, file_bytes=4 * GIB, computed_sha256="",
                  free_bytes=32 * GIB, partial_bytes=4 * GIB)
check("中断可续传", d.verdict is ImportVerdict.RESUME)
d = assess_import(man, file_bytes=4 * GIB, computed_sha256="",
                  free_bytes=32 * GIB)
check("半成品不导入", d.verdict is ImportVerdict.BLOCK_INCOMPLETE)
d = assess_import(man, file_bytes=9 * GIB, computed_sha256=H1,
                  free_bytes=32 * GIB)
check("大小不符不导入", d.verdict is ImportVerdict.BLOCK_INCOMPLETE)
check("清单校验", raises(lambda: ImageManifest(
    "x", "vhd", GIB, GIB, H1, 1)) and raises(lambda: ImageManifest(
    "x", "qcow2", GIB, 2 * GIB, H1, 1)))

# ---- 传输中断恢复：半成品永不标完成
ts = TransferState(total_bytes=1000)
ts.advance(400)
check("拷贝进度", ts.phase is TransferPhase.COPYING
      and abs(ts.progress - 0.4) < 1e-9)
ts.interrupt("空间不足")
check("中断可续传", ts.resumable and ts.phase is TransferPhase.INTERRUPTED)
check("中断不能直接拷贝", raises(lambda: ts.advance(10)))
ts.resume()
ts.advance(600)
check("拷完先校验不完成", ts.phase is TransferPhase.VERIFYING)
check("校验通过才完成", ts.verify(True) is TransferPhase.DONE)
check("完成后不能中断", raises(lambda: ts.interrupt("x")))
ts2 = TransferState(total_bytes=100)
ts2.advance(100)
check("校验失败判失败", ts2.verify(False) is TransferPhase.FAILED)
ts2.restart_from_scratch()
check("失败从头来", ts2.done_bytes == 0 and ts2.phase is TransferPhase.IDLE)
check("进度越界拦截", raises(lambda: TransferState(10).advance(11)))

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
