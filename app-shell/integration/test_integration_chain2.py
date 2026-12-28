#!/usr/bin/env python3
"""集成串联第二轮：router/feedback/storage/lifecycle/usb/
display/input/netaudio 合成场景。未真机验证，仓库名 LYJ-Win。"""
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
for sub in ("router", "feedback", "storage", "lifecycle", "usb",
            "display", "input", "netaudio", "safety", "compatdb",
            "onboarding", "launch", "basedrv"):
    sys.path.insert(0, str(APP / sub))

import compatdb_core as compat          # noqa: E402
import display_mapper as disp           # noqa: E402
import feedback_core as fb              # noqa: E402
import input_mapper as inp              # noqa: E402
import lifecycle_core as life           # noqa: E402
import netaudio_core as net             # noqa: E402
import router_core as router            # noqa: E402
import safety_core as safety            # noqa: E402
import storage_core as stor             # noqa: E402
import basedrv_core as basedrv          # noqa: E402
import launch_core as launch            # noqa: E402
import onboarding_core as onboard        # noqa: E402
import usb_core as usb                  # noqa: E402
from diagnostic_bundle import ENGINES, FeedbackReport, normalize_engine  # noqa: E402

checks = []
GIB = 1024 ** 3
NOW = 1_800_000_000_000


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def pe(name, arch, flags=(), signed=False, subsystem=2):
    return router.PeInfo(
        file_name=name, size=1024, sha256="c" * 64, is_pe=True,
        arch=arch, arch_label=arch.value, subsystem=subsystem,
        is_64bit=arch is not router.ExeArch.X86,
        signed_present=signed, flags=tuple(flags),
        product_name="FlashTool", file_version="1.0.0")


# ---- 场景六 router→usb→safety/compatdb：刷机工具全链
tool = pe("flash.exe", router.ExeArch.X86,
          flags=("winusb", "com_port_hint", "edl_hint"))
req = router.derive_requirement(tool)
dec = router.assess(tool, req, router.HostCapability())
check("router USB工具需求→免Root首选QEMU 未知仅提醒默认取消",
      req.needs_usb_passthrough and not req.needs_kernel_driver
      and dec.primary_engine is router.Engine.QEMU_X86
      and dec.unknown_exe and dec.can_still_try
      and dec.default_focus == "cancel"
      and dec.recommended_choice == "snapshot_first")
s_req = router.to_safety_requirement(safety, req)
s_rec = safety.recommend_engine(s_req, safety.HostCapability())
check("router→safety 分流一致 QEMU 驱动文案按引擎分",
      s_rec.primary is safety.Engine.QEMU_X86
      and "完整驱动" in dec.driver_note)
prof = router.to_safety_profile(
    safety, pe("s.exe", router.ExeArch.X64, signed=True),
    safety.ExeOrigin.NETWORK_DOWNLOAD, True, False)
check("router 证书表存在不冒充签名有效 safety按未核实",
      prof.signature is safety.SignatureStatus.UNKNOWN)
db = compat.CompatDB()
qr = router.query_compat(db, compat, tool, req,
                         router.HostCapability(), NOW)
dec2 = router.assess(tool, req, router.HostCapability(),
                     compat_result=qr)
check("router→compatdb 空库未知提醒 预测不冒充实测",
      qr.unknown_exe and dec2.confidence == "predicted"
      and not dec2.in_compat_list)
drv = pe("qcusbser.sys", router.ExeArch.X64,
         flags=("kernel_imports",), subsystem=1)
ddec = router.assess(drv, router.derive_requirement(drv),
                     router.HostCapability(
                         root_available=True, hw_virt_available=True))
check("router x64驱动绑QEMU实验标 Wine/原生跑不了",
      ddec.primary_engine is router.Engine.QEMU_X86
      and ddec.experimental and ddec.badge == "实验"
      and {c.engine: c.grade for c in ddec.candidates}
      [router.Engine.WINE_AUX] == "跑不了")

table, store = usb.ModeTable(), usb.BindingStore()
sess = usb.DeviceSession("port-a", table, store, "vm1")
r = sess.attach("18d1", "4ee1", NOW)
check("usb adb首次接入待授权 未实测不宣称可用",
      r.ok and sess.state is usb.SessionState.ATTACHED
      and "不承诺可用" in sess.assessment.claim)
