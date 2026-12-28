#!/usr/bin/env python3
"""display_mapper 自测：python3 test_display_mapper.py，全部通过退出码 0。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from display_mapper import (EngineKind, ExternalDisplay, FitMode,
                            Insets, OrientationController, ResolutionTier,
                            Rotation, Size, Surface, all_tiers,
                            compute_viewport, guest_resolution,
                            guest_to_host, host_delta_to_guest,
                            host_to_guest, insets_for_corner,
                            recommend_tier, safe_rect,
                            transform_input_event)

checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def close(a, b, eps=1e-6):
    return abs(a - b) <= eps


# ---- 分辨率档位（宿主一加级 3168x1440 竖屏物理尺寸）
host = Size(1440, 3168)  # 竖屏报告尺寸，内部横屏归一化
tiers = all_tiers(host)
check("流畅档长边1280", tiers[ResolutionTier.SMOOTH].size.width == 1280)
check("均衡档长边1920", tiers[ResolutionTier.BALANCED].size.width == 1920)
check("清晰档不超原生3168但封顶2560",
      tiers[ResolutionTier.SHARP].size.width == 2560)
check("客户机恒横屏", all(t.size.width >= t.size.height
                          for t in tiers.values()))
check("边长皆偶数", all(t.size.width % 2 == 0 and t.size.height % 2 == 0
                        for t in tiers.values()))
check("保宿主宽高比(误差<1%)",
      abs(tiers[ResolutionTier.BALANCED].size.aspect
          - 3168 / 1440) / (3168 / 1440) < 0.01)
check("均衡档Windows缩放125%",
      tiers[ResolutionTier.BALANCED].windows_scale_percent == 125)
check("流畅档Windows缩放100%",
      tiers[ResolutionTier.SMOOTH].windows_scale_percent == 100)
check("清晰档Windows缩放150%",
      tiers[ResolutionTier.SHARP].windows_scale_percent == 150)
check("正常屏不托底",
      not any(t.clamped_to_min for t in tiers.values()))

small = guest_resolution(Size(720, 1280), ResolutionTier.SMOOTH)
check("小屏清晰=原生不放大",
      guest_resolution(Size(720, 1280),
                       ResolutionTier.SHARP).size == Size(1280, 720))
tiny = guest_resolution(Size(480, 800), ResolutionTier.SMOOTH)
check("极小屏托底到最小可用", tiny.clamped_to_min
      and tiny.size.width >= 1024 and tiny.size.height >= 540)

check("模拟引擎高分屏推荐均衡",
      recommend_tier(host, 510) is ResolutionTier.BALANCED)
check("模拟引擎小屏推荐清晰(=原生)",
      recommend_tier(Size(720, 1280), 320) is ResolutionTier.SHARP)
check("原生引擎推荐清晰",
      recommend_tier(host, 510, EngineKind.NATIVE_ARM64_VM) is ResolutionTier.SHARP)
check("三引擎口径同名同值", [(e.name, e.value) for e in EngineKind] == [
    ("NATIVE_ARM64_VM", "native_arm64_vm"), ("QEMU_X86", "qemu_x86"),
    ("WINE_AUX", "wine_aux")])
check("Wine受限档推荐均衡",
      recommend_tier(host, 510, EngineKind.WINE_AUX) is ResolutionTier.BALANCED)
check("原生引擎4K级推荐均衡",
      recommend_tier(Size(2160, 4320), 560,
                     EngineKind.NATIVE_ARM64_VM) is ResolutionTier.BALANCED)

# ---- 安全区 / 等比缩放黑边
check("安全区扣除挖孔", safe_rect(Size(2400, 1080),
                                   Insets(left=100)) == __import__(
                                       "display_mapper").Rect(
                                           100.0, 0.0, 2300.0, 1080.0))
check("圆角避让取大者",
      insets_for_corner(Insets(left=100), 80).left == 100
      and insets_for_corner(Insets(), 80).top == 40)

vp = compute_viewport(Size(1920, 1080), Size(1920, 1080))
check("同宽高比无黑边", all(close(v, 0) for v in vp.bars.values()))
check("同尺寸缩放1.0", close(vp.scale, 1.0))

vp = compute_viewport(Size(2400, 1080), Size(1280, 720))
check("16:9入20:9左右黑边", vp.bars["left"] > 0 and vp.bars["right"] > 0
      and close(vp.bars["top"], 0) and close(vp.bars["bottom"], 0))
check("黑边左右对称居中", close(vp.bars["left"], vp.bars["right"]))
check("letterbox可见全图", vp.visible_guest.width == 1280
      and vp.visible_guest.height == 720)

vp_safe = compute_viewport(Size(2400, 1080), Size(1920, 1080),
                           insets=Insets(left=120))
check("挖孔侧画面右移避让", vp_safe.displayed.x >= 120)

vp_crop = compute_viewport(Size(2400, 1080), Size(1280, 720),
                           fit=FitMode.CROP)
check("裁切无黑边且铺满宽", all(v == 0 for v in vp_crop.bars.values())
      and close(vp_crop.displayed.width, 2400))
check("裁切上下溢出", vp_crop.displayed.y < 0
      and vp_crop.displayed.bottom > 1080)
check("裁切可见区为客户机中段", vp_crop.visible_guest.y > 0
      and vp_crop.visible_guest.height < 720
      and close(vp_crop.visible_guest.width, 1280))

# ---- 坐标变换
vp = compute_viewport(Size(2400, 1080), Size(1280, 720))  # 左右黑边240
check("画面中心映射客户机中心",
      host_to_guest(1200, 540, vp) == (640.0, 360.0))
check("黑边点击返回None", host_to_guest(10, 540, vp) is None)
clamped = host_to_guest(10, 540, vp, clamp=True)
check("clamp夹到左边缘", clamped is not None and close(clamped[0], 0))
hx, hy = guest_to_host(640, 360, vp)
check("客户机->宿主逆变换", close(hx, 1200) and close(hy, 540))
gx, gy = host_to_guest(*guest_to_host(123, 456, vp), vp)
check("往返变换一致", close(gx, 123) and close(gy, 456))

for rot in Rotation:
    vpr = compute_viewport(Size(1080, 2400), Size(1920, 1080),
                           rotation=rot)
    cx, cy = guest_to_host(960, 540, vpr)
    back = host_to_guest(cx, cy, vpr)
    check(f"旋转{rot.value}中心往返", back is not None
          and close(back[0], 960) and close(back[1], 540))
    ox, oy = guest_to_host(0, 0, vpr)
    back0 = host_to_guest(ox + 0.01, oy + 0.01, vpr, clamp=True)
    check(f"旋转{rot.value}原点往返", close(back0[0], 0, 1)
          and close(back0[1], 0, 1))

vp90 = compute_viewport(Size(1080, 2400), Size(1920, 1080),
                        rotation=Rotation.R90)
check("90度时显示宽高互换", vp90.displayed.height > vp90.displayed.width)
check("相对位移除缩放", host_delta_to_guest(15, 30, vp) == (10.0, 20.0))
check("相对位移90度逆旋转",
      host_delta_to_guest(10, 0, vp90)[1] < 0)
check("相对位移180度取反",
      host_delta_to_guest(10, 20, compute_viewport(
          Size(2400, 1080), Size(1280, 720),
          rotation=Rotation.R180)) == (-10.0 / 1.5, -20.0 / 1.5))

# ---- 与 input 事件对接
ev = transform_input_event(
    {"type": "button", "button": "left", "action": "click",
     "x": 1200, "y": 540}, vp)
check("button事件坐标换算", ev["x"] == 640.0 and ev["y"] == 360.0)
check("黑边button事件丢弃", transform_input_event(
    {"type": "button", "button": "left", "action": "click",
     "x": 5, "y": 540}, vp) is None)
ev_rel = transform_input_event(
    {"type": "mouse_move_rel", "dx": 15, "dy": -30}, vp)
check("mouse_move_rel换算", ev_rel["dx"] == 10.0 and ev_rel["dy"] == -20.0)
ev_wheel = {"type": "wheel", "dy_notches": 2}
check("wheel透传不改", transform_input_event(ev_wheel, vp) == ev_wheel
      and transform_input_event(ev_wheel, vp) is not ev_wheel)

# ---- 横竖屏状态机
oc = OrientationController()
d = oc.switch_shell_page(Surface.SETTINGS)
check("设置页竖屏无悬浮钮", d["requested_orientation"] == "portrait"
      and not d["floating_button_visible"] and not d["fullscreen"])
d = oc.enter_windows()
check("进Windows横屏全屏+悬浮钮", d["requested_orientation"]
      == "sensor_landscape" and d["fullscreen"]
      and d["hide_system_bars"] and d["floating_button_visible"])
check("重复进Windows幂等", oc.enter_windows()["surface"]
      == "windows_desktop")
try:
    oc.switch_shell_page(Surface.HOME)
    check("Windows中切外壳页报错", False)
except ValueError:
    check("Windows中切外壳页报错", True)
oc.on_rotation_changed(Rotation.R180)
check("横屏翻转记180", oc.rotation is Rotation.R180)
oc.on_rotation_changed(Rotation.R90)
check("竖屏角度被横屏锁定忽略", oc.rotation is Rotation.R180)
d = oc.exit_windows()
check("退出恢复进Windows前的设置页竖屏",
      d["surface"] == "settings"
      and d["requested_orientation"] == "portrait"
      and not d["floating_button_visible"])
oc.enter_windows()
d = oc.exit_windows(to=Surface.HOME)
check("退出可指定回首页", d["surface"] == "home")

# ---- 外接显示
ext = ExternalDisplay("dp-1", "USB-C 显示器", Size(2560, 1440),
                      refresh_hz=60)
d = oc.on_external_connected(ext)
check("外壳页接外接屏只登记不切输出", d["output_target"] == "internal"
      and ext.connected)
d = oc.enter_windows()
check("进Windows后输出切外接", d["output_target"] == "external")
d = oc.on_external_disconnected()
check("外接断开回落手机屏且不退出Windows",
      d["output_target"] == "internal" and oc.in_windows)

# ---- 参数校验
for name, fn in [
        ("零尺寸报错", lambda: Size(0, 100)),
        ("负insets报错", lambda: Insets(left=-1)),
        ("安全区扣光报错", lambda: safe_rect(Size(100, 100),
                                              Insets(left=60, right=60))),
        ("dpi为零报错", lambda: recommend_tier(host, 0)),
        ("外接刷新率为零报错", lambda: ExternalDisplay(
            "x", "x", Size(1920, 1080), refresh_hz=0))]:
    try:
        fn()
        check(name, False)
    except ValueError:
        check(name, True)

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
