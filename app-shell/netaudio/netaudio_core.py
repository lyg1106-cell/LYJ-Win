#!/usr/bin/env python3
"""栖境Win 网络/声音/剪贴板核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块
（feedback/router/icons/input/display）一致，先把配置生成、状态机、
同步去重跑通自测；逻辑无平台调用，移植 Kotlin 时按类/枚举
1:1 翻译（见 README 移植对照表）。

对应口径（2026-12-28 定，4851Muse 网络/声音/剪贴板规范）：
- 网络默认 NAT 零配置（QEMU user 模式）；桥接仅 Root；
  宿主 VPN 流量被 NAT 继承；断网明示，不假装在线。
- 声音播放默认通；麦克风用到才申请（默认关、按需开、用完释放）；
  蓝牙耳机接入自动切换、断开回落。
- 剪贴板文本/图片双向同步，防循环回声；共享目录默认只读、
  沙箱外不可见（只暴露显式登记的目录，路径不许越界）。

本模块只生成配置与状态判定，不调 Android API、不起 QEMU、
不开 socket，未真机验证；数值（大小上限等）为设计规格。
"""
from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePosixPath


# ------------------------------------------------------------------ 网络
class NetworkMode(Enum):
    NAT = "nat"          # QEMU user，默认，零配置免 Root
    BRIDGE = "bridge"    # 桥接，仅 Root
    OFF = "off"          # 断网模式（无网卡）


class NicModel(Enum):
    VIRTIO_NET = "virtio-net-pci"   # 首选，需 virtio-win 驱动
    E1000E = "e1000e"               # 回退，Windows inbox 驱动


# QEMU user 网络默认值（与 QEMU 文档一致）
NAT_NET = "10.0.2.0/24"
NAT_GATEWAY = "10.0.2.2"     # host= 宿主在客户机侧的地址
NAT_DNS = "10.0.2.3"
NAT_DHCP_START = "10.0.2.15"


@dataclass(frozen=True)
class PortForward:
    """一条端口转发（宿主端口 -> 客户机端口），仅 NAT 模式有意义。"""
    proto: str                    # "tcp" / "udp"
    host_port: int
    guest_port: int
    host_addr: str = ""           # 空=监听全部；建议填 127.0.0.1 只本机
    guest_addr: str = ""          # 空=DHCP 首个地址

    def __post_init__(self):
        if self.proto not in ("tcp", "udp"):
            raise ValueError(f"协议须 tcp/udp: {self.proto}")
        for name, port in (("host_port", self.host_port),
                           ("guest_port", self.guest_port)):
            if not 1 <= port <= 65535:
                raise ValueError(f"{name} 超出 1-65535: {port}")
        for addr in (self.host_addr, self.guest_addr):
            if addr:
                ipaddress.ip_address(addr)  # 非法地址抛 ValueError

    def qemu_hostfwd(self) -> str:
        return (f"hostfwd={self.proto}:{self.host_addr}:{self.host_port}"
                f"-{self.guest_addr}:{self.guest_port}")


def validate_forwards(forwards) -> list:
    """校验转发规则集，返回问题清单（空=可下发）。

    - 同协议+同监听地址+同宿主端口重复 = 冲突（QEMU 起不来）。
    - 宿主端口 <1024：安卓免 Root 绑不了（特权端口），标问题；
      Root 也不建议占系统端口。
    - 监听全部地址（host_addr 空）只提醒不拦截：局域网可达，
      调用方应明示用户；填 127.0.0.1 只本机最安全。
    """
    problems = []
    seen = {}
    for f in forwards:
        key = (f.proto, f.host_addr, f.host_port)
        if key in seen:
            problems.append(
                f"端口冲突: {f.proto} {f.host_addr or '*'}:{f.host_port} 重复")
        seen[key] = f
        if f.host_port < 1024:
            problems.append(
                f"宿主端口 {f.host_port} 为特权端口(<1024)，免Root绑不了")
        if not f.host_addr:
            problems.append(
                f"提醒: {f.proto}:{f.host_port} 监听全部地址，"
                "局域网可达，建议改 127.0.0.1")
    return problems


@dataclass(frozen=True)
class NetworkConfig:
    mode: NetworkMode = NetworkMode.NAT
    nic: NicModel = NicModel.VIRTIO_NET
    net: str = NAT_NET
    gateway: str = NAT_GATEWAY
    dns: str = NAT_DNS
    dhcp_start: str = NAT_DHCP_START
    forwards: tuple = ()
    vpn_inherited: bool = False   # 宿主 VPN 开着时 NAT 流量自动走 VPN
    notices: tuple = ()           # 明示文案（回退/继承等），UI 直接展示

    def __post_init__(self):
        if self.mode is NetworkMode.NAT:
            network = ipaddress.ip_network(self.net)
            for name, addr in (("gateway", self.gateway),
                               ("dns", self.dns),
                               ("dhcp_start", self.dhcp_start)):
                if ipaddress.ip_address(addr) not in network:
                    raise ValueError(f"{name} {addr} 不在网段 {self.net} 内")


