#!/usr/bin/env python3
"""usb_core 自测（纯标准库，check 列表风格与同仓一致）。"""
import sys

from usb_core import (
    REENUMERATION_WINDOW_MS, UI_PAGES, UNKNOWN_EXE_DEFAULT_FOCUS,
    UNKNOWN_EXE_RECOMMENDED, AuthDecision, BindingStore, DescriptorHints,
    DeviceMode, DeviceSession, Engine, ModeEntry, ModeTable, Route,
    SessionState, Verification, decide_authorization, normalize_hex4,
    route_allowed_on_engine,
)

NOW = 1_800_000_000_000
checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    if not cond:
        print(f"FAIL: {name}")


# ---- 口径常量
check("UI只留两页", UI_PAGES == ("home", "settings"))
check("未知exe默认焦点取消", UNKNOWN_EXE_DEFAULT_FOCUS == "cancel")
check("先快照为推荐", UNKNOWN_EXE_RECOMMENDED == "snapshot_first")

# ---- VID/PID 归一
check("hex归一0x大写", normalize_hex4("0X18D1") == "18d1")
check("hex归一空白", normalize_hex4(" 9008 ") == "9008")
for bad in ("18d", "18d11", "zzzz", "", None):
    try:
        normalize_hex4(bad)
        check(f"坏hex拒绝{bad!r}", False)
    except ValueError:
        check(f"坏hex拒绝{bad!r}", True)

# ---- 模式表判定
table = ModeTable()
check("种子表8条", len(table) == 8)
a = table.assess("18d1", "4ee1")
check("adb判定", a.known and a.mode is DeviceMode.ADB
      and a.route is Route.WINUSB_PASSTHROUGH and a.bindable)
check("未实测不宣称可用", "疑似" in a.claim and "不承诺可用" in a.claim)
check("fastboot判定", table.assess("18d1", "4ee0").mode is DeviceMode.FASTBOOT)
e = table.assess("05c6", "9008")
check("9008宿主代理", e.mode is DeviceMode.EDL_9008
      and e.route is Route.HOST_PROXY)
check("Odin WinUSB", table.assess("04e8", "685d").route
      is Route.WINUSB_PASSTHROUGH)
u = table.assess("1234", "5678")
check("未知设备pending不绑定", not u.known and u.route is Route.PENDING
      and not u.bindable and "未判定不直通" in u.claim)
try:
    table.assess("xyz", "4ee1")
    check("坏vid判定拒绝", False)
except ValueError:
    check("坏vid判定拒绝", True)

# ---- MTK 描述符分流
m0 = table.assess("0e8d", "2000")
check("MTK未判描述符先抓", "先抓描述符" in m0.next_step)
m1 = table.assess("0e8d", "2000", DescriptorHints((0x02, 0x0a), True))
check("MTK合规虚拟COM", m1.route is Route.VIRTUAL_COM)
m2 = table.assess("0e8d", "0003", DescriptorHints((0xff,), False))
check("MTK不合规宿主代理", m2.route is Route.HOST_PROXY)
check("CDC类识别", DescriptorHints((0x02,)).looks_like_cdc
      and not DescriptorHints((0xff,)).looks_like_cdc)

# ---- 登记冲突与验证档升级
try:
    table.register(ModeEntry("18d1", "4ee1", DeviceMode.FASTBOOT,
                             Route.WINUSB_PASSTHROUGH))
    check("冲突登记拒绝", False)
except ValueError:
    check("冲突登记拒绝", True)
table.register(ModeEntry("18d1", "4ee1", DeviceMode.ADB,
                         Route.WINUSB_PASSTHROUGH,
                         vendor_label="Google/Pixel adb",
                         transitions=(DeviceMode.FASTBOOT,)))
check("同条目重复登记幂等", len(table) == 8)
try:
    ModeEntry("1111", "2222", DeviceMode.UNKNOWN, Route.WINUSB_PASSTHROUGH)
    check("unknown不入表", False)
except ValueError:
    check("unknown不入表", True)
try:
    ModeEntry("1111", "2222", DeviceMode.ADB, Route.PENDING)
    check("pending路线不入表", False)
except ValueError:
    check("pending路线不入表", True)
try:
    table.upgrade_verification("18d1", "4ee1", Verification.HANDSHAKE)
    check("验证档跳档拒绝", False)
except ValueError:
    check("验证档跳档拒绝", True)
up = table.upgrade_verification("18d1", "4ee1", Verification.DESCRIPTOR_ONLY)
check("验证档逐档升", up.verification is Verification.DESCRIPTOR_ONLY)
try:
    table.upgrade_verification("18d1", "4ee1", Verification.UNVERIFIED)
    check("验证档降档拒绝", False)
except ValueError:
    check("验证档降档拒绝", True)
table.upgrade_verification("18d1", "4ee1", Verification.HANDSHAKE)
check("握手后可宣称可用", "已实测可用" in table.assess("18d1", "4ee1").claim)
try:
    table.upgrade_verification("9999", "8888", Verification.DESCRIPTOR_ONLY)
    check("未登记升级拒绝", False)
except ValueError:
    check("未登记升级拒绝", True)

