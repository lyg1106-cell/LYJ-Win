#!/usr/bin/env python3
"""栖境Win 输入映射核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型。理由：本仓 app-shell 现有模块（feedback/router/icons）
均为纯标准库 Python，先用 Python 把状态机/手势/键盘映射逻辑跑通自测，
不依赖 Android 构建环境；逻辑无平台调用、时间戳由调用方注入，
移植 Kotlin 时按类/枚举 1:1 翻译即可（见 README 移植对照表）。

对应 UI 口径（2026-12-28 定）：
- UI 只留首页+设置；输入控制悬浮钮只进 Windows 桌面后显示，首页/设置不显示。
- 菜单：触摸/鼠标切换、呼出键盘、外接 USB/蓝牙/WiFi 键鼠状态。
- 适配外接键鼠，也支持直接触摸。

本模块只产出抽象事件（dict），不直接注入虚拟机；真机层把事件翻译成
QEMU/VNC/SPICE/virtio-input 等通道的输入，未真机验证。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


# ---------------------------------------------------------------- 模式状态机
class InputMode(Enum):
    TOUCH = "touch"   # 直接触摸：点哪是哪
    MOUSE = "mouse"   # 鼠标：相对移动光标（外接键鼠或手指当触控板）


class InputModeController:
    """触摸/鼠标模式状态机。

    规则：
    - 外接键鼠接入 -> 自动切 MOUSE（记住接入前模式）；
      最后一个外接设备断开 -> 回到接入前模式。
    - 手动切换优先：手动切过后置 manual_override，自动规则不再改模式，
      直到 clear_manual_override()（设置里恢复自动）才重新受自动规则管。
    - 多个外接设备：只在 0->1 时自动切、1->0 时回退。
    """

    def __init__(self, default: InputMode = InputMode.TOUCH):
        self.mode = default
        self.manual_override = False
        self._pre_external_mode: InputMode | None = None
        self._external_count = 0

    @property
    def external_count(self) -> int:
        return self._external_count

    def manual_switch(self, mode: InputMode) -> InputMode:
        self.mode = mode
        self.manual_override = True
        return self.mode

    def clear_manual_override(self) -> InputMode:
        """恢复自动：若当前有外接设备则切 MOUSE，否则保持现状。"""
        self.manual_override = False
        if self._external_count > 0 and self.mode is not InputMode.MOUSE:
            self._pre_external_mode = self.mode
            self.mode = InputMode.MOUSE
        return self.mode

    def external_connected(self) -> InputMode:
        self._external_count += 1
        if self._external_count == 1 and not self.manual_override:
            self._pre_external_mode = self.mode
            self.mode = InputMode.MOUSE
        return self.mode

    def external_disconnected(self) -> InputMode:
        if self._external_count > 0:
            self._external_count -= 1
        if (self._external_count == 0 and not self.manual_override
                and self._pre_external_mode is not None):
            self.mode = self._pre_external_mode
            self._pre_external_mode = None
        return self.mode


# ---------------------------------------------------------------- 悬浮钮规则
class Surface(Enum):
    HOME = "home"
    SETTINGS = "settings"
    WINDOWS_DESKTOP = "windows_desktop"


def floating_button_visible(surface: Surface) -> bool:
    """功能圆圈只进 Windows 系统后再显示，首页/设置用不着。"""
    return surface is Surface.WINDOWS_DESKTOP


def input_menu_items(controller: InputModeController, keyboard_visible: bool,
                     external_summary: list[dict],
                     busy_download_or_flash: bool = False) -> list[dict]:
    """与原型 prototype.html 桌面输入菜单一一对应的菜单模型。"""
    items = [
        {"id": "mode", "type": "segmented",
         "options": [InputMode.TOUCH.value, InputMode.MOUSE.value],
         "selected": controller.mode.value},
        {"id": "keyboard", "type": "action",
         "label": "收起键盘" if keyboard_visible else "呼出键盘"},
        {"id": "external", "type": "status", "devices": external_summary},
    ]
    # 下载/刷机中隐藏「回首页」防误触中断，输入项保留（UI-DESIGN 7.1）
    if not busy_download_or_flash:
        items.append({"id": "back_home", "type": "action", "label": "回首页"})
    items.append({"id": "settings", "type": "action", "label": "设置"})
    return items


# ---------------------------------------------------------------- 手势映射
# 阈值（设计规格，未真机调参）：单位 px / ms，调用方传单调时间戳。
TAP_MAX_MS = 250
TAP_MAX_MOVE_PX = 12
LONG_PRESS_MS = 500
DOUBLE_TAP_MS = 300
DOUBLE_TAP_MAX_DIST_PX = 40
SCROLL_PX_PER_NOTCH = 40      # 双指移动多少 px 折一格滚轮
PINCH_PX_PER_STEP = 30        # 捏合距离变化多少 px 折一格缩放


@dataclass
class _Pointer:
    x: float
    y: float
    down_x: float
    down_y: float
    down_t: int
    dragging: bool = False
    long_pressed: bool = False


class GestureMapper:
    """手指事件 -> 抽象鼠标/键盘事件。两种模式共用入口，按 mode 分流。

    输入：pointer_down/move/up(pointer_id, x, y, t_ms)，tick(t_ms) 查长按。
    输出事件 dict，type 取值：
      mouse_move_abs{x,y} / mouse_move_rel{dx,dy} /
      button{button:left|right, action:down|up|click|double_click, x?,y?} /
      wheel{dy_notches} / zoom{steps}（真机层译为 Ctrl+滚轮）/
      toggle_keyboard{}
    """

    def __init__(self, controller: InputModeController):
        self.controller = controller
        self._pointers: dict[int, _Pointer] = {}
        self._last_tap: tuple[int, float, float] | None = None  # t,x,y
        self._two_finger: dict | None = None  # {cx,cy,dist,moved}
        self._peak = 0  # 本次手势峰值指针数（三指判定）

    # -- 内部工具
    @staticmethod
    def _centroid(ps: list[_Pointer]) -> tuple[float, float]:
        return (sum(p.x for p in ps) / len(ps), sum(p.y for p in ps) / len(ps))

    @staticmethod
    def _dist(a: _Pointer, b: _Pointer) -> float:
        return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5

    def _begin_two_finger(self):
        ps = list(self._pointers.values())[:2]
        cx, cy = self._centroid(ps)
        self._two_finger = {"cx": cx, "cy": cy, "dist": self._dist(ps[0], ps[1]),
                            "scroll_acc": 0.0, "pinch_acc": 0.0, "moved": False}

    # -- 入口
    def pointer_down(self, pid: int, x: float, y: float, t_ms: int) -> list[dict]:
        self._pointers[pid] = _Pointer(x, y, x, y, t_ms)
        self._peak = max(self._peak, len(self._pointers))
        if len(self._pointers) == 2:
            self._begin_two_finger()
        return []

    def tick(self, t_ms: int) -> list[dict]:
        """长按检测（触摸模式单指静止 >=500ms = 右键）。"""
        out = []
        if (self.controller.mode is InputMode.TOUCH
                and len(self._pointers) == 1):
            p = next(iter(self._pointers.values()))
            if (not p.dragging and not p.long_pressed
                    and t_ms - p.down_t >= LONG_PRESS_MS):
                p.long_pressed = True
                out.append({"type": "button", "button": "right",
                            "action": "click", "x": p.x, "y": p.y})
        return out

    def pointer_move(self, pid: int, x: float, y: float, t_ms: int) -> list[dict]:
        p = self._pointers.get(pid)
        if p is None:
            return []
        dx, dy = x - p.x, y - p.y
        p.x, p.y = x, y
        mode = self.controller.mode
        out: list[dict] = []

        if len(self._pointers) >= 2 and self._two_finger is not None:
            ps = list(self._pointers.values())[:2]
            cx, cy = self._centroid(ps)
            tf = self._two_finger
            tf["scroll_acc"] += cy - tf["cy"]      # 双指上下 = 滚动
            tf["pinch_acc"] += self._dist(ps[0], ps[1]) - tf["dist"]
            if abs(cy - tf["cy"]) > 2 or abs(tf["pinch_acc"]) > 2:
                tf["moved"] = True
            tf["cx"], tf["cy"] = cx, cy
            tf["dist"] = self._dist(ps[0], ps[1])
            while abs(tf["scroll_acc"]) >= SCROLL_PX_PER_NOTCH:
                step = 1 if tf["scroll_acc"] > 0 else -1
                out.append({"type": "wheel", "dy_notches": -step})
                tf["scroll_acc"] -= step * SCROLL_PX_PER_NOTCH
            while abs(tf["pinch_acc"]) >= PINCH_PX_PER_STEP:
                step = 1 if tf["pinch_acc"] > 0 else -1
                out.append({"type": "zoom", "steps": step})
                tf["pinch_acc"] -= step * PINCH_PX_PER_STEP
            return out

        moved = ((x - p.down_x) ** 2 + (y - p.down_y) ** 2) ** 0.5
        if mode is InputMode.TOUCH:
            if not p.dragging and moved > TAP_MAX_MOVE_PX and not p.long_pressed:
                p.dragging = True
                out.append({"type": "button", "button": "left",
                            "action": "down", "x": p.down_x, "y": p.down_y})
            if p.dragging:
                out.append({"type": "mouse_move_abs", "x": x, "y": y})
        else:  # MOUSE：手指当触控板，相对移动光标，不按下
            if moved > TAP_MAX_MOVE_PX:
                p.dragging = True
            if p.dragging and (dx or dy):
                out.append({"type": "mouse_move_rel", "dx": dx, "dy": dy})
        return out

    def pointer_up(self, pid: int, x: float, y: float, t_ms: int) -> list[dict]:
        p = self._pointers.pop(pid, None)
        if p is None:
            return []
        out: list[dict] = []
        mode = self.controller.mode
        duration = t_ms - p.down_t
        moved = ((x - p.down_x) ** 2 + (y - p.down_y) ** 2) ** 0.5
        was_two = self._two_finger is not None

        if len(self._pointers) == 0:
            # 三指点按呼键盘：靠 down 时记录的峰值指针数判定，见 _peak
            if self._peak >= 3 and duration <= TAP_MAX_MS * 2:
                out.append({"type": "toggle_keyboard"})
                self._peak = 0
                self._two_finger = None
                return out
            self._peak = 0

        if was_two:
            # 双指点按：鼠标模式 = 右键；触摸模式不触发（滚动/捏合已处理）
            if (not self._two_finger["moved"] and duration <= TAP_MAX_MS
                    and mode is InputMode.MOUSE and len(self._pointers) == 0):
                out.append({"type": "button", "button": "right",
                            "action": "click"})
            if len(self._pointers) == 0:
                self._two_finger = None
            return out

        if p.dragging and mode is InputMode.TOUCH:
            out.append({"type": "button", "button": "left", "action": "up",
                        "x": x, "y": y})
            return out
        if p.long_pressed:
            return out  # 右键已在 tick 发出
        if duration <= TAP_MAX_MS and moved <= TAP_MAX_MOVE_PX:
            # 双击判定
            if self._last_tap is not None:
                lt, lx, ly = self._last_tap
                if (t_ms - lt <= DOUBLE_TAP_MS
                        and ((x - lx) ** 2 + (y - ly) ** 2) ** 0.5
                        <= DOUBLE_TAP_MAX_DIST_PX):
                    self._last_tap = None
                    ev = {"type": "button", "button": "left",
                          "action": "double_click"}
                    if mode is InputMode.TOUCH:
                        ev.update(x=x, y=y)
                    out.append(ev)
                    return out
            self._last_tap = (t_ms, x, y)
            ev = {"type": "button", "button": "left", "action": "click"}
            if mode is InputMode.TOUCH:
                ev.update(x=x, y=y)
            out.append(ev)
        return out



# ---------------------------------------------------------------- 键盘映射
class KeyboardBackend(Enum):
    ANDROID_IME = "android_ime"          # 安卓输入法：组字在安卓侧，commit 后整串送入
    WINDOWS_TOUCH = "windows_touch"      # Windows 触摸键盘：只送按键事件，组字在 Windows 侧


# 特殊键表：名字 -> (USB HID usage, Windows VK)。真机层按通道取用。
SPECIAL_KEYS: dict[str, tuple[int, int]] = {
    "ESC": (0x29, 0x1B), "TAB": (0x2B, 0x09), "ENTER": (0x28, 0x0D),
    "BACKSPACE": (0x2A, 0x08), "DELETE": (0x4C, 0x2E),
    "HOME": (0x4A, 0x24), "END": (0x4D, 0x23),
    "PAGE_UP": (0x4B, 0x21), "PAGE_DOWN": (0x4E, 0x22),
    "LEFT": (0x50, 0x25), "RIGHT": (0x4F, 0x27),
    "UP": (0x52, 0x26), "DOWN": (0x51, 0x28),
    "F1": (0x3A, 0x70), "F4": (0x3D, 0x73), "F5": (0x3E, 0x74),
    "F12": (0x45, 0x7B),
    "CTRL": (0xE0, 0x11), "SHIFT": (0xE1, 0x10), "ALT": (0xE2, 0x12),
    "WIN": (0xE3, 0x5B),
}

# 常用组合键（菜单/快捷栏用）：名字 -> 按键序列（按下序，抬起逆序）
KEY_COMBOS: dict[str, list[str]] = {
    "WIN": ["WIN"],
    "WIN_R": ["WIN", "R"], "WIN_D": ["WIN", "D"], "WIN_E": ["WIN", "E"],
    "WIN_L": ["WIN", "L"],
    "ALT_TAB": ["ALT", "TAB"], "ALT_F4": ["ALT", "F4"],
    "CTRL_ALT_DEL": ["CTRL", "ALT", "DELETE"],
    "CTRL_SHIFT_ESC": ["CTRL", "SHIFT", "ESC"],
    "CTRL_C": ["CTRL", "C"], "CTRL_V": ["CTRL", "V"],
    "CTRL_Z": ["CTRL", "Z"], "CTRL_S": ["CTRL", "S"],
}


def _letter_hid_vk(ch: str) -> tuple[int, int]:
    """A-Z 单字母的 HID usage / VK。"""
    return (0x04 + ord(ch) - ord("A"), ord(ch))


def key_event(name: str, action: str) -> dict:
    """单键事件。name 为 SPECIAL_KEYS 键名或单字母 A-Z。"""
    if action not in ("down", "up"):
        raise ValueError(f"action 须为 down/up: {action}")
    name = name.upper()
    if name in SPECIAL_KEYS:
        hid, vk = SPECIAL_KEYS[name]
    elif len(name) == 1 and "A" <= name <= "Z":
        hid, vk = _letter_hid_vk(name)
    else:
        raise ValueError(f"未知按键: {name}")
    return {"type": "key", "name": name, "action": action,
            "hid_usage": hid, "vk": vk}


def combo_events(combo: str) -> list[dict]:
    """组合键展开：依次按下、逆序抬起。CTRL_ALT_DEL 为安全注意序列，
    客人系统是否响应取决于注入通道，未真机验证。"""
    if combo not in KEY_COMBOS:
        raise ValueError(f"未知组合键: {combo}")
    keys = KEY_COMBOS[combo]
    return ([key_event(k, "down") for k in keys]
            + [key_event(k, "up") for k in reversed(keys)])


class KeyboardRouter:
    """键盘后端二选一的事件接口。

    - ANDROID_IME：commit_text 整串送入；组字中（composing）不转发，
      避免拼音未上屏内容进 Windows。
    - WINDOWS_TOUCH：不接受 commit_text（触摸键盘在 Windows 内组字），
      只转发 key/combo 事件；呼出方式为通知客人系统显示触摸键盘。
    """

    def __init__(self, backend: KeyboardBackend = KeyboardBackend.ANDROID_IME):
        self.backend = backend
        self.visible = False

    def set_backend(self, backend: KeyboardBackend) -> None:
        self.backend = backend

    def toggle(self) -> dict:
        self.visible = not self.visible
        return {"type": "keyboard_visibility", "visible": self.visible,
                "backend": self.backend.value}

    def commit_text(self, text: str) -> list[dict]:
        if self.backend is not KeyboardBackend.ANDROID_IME:
            raise ValueError("Windows 触摸键盘后端不接受 commit_text")
        if not text:
            return []
        return [{"type": "text", "text": text}]

    def composing(self, text: str) -> list[dict]:
        return []  # 组字中不转发，两种后端一致


# ---------------------------------------------------------------- 外接设备模型
class Transport(Enum):
    USB_HID = "usb_hid"            # USB OTG 有线键鼠
    BLUETOOTH_HID = "bluetooth_hid"
    WIFI = "wifi"                  # WiFi 键鼠（局域网协议，规格占位）


class DeviceKind(Enum):
    KEYBOARD = "keyboard"
    MOUSE = "mouse"
    COMBO = "combo"                # 键鼠一体接收器等


@dataclass
class ExternalDevice:
    device_id: str
    name: str
    transport: Transport
    kind: DeviceKind
    connected: bool = False
    battery_percent: int | None = None   # None=未知/有线无电量
    vid: int | None = None
    pid: int | None = None
    last_seen_ms: int | None = None

    def __post_init__(self):
        if self.battery_percent is not None and not 0 <= self.battery_percent <= 100:
            raise ValueError("battery_percent 须在 0-100 或 None")


class ExternalDeviceRegistry:
    """外接键鼠注册表：连接状态变化驱动模式状态机，summary 喂输入菜单。"""

    def __init__(self, controller: InputModeController):
        self.controller = controller
        self._devices: dict[str, ExternalDevice] = {}

    def connect(self, device: ExternalDevice, t_ms: int) -> InputMode:
        was = self._devices.get(device.device_id)
        device.connected = True
        device.last_seen_ms = t_ms
        self._devices[device.device_id] = device
        if was is None or not was.connected:
            return self.controller.external_connected()
        return self.controller.mode

    def disconnect(self, device_id: str, t_ms: int) -> InputMode:
        dev = self._devices.get(device_id)
        if dev is None or not dev.connected:
            return self.controller.mode
        dev.connected = False
        dev.last_seen_ms = t_ms
        return self.controller.external_disconnected()

    def update_battery(self, device_id: str, percent: int) -> None:
        dev = self._devices[device_id]
        if not 0 <= percent <= 100:
            raise ValueError("battery_percent 须在 0-100")
        dev.battery_percent = percent

    def summary(self) -> list[dict]:
        """按 USB/蓝牙/WiFi 三行汇总，与原型菜单外接状态对应。"""
        labels = {Transport.USB_HID: "USB OTG",
                  Transport.BLUETOOTH_HID: "蓝牙",
                  Transport.WIFI: "WiFi"}
        out = []
        for transport in Transport:
            devs = [d for d in self._devices.values()
                    if d.transport is transport and d.connected]
            out.append({
                "transport": transport.value, "label": labels[transport],
                "connected": bool(devs),
                "devices": [{"name": d.name, "kind": d.kind.value,
                             "battery_percent": d.battery_percent}
                            for d in devs],
                "hint": None if devs else "未连接",
            })
        return out