def build_network_config(mode=NetworkMode.NAT, nic=NicModel.VIRTIO_NET,
                         forwards=(), rooted=False,
                         host_vpn_active=False) -> NetworkConfig:
    """按口径生成网络配置：默认 NAT 零配置；桥接没 Root 回退 NAT 并明示。"""
    notices = []
    if mode is NetworkMode.BRIDGE and not rooted:
        mode = NetworkMode.NAT
        notices.append("桥接需要 Root，已改用 NAT（免Root、开箱上网）")
    if mode is NetworkMode.OFF:
        notices.append("已选择断网模式：Windows 内无网络")
        return NetworkConfig(mode=mode, nic=nic, notices=tuple(notices))
    if mode is NetworkMode.BRIDGE:
        notices.append("桥接模式：Windows 与手机同局域网，"
                       "IP 由路由器分配")
        return NetworkConfig(mode=mode, nic=nic, notices=tuple(notices))
    # NAT
    problems = [p for p in validate_forwards(forwards)
                if not p.startswith("提醒")]
    if problems:
        raise ValueError("端口转发不合法: " + "; ".join(problems))
    notices.extend(p for p in validate_forwards(forwards)
                   if p.startswith("提醒"))
    if host_vpn_active:
        notices.append("手机 VPN 已开启，Windows 流量自动走 VPN（继承）")
    return NetworkConfig(mode=mode, nic=nic, forwards=tuple(forwards),
                         vpn_inherited=bool(host_vpn_active),
                         notices=tuple(notices))


def qemu_net_args(cfg: NetworkConfig) -> list:
    """生成 QEMU 网络参数（netdev + device 两段）。

    OFF 返回空列表（不挂网卡）；BRIDGE 返回 tap 占位参数，
    真机层负责建 tap/桥（仅 Root 路径）。
    """
    if cfg.mode is NetworkMode.OFF:
        return []
    if cfg.mode is NetworkMode.BRIDGE:
        return ["-netdev", "tap,id=net0,ifname=qijing-tap0,"
                           "script=no,downscript=no",
                "-device", f"{cfg.nic.value},netdev=net0"]
    parts = ["user", "id=net0", f"net={cfg.net}", f"host={cfg.gateway}",
             f"dns={cfg.dns}", f"dhcpstart={cfg.dhcp_start}"]
    parts.extend(f.qemu_hostfwd() for f in cfg.forwards)
    return ["-netdev", ",".join(parts),
            "-device", f"{cfg.nic.value},netdev=net0"]


class HostTransport(Enum):
    WIFI = "wifi"
    CELLULAR = "cellular"
    ETHERNET = "ethernet"
    NONE = "none"


class Connectivity(Enum):
    ONLINE = "online"
    OFFLINE = "offline"        # 宿主没网，客户机必然没网
    CAPTIVE = "captive"        # 连上但要网页认证（酒店/机场 WiFi）
    GUEST_OFF = "guest_off"    # 用户选了断网模式


@dataclass(frozen=True)
class ConnectivityReport:
    status: Connectivity
    banner: str                # 明示文案，UI/首页状态直接展示
    guest_can_reach_internet: bool


def assess_connectivity(cfg: NetworkConfig, transport: HostTransport,
                        captive_portal=False) -> ConnectivityReport:
    """断网判定与明示：宿主没网就明说，不让用户在 Windows 里猜。"""
    if cfg.mode is NetworkMode.OFF:
        return ConnectivityReport(
            Connectivity.GUEST_OFF, "断网模式：Windows 内无网络", False)
    if transport is HostTransport.NONE:
        return ConnectivityReport(
            Connectivity.OFFLINE,
            "手机当前无网络，Windows 里也上不了网；"
            "连上 WiFi/移动数据后自动恢复", False)
    if captive_portal:
        return ConnectivityReport(
            Connectivity.CAPTIVE,
            "当前 WiFi 需要网页认证，请先在手机浏览器完成认证，"
            "Windows 才能上网", False)
    via = {"wifi": "WiFi", "cellular": "移动数据",
           "ethernet": "有线网络"}[transport.value]
    banner = f"网络正常（经手机{via}）"
    if cfg.vpn_inherited:
        banner += "，流量走手机 VPN"
    return ConnectivityReport(Connectivity.ONLINE, banner, True)


# ------------------------------------------------------------------ 声音
class AudioOutput(Enum):
    SPEAKER = "speaker"
    WIRED_HEADSET = "wired_headset"
    BLUETOOTH = "bluetooth"
    USB_HEADSET = "usb_headset"