# ---- 路线×引擎（驱动文案按引擎分）
ok, why = route_allowed_on_engine(Route.WINUSB_PASSTHROUGH, Engine.WINE_AUX)
check("Wine不承诺驱动", not ok and "不承诺" in why)
ok, why = route_allowed_on_engine(Route.HOST_PROXY, Engine.QEMU_X86)
check("QEMU完整驱动", ok and "完整驱动" in why)
ok, why = route_allowed_on_engine(Route.HOST_PROXY, Engine.NATIVE_ARM64_VM)
check("原生仅已测", ok and "仅已测" in why)
check("三引擎口径同名同值", [(e.name, e.value) for e in Engine] == [
    ("NATIVE_ARM64_VM", "native_arm64_vm"), ("QEMU_X86", "qemu_x86"),
    ("WINE_AUX", "wine_aux")])
ok, _ = route_allowed_on_engine(Route.PENDING, Engine.QEMU_X86)
check("pending路线不可用", not ok)

# ---- 授权判定
known = ModeTable().assess("18d1", "4ee1")
unknown = ModeTable().assess("1234", "5678")
check("未知永不自动", decide_authorization(
    unknown, "vm1", "vm1", True).decision is AuthDecision.DENY)
check("记住+默认自动", decide_authorization(
    known, "vm1", "vm1", True).decision is AuthDecision.AUTO)
d = decide_authorization(known, "vm1", "vm1", False)
check("记住非默认问+引导", d.decision is AuthDecision.ASK
      and d.guide_set_default)
check("归属别家必须问", decide_authorization(
    known, "vm2", "vm1", True).decision is AuthDecision.ASK)
check("首次接入问", decide_authorization(
    known, None, "vm1", True).decision is AuthDecision.ASK)

# ---- 归属记忆可清除
store = BindingStore()
store.remember("port-a", "vm1", DeviceMode.ADB, NOW)
check("记住归属", store.owner_of("port-a") == "vm1" and len(store) == 1)
check("清除归属", store.clear("port-a") and store.owner_of("port-a") is None)
check("清不存在不报错", not store.clear("port-a"))
store.remember("port-a", "vm1", DeviceMode.ADB, NOW)
store.remember("port-b", "vm1", DeviceMode.FASTBOOT, NOW)
check("清除全部", store.clear_all() == 2 and len(store) == 0)
try:
    store.remember("", "vm1", DeviceMode.ADB, NOW)
    check("空端口拒绝", False)
except ValueError:
    check("空端口拒绝", True)

# ---- 会话状态机：接入→授权→绑定→迁移重枚举
t2, s2 = ModeTable(), BindingStore()
sess = DeviceSession("port-a", t2, s2, "vm1")
check("未授权不能绑定", not sess.bind().ok)
r = sess.attach("18d1", "4ee1", NOW)
check("首次接入待授权", r.ok and sess.state is SessionState.ATTACHED)
check("重复接入拒绝", not sess.attach("18d1", "4ee1", NOW).ok)
r = sess.authorize(True, NOW)
check("授权后记住归属", r.ok and sess.state is SessionState.AUTHORIZED
      and s2.owner_of("port-a") == "vm1")
check("绑定成功", sess.bind().ok and sess.state is SessionState.BOUND)
r = sess.expect_migration(NOW)
check("预期迁移等待", r.ok and sess.state is SessionState.REENUMERATING)
r = sess.attach("18d1", "4ee0", NOW + 5000)
check("迁移自动重绑", r.ok and r.auto_rebind
      and sess.state is SessionState.BOUND
      and sess.assessment.mode is DeviceMode.FASTBOOT)
check("迁移后归属更新模式", s2.get("port-a").last_mode is DeviceMode.FASTBOOT)
diag = sess.diagnostic_summary()
check("诊断包字段无序列号", diag["vid_pid"] == "18d1:4ee0"
      and "serial" not in diag)

# 非预期模式重枚举不自动重绑
sess.expect_migration(NOW, expected_modes=(DeviceMode.ADB,))
r = sess.attach("05c6", "9008", NOW + 1000)
check("非预期模式不重绑", not r.ok
      and sess.state is SessionState.REENUMERATING)
r = sess.attach("18d1", "4ee1", NOW + 2000)
check("预期模式回来重绑", r.ok and r.auto_rebind)

# 迁移超时
sess.expect_migration(NOW)
r = sess.attach("18d1", "4ee0", NOW + REENUMERATION_WINDOW_MS + 1)
check("迁移超时断开", not r.ok and sess.state is SessionState.DETACHED
      and s2.owner_of("port-a") == "vm1")

# 记住归属+默认处理应用：重新接入自动授权
r = sess.attach("18d1", "4ee1", NOW, is_default_handler=True)
check("记住归属自动授权", r.ok and sess.state is SessionState.AUTHORIZED)
sess.bind()
r = sess.detach(NOW)
check("非预期拔出明示", r.ok and sess.state is SessionState.DETACHED
      and "归属记忆保留" in r.reason)
check("无设备拔出拒绝", not sess.detach(NOW).ok)

# 拒绝授权与未知设备
sess2 = DeviceSession("port-b", t2, s2, "vm1")
sess2.attach("18d1", "4ee1", NOW)
r = sess2.authorize(False, NOW)
check("拒绝授权断开", r.ok and sess2.state is SessionState.DETACHED)
sess2.attach("1234", "5678", NOW)
check("未知设备接入不授权", sess2.state is SessionState.ATTACHED
      and not sess2.authorize(True, NOW).ok
      and not sess2.bind().ok)
sess2.detach(NOW)

# 清除归属后不再自动授权
s2.clear("port-a")
r = sess.attach("18d1", "4ee1", NOW, is_default_handler=True)
check("清归属后重新问", r.ok and sess.state is SessionState.ATTACHED)

failed = [n for n, ok in checks if not ok]
print(f"{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
