#!/usr/bin/env python3
"""栖境Win 安全/隔离+引擎分流核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块
（feedback/router/icons/input/display/netaudio/storage）一致，
先把未知 exe 提醒判定、宿主-客户机通道清单、引擎分流
跑通自测；无平台调用、时间戳由调用方注入，移植 Kotlin 时
按类/枚举 1:1 翻译（见 README 移植对照表）。

对应口径（2026-12-28 定）：
- 未知 exe 仅提醒不隔离（主人拍板）：无签名 / 网络下载 /
  首次运行三因子满足其二才弹提醒；三选项继续 / 先快照 /
  取消，默认焦点为「取消」（零副作用，7455Muse 裁决
  2026-12-28），「先快照」是推荐按钮但非默认焦点；
  记住选择后同哈希不再弹；
  决策记录只记哈希与因子，不记文件内容。
- 共享默认单目录只读；宿主-客户机通道走白名单清单，
  清单外一律默认关、拒绝开启（新通路先登记进清单）。
- 三引擎：原生 ARM64 虚拟机（Root+硬件虚拟化，近原生）、
  免 Root QEMU x86（唯一能装 x86/x64 内核驱动的真
  Windows）、Wine 辅助（快但无内核/驱动层）。x64 档
  标「实验」展示、不作卖点；未知架构默认真虚拟机。
- 驱动文案按引擎分：原生仅已测（ARM64 驱动），完整
  驱动归真虚拟机，Wine 不承诺驱动。

本模块只做判定与状态机，不验签名、不解析 PE、不起引擎、
不碰真实文件，未真机验证；签名状态/架构/驱动需求由
平台层（router/exe_router.py 等）解析后注入。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


# ------------------------------------------------------------ 未知 exe 提醒
class SignatureStatus(Enum):
    VALID = "valid"          # 有效签名
    UNSIGNED = "unsigned"    # 无签名
    INVALID = "invalid"      # 签名损坏/不匹配（按无签名计因子）
    UNKNOWN = "unknown"      # 平台层没查出来（不计因子，明示未核实）


class ExeOrigin(Enum):
    NETWORK_DOWNLOAD = "network_download"  # 浏览器/下载器来的（带标记）
    SHARED_FOLDER = "shared_folder"        # 共享目录里放的
    LOCAL_IMPORT = "local_import"          # 用户本地导入
    PREINSTALLED = "preinstalled"          # 随环境预装/官方清单渠道
    UNKNOWN = "unknown"                    # 来源不明（不计下载因子）


class PromptChoice(Enum):
    CONTINUE = "continue"            # 继续运行
    SNAPSHOT_FIRST = "snapshot_first"  # 先打快照再运行（推荐按钮，非默认焦点）
    CANCEL = "cancel"                # 取消，本次不运行（默认焦点，零副作用）


# 提醒触发门槛：三因子满足其二（单因子不打扰用户）
PROMPT_FACTOR_THRESHOLD = 2
# 默认焦点统一为「取消」：误触回车/确认零副作用（7455Muse 裁决）；
# 「先快照」只作推荐按钮高亮，不抢默认焦点。
DEFAULT_FOCUS = PromptChoice.CANCEL
RECOMMENDED_CHOICE = PromptChoice.SNAPSHOT_FIRST


@dataclass(frozen=True)
class ExeProfile:
    """平台层解析出的 exe 画像（只含判定字段，不含文件内容）。"""
    sha256: str
    signature: SignatureStatus = SignatureStatus.UNKNOWN
    origin: ExeOrigin = ExeOrigin.UNKNOWN
    first_seen: bool = False        # 本机第一次运行这个哈希
    in_compat_list: bool = False    # 已在兼容清单验证过

    def __post_init__(self):
        if not _SHA256_RE.match(self.sha256 or ""):
            raise ValueError(f"sha256 须为 64 位十六进制: {self.sha256!r}")
        object.__setattr__(self, "sha256", self.sha256.lower())

    @property
    def risk_factors(self) -> tuple:
        """命中的提醒因子（人话，提醒弹窗逐条展示）。"""
        out = []
        if self.signature is SignatureStatus.UNSIGNED:
            out.append("无数字签名")
        elif self.signature is SignatureStatus.INVALID:
            out.append("数字签名无效")
        if self.origin is ExeOrigin.NETWORK_DOWNLOAD:
            out.append("来自网络下载")
        if self.first_seen:
            out.append("本机首次运行")
        return tuple(out)


@dataclass(frozen=True)
class PromptAssessment:
    """一次判定结果：弹不弹、为什么、默认/推荐选项、免弹动作。"""
    should_prompt: bool
    factors: tuple
    reason: str
    default_focus: PromptChoice = DEFAULT_FOCUS
    recommended_choice: PromptChoice = RECOMMENDED_CHOICE
    options: tuple = (PromptChoice.CONTINUE,
                      PromptChoice.SNAPSHOT_FIRST,
                      PromptChoice.CANCEL)
    auto_action: PromptChoice | None = None   # 不弹时直接执行的动作
    remembered: bool = False                  # 是否命中记住的选择

    @property
    def prompt_text(self) -> str:
        """提醒弹窗正文（仅提醒不隔离，风险自担写明）。"""
        lines = ["这个程序未经验证：" + "、".join(self.factors) + "。"]
        if self.factors:
            lines.append("栖境Win 不隔离、不拦截，确认后照常运行；"
                         "建议先打快照，出问题可回滚。")
        return "\n".join(lines)


@dataclass(frozen=True)
class DecisionRecord:
    """决策记录：只记哈希/因子/选择/时间，不记文件名与内容。"""
    sha256: str
    factors: tuple
    choice: PromptChoice
    remembered: bool
    timestamp: int                  # 调用方注入（毫秒）
    prompted: bool                  # 是否真的弹过提醒


class ReminderGate:
    """未知 exe 提醒状态机：判定 → 用户选择 → 记住/记录。

    - 兼容清单内：不弹，直接继续（已验证）。
    - 记住过选择（继续/先快照）：同哈希不弹，照记住的办；
      哈希变了（文件被换）视为新程序，重新判定。
    - 取消不记住：下次运行重新提醒，避免误点把程序永久堵死
      （仅提醒不隔离，用户永远能改主意）。
    """

    def __init__(self):
        self._remembered: dict = {}     # sha256 -> PromptChoice
        self._seen: set = set()         # 运行/决策过的哈希
        self.history: list = []         # DecisionRecord，只增不改

    def is_first_seen(self, sha256: str) -> bool:
        return sha256.lower() not in self._seen

    def remembered_choice(self, sha256: str):
        return self._remembered.get(sha256.lower())

    def evaluate(self, profile: ExeProfile) -> PromptAssessment:
        factors = profile.risk_factors
        if profile.in_compat_list:
            return PromptAssessment(
                should_prompt=False, factors=factors,
                reason="已在兼容清单验证，不提醒",
                auto_action=PromptChoice.CONTINUE)
        remembered = self._remembered.get(profile.sha256)
        if remembered is not None:
            return PromptAssessment(
                should_prompt=False, factors=factors,
                reason="已记住对此程序的选择，不再提醒",
                auto_action=remembered, remembered=True)
        if len(factors) >= PROMPT_FACTOR_THRESHOLD:
            return PromptAssessment(
                should_prompt=True, factors=factors,
                reason=f"三因子命中 {len(factors)} 项"
                       f"（门槛 {PROMPT_FACTOR_THRESHOLD}），弹提醒")
        return PromptAssessment(
            should_prompt=False, factors=factors,
            reason="因子不足门槛，不打扰，直接运行",
            auto_action=PromptChoice.CONTINUE)

    def resolve(self, profile: ExeProfile, choice: PromptChoice,
                remember: bool = False,
                timestamp: int = 0) -> dict:
        """落用户选择，返回平台层指令 dict（不直接运行任何东西）。

        snapshot_first 指令要求平台层先打快照、成功后再运行；
        快照失败怎么办由平台层明示用户，不在本模块静默降级。
        """
        assessment = self.evaluate(profile)
        if assessment.should_prompt and choice is None:
            raise ValueError("已弹提醒，必须给出用户选择")
        if choice is None:
            choice = assessment.auto_action
        stored = False
        if remember and choice is not PromptChoice.CANCEL:
            self._remembered[profile.sha256] = choice
            stored = True
        self._seen.add(profile.sha256)
        self.history.append(DecisionRecord(
            sha256=profile.sha256, factors=assessment.factors,
            choice=choice, remembered=stored, timestamp=timestamp,
            prompted=assessment.should_prompt))
        if choice is PromptChoice.CANCEL:
            return {"action": "do_not_run", "remembered": False,
                    "notice": "已取消，本次不运行；下次运行会再次提醒"}
        if choice is PromptChoice.SNAPSHOT_FIRST:
            return {"action": "snapshot_then_run",
                    "snapshot_required": True, "remembered": stored,
                    "notice": "先打快照再运行，出问题可回滚到运行前"}
        return {"action": "run", "remembered": stored,
                "notice": "照常运行（仅提醒不隔离）"}

    def clear_remembered(self, sha256: str) -> bool:
        """设置里清除记住的选择，下次运行重新提醒。"""
        return self._remembered.pop(sha256.lower(), None) is not None


# ------------------------------------------------------------ 通道清单
class Channel(Enum):
    """宿主-客户机通道白名单：清单外无通路，默认关、拒绝开启。"""
    DISPLAY = "display"              # 画面输出
    INPUT = "input"                  # 触摸/键鼠注入
    AUDIO = "audio"                  # 声音播放（麦克风另按需申请）
    NAT = "nat"                      # NAT 上网（默认不开放入站）
    VSOCK = "vsock"                  # 宿主代理内部通道（剪贴板/共享靠它）
    SHARED_FOLDER = "shared_folder"  # 共享目录（默认单目录只读）
    CLIPBOARD = "clipboard"          # 剪贴板文本/图片同步


@dataclass(frozen=True)
class ChannelSpec:
    channel: Channel
    default_on: bool
    can_disable: bool        # 会话中能否关（显示/输入关了就锁死，不许）
    direction: str           # host_to_guest / guest_to_host / bidirectional
    depends_on: Channel | None
    description: str


CHANNEL_SPECS = {spec.channel: spec for spec in (
    ChannelSpec(Channel.DISPLAY, True, False, "guest_to_host", None,
                "Windows 画面输出到手机屏幕"),
    ChannelSpec(Channel.INPUT, True, False, "host_to_guest", None,
                "触摸/鼠标/键盘注入 Windows"),
    ChannelSpec(Channel.AUDIO, True, True, "bidirectional", None,
                "声音播放默认通；麦克风用到才申请、用完释放"),
    ChannelSpec(Channel.NAT, True, True, "bidirectional", None,
                "NAT 零配置上网，默认不开放入站端口"),
    ChannelSpec(Channel.VSOCK, True, True, "bidirectional", None,
                "宿主代理内部通道，剪贴板/共享目录经它走"),
    ChannelSpec(Channel.SHARED_FOLDER, True, True, "bidirectional",
                Channel.VSOCK,
                "共享目录默认只暴露一个、只读，沙箱外不可见"),
    ChannelSpec(Channel.CLIPBOARD, True, True, "bidirectional",
                Channel.VSOCK,
                "剪贴板文本/图片双向同步，防循环回声"),
)}


def parse_channel(name: str) -> Channel:
    """按名字取通道；清单外名字直接拒绝（默认关、无通路）。"""
    try:
        return Channel(name)
    except ValueError:
        raise ValueError(
            f"通道 {name!r} 不在白名单清单内，默认关闭、拒绝开启；"
            f"新通路须先登记进 CHANNEL_SPECS 再开放") from None


def validate_channel_config(config: dict) -> list:
    """校验一份通道开关配置（设置落盘/导入时用），返回问题清单。

    清单外键、非布尔值、显示/输入被关、依赖通道关着却开
    依赖项，都算问题；空清单 = 合法。
    """
    problems = []
    for name, value in config.items():
        try:
            channel = parse_channel(name)
        except ValueError as exc:
            problems.append(str(exc))
            continue
        if not isinstance(value, bool):
            problems.append(f"通道 {name} 开关须为布尔值: {value!r}")
            continue
        spec = CHANNEL_SPECS[channel]
        if not value and not spec.can_disable:
            problems.append(f"通道 {name} 是会话必需通道，不可关闭")
        if value and spec.depends_on is not None:
            if config.get(spec.depends_on.value,
                          CHANNEL_SPECS[spec.depends_on].default_on) \
                    is not True:
                problems.append(
                    f"通道 {name} 依赖 {spec.depends_on.value}，"
                    f"依赖通道关闭时它实际不通")
    return problems


@dataclass(frozen=True)
class ChannelChange:
    applied: bool
    channel: Channel
    on: bool
    notices: tuple           # 级联开关等必须明示，不静默
    state: dict              # 变更后全清单状态快照（名字->bool）


class ChannelManager:
    """通道开关状态机：级联规则明示，不静默开关任何通路。

    - 显示/输入不可关（关了用户被锁在 Windows 外）。
    - 开剪贴板/共享而 vsock 关着：自动连带开 vsock 并明示。
    - 关 vsock：连带关剪贴板/共享并明示（它们实际已不通，
      状态与实际保持一致，不留假开）。
    """

    def __init__(self, overrides: dict | None = None):
        self._state = {ch: spec.default_on
                       for ch, spec in CHANNEL_SPECS.items()}
        if overrides:
            problems = validate_channel_config(overrides)
            if problems:
                raise ValueError("通道配置非法: " + "；".join(problems))
            for name, value in overrides.items():
                self._state[parse_channel(name)] = value

    def is_open(self, channel: Channel) -> bool:
        return self._state[channel]

    def snapshot(self) -> dict:
        return {ch.value: on for ch, on in self._state.items()}

    def set_channel(self, channel: Channel, on: bool) -> ChannelChange:
        spec = CHANNEL_SPECS[channel]
        if not on and not spec.can_disable:
            return ChannelChange(
                applied=False, channel=channel, on=self._state[channel],
                notices=(f"{channel.value} 是会话必需通道，"
                         f"关闭会把用户锁在 Windows 外，已拒绝",),
                state=self.snapshot())
        notices = []
        self._state[channel] = on
        if on and spec.depends_on is not None \
                and not self._state[spec.depends_on]:
            self._state[spec.depends_on] = True
            notices.append(
                f"{channel.value} 需要 {spec.depends_on.value} 通道，"
                f"已连带开启")
        if not on:
            for other, other_spec in CHANNEL_SPECS.items():
                if other_spec.depends_on is channel \
                        and self._state[other]:
                    self._state[other] = False
                    notices.append(
                        f"{other.value} 依赖 {channel.value}，"
                        f"已连带关闭")
        return ChannelChange(applied=True, channel=channel, on=on,
                             notices=tuple(notices),
                             state=self.snapshot())

    def summary(self) -> list:
        """设置页清单：每条通道默认/当前/可关/说明，一行一条。"""
        return [{"channel": ch.value, "on": self._state[ch],
                 "default_on": spec.default_on,
                 "can_disable": spec.can_disable,
                 "direction": spec.direction,
                 "description": spec.description}
                for ch, spec in CHANNEL_SPECS.items()]


@dataclass(frozen=True)
class SharedFolderPolicy:
    """共享目录策略：默认单目录只读，放宽必须显式确认。"""
    paths: tuple = ()            # 宿主绝对路径，默认由平台层填一个
    readonly: bool = True
    multi_dir_confirmed: bool = False   # 用户显式确认过多目录
    writable_confirmed: bool = False    # 用户显式确认过可写

    def __post_init__(self):
        for path in self.paths:
            if not path.startswith("/") or ".." in path.split("/"):
                raise ValueError(
                    f"共享目录须为无 .. 的宿主绝对路径: {path!r}")
        if len(self.paths) > 1 and not self.multi_dir_confirmed:
            raise ValueError(
                "共享默认只暴露一个目录；多目录须用户显式确认")
        if not self.readonly and not self.writable_confirmed:
            raise ValueError(
                "共享默认只读；改可写须用户显式确认并明示风险")

    @property
    def notice(self) -> str:
        if not self.paths:
            return "未共享任何目录，Windows 看不到手机文件"
        mode = "只读" if self.readonly else "可写（已确认）"
        return f"共享 {len(self.paths)} 个目录，{mode}，沙箱外不可见"


# ------------------------------------------------------------ 引擎分流
class ExeArch(Enum):
    X86 = "x86"
    X64 = "x64"
    ARM64 = "arm64"
    UNKNOWN = "unknown"      # 解析不出架构：默认真虚拟机


class Engine(Enum):
    NATIVE_ARM64_VM = "native_arm64_vm"  # Root+硬件虚拟化 Win ARM64
    QEMU_X86 = "qemu_x86"                # 免 Root QEMU 真 Windows
    WINE_AUX = "wine_aux"                # Wine 辅助，无内核/驱动层


ENGINE_DRIVER_NOTE = {
    Engine.NATIVE_ARM64_VM: "原生引擎仅承诺已实测的 ARM64 驱动",
    Engine.QEMU_X86: "完整驱动归真虚拟机（x86/x64 内核驱动可装）",
    Engine.WINE_AUX: "Wine 无内核与驱动层，不承诺任何驱动",
}


@dataclass(frozen=True)
class HostCapability:
    root_available: bool = False
    hw_virt_available: bool = False   # Gunyah/KVM 等硬件虚拟化可用
    qemu_available: bool = True
    wine_available: bool = True

    @property
    def native_vm_available(self) -> bool:
        """原生 ARM64 虚拟机要 Root 与硬件虚拟化同时具备。"""
        return self.root_available and self.hw_virt_available


@dataclass(frozen=True)
class ExeRequirement:
    arch: ExeArch = ExeArch.UNKNOWN
    needs_kernel_driver: bool = False
    driver_arch: ExeArch | None = None   # 需装驱动的架构（.sys）
    needs_usb_passthrough: bool = False  # WinUSB/COM 连机（无内核驱动）
    prefer_speed: bool = False           # 轻量软件优先快（Wine 辅助）

    def __post_init__(self):
        if self.needs_kernel_driver and self.driver_arch is None:
            raise ValueError("需要内核驱动时必须给出驱动架构")
        if self.driver_arch is ExeArch.UNKNOWN:
            raise ValueError("驱动架构不能为 unknown，解析不出先别分流")


@dataclass(frozen=True)
class EngineCandidate:
    engine: Engine
    grade: str               # 首选 / 可跑 / 受限 / 跑不了
    reason: str
    experimental: bool = False   # x64 档实验标


@dataclass(frozen=True)
class EngineRecommendation:
    primary: Engine | None       # None = 当前宿主条件无引擎可跑
    candidates: tuple            # 全部候选（含跑不了与理由）
    fallback_chain: tuple        # 可用引擎按优先序（首个=primary）
    experimental: bool           # 是否展示「实验」徽章
    badge: str                   # 展示徽章文案（""=不展示）
    warnings: tuple
    driver_note: str             # primary 引擎的驱动口径文案


def _candidates(req: ExeRequirement, host: HostCapability) -> list:
    """按规则生成候选（未过滤可用性），顺序即优先序。"""
    arch = req.arch
    x64_exp = arch is ExeArch.X64
    out = []

    if req.needs_kernel_driver:
        if req.driver_arch is ExeArch.ARM64:
            out.append(EngineCandidate(
                Engine.NATIVE_ARM64_VM, "首选",
                "ARM64 内核驱动只能装进原生 ARM64 Windows"))
            out.append(EngineCandidate(
                Engine.QEMU_X86, "跑不了",
                "QEMU x86 客户机装不了 ARM64 驱动"))
            out.append(EngineCandidate(
                Engine.WINE_AUX, "跑不了",
                "Wine 无内核，装不了任何 .sys 驱动"))
        else:
            out.append(EngineCandidate(
                Engine.QEMU_X86, "首选",
                f"{req.driver_arch.value} 内核驱动只能装进"
                f"同架构真 Windows，免 Root QEMU 是唯一路径",
                experimental=req.driver_arch is ExeArch.X64))
            out.append(EngineCandidate(
                Engine.NATIVE_ARM64_VM, "跑不了",
                "原生 ARM64 Windows 装不了 x86/x64 内核驱动"))
            out.append(EngineCandidate(
                Engine.WINE_AUX, "跑不了",
                "Wine 无内核，装不了任何 .sys 驱动"))
        return out

    if req.needs_usb_passthrough:
        out.append(EngineCandidate(
            Engine.QEMU_X86, "首选",
            "USB/COM 连机走 QEMU fd 直通+宿主代理",
            experimental=x64_exp))
        out.append(EngineCandidate(
            Engine.NATIVE_ARM64_VM, "受限",
            "原生引擎 USB 直通未实测，仅已测设备承诺"))
        out.append(EngineCandidate(
            Engine.WINE_AUX, "受限",
            "Wine 无真设备，连机功能靠宿主桥垫片"))
        return out

    if arch is ExeArch.ARM64:
        out.append(EngineCandidate(
            Engine.NATIVE_ARM64_VM, "首选", "ARM64 原生运行，近原生性能"))
        out.append(EngineCandidate(
            Engine.WINE_AUX, "受限",
            "ARM64 exe 在 Wine 里支持弱，作辅助兜底"))
        out.append(EngineCandidate(
            Engine.QEMU_X86, "跑不了",
            "QEMU x86 客户机跑不了 ARM64 exe"))
        return out

    if arch is ExeArch.X64:
        out.append(EngineCandidate(
            Engine.NATIVE_ARM64_VM, "首选",
            "x64 靠 ARM64 Windows 转译（Prism），实验档",
            experimental=True))
        out.append(EngineCandidate(
            Engine.QEMU_X86, "可跑",
            "QEMU 模拟 x64 真 Windows，慢，实验档",
            experimental=True))
        out.append(EngineCandidate(
            Engine.WINE_AUX, "可跑",
            "Wine+Box64 转译，轻量软件更快，实验档",
            experimental=True))
        return out

    if arch is ExeArch.X86:
        qemu = EngineCandidate(
            Engine.QEMU_X86, "首选",
            "免 Root 真 Windows，兼容最完整（模拟性能约原生 5-20%）")
        wine = EngineCandidate(
            Engine.WINE_AUX, "可跑",
            "Wine+Box86 转译，轻量软件更快，兼容面窄于真 Windows")
        native = EngineCandidate(
            Engine.NATIVE_ARM64_VM, "受限",
            "ARM64 Windows 对 32 位 x86 支持有限，不作首选")
        out = [wine, qemu, native] if req.prefer_speed \
            else [qemu, wine, native]
        if req.prefer_speed:
            out[0] = EngineCandidate(Engine.WINE_AUX, "首选",
                                     wine.reason)
            out[1] = EngineCandidate(Engine.QEMU_X86, "可跑",
                                     qemu.reason)
        return out

    # UNKNOWN：未知默认真虚拟机（兼容优先，不猜）
    out.append(EngineCandidate(
        Engine.QEMU_X86, "首选",
        "架构未解析出，默认真虚拟机兼容优先"))
    out.append(EngineCandidate(
        Engine.NATIVE_ARM64_VM, "受限",
        "架构不明，原生引擎可能跑不了"))
    out.append(EngineCandidate(
        Engine.WINE_AUX, "受限",
        "架构不明，Wine 转译面不确定"))
    return out


def _engine_available(engine: Engine, host: HostCapability) -> bool:
    if engine is Engine.NATIVE_ARM64_VM:
        return host.native_vm_available
    if engine is Engine.QEMU_X86:
        return host.qemu_available
    return host.wine_available


def recommend_engine(req: ExeRequirement,
                     host: HostCapability) -> EngineRecommendation:
    """引擎分流判定：候选全列、回退链只含当前宿主真能跑的。"""
    candidates = tuple(_candidates(req, host))
    warnings = []
    chain = []
    for cand in candidates:
        if cand.grade == "跑不了":
            continue
        if not _engine_available(cand.engine, host):
            if cand.engine is Engine.NATIVE_ARM64_VM:
                missing = []
                if not host.root_available:
                    missing.append("Root")
                if not host.hw_virt_available:
                    missing.append("硬件虚拟化")
                warnings.append(
                    "原生 ARM64 引擎不可用：缺"
                    + "与".join(missing)
                    + "（免 Root 优先，不强求）")
            else:
                warnings.append(
                    f"{cand.engine.value} 引擎包未就绪，已跳过")
            continue
        chain.append(cand.engine)
    primary = chain[0] if chain else None
    if primary is None:
        warnings.append(
            "当前宿主条件下无引擎可跑此程序，已明示不假装能跑；"
            "可尝试开启 Root+硬件虚拟化或换同架构驱动版本")
    experimental = req.arch is ExeArch.X64 or (
        req.needs_kernel_driver
        and req.driver_arch is ExeArch.X64)
    badge = "实验" if experimental else ""
    if experimental:
        warnings.append("x64 档为实验展示，不作卖点，性能与兼容不承诺")
    if req.needs_usb_passthrough and not req.needs_kernel_driver:
        warnings.append(
            "连机走宿主代理+fd 直通，刷机写入仍须宿主二次确认")
    return EngineRecommendation(
        primary=primary, candidates=candidates,
        fallback_chain=tuple(chain), experimental=experimental,
        badge=badge, warnings=tuple(warnings),
        driver_note=ENGINE_DRIVER_NOTE[primary] if primary else
        "无可用引擎，不承诺驱动")