sess.authorize(True, NOW)
check("usb 授权记住归属 绑定成功",
      sess.bind().ok and store.owner_of("port-a") == "vm1")
sess.expect_migration(NOW)
r = sess.attach("18d1", "4ee0", NOW + 5000)
check("usb 模式迁移自动重绑 fastboot 诊断无序列号",
      r.ok and r.auto_rebind
      and sess.assessment.mode is usb.DeviceMode.FASTBOOT
      and "serial" not in sess.diagnostic_summary())
ok_wine, why = usb.route_allowed_on_engine(
    usb.Route.WINUSB_PASSTHROUGH, usb.Engine.WINE_AUX)
unk = table.assess("1234", "5678")
check("usb Wine不承诺驱动 未知设备pending永不自动授权",
      not ok_wine and "不承诺" in why
      and unk.route is usb.Route.PENDING
      and usb.decide_authorization(unk, "vm1", "vm1", True).decision
      is usb.AuthDecision.DENY)
check("usb 两页UI/默认焦点口径与router一致",
      usb.UI_PAGES == ("home", "settings")
      and usb.UNKNOWN_EXE_DEFAULT_FOCUS == dec.default_focus)

# ---- 场景七 display+input：进桌面横屏→触摸坐标→外接键鼠
oc = disp.OrientationController()
check("display 首页竖屏悬浮钮不显示",
      not oc.floating_button_visible
      and oc.switch_shell_page(disp.Surface.SETTINGS)
      ["requested_orientation"] == "portrait")
d = oc.enter_windows()
check("display 进Windows横屏全屏悬浮钮显示 与input口径一致",
      d["fullscreen"] and oc.floating_button_visible
      and inp.floating_button_visible(inp.Surface.WINDOWS_DESKTOP)
      and not inp.floating_button_visible(inp.Surface.HOME))
host = disp.Size(2400, 1080)
guest = disp.guest_resolution(host, disp.ResolutionTier.BALANCED)
vp = disp.compute_viewport(host, guest.size, disp.Insets(left=120))
ctl = inp.InputModeController()
g = inp.GestureMapper(ctl)
g.pointer_down(1, 1200, 540, 0)
ev = g.pointer_up(1, 1200, 540, 100)
gev = disp.transform_input_event(ev[0], vp)
check("input触摸点按经display换算进客户机画面内",
      gev is not None and 0 <= gev["x"] < guest.size.width
      and 0 <= gev["y"] < guest.size.height
      and gev["button"] == "left")
check("display 黑边触摸丢弃不注入",
      disp.transform_input_event(
          {"type": "button", "x": 10, "y": 540}, vp) is None)
reg = inp.ExternalDeviceRegistry(ctl)
mode = reg.connect(inp.ExternalDevice(
    "kb1", "蓝牙键盘", inp.Transport.BLUETOOTH_HID,
    inp.DeviceKind.KEYBOARD, battery_percent=80), NOW)
menu = inp.input_menu_items(ctl, False, reg.summary())
check("input 蓝牙键鼠接入自动切鼠标 菜单外接状态如实",
      mode is inp.InputMode.MOUSE
      and any(i["id"] == "external" for i in menu)
      and [s for s in reg.summary()
           if s["transport"] == "bluetooth_hid"][0]["connected"])
check("input 拔出回触摸 键盘组合键事件齐",
      reg.disconnect("kb1", NOW) is inp.InputMode.TOUCH
      and inp.combo_events("CTRL_ALT_DEL"))
d = oc.exit_windows(to=disp.Surface.SETTINGS)
check("display 退出回设置竖屏悬浮钮隐藏",
      oc.surface is disp.Surface.SETTINGS
      and not oc.floating_button_visible and not d["fullscreen"])

# ---- 场景八 netaudio：NAT/断网/声音/剪贴板/共享
cfg = net.build_network_config()
args = net.qemu_net_args(cfg)
conn = net.assess_connectivity(cfg, net.HostTransport.WIFI)
check("netaudio 默认NAT参数与在线判定一致",
      args[0] == "-netdev" and "dns=10.0.2.3" in args[1]
      and conn.status is net.Connectivity.ONLINE)