class MicState(Enum):
    OFF = "off"                  # 默认关，用到才申请
    REQUESTING = "requesting"    # 等用户授权
    ON = "on"
    DENIED = "denied"            # 用户拒绝，明示不偷开


@dataclass
class AudioRouteController:
    """声音路由状态机：播放默认通、麦克风按需、蓝牙切换、音量同步。

    平台层执行返回的指令 dict（申请权限/切路由/设音量），
    本类只管状态与判定。音量 0-100，宿主与客户机双向同步，
    用 origin 标记防回声（同剪贴板思路）。
    """
    output: AudioOutput = AudioOutput.SPEAKER
    playback_on: bool = True               # 播放默认通
    mic: MicState = MicState.OFF
    mic_permission_granted: bool = False
    volume: int = 60                       # 0-100，宿主/客户机共用一份
    muted: bool = False
    _bt_connected: bool = False
    _output_before_bt: AudioOutput = AudioOutput.SPEAKER
    _last_volume_origin: str = ""

    # -- 麦克风：用到才申请
    def request_mic(self) -> dict:
        if self.mic is MicState.ON:
            return {"action": "none", "mic": "on"}
        if not self.mic_permission_granted:
            self.mic = MicState.REQUESTING
            return {"action": "request_permission",
                    "permission": "RECORD_AUDIO",
                    "notice": "Windows 里有应用要用麦克风，"
                              "授权后才开启，用完自动关"}
        self.mic = MicState.ON
        return {"action": "open_mic", "mic": "on"}

    def mic_permission_result(self, granted: bool) -> dict:
        self.mic_permission_granted = bool(granted)
        if granted:
            self.mic = MicState.ON
            return {"action": "open_mic", "mic": "on"}
        self.mic = MicState.DENIED
        return {"action": "none", "mic": "denied",
                "notice": "麦克风未授权，Windows 里录音/通话无声；"
                          "可在设置里开启"}

    def release_mic(self) -> dict:
        """用完释放（客户机应用退出/关麦时调用）。"""
        was = self.mic
        self.mic = MicState.OFF
        return {"action": "close_mic" if was is MicState.ON else "none",
                "mic": "off"}

    # -- 路由：蓝牙/有线接入自动切、断开回落
    def device_connected(self, output: AudioOutput) -> dict:
        if output is AudioOutput.BLUETOOTH:
            if not self._bt_connected:
                self._output_before_bt = self.output
            self._bt_connected = True
        self.output = output
        return {"action": "switch_output", "output": output.value}

    def device_disconnected(self, output: AudioOutput) -> dict:
        if output is AudioOutput.BLUETOOTH:
            self._bt_connected = False
            if self.output is AudioOutput.BLUETOOTH:
                self.output = self._output_before_bt
        elif self.output is output:
            self.output = (AudioOutput.BLUETOOTH if self._bt_connected
                           else AudioOutput.SPEAKER)
        return {"action": "switch_output", "output": self.output.value}

    # -- 音量同步（双向，防回声）
    def set_volume(self, volume: int, origin: str) -> dict:
        """origin: 'host'（手机音量键）/ 'guest'（Windows 音量条）。

        返回要同步给另一端的指令；同值重复设置返回 none，
        平台层回写时带 origin 即可避免来回抖动。
        """
        if origin not in ("host", "guest"):
            raise ValueError(f"origin 须 host/guest: {origin}")
        volume = max(0, min(100, int(volume)))
        if volume == self.volume and not self.muted:
            return {"action": "none", "volume": volume}
        self.volume = volume
        self.muted = volume == 0
        self._last_volume_origin = origin
        target = "guest" if origin == "host" else "host"
        return {"action": "sync_volume", "to": target,
                "volume": volume, "muted": self.muted}

    def set_muted(self, muted: bool, origin: str) -> dict:
        if origin not in ("host", "guest"):
            raise ValueError(f"origin 须 host/guest: {origin}")
        if muted == self.muted:
            return {"action": "none", "muted": muted}
        self.muted = bool(muted)
        target = "guest" if origin == "host" else "host"
        return {"action": "sync_mute", "to": target, "muted": self.muted,
                "volume": self.volume}


# ---------------------------------------------------------------- 剪贴板
class ClipboardKind(Enum):
    TEXT = "text"
    IMAGE = "image"      # PNG 字节


TEXT_LIMIT_BYTES = 1 * 1024 * 1024        # 文本上限 1MiB（UTF-8）
IMAGE_LIMIT_BYTES = 10 * 1024 * 1024      # 图片上限 10MiB


