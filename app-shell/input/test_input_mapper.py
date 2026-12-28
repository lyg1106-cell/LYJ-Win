#!/usr/bin/env python3
"""input_mapper 自测：python3 test_input_mapper.py，全部通过退出码 0。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from input_mapper import (DeviceKind, ExternalDevice, ExternalDeviceRegistry,
                          GestureMapper, InputMode, InputModeController,
                          KeyboardBackend, KeyboardRouter, Surface, Transport,
                          combo_events, floating_button_visible,
                          input_menu_items, key_event)

checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def tap(g, x=100, y=100, t=0):
    g.pointer_down(1, x, y, t)
    return g.pointer_up(1, x, y, t + 100)


# ---- 模式状态机
c = InputModeController()
check("默认触摸模式", c.mode is InputMode.TOUCH)
check("外接接入自动切鼠标", c.external_connected() is InputMode.MOUSE)
check("第二个外接接入保持鼠标", c.external_connected() is InputMode.MOUSE)
check("拔一个仍有外接保持鼠标", c.external_disconnected() is InputMode.MOUSE)
check("全拔回上次模式(触摸)", c.external_disconnected() is InputMode.TOUCH)

c = InputModeController(default=InputMode.MOUSE)
c.external_connected()
check("接入前是鼠标,拔出回鼠标", c.external_disconnected() is InputMode.MOUSE)

c = InputModeController()
c.manual_switch(InputMode.TOUCH)
check("手动优先:外接接入不改模式", c.external_connected() is InputMode.TOUCH)
check("手动优先:拔出不改模式", c.external_disconnected() is InputMode.TOUCH)
c.external_connected()
check("恢复自动后有外接切鼠标", c.clear_manual_override() is InputMode.MOUSE)
check("恢复自动后拔出回触摸", c.external_disconnected() is InputMode.TOUCH)

c = InputModeController()
c.external_connected()          # 自动切鼠标
c.manual_switch(InputMode.TOUCH)  # 外接在时手动切回触摸
check("自动切后手动改,拔出不回退", c.external_disconnected() is InputMode.TOUCH)

# ---- 悬浮钮显示规则 / 菜单
check("首页不显示悬浮钮", not floating_button_visible(Surface.HOME))
check("设置不显示悬浮钮", not floating_button_visible(Surface.SETTINGS))
check("Windows桌面显示悬浮钮", floating_button_visible(Surface.WINDOWS_DESKTOP))
menu = input_menu_items(InputModeController(), False, [])
check("菜单含模式/键盘/外接/回首页/设置",
      [i["id"] for i in menu] == ["mode", "keyboard", "external",
                                  "back_home", "settings"])
menu_busy = input_menu_items(InputModeController(), True, [],
                             busy_download_or_flash=True)
check("下载刷机中隐藏回首页,键盘项变收起",
      "back_home" not in [i["id"] for i in menu_busy]
      and menu_busy[1]["label"] == "收起键盘")

# ---- 触摸模式手势
g = GestureMapper(InputModeController())
ev = tap(g)
check("触摸单指点按=左键(带坐标)",
      ev == [{"type": "button", "button": "left", "action": "click",
              "x": 100, "y": 100}])

g = GestureMapper(InputModeController())
tap(g, t=0)
ev = tap(g, t=200)
check("触摸双击", ev and ev[0]["action"] == "double_click")

g = GestureMapper(InputModeController())
g.pointer_down(1, 100, 100, 0)
check("长按未到时无事件", g.tick(400) == [])
ev = g.tick(500)
check("触摸长按=右键", ev and ev[0]["button"] == "right")
check("长按后抬起不补左键", g.pointer_up(1, 100, 100, 600) == [])

g = GestureMapper(InputModeController())
g.pointer_down(1, 100, 100, 0)
ev = g.pointer_move(1, 130, 100, 50)
check("触摸拖动先左键按下", ev[0]["action"] == "down")
ev = g.pointer_move(1, 160, 100, 80)
check("触摸拖动绝对移动", ev == [{"type": "mouse_move_abs", "x": 160, "y": 100}])
ev = g.pointer_up(1, 160, 100, 100)
check("触摸拖动抬起左键抬起", ev[0]["action"] == "up")

g = GestureMapper(InputModeController())
g.pointer_down(1, 100, 200, 0); g.pointer_down(2, 200, 200, 10)
ev = []
for i in range(1, 6):
    ev += g.pointer_move(1, 100, 200 - i * 20, 10 + i * 16)
    ev += g.pointer_move(2, 200, 200 - i * 20, 10 + i * 16)
check("触摸双指上滑=滚轮", any(e["type"] == "wheel" for e in ev))
g.pointer_up(1, 100, 100, 200); g.pointer_up(2, 200, 100, 210)

g = GestureMapper(InputModeController())
g.pointer_down(1, 100, 200, 0); g.pointer_down(2, 160, 200, 10)
ev = []
for i in range(1, 6):
    ev += g.pointer_move(2, 160 + i * 20, 200, 10 + i * 16)
check("双指张开=缩放", any(e["type"] == "zoom" and e["steps"] > 0 for e in ev))
g.pointer_up(1, 100, 200, 200); g.pointer_up(2, 260, 200, 210)

g = GestureMapper(InputModeController())
for pid in (1, 2, 3):
    g.pointer_down(pid, pid * 50, 100, 0)
ev = []
for pid in (1, 2, 3):
    ev += g.pointer_up(pid, pid * 50, 100, 100)
check("三指点按呼键盘", ev == [{"type": "toggle_keyboard"}])

# ---- 鼠标模式手势
mc = InputModeController(default=InputMode.MOUSE)
g = GestureMapper(mc)
ev = tap(g)
check("鼠标模式点按=左键(无坐标,点在光标处)",
      ev == [{"type": "button", "button": "left", "action": "click"}])

g = GestureMapper(mc)
g.pointer_down(1, 100, 100, 0)
g.pointer_move(1, 120, 100, 30)
ev = g.pointer_move(1, 150, 110, 60)
check("鼠标模式拖动=相对移动",
      ev == [{"type": "mouse_move_rel", "dx": 30, "dy": 10}])
check("鼠标模式拖动抬起无按键事件", g.pointer_up(1, 150, 110, 80) == [])

g = GestureMapper(mc)
g.pointer_down(1, 100, 100, 0); g.pointer_down(2, 200, 100, 10)
g.pointer_up(1, 100, 100, 100)
ev = g.pointer_up(2, 200, 100, 110)
check("鼠标模式双指点按=右键", ev and ev[0]["button"] == "right")

# ---- 键盘映射
check("WIN键 HID/VK", key_event("WIN", "down")["hid_usage"] == 0xE3
      and key_event("WIN", "down")["vk"] == 0x5B)
check("字母键 R", key_event("R", "down")["vk"] == ord("R"))
ev = combo_events("ALT_TAB")
check("Alt+Tab 按下序/抬起逆序",
      [e["name"] for e in ev] == ["ALT", "TAB", "TAB", "ALT"])
ev = combo_events("CTRL_ALT_DEL")
check("Ctrl+Alt+Del 六事件", len(ev) == 6 and ev[2]["name"] == "DELETE")
try:
    combo_events("NOPE"); check("未知组合键报错", False)
except ValueError:
    check("未知组合键报错", True)

kr = KeyboardRouter()
check("默认安卓输入法后端", kr.backend is KeyboardBackend.ANDROID_IME)
check("组字中不转发", kr.composing("nihao") == [])
check("commit整串送入", kr.commit_text("你好") == [{"type": "text", "text": "你好"}])
check("呼出键盘事件", kr.toggle()["visible"] is True)
kr.set_backend(KeyboardBackend.WINDOWS_TOUCH)
try:
    kr.commit_text("x"); check("Windows触摸键盘后端拒commit", False)
except ValueError:
    check("Windows触摸键盘后端拒commit", True)

# ---- 外接设备模型
c = InputModeController()
reg = ExternalDeviceRegistry(c)
mouse = ExternalDevice("m1", "蓝牙鼠标", Transport.BLUETOOTH_HID,
                       DeviceKind.MOUSE, battery_percent=80)
check("蓝牙鼠标接入切鼠标模式", reg.connect(mouse, 1000) is InputMode.MOUSE)
check("重复connect不重复计数",
      reg.connect(mouse, 1100) is InputMode.MOUSE and c.external_count == 1)
kb = ExternalDevice("k1", "USB键盘", Transport.USB_HID, DeviceKind.KEYBOARD)
reg.connect(kb, 1200)
check("拔蓝牙仍有USB键盘保持鼠标", reg.disconnect("m1", 1300) is InputMode.MOUSE)
check("全拔回触摸", reg.disconnect("k1", 1400) is InputMode.TOUCH)
check("拔不存在设备无副作用", reg.disconnect("nope", 1500) is InputMode.TOUCH)
reg.connect(mouse, 1600)
reg.update_battery("m1", 55)
s = reg.summary()
check("summary三行USB/蓝牙/WiFi", [r["label"] for r in s] == ["USB OTG", "蓝牙", "WiFi"])
check("summary蓝牙行带电量", s[1]["connected"] and s[1]["devices"][0]["battery_percent"] == 55)
check("summary WiFi行未连接提示", not s[2]["connected"] and s[2]["hint"] == "未连接")
try:
    ExternalDevice("x", "x", Transport.WIFI, DeviceKind.MOUSE, battery_percent=101)
    check("电量越界报错", False)
except ValueError:
    check("电量越界报错", True)

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