cfg_off = net.build_network_config(mode=net.NetworkMode.OFF)
check("netaudio 断网模式无网卡且明示优先于宿主状态",
      net.qemu_net_args(cfg_off) == []
      and net.assess_connectivity(cfg_off, net.HostTransport.WIFI)
      .status is net.Connectivity.GUEST_OFF)
cfg_br = net.build_network_config(mode=net.NetworkMode.BRIDGE,
                                  rooted=False)
check("netaudio 桥接无Root回退NAT明示",
      cfg_br.mode is net.NetworkMode.NAT
      and any("桥接需要 Root" in n for n in cfg_br.notices))
au = net.AudioRouteController()
au.request_mic()
au.mic_permission_result(False)
check("netaudio 麦克风拒绝不偷开 播放默认通",
      au.mic is net.MicState.DENIED and au.playback_on)
cs = net.ClipboardSync(enabled=False)
check("netaudio 剪贴板默认关不转发",
      cs.offer(net.ClipboardPayload.text("hi", "host")).reason
      == "disabled")
cs = net.ClipboardSync()
cs.offer(net.ClipboardPayload.text("你好", "host"))
check("netaudio 剪贴板开启转发 回声丢弃防循环",
      cs.offer(net.ClipboardPayload.text("你好", "guest")).reason
      == "echo" and cs.sequence == 1)
share = net.SharedFolder("QijingShare", "/storage/QijingShare")
check("netaudio 共享默认只读 越界拒绝",
      share.read_only and not share.check_access("a.txt", write=True)[0]
      and not net.ShareRegistry().check_access("Photos", "a.jpg")[0])

# ---- 场景九 storage+lifecycle：快照→被杀恢复→更新保留
spec = stor.ImageSpec(path="/data/win10.qcow2")
space = stor.assess_space(free_bytes=1 * GIB, virtual_bytes=64 * GIB,
                          actual_bytes=20 * GIB)
check("storage 空间不足拦截明示 充足可写",
      space.level is stor.SpaceLevel.BLOCK
      and not stor.can_write(space)
      and stor.can_write(stor.assess_space(100 * GIB, 64 * GIB,
                                           20 * GIB)))
chain = stor.SnapshotChain("/data/win10.qcow2")
snap, _ = chain.create_snapshot("装驱动前", stor.SnapshotKind.AUTO,
                                1000.0)
plan = chain.rollback_plan(snap.snap_id)
check("storage 快照链overlay 回滚计划须确认",
      chain.current_path != "/data/win10.qcow2" and plan is not None)
m = life.LifecycleMachine()
m.handle(life.LifecycleEvent.START_SESSION,
         snapshot=life.SessionSnapshot(
             image_id="img1", engine="qemu-x86", started_at=1000,
             guest_dirty=True, has_snapshot=True))
m.handle(life.LifecycleEvent.APP_BACKGROUND)
t = m.handle(life.LifecycleEvent.PROCESS_KILLED, now=2000)
card = life.recovery_card(m)
check("lifecycle 被杀弹恢复卡 有快照给回滚不默认回滚",
      t.action is life.RecoveryAction.SHOW_RECOVERY_CARD
      and card.show and card.offer_snapshot_rollback
      and card.warn_disk_check)
check("lifecycle 未实测不承诺保活 电池只引导不改设置",
      "不承诺" in life.survival_promise(())
      and not life.battery_guide(whitelisted=False,
                                 killed_count=3).modifies_settings)
pkg = life.UpdatePackage(version_code=10, version_name="1.0",
                         sha256="a" * 64, size_bytes=200 * 1024 ** 2,
                         signature_matches=True,
                         downloaded_sha256="a" * 64)
upd = life.assess_update(pkg, installed_version_code=9,
                         free_bytes=10 * GIB, session_running=False)
check("lifecycle 更新校验过保留镜像设置 需回滚副本",
      upd.verdict is life.UpdateVerdict.PROCEED
      and upd.preserve_images and upd.need_rollback_copy)