@dataclass(frozen=True)
class ClipboardPayload:
    kind: ClipboardKind
    data: bytes
    origin: str                    # 'host' / 'guest'

    def __post_init__(self):
        if self.origin not in ("host", "guest"):
            raise ValueError(f"origin 须 host/guest: {self.origin}")
        if self.kind is ClipboardKind.TEXT:
            self.data.decode("utf-8")    # 非法 UTF-8 抛错

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.kind.value.encode() + b"\0"
                              + self.data).hexdigest()

    @property
    def size(self) -> int:
        return len(self.data)

    @classmethod
    def text(cls, s: str, origin: str) -> "ClipboardPayload":
        return cls(ClipboardKind.TEXT, s.encode("utf-8"), origin)

    @classmethod
    def image_png(cls, data: bytes, origin: str) -> "ClipboardPayload":
        return cls(ClipboardKind.IMAGE, bytes(data), origin)


@dataclass(frozen=True)
class SyncDecision:
    forward: bool
    reason: str          # forward/echo/duplicate/too_large/empty/disabled


@dataclass
class ClipboardSync:
    """双向同步防回声：记住最近一次已同步内容的哈希与来源。

    典型回声：宿主复制 -> 同步到客户机 -> 客户机剪贴板变化事件
    又报回来。事件内容哈希与已同步一致且来源相反 = 回声，丢弃；
    同一端重复复制同内容 = duplicate，也不重复转发。
    真正的新内容（哈希不同）照常双向转发。
    """
    enabled: bool = True
    _last_digest: str = ""
    _last_origin: str = ""
    _seq: int = 0

    def offer(self, payload: ClipboardPayload) -> SyncDecision:
        if not self.enabled:
            return SyncDecision(False, "disabled")
        if payload.size == 0:
            return SyncDecision(False, "empty")
        limit = (TEXT_LIMIT_BYTES if payload.kind is ClipboardKind.TEXT
                 else IMAGE_LIMIT_BYTES)
        if payload.size > limit:
            return SyncDecision(False, "too_large")
        if payload.digest == self._last_digest:
            if payload.origin != self._last_origin:
                return SyncDecision(False, "echo")
            return SyncDecision(False, "duplicate")
        self._last_digest = payload.digest
        self._last_origin = payload.origin
        self._seq += 1
        return SyncDecision(True, "forward")

    @property
    def sequence(self) -> int:
        return self._seq


# ------------------------------------------------------------ 共享目录
@dataclass(frozen=True)
class SharedFolder:
    """共享给 Windows 的目录：默认只读，沙箱外不可见。

    guest_name 是 Windows 里看到的名字（如 QijingShare）；
    host_root 是安卓侧真实目录。resolve 把客户机相对路径映射到
    宿主路径并做越界校验：绝对路径、.. 穿越一律拒绝。
    符号链接的真实目标校验在平台层（realpath 后再比前缀），
    本模型只做词法校验并在 README 标注。
    """
    guest_name: str
    host_root: str
    read_only: bool = True

    def __post_init__(self):
        if not self.guest_name or "/" in self.guest_name \
                or "\\" in self.guest_name:
            raise ValueError(f"共享名不合法: {self.guest_name!r}")
        if not PurePosixPath(self.host_root).is_absolute():
            raise ValueError(f"host_root 须绝对路径: {self.host_root}")

    def resolve(self, guest_rel_path: str) -> str:
        """客户机相对路径 -> 宿主绝对路径；越界抛 ValueError。"""
        rel = guest_rel_path.replace("\\", "/").strip("/")
        if not rel:
            return self.host_root
        parts = PurePosixPath(rel).parts
        if any(p in ("..", "") for p in parts) or rel.startswith("/"):
            raise ValueError(f"路径越界，拒绝: {guest_rel_path!r}")
        return str(PurePosixPath(self.host_root, *parts))

    def check_access(self, guest_rel_path: str, write=False,
                     delete=False) -> tuple:
        """返回 (允许?, 原因)。只读时写/删一律拒绝并明示。"""
        try:
            self.resolve(guest_rel_path)
        except ValueError as e:
            return False, str(e)
        if (write or delete) and self.read_only:
            return False, (f"共享目录「{self.guest_name}」为只读，"
                           "可在栖境Win 设置里改为可写")
        return True, "ok"


@dataclass
class ShareRegistry:
    """已登记共享集合：没登记的目录 Windows 里根本看不到。"""
    shares: dict = field(default_factory=dict)

    def add(self, share: SharedFolder):
        if share.guest_name in self.shares:
            raise ValueError(f"共享名重复: {share.guest_name}")
        self.shares[share.guest_name] = share

    def visible_names(self) -> list:
        return sorted(self.shares)

    def check_access(self, guest_name: str, guest_rel_path: str,
                     write=False, delete=False) -> tuple:
        share = self.shares.get(guest_name)
        if share is None:
            return False, f"未共享的目录不可见: {guest_name}"
        return share.check_access(guest_rel_path, write=write,
                                  delete=delete)
