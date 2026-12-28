#!/usr/bin/env python3
"""栖境Win 显示/横竖屏核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块
（feedback/router/icons/input）一致，先把分辨率档位、等比缩放、
坐标变换、横竖屏状态机跑通自测；逻辑无平台调用，
移植 Kotlin 时按类/枚举 1:1 翻译（见 README 移植对照表）。

对应口径（2026-12-28 定）：
- UI 只留首页+设置（竖屏）；进 Windows 自动横屏全屏、等比缩放、
  三档分辨率（流畅/均衡/清晰）、安全区避让（4851Muse 显示规范）。
- 输入控制悬浮钮只进 Windows 桌面后显示，首页/设置不显示。
- 坐标对接：input/GestureMapper 产出的事件坐标是宿主窗口坐标，
  本模块 transform_input_event 把它换算成 Windows 客户机坐标。

坐标系约定：
- 宿主坐标：当前方向下窗口物理像素，原点左上，x 右、y 下。
- 客户机坐标：Windows 帧缓冲像素（恒横屏，宽>=高），原点左上。
- rotation：客户机画面在宿主窗口内顺时针旋转的角度（0/90/180/270）。
  正常横屏全屏为 0；宿主被迫竖屏或外接屏方向不同时才用 90/270，
  180 为横屏翻转（充电口朝向互换）。
- 安全区：挖孔/圆角/手势条 insets 从宿主窗口四边扣除后才是
  画面可放区域；黑边在安全区内居中产生，不侵入挖孔。

本模块只算几何与状态，不调 Android API、不设真实分辨率，
未真机验证；档位数值与推荐规则为设计规格，待真机调参。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


# ---------------------------------------------------------------- 基础几何
@dataclass(frozen=True)
class Size:
    width: int
    height: int

    def __post_init__(self):
        if self.width <= 0 or self.height <= 0:
            raise ValueError(f"尺寸须为正: {self.width}x{self.height}")

    @property
    def aspect(self) -> float:
        return self.width / self.height

    @property
    def long_side(self) -> int:
        return max(self.width, self.height)

    @property
    def short_side(self) -> int:
        return min(self.width, self.height)

    @property
    def landscape(self) -> "Size":
        """横屏归一化：长边为宽（客户机恒横屏）。"""
        return Size(self.long_side, self.short_side)


@dataclass(frozen=True)
class Insets:
    """安全区四边扣除量（px）：挖孔/圆角/状态栏/手势条。"""
    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0

    def __post_init__(self):
        if min(self.left, self.top, self.right, self.bottom) < 0:
            raise ValueError("insets 不能为负")


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px < self.right and self.y <= py < self.bottom


def safe_rect(host: Size, insets: Insets) -> Rect:
    """宿主窗口扣除安全区后的可放画面区域。"""
    w = host.width - insets.left - insets.right
    h = host.height - insets.top - insets.bottom
    if w <= 0 or h <= 0:
        raise ValueError("安全区扣除后无可用区域")
    return Rect(float(insets.left), float(insets.top), float(w), float(h))


def insets_for_corner(insets: Insets, corner_radius_px: int) -> Insets:
    """圆角避让：四边至少留圆角半径的 1/2，避免画面内容被圆角切掉
    （设计规格系数，未真机调参；挖孔侧 insets 本身更大时取大者）。"""
    pad = max(0, corner_radius_px // 2)
    return Insets(max(insets.left, pad), max(insets.top, pad),
                  max(insets.right, pad), max(insets.bottom, pad))


# ---------------------------------------------------------------- 分辨率档位
class ResolutionTier(Enum):
    SMOOTH = "smooth"      # 流畅：低分辨率换帧率（模拟引擎/低端机）
    BALANCED = "balanced"  # 均衡：默认推荐
    SHARP = "sharp"        # 清晰：接近宿主原生


class EngineKind(Enum):
    # 三引擎统一口径：与 safety/launch/compatdb/router/basedrv 同名同值
    NATIVE_ARM64_VM = "native_arm64_vm"  # Root+硬件虚拟化 Win ARM64，近原生
    QEMU_X86 = "qemu_x86"                # 免 Root QEMU 真 Windows，TCG 性能吃紧（x64 实验标）
    WINE_AUX = "wine_aux"                # Wine 辅助，无桌面/内核，按受限档推荐分辨率


# 档位长边目标（px，设计规格）：实际取 min(目标, 宿主长边)，不超原生放大。
_TIER_LONG_SIDE = {
    ResolutionTier.SMOOTH: 1280,
    ResolutionTier.BALANCED: 1920,
    ResolutionTier.SHARP: 2560,
}
GUEST_MIN_WIDTH = 1024    # Windows 桌面可用下限（设计规格）
GUEST_MIN_HEIGHT = 540    # 超宽屏(21:9)流畅档高约582，不设600免托底顶破档位


def _even(n: float) -> int:
    """取偶数（帧缓冲/编码器普遍要求偶数边长），至少 2。"""
    v = int(round(n))
    if v % 2:
        v += 1
    return max(2, v)


@dataclass(frozen=True)
class GuestResolution:
    tier: ResolutionTier
    size: Size                 # 客户机分辨率（恒横屏）
    windows_scale_percent: int  # 建议的 Windows 显示缩放 %
    clamped_to_min: bool       # 是否被最小分辨率下限托底


def guest_resolution(host: Size, tier: ResolutionTier) -> GuestResolution:
    """按宿主屏幕长宽比算客户机分辨率：保宿主宽高比、横屏锁定、
    边长取偶数、不超过宿主原生（清晰档在小屏上等于原生）。"""
    land = host.landscape
    long_side = min(_TIER_LONG_SIDE[tier], land.long_side)
    short_side = long_side * land.short_side / land.long_side
    w, h = _even(long_side), _even(short_side)
    clamped = False
    if w < GUEST_MIN_WIDTH or h < GUEST_MIN_HEIGHT:
        # 小屏/极端宽高比托底：按最小宽等比放大（可能略超宿主，靠缩放显示）
        scale = max(GUEST_MIN_WIDTH / w, GUEST_MIN_HEIGHT / h)
        w, h = _even(w * scale), _even(h * scale)
        clamped = True
    # Windows 缩放建议：分辨率越高建议缩放越大，保菜单文字可读（规格值）
    if w >= 2200:
        pct = 150
    elif w >= 1600:
        pct = 125
    else:
        pct = 100
    return GuestResolution(tier, Size(w, h), pct, clamped)


def all_tiers(host: Size) -> dict[ResolutionTier, GuestResolution]:
    return {t: guest_resolution(host, t) for t in ResolutionTier}


def recommend_tier(host: Size, dpi: int,
                   engine: EngineKind = EngineKind.QEMU_X86) -> ResolutionTier:
    """推荐档位（设计规则，未真机调参）：
    - 模拟引擎性能吃紧：高分屏默认均衡（清晰档渲染量大、TCG 跟不上），
      宿主长边 <=1280 时原生即流畅档、直接清晰（等于原生不浪费）。
    - 原生虚拟化：默认清晰（清晰档已封顶2560）；4K级（长边>3840）
      仍均衡保帧率。
    - DPI 只作小屏高密修正：长边不大但 DPI 很高时不升档
      （物理尺寸小，均衡已够锐）。"""
    if dpi <= 0:
        raise ValueError("dpi 须为正")
    long_side = host.long_side
    if engine is EngineKind.NATIVE_ARM64_VM:
        return (ResolutionTier.BALANCED if long_side > 3840
                else ResolutionTier.SHARP)
    if long_side <= _TIER_LONG_SIDE[ResolutionTier.SMOOTH]:
        return ResolutionTier.SHARP
    return ResolutionTier.BALANCED


# ---------------------------------------------------------------- 等比缩放
class FitMode(Enum):
    LETTERBOX = "letterbox"  # 等比完整显示，空余黑边（默认，不丢内容）
    CROP = "crop"            # 等比铺满安全区，溢出裁切（丢边缘内容）
    # 不提供拉伸：非等比会变形鼠标/文字，规格上禁止。


class Rotation(Enum):
    R0 = 0
    R90 = 90
    R180 = 180
    R270 = 270

    @property
    def swaps_axes(self) -> bool:
        return self in (Rotation.R90, Rotation.R270)


@dataclass(frozen=True)
class Viewport:
    """一次布局结果：客户机画面在宿主窗口中的位置与缩放。"""
    host: Size
    guest: Size
    safe: Rect               # 安全区（宿主坐标）
    fit: FitMode
    rotation: Rotation
    scale: float             # 宿主 px / 客户机 px
    displayed: Rect          # 画面在宿主坐标中的矩形（裁切时可超出安全区）
    bars: dict               # letterbox 黑边 {left,right,top,bottom}；crop 全 0
    visible_guest: Rect      # 客户机中实际可见的矩形（letterbox=全图）

    @property
    def offset_x(self) -> float:
        return self.displayed.x

    @property
    def offset_y(self) -> float:
        return self.displayed.y


def compute_viewport(host: Size, guest: Size, insets: Insets = Insets(),
                     fit: FitMode = FitMode.LETTERBOX,
                     rotation: Rotation = Rotation.R0) -> Viewport:
    """等比缩放+居中：黑边（letterbox）或裁切（crop），安全区避让。"""
    safe = safe_rect(host, insets)
    eff_w, eff_h = ((guest.height, guest.width) if rotation.swaps_axes
                    else (guest.width, guest.height))
    sx, sy = safe.width / eff_w, safe.height / eff_h
    scale = min(sx, sy) if fit is FitMode.LETTERBOX else max(sx, sy)
    disp_w, disp_h = eff_w * scale, eff_h * scale
    x = safe.x + (safe.width - disp_w) / 2
    y = safe.y + (safe.height - disp_h) / 2
    displayed = Rect(x, y, disp_w, disp_h)
    if fit is FitMode.LETTERBOX:
        bars = {"left": x - safe.x, "right": safe.right - displayed.right,
                "top": y - safe.y, "bottom": safe.bottom - displayed.bottom}
        visible = Rect(0.0, 0.0, float(guest.width), float(guest.height))
    else:
        bars = {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}
        # 可见区：安全区反投影回客户机（归一化后按旋转还原，见坐标变换）
        u0 = (safe.x - x) / disp_w
        v0 = (safe.y - y) / disp_h
        u1 = (safe.right - x) / disp_w
        v1 = (safe.bottom - y) / disp_h
        gu0, gv0 = _unrotate_norm(u0, v0, rotation)
        gu1, gv1 = _unrotate_norm(u1, v1, rotation)
        gx0, gx1 = sorted((gu0, gu1))
        gy0, gy1 = sorted((gv0, gv1))
        visible = Rect(gx0 * guest.width, gy0 * guest.height,
                       (gx1 - gx0) * guest.width,
                       (gy1 - gy0) * guest.height)
    return Viewport(host, guest, safe, fit, rotation, scale,
                    displayed, bars, visible)


# ---------------------------------------------------------------- 坐标变换
def _unrotate_norm(u: float, v: float,
                   rotation: Rotation) -> tuple[float, float]:
    """宿主画面归一化坐标 (u,v) -> 客户机归一化坐标 (gu,gv)。
    rotation 为画面顺时针旋转角，故此处逆旋转。"""
    if rotation is Rotation.R0:
        return u, v
    if rotation is Rotation.R90:
        return v, 1.0 - u
    if rotation is Rotation.R180:
        return 1.0 - u, 1.0 - v
    return 1.0 - v, u  # R270


def _rotate_norm(gu: float, gv: float,
                 rotation: Rotation) -> tuple[float, float]:
    if rotation is Rotation.R0:
        return gu, gv
    if rotation is Rotation.R90:
        return 1.0 - gv, gu
    if rotation is Rotation.R180:
        return 1.0 - gu, 1.0 - gv
    return gv, 1.0 - gu  # R270


def host_to_guest(x: float, y: float, vp: Viewport,
                  clamp: bool = False) -> tuple[float, float] | None:
    """宿主触摸坐标 -> 客户机坐标。
    点在黑边/画面外：默认返回 None（忽略该次触摸）；
    clamp=True 时夹到客户机边缘（拖动越界不断触时用）。"""
    u = (x - vp.displayed.x) / vp.displayed.width
    v = (y - vp.displayed.y) / vp.displayed.height
    if not (0.0 <= u < 1.0 and 0.0 <= v < 1.0):
        if not clamp:
            return None
        u = min(max(u, 0.0), 1.0 - 1e-9)
        v = min(max(v, 0.0), 1.0 - 1e-9)
    gu, gv = _unrotate_norm(u, v, vp.rotation)
    return gu * vp.guest.width, gv * vp.guest.height


def guest_to_host(gx: float, gy: float, vp: Viewport) -> tuple[float, float]:
    """客户机坐标 -> 宿主坐标（光标回显/悬浮钮避让等反向用途）。"""
    u, v = _rotate_norm(gx / vp.guest.width, gy / vp.guest.height,
                        vp.rotation)
    return (vp.displayed.x + u * vp.displayed.width,
            vp.displayed.y + v * vp.displayed.height)


def host_delta_to_guest(dx: float, dy: float,
                        vp: Viewport) -> tuple[float, float]:
    """相对位移变换（鼠标模式 mouse_move_rel）：除以缩放比并逆旋转。"""
    dx, dy = dx / vp.scale, dy / vp.scale
    if vp.rotation is Rotation.R0:
        return dx, dy
    if vp.rotation is Rotation.R90:
        return dy, -dx
    if vp.rotation is Rotation.R180:
        return -dx, -dy
    return -dy, dx  # R270


def transform_input_event(event: dict, vp: Viewport,
                          clamp: bool = False) -> dict | None:
    """与 input 模块对接：GestureMapper 事件（宿主坐标）-> 客户机坐标。

    - 带 x/y 的事件（mouse_move_abs、button click/down/up）换算坐标；
      点在黑边返回 None（整事件丢弃，调用方不注入）。
    - mouse_move_rel 的 dx/dy 按缩放比+旋转换算。
    - 其余事件（wheel/zoom/toggle_keyboard/key/text 等）原样透传。
    不修改原事件，返回新 dict。"""
    ev = dict(event)
    if "x" in ev and "y" in ev:
        pt = host_to_guest(ev["x"], ev["y"], vp, clamp=clamp)
        if pt is None:
            return None
        ev["x"], ev["y"] = pt
    elif ev.get("type") == "mouse_move_rel":
        ev["dx"], ev["dy"] = host_delta_to_guest(ev["dx"], ev["dy"], vp)
    return ev


# ---------------------------------------------------------------- 横竖屏状态机
class Surface(Enum):
    # 与 input.Surface 同名同值，Kotlin 移植时合并为一个枚举。
    HOME = "home"
    SETTINGS = "settings"
    WINDOWS_DESKTOP = "windows_desktop"


class RequestedOrientation(Enum):
    PORTRAIT = "portrait"                    # 首页/设置竖屏锁定
    SENSOR_LANDSCAPE = "sensor_landscape"    # Windows 横屏，允许左右翻转


class ExternalConnection(Enum):
    USB_C_DP = "usb_c_dp"      # USB-C DP Alt Mode
    HDMI = "hdmi"
    WIRELESS_CAST = "wireless_cast"  # WiFi 投屏（规格占位）


class ExternalMode(Enum):
    MIRROR = "mirror"    # 镜像：外接屏与手机同画面
    EXTEND = "extend"    # 扩展：Windows 桌面上外接屏，手机作触控板/设置


@dataclass
class ExternalDisplay:
    """外接显示规格字段（发现/协商未接真机，仅模型）。"""
    display_id: str
    name: str
    size: Size
    refresh_hz: int = 60
    dpi: int = 160
    connection: ExternalConnection = ExternalConnection.USB_C_DP
    mode: ExternalMode = ExternalMode.EXTEND
    connected: bool = False

    def __post_init__(self):
        if self.refresh_hz <= 0 or self.dpi <= 0:
            raise ValueError("refresh_hz/dpi 须为正")


class OrientationController:
    """横竖屏状态机：首页/设置竖屏 -> 进 Windows 横屏全屏 -> 退出恢复。

    每次状态变化返回平台指令 dict（Kotlin 层照此设
    requestedOrientation / 全屏沉浸 / 系统栏），本模块不调平台 API。
    输入悬浮钮可见性与 input.floating_button_visible 同规则：
    只 Windows 桌面显示。"""

    def __init__(self):
        self.surface = Surface.HOME
        self.rotation = Rotation.R0       # 当前画面旋转（横屏翻转记 180）
        self.external: ExternalDisplay | None = None
        self._pre_windows_surface = Surface.HOME

    @property
    def in_windows(self) -> bool:
        return self.surface is Surface.WINDOWS_DESKTOP

    @property
    def floating_button_visible(self) -> bool:
        return self.in_windows

    @property
    def output_target(self) -> str:
        if self.in_windows and self.external is not None \
                and self.external.connected:
            return "external"
        return "internal"

    def _directives(self) -> dict:
        if self.in_windows:
            return {"surface": self.surface.value,
                    "requested_orientation":
                        RequestedOrientation.SENSOR_LANDSCAPE.value,
                    "fullscreen": True, "hide_system_bars": True,
                    "floating_button_visible": True,
                    "output_target": self.output_target}
        return {"surface": self.surface.value,
                "requested_orientation": RequestedOrientation.PORTRAIT.value,
                "fullscreen": False, "hide_system_bars": False,
                "floating_button_visible": False,
                "output_target": "internal"}

    def switch_shell_page(self, page: Surface) -> dict:
        """首页/设置互切：保持竖屏。Windows 中调用无效（先退出）。"""
        if page is Surface.WINDOWS_DESKTOP:
            raise ValueError("进 Windows 用 enter_windows()")
        if self.in_windows:
            raise ValueError("Windows 运行中不能切外壳页，先 exit_windows()")
        self.surface = page
        return self._directives()

    def enter_windows(self) -> dict:
        """进 Windows：记下外壳页、横屏全屏、显示输入悬浮钮。"""
        if not self.in_windows:
            self._pre_windows_surface = self.surface
            self.surface = Surface.WINDOWS_DESKTOP
            self.rotation = Rotation.R0
        return self._directives()

    def exit_windows(self, to: Surface | None = None) -> dict:
        """退出 Windows：恢复竖屏与系统栏，回到进 Windows 前的外壳页
        （或 to 指定页，如输入菜单「设置」直达设置）。"""
        if to is Surface.WINDOWS_DESKTOP:
            raise ValueError("退出目标不能是 Windows 桌面")
        self.surface = to if to is not None else self._pre_windows_surface
        self.rotation = Rotation.R0
        return self._directives()

    def on_rotation_changed(self, rotation: Rotation) -> dict:
        """传感器方向变化：Windows 中只接受横屏翻转（0/180），
        竖屏角度忽略（横屏锁定）；外壳竖屏锁定，全部忽略。"""
        if self.in_windows and rotation in (Rotation.R0, Rotation.R180):
            self.rotation = rotation
        return self._directives()

    def on_external_connected(self, display: ExternalDisplay) -> dict:
        """外接显示接入：Windows 中输出切外接（extend）或镜像；
        外壳页接入只登记，进 Windows 后生效。"""
        display.connected = True
        self.external = display
        return self._directives()

    def on_external_disconnected(self) -> dict:
        """外接断开：输出回落手机屏，状态机其余不变（不退出 Windows）。"""
        if self.external is not None:
            self.external.connected = False
        return self._directives()
