#!/usr/bin/env python3
"""netaudio_core 自测：python3 test_netaudio_core.py，全部通过退出码 0。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from netaudio_core import (NAT_DHCP_START, NAT_DNS, NAT_GATEWAY, NAT_NET,
                           AudioOutput, AudioRouteController, ClipboardKind,
                           ClipboardPayload, ClipboardSync, Connectivity,
                           HostTransport, MicState, NetworkMode, NicModel,
                           PortForward, ShareRegistry, SharedFolder,
                           assess_connectivity, build_network_config,
                           qemu_net_args, validate_forwards)

checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def raises(fn):
    try:
        fn()
        return False
    except (ValueError, UnicodeDecodeError):
        return True


# ---- 网络：默认 NAT 零配置
cfg = build_network_config()
check("默认NAT", cfg.mode is NetworkMode.NAT)
check("默认网段/网关/DNS/DHCP为QEMU user默认",
      (cfg.net, cfg.gateway, cfg.dns, cfg.dhcp_start)
      == (NAT_NET, NAT_GATEWAY, NAT_DNS, NAT_DHCP_START)
      == ("10.0.2.0/24", "10.0.2.2", "10.0.2.3", "10.0.2.15"))
check("默认无VPN继承标记", cfg.vpn_inherited is False)
args = qemu_net_args(cfg)
check("QEMU参数含user netdev与virtio网卡",
      args[0] == "-netdev" and args[1].startswith("user,id=net0")
      and "net=10.0.2.0/24" in args[1] and "dns=10.0.2.3" in args[1]
      and args[2:] == ["-device", "virtio-net-pci,netdev=net0"])
cfg_e = build_network_config(nic=NicModel.E1000E)
check("回退网卡e1000e", "e1000e,netdev=net0" in qemu_net_args(cfg_e)[3])

# ---- 端口转发
fwd = PortForward("tcp", 2222, 22, host_addr="127.0.0.1")
check("hostfwd串格式", fwd.qemu_hostfwd() == "hostfwd=tcp:127.0.0.1:2222-:22")
cfg_f = build_network_config(forwards=[fwd,
                                       PortForward("udp", 5353, 53,
                                                   host_addr="127.0.0.1")])
check("转发进QEMU参数", "hostfwd=tcp:127.0.0.1:2222-:22" in qemu_net_args(cfg_f)[1]
      and "hostfwd=udp:127.0.0.1:5353-:53" in qemu_net_args(cfg_f)[1])
check("合法转发无问题", validate_forwards([fwd]) == [])
check("重复端口冲突被检出",
      any("冲突" in p for p in validate_forwards(
          [fwd, PortForward("tcp", 2222, 3389, host_addr="127.0.0.1")])))
check("同端口不同协议不冲突",
      validate_forwards([fwd, PortForward("udp", 2222, 22,
                                          host_addr="127.0.0.1")]) == [])
check("特权端口被检出",
      any("特权" in p for p in validate_forwards([PortForward("tcp", 80, 80)])))
check("监听全部地址只提醒",
      any(p.startswith("提醒") for p in validate_forwards(
          [PortForward("tcp", 8080, 80)])))
check("冲突转发建配置抛错",
      raises(lambda: build_network_config(forwards=[
          fwd, PortForward("tcp", 2222, 3389, host_addr="127.0.0.1")])))
check("非法端口抛错", raises(lambda: PortForward("tcp", 0, 22))
      and raises(lambda: PortForward("tcp", 70000, 22)))
check("非法协议抛错", raises(lambda: PortForward("icmp", 2222, 22)))
check("非法地址抛错",
      raises(lambda: PortForward("tcp", 2222, 22, host_addr="999.1.1.1")))

# ---- 桥接仅 Root / 断网 / VPN 继承
cfg_b = build_network_config(mode=NetworkMode.BRIDGE, rooted=False)
check("桥接没Root回退NAT", cfg_b.mode is NetworkMode.NAT)
check("回退明示文案", any("桥接需要 Root" in n for n in cfg_b.notices))
cfg_br = build_network_config(mode=NetworkMode.BRIDGE, rooted=True)
check("桥接有Root放行", cfg_br.mode is NetworkMode.BRIDGE
      and qemu_net_args(cfg_br)[1].startswith("tap,id=net0"))
cfg_off = build_network_config(mode=NetworkMode.OFF)
check("断网模式无网卡参数", qemu_net_args(cfg_off) == []
      and any("断网" in n for n in cfg_off.notices))
cfg_vpn = build_network_config(host_vpn_active=True)
check("VPN继承标记+明示", cfg_vpn.vpn_inherited is True
      and any("VPN" in n for n in cfg_vpn.notices))

# ---- 断网判定明示
r = assess_connectivity(cfg, HostTransport.WIFI)
check("WiFi在线判定", r.status is Connectivity.ONLINE
      and r.guest_can_reach_internet and "WiFi" in r.banner)
r = assess_connectivity(cfg, HostTransport.NONE)
check("宿主没网明示", r.status is Connectivity.OFFLINE
      and not r.guest_can_reach_internet and "无网络" in r.banner)
r = assess_connectivity(cfg, HostTransport.WIFI, captive_portal=True)
check("门户认证明示", r.status is Connectivity.CAPTIVE
      and "认证" in r.banner)
r = assess_connectivity(cfg_off, HostTransport.WIFI)
check("断网模式优先于宿主状态", r.status is Connectivity.GUEST_OFF)
r = assess_connectivity(cfg_vpn, HostTransport.CELLULAR)
check("在线横幅带VPN继承", "VPN" in r.banner and "移动数据" in r.banner)

# ---- 声音：播放默认通、麦克风按需
au = AudioRouteController()
check("播放默认通/扬声器/麦默认关",
      au.playback_on and au.output is AudioOutput.SPEAKER
      and au.mic is MicState.OFF)
d = au.request_mic()
check("首次用麦先申请权限", d["action"] == "request_permission"
      and au.mic is MicState.REQUESTING)
d = au.mic_permission_result(False)
check("拒绝后明示不偷开", au.mic is MicState.DENIED and "未授权" in d["notice"])
d = au.request_mic()
check("拒绝后再次申请仍走权限", d["action"] == "request_permission")
d = au.mic_permission_result(True)
check("授权后开麦", d["action"] == "open_mic" and au.mic is MicState.ON)
check("麦已开重复申请无动作", au.request_mic()["action"] == "none")
d = au.release_mic()
check("用完释放关麦", d["action"] == "close_mic" and au.mic is MicState.OFF)
check("已授权后直接开麦", au.request_mic()["action"] == "open_mic")
au.release_mic()

# ---- 蓝牙切换回落
au.device_connected(AudioOutput.WIRED_HEADSET)
check("有线耳机接入切换", au.output is AudioOutput.WIRED_HEADSET)
au.device_connected(AudioOutput.BLUETOOTH)
check("蓝牙接入切换", au.output is AudioOutput.BLUETOOTH)
au.device_disconnected(AudioOutput.BLUETOOTH)
check("蓝牙断开回落到接入前(有线)", au.output is AudioOutput.WIRED_HEADSET)
au.device_disconnected(AudioOutput.WIRED_HEADSET)
check("有线拔出回扬声器", au.output is AudioOutput.SPEAKER)
au.device_connected(AudioOutput.BLUETOOTH)
au.device_disconnected(AudioOutput.WIRED_HEADSET)   # 无关设备断开不影响
check("无关设备断开不抢路由", au.output is AudioOutput.BLUETOOTH)

# ---- 音量同步防回声
au2 = AudioRouteController()
d = au2.set_volume(80, "host")
check("宿主调音量同步给客户机", d == {"action": "sync_volume", "to": "guest",
                                      "volume": 80, "muted": False})
check("同值重复设置无动作", au2.set_volume(80, "guest")["action"] == "none")
d = au2.set_volume(30, "guest")
check("客户机调音量同步回宿主", d["to"] == "host" and au2.volume == 30)
check("音量夹到0-100", au2.set_volume(150, "host")["volume"] == 100
      and au2.set_volume(-5, "host")["volume"] == 0 and au2.muted)
d = au2.set_muted(False, "guest")
check("取消静音同步", d["action"] == "sync_mute" and d["to"] == "host")
check("非法origin抛错", raises(lambda: au2.set_volume(50, "bt")))

# ---- 剪贴板双向+防回声
cs = ClipboardSync()
p1 = ClipboardPayload.text("你好 Windows", "host")
check("宿主文本首次转发", cs.offer(p1).forward)
check("客户机回声被丢弃",
      cs.offer(ClipboardPayload.text("你好 Windows", "guest")).reason == "echo")
check("同端重复复制不重复转发", cs.offer(p1).reason == "duplicate")
p2 = ClipboardPayload.text("客户机里复制的", "guest")
check("客户机新文本反向转发", cs.offer(p2).forward)
check("宿主侧回声被丢弃",
      cs.offer(ClipboardPayload.text("客户机里复制的", "host")).reason == "echo")
img = ClipboardPayload.image_png(b"\x89PNG" + b"\x00" * 100, "host")
check("图片转发", cs.offer(img).forward)
check("图片回声被丢弃",
      cs.offer(ClipboardPayload.image_png(img.data, "guest")).reason == "echo")
check("空内容不转发", cs.offer(ClipboardPayload.text("", "host")).reason == "empty")
big_text = ClipboardPayload.text("x" * (1024 * 1024 + 1), "host")
check("超限文本不转发", cs.offer(big_text).reason == "too_large")
big_img = ClipboardPayload.image_png(b"\x00" * (10 * 1024 * 1024 + 1), "guest")
check("超限图片不转发", cs.offer(big_img).reason == "too_large")
cs_off = ClipboardSync(enabled=False)
check("同步关闭不转发", cs_off.offer(p1).reason == "disabled")
check("序号只随成功转发增长", cs.sequence == 3)
check("非法UTF-8文本抛错",
      raises(lambda: ClipboardPayload(ClipboardKind.TEXT, b"\xff\xfe", "host")))

# ---- 共享目录只读+越界
share = SharedFolder("QijingShare", "/storage/emulated/0/QijingShare")
check("默认只读", share.read_only is True)
check("根路径解析", share.resolve("") == "/storage/emulated/0/QijingShare")
check("子路径解析",
      share.resolve("docs\\a.txt")
      == "/storage/emulated/0/QijingShare/docs/a.txt")
check("..穿越拒绝", raises(lambda: share.resolve("../secret.txt")))
check("深层..拒绝", raises(lambda: share.resolve("docs/../../etc/passwd")))
ok, _ = share.check_access("docs/a.txt")
check("只读可读", ok)
ok, why = share.check_access("docs/a.txt", write=True)
check("只读拒写并明示", not ok and "只读" in why)
ok, _ = share.check_access("docs/a.txt", delete=True)
check("只读拒删", not ok)
rw = SharedFolder("Work", "/data/work", read_only=False)
check("可写共享放行写删",
      rw.check_access("a.txt", write=True)[0]
      and rw.check_access("a.txt", delete=True)[0])
reg = ShareRegistry()
reg.add(share)
check("只暴露已登记共享", reg.visible_names() == ["QijingShare"])
ok, why = reg.check_access("Photos", "a.jpg")
check("未登记目录不可见", not ok and "不可见" in why)
check("共享名重复抛错", raises(lambda: reg.add(share)))
check("共享名带斜杠抛错",
      raises(lambda: SharedFolder("a/b", "/data/x")))
check("host_root须绝对路径",
      raises(lambda: SharedFolder("X", "relative/path")))

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