host_spec = stor.HostSpec(cpu_cores=8, ram_gib=16)
alloc_tier = stor.recommend_tier(host_spec,
                                 stor.EngineKind.QEMU_X86)
alloc = stor.allocate(host_spec, alloc_tier,
                      stor.EngineKind.QEMU_X86)
check("storage 模拟引擎默认均衡档 分配留宿主余量 参数可生成",
      alloc_tier is stor.PerfTier.BALANCED
      and alloc.host_reserve_ram_gib >= 4
      and stor.qemu_perf_args(alloc, stor.EngineKind.QEMU_X86)
      and stor.qemu_drive_args(spec)[0] == "-drive")

# ---- 场景十 feedback：usb诊断→脱敏预览→离线队列不自动发
diag = sess.diagnostic_summary()
report = FeedbackReport(
    description="fastboot 连不上", error_code="USB-001",
    app_version="0.1.1 (2)", device_model="示例机型",
    # 三引擎口径：免 Root QEMU 档为 qemu_x86（feedback 已对齐）。
    android_version="17", engine="qemu_x86", steps="插线进fastboot",
    expected="枚举", actual="无设备",
    usb_devices=[diag["vid_pid"] + " fastboot"])
log = "password=hunter2 key ABCDE-12345-FGHIJ-67890-KLMNO USB-001 fail"
prev = fb.build_preview(report, log,
                        extra_fields={"imei": "860123456789012"})
blob = "\n".join(i.value for i in prev.included_items())
check("feedback 预览白名单 红线排除 假秘密脱敏 错误码保留",
      prev.can_confirm and "hunter2" not in blob
      and "ABCDE" not in blob and "860123456789012" not in blob
      and "imei" in dict(prev.excluded_fields))
ps = fb.PreviewSession(report, log)
check("feedback 未确认不可发", not ps.can_send)
ps.preview()
ps.confirm()
check("feedback 确认后可发 编辑失效须重确认",
      ps.can_send and (ps.edit_field("description", "改") or True)
      and not ps.can_send)
ps.confirm()
ps.mark_queued()
item = fb.QueueItem(bundle_id="b1", error_code="USB-001",
                    created_at_ms=NOW, size_bytes=1024)
enq = fb.enqueue_decision([], "b1", 1024, NOW)
summ = fb.queue_summary([item], NOW)
check("feedback 离线入队只提醒永不自动发",
      enq.allowed and summ.unsent_count == 1
      and summ.auto_send is False
      and fb.assess_item(item, NOW).auto_send is False)
spec_code, registered = fb.resolve_injection("usb.unknown.point")
check("feedback 引擎三引擎口径 qemu_x86在档旧名归一",
      ENGINES == {"native_arm64_vm", "qemu_x86", "wine_aux", "none"}
      and report.engine == "qemu_x86"
      and normalize_engine("qemu-x64") == "qemu_x86"
      and normalize_engine("compat") == "wine_aux"
      and normalize_engine("droidvm-arm64") == "native_arm64_vm")
check("feedback 未登记注入点回退ENG-000不崩溃 码表自校验过",
      not registered and spec_code.code == "ENG-000"
      and fb.validate_registry() == []
      and fb.codes_for_module("usb"))

# ---- 场景十一 三引擎枚举全仓统一口径
_canonical = [("NATIVE_ARM64_VM", "native_arm64_vm"),
              ("QEMU_X86", "qemu_x86"), ("WINE_AUX", "wine_aux")]
check("三引擎枚举全仓同名同值 usb/storage/display/onboarding/launch/"
      "basedrv/safety/compatdb/router",
      all([(e.name, e.value) for e in cls] == _canonical for cls in (
          usb.Engine, stor.EngineKind, disp.EngineKind,
          onboard.EngineOption, launch.Engine, basedrv.Engine,
          safety.Engine, compat.Engine, router.Engine))
      and {v for _, v in _canonical} <= ENGINES)

print()
failed = [n for n, ok in checks if not ok]
print(f"集成自测二 {len(checks) - len(failed)}/{len(checks)} 通过"
      "（合成信号，未真机验证）")
sys.exit(1 if failed else 0)
