#!/usr/bin/env python3
"""栖境Win 两页壳最小启动链核心逻辑原型（纯逻辑，未真机验证）。

Python 原型（纯标准库），与 app-shell 现有模块一致；无平台
调用、不起进程、不碰真实文件，宿主能力/文件存在性/时间戳由
调用方注入，移植 Kotlin 时按类/枚举 1:1 翻译（见 README）。

对应口径（2026-12-28 定）与里程碑 0 的 M0-06：
- UI 只留首页+设置两页；首页放环境状态/镜像/「进入桌面」，
  设置放输入/反馈诊断。刷机等功能不放明面，无工具箱入口，
  需要的人自己在 Windows 里用浏览器下载工具。
- 输入控制悬浮钮只进 Windows 桌面后显示，首页/设置/启动中
  都不显示（input/ 口径）。
- 引擎选择：ARM64 客户机走原生虚拟机（Root+硬件虚拟化，
  缺一不可用并写原因）；x86/x64 客户机走免 Root QEMU，
  x64 全档带实验标；Wine 无桌面无内核，不承担「进入桌面」。
  首选引擎不可用时不静默换引擎，明示原因、回退须用户确认
  （safety/ 分流口径）。驱动文案按引擎分：原生仅已测、
  完整归虚拟机。
- QEMU 命令只生成 argv 列表（不拼 shell 字符串防注入），
  显示后端/QMP socket 路径由平台层注入；USB 直通设备不在
  argv 里写死，运行时经 QMP getfd+device_add 动态加
  （fdname 补丁，见 qemu-pack/fd-patch）。
- 启动失败停原地明示原因与下一步，不假装进桌面；未知
  （没探出来）不许当通过。
"""
from __future__ import annotations

import shlex
from dataclasses import dataclass
from enum import Enum

UI_PAGES = ("home", "settings")
PACKAGE_ID = "com.lyjandroid.windows"
UNKNOWN_EXE_DEFAULT_FOCUS = "cancel"        # 默认焦点取消，零副作用
UNKNOWN_EXE_RECOMMENDED = "snapshot_first"  # 先快照为推荐按钮

# 启动超时（设计规格，未真机调参）：QEMU TCG 慢，桌面判据
# 先给 15 分钟上限，超时明示失败不无限转圈。
BOOT_TIMEOUT_SECONDS = 900


# ------------------------------------------------------------ 引擎选择
class GuestArch(Enum):
    X86 = "x86"
    X64 = "x64"
    ARM64 = "arm64"


class Engine(Enum):
    # 与 safety.Engine 同名同值，移植时共用一份枚举
    NATIVE_ARM64_VM = "native_arm64_vm"  # Root+硬件虚拟化 Win ARM64
    QEMU_X86 = "qemu_x86"                # 免 Root QEMU 真 Windows
    WINE_AUX = "wine_aux"                # Wine 辅助，无桌面/内核


ENGINE_DRIVER_NOTE = {
    Engine.NATIVE_ARM64_VM: "原生引擎仅承诺已实测的 ARM64 驱动",
    Engine.QEMU_X86: "完整驱动归真虚拟机（x86/x64 内核驱动可装）",
    Engine.WINE_AUX: "Wine 无内核与驱动层，不承诺任何驱动",
}

QEMU_BINARY = {
    GuestArch.X86: "qemu-system-i386",
    GuestArch.X64: "qemu-system-x86_64",
    GuestArch.ARM64: "qemu-system-aarch64",
}


@dataclass(frozen=True)
class HostCapability:
    """平台层探测注入；None=没探出来（不许当可用）。"""
    root_available: bool | None = None
    hw_virt_available: bool | None = None
    qemu_available: bool | None = None

    @property
    def native_vm_available(self) -> bool:
        return self.root_available is True \
            and self.hw_virt_available is True


@dataclass(frozen=True)
class EngineDecision:
    engine: Engine | None          # None=当前条件无引擎可进桌面
    experimental: bool = False     # x64 档实验标展示
    badge: str = ""                # 首页卡徽章文案（""=不展示）
    reason: str = ""               # 人话原因，置灰/拦截时直接展示
    driver_note: str = ""
    fallback: Engine | None = None             # 可回退到的引擎
    fallback_requires_confirmation: bool = False  # 回退不静默


def _native_block_reason(host: HostCapability) -> str:
    if host.root_available is None or host.hw_virt_available is None:
        return "原生引擎条件未核实（Root/硬件虚拟化没探出来），不假装可用"
    if not host.root_available and not host.hw_virt_available:
        return "原生引擎需要 Root 和硬件虚拟化，当前都没有"
    if not host.root_available:
        return "原生引擎需要 Root，当前未开启（免 Root 请走 QEMU）"
    return "原生引擎需要硬件虚拟化，当前设备未提供"


def select_engine(host: HostCapability, guest_arch: GuestArch,
                  preferred: Engine | None = None) -> EngineDecision:
    """为「进入桌面」选引擎；不可用明示原因，绝不静默换引擎。"""
    if preferred is Engine.WINE_AUX:
        return EngineDecision(
            None, reason="Wine 是单程序兼容层，没有 Windows 桌面，"
                         "不能用它进入桌面",
            driver_note=ENGINE_DRIVER_NOTE[Engine.WINE_AUX])
    if guest_arch is GuestArch.ARM64:
        if preferred is Engine.QEMU_X86:
            return EngineDecision(
                None, reason="ARM64 镜像不能用 x86 引擎启动，"
                             "请选原生引擎或换 x86/x64 镜像",
                fallback=Engine.NATIVE_ARM64_VM
                if host.native_vm_available else None,
                fallback_requires_confirmation=True)
        if host.native_vm_available:
            return EngineDecision(
                Engine.NATIVE_ARM64_VM, badge="原生 · 推荐",
                reason="Root+硬件虚拟化齐备，ARM64 近原生运行",
                driver_note=ENGINE_DRIVER_NOTE[Engine.NATIVE_ARM64_VM])
        return EngineDecision(
            None, reason=_native_block_reason(host)
            + "；ARM64 镜像暂无免 Root 路径，可改装 x86/x64 镜像走 QEMU",
            driver_note=ENGINE_DRIVER_NOTE[Engine.NATIVE_ARM64_VM])
    # x86 / x64 客户机：免 Root QEMU 真虚拟机
    experimental = guest_arch is GuestArch.X64
    if preferred is Engine.NATIVE_ARM64_VM:
        return EngineDecision(
            None, experimental=experimental,
            reason="原生引擎只跑 ARM64 镜像，x86/x64 镜像请走 QEMU",
            fallback=Engine.QEMU_X86,
            fallback_requires_confirmation=True,
            driver_note=ENGINE_DRIVER_NOTE[Engine.QEMU_X86])
    if host.qemu_available is not True:
        reason = ("QEMU 引擎未核实（没探出来），不假装可用"
                  if host.qemu_available is None
                  else "QEMU 引擎包未就绪，先在设置里完成引擎准备")
        return EngineDecision(None, experimental=experimental,
                              reason=reason,
                              driver_note=ENGINE_DRIVER_NOTE[Engine.QEMU_X86])
    return EngineDecision(
        Engine.QEMU_X86, experimental=experimental,
        badge="实验" if experimental else "",
        reason=("x64 客户机为实验档：能进桌面但慢，性能不作承诺"
                if experimental else
                "免 Root QEMU 真虚拟机，驱动完整、速度偏慢"),
        driver_note=ENGINE_DRIVER_NOTE[Engine.QEMU_X86])


# ------------------------------------------------------------ 虚拟机配置
def _check_path(name: str, path: str) -> None:
    if not path or not path.strip():
        raise ValueError(f"{name}路径不能为空")
    # 逗号是 QEMU -drive 选项分隔符，换行会污染日志/参数，一律拒绝
    if "," in path or "\n" in path or "\r" in path:
        raise ValueError(f"{name}路径含非法字符（逗号/换行）: {path!r}")


@dataclass(frozen=True)
class VmProfile:
    """一台 Windows 的启动配置（首页镜像卡对应一条）。"""
    vm_id: str
    name: str
    guest_arch: GuestArch
    disk_path: str                      # qcow2 系统盘（disks/ 下）
    iso_path: str = ""                  # 非空=安装模式挂官方 ISO
    vcpus: int = 4
    ram_gib: int = 4
    display_width: int = 1920
    display_height: int = 1080
    network_nat: bool = True            # 默认 NAT 开箱上网
    audio: bool = True
    usb_passthrough: bool = True        # 预留 xhci，设备运行时 QMP 加

    def __post_init__(self):
        if not self.vm_id.strip() or not self.name.strip():
            raise ValueError("vm_id 与名称不能为空")
        _check_path("系统盘", self.disk_path)
        if self.iso_path:
            _check_path("镜像", self.iso_path)
            if not self.iso_path.lower().endswith(".iso"):
                raise ValueError("安装镜像必须是 .iso 文件")
        if not 1 <= self.vcpus <= 16:
            raise ValueError(f"vCPU 数异常: {self.vcpus}")
        if not 1 <= self.ram_gib <= 32:
            raise ValueError(f"客户机内存异常: {self.ram_gib} GiB")
        if not (640 <= self.display_width <= 3840
                and 480 <= self.display_height <= 2160):
            raise ValueError("显示分辨率超出支持范围")

    @property
    def install_mode(self) -> bool:
        return bool(self.iso_path)


@dataclass(frozen=True)
class LaunchPlan:
    """可直接 exec 的启动计划（argv 列表，不经 shell）。"""
    engine: Engine
    argv: tuple
    experimental: bool
    warnings: tuple = ()
    qmp_socket_path: str = ""

    def shell_preview(self) -> str:
        """仅供日志/诊断展示，执行必须用 argv 本身。"""
        return " ".join(shlex.quote(a) for a in self.argv)


def build_launch_plan(profile: VmProfile, decision: EngineDecision,
                      qmp_socket_path: str = "",
                      display_backend: str = "none") -> LaunchPlan:
    """按引擎生成 QEMU argv；引擎不可用时拒绝生成，不给假命令。"""
    if decision.engine is None:
        raise ValueError("引擎不可用，不能生成启动命令: " + decision.reason)
    if decision.engine is Engine.WINE_AUX:
        raise ValueError("Wine 无桌面，不生成进入桌面命令")
    if qmp_socket_path:
        _check_path("QMP socket", qmp_socket_path)
    warnings = []
    argv = [QEMU_BINARY[profile.guest_arch]]
    if decision.engine is Engine.NATIVE_ARM64_VM:
        argv += ["-machine", "virt", "-accel", "kvm", "-cpu", "host"]
    else:
        argv += ["-machine", "q35", "-accel", "tcg,thread=multi",
                 "-cpu", "qemu64" if profile.guest_arch is GuestArch.X64
                 else "qemu32"]
        warnings.append("QEMU 软件模拟明显慢于真机，属预期表现")
        if decision.experimental:
            warnings.append("x64 实验档：兼容与性能均不作承诺")
    argv += ["-smp", str(profile.vcpus), "-m", f"{profile.ram_gib}G"]
    # 存储走 IDE 兼容路径：virtio 盘要先注入驱动，属后续优化，
    # 最小启动链先保证官方镜像无人值守能装（storage/ 口径）。
    argv += ["-drive", f"file={profile.disk_path},format=qcow2,"
                       "if=ide,index=0,media=disk"]
    if profile.install_mode:
        argv += ["-drive", f"file={profile.iso_path},format=raw,"
                           "if=ide,index=2,media=cdrom,readonly=on",
                 "-boot", "order=d,menu=off"]
        warnings.append("安装模式：从官方镜像启动，装完请移除镜像再进桌面")
    else:
        argv += ["-boot", "order=c,menu=off"]
    argv += ["-vga", "std",
             "-device", "usb-tablet,id=input-tablet"]
    if profile.usb_passthrough:
        # 只预留控制器；真机设备运行时经 QMP getfd+device_add
        # fdname 直通动态加入，不在 argv 写死（usb/ 口径）。
        argv += ["-device", "qemu-xhci,id=xhci"]
    if profile.network_nat:
        argv += ["-netdev", "user,id=net0",
                 "-device", "e1000,netdev=net0"]
    else:
        warnings.append("已选择断网：Windows 内无网络")
    if profile.audio:
        argv += ["-audiodev", "none,id=snd0",
                 "-device", "ich9-intel-hda",
                 "-device", "hda-output,audiodev=snd0"]
    if qmp_socket_path:
        argv += ["-qmp", f"unix:{qmp_socket_path},server=on,wait=off"]
    argv += ["-display", display_backend]
    return LaunchPlan(engine=decision.engine, argv=tuple(argv),
                      experimental=decision.experimental,
                      warnings=tuple(warnings),
                      qmp_socket_path=qmp_socket_path)


# ------------------------------------------------------------ 启动前检查
@dataclass(frozen=True)
class PreflightInput:
    """平台层注入的事实；None=没探出来，不许当通过。"""
    disk_exists: bool | None = None
    iso_exists: bool | None = None
    host_ram_gib: int = 0
    free_storage_gib: int = 0


@dataclass(frozen=True)
class Blocker:
    reason: str    # 人话原因，首页按钮置灰时直接展示
    action: str    # 用户下一步能做什么


@dataclass(frozen=True)
class PreflightReport:
    can_launch: bool
    blockers: tuple = ()   # tuple[Blocker]
    warnings: tuple = ()

    @property
    def grey_reason(self) -> str:
        return self.blockers[0].reason if self.blockers else ""


def run_preflight(profile: VmProfile, decision: EngineDecision,
                  facts: PreflightInput) -> PreflightReport:
    blockers, warnings = [], []
    if decision.engine is None:
        blockers.append(Blocker(decision.reason,
                                "按提示换镜像或补齐引擎条件"))
    if facts.disk_exists is not True:
        blockers.append(Blocker(
            "系统盘未核实（没探出来），不假装能启动"
            if facts.disk_exists is None else "系统盘文件不存在",
            "在首页重新创建或导入系统盘"))
    if profile.install_mode and facts.iso_exists is not True:
        blockers.append(Blocker(
            "安装镜像未核实（没探出来），不假装能启动"
            if facts.iso_exists is None else "安装镜像文件不存在",
            "从微软官方重新下载或导入镜像"))
    if facts.host_ram_gib > 0:
        # 宿主至少留 4 GiB（storage/ 口径），不够就拦下明示
        if profile.ram_gib > facts.host_ram_gib - 4:
            blockers.append(Blocker(
                f"客户机内存 {profile.ram_gib} GiB 超出可用额度"
                f"（手机 {facts.host_ram_gib} GiB 须给系统留 4 GiB）",
                "在设置里调低客户机内存或关掉后台大应用"))
    else:
        warnings.append("手机内存未核实，启动后可能被系统杀进程")
    if facts.free_storage_gib and facts.free_storage_gib < 2:
        blockers.append(Blocker("手机可用空间不足 2 GiB，Windows 写入会失败",
                                "先清理空间再进入桌面"))
    warnings.extend(decision.reason for _ in [0] if decision.experimental)
    return PreflightReport(can_launch=not blockers,
                           blockers=tuple(blockers),
                           warnings=tuple(warnings))


# ------------------------------------------------------------ 启动状态机
class LaunchState(Enum):
    IDLE = "idle"                    # 首页，未启动
    PREFLIGHT = "preflight"          # 启动前检查中
    STARTING = "starting"            # 进程已拉起，未见画面
    BOOTING = "booting"              # Windows 启动中
    DESKTOP = "desktop"              # 已进桌面
    SHUTTING_DOWN = "shutting_down"  # 关机中
    STOPPED = "stopped"              # 已停止（正常关机/进程退出）
    FAILED = "failed"                # 失败停原地明示


class LaunchSession:
    """一次「进入桌面」会话；非法跳转抛错，不静默吞状态。"""

    def __init__(self, boot_timeout_seconds: int = BOOT_TIMEOUT_SECONDS):
        if boot_timeout_seconds <= 0:
            raise ValueError("启动超时必须为正数")
        self.state = LaunchState.IDLE
        self.boot_timeout_seconds = boot_timeout_seconds
        self.pid: int | None = None
        self.failure_reason = ""
        self._started_at: float | None = None

    # -- 展示口径
    @property
    def input_button_visible(self) -> bool:
        """输入悬浮钮只进 Windows 桌面后显示。"""
        return self.state is LaunchState.DESKTOP

    @property
    def surface(self) -> str:
        """当前画面：桌面内为 windows_desktop，其余回首页。"""
        return "windows_desktop" if self.state is LaunchState.DESKTOP \
            else "home"

    @property
    def busy(self) -> bool:
        return self.state in (LaunchState.PREFLIGHT, LaunchState.STARTING,
                              LaunchState.BOOTING,
                              LaunchState.SHUTTING_DOWN)

    def _require(self, *states: LaunchState, action: str) -> None:
        if self.state not in states:
            raise ValueError(f"{action} 时状态应为 "
                             f"{[s.value for s in states]}，"
                             f"当前 {self.state.value}")

    # -- 状态流转
    def begin_preflight(self) -> None:
        self._require(LaunchState.IDLE, LaunchState.STOPPED,
                      LaunchState.FAILED, action="开始启动前检查")
        self.state = LaunchState.PREFLIGHT
        self.failure_reason = ""
        self.pid = None

    def preflight_failed(self, reason: str) -> None:
        self._require(LaunchState.PREFLIGHT, action="检查失败")
        self.state = LaunchState.FAILED
        self.failure_reason = reason or "启动前检查未通过"

    def process_started(self, pid: int, now: float) -> None:
        self._require(LaunchState.PREFLIGHT, action="进程拉起")
        if pid <= 0:
            raise ValueError(f"进程 pid 异常: {pid}")
        self.pid = pid
        self._started_at = now
        self.state = LaunchState.STARTING

    def boot_screen_seen(self) -> None:
        self._require(LaunchState.STARTING, action="见到启动画面")
        self.state = LaunchState.BOOTING

    def desktop_reached(self) -> None:
        self._require(LaunchState.STARTING, LaunchState.BOOTING,
                      action="进入桌面")
        self.state = LaunchState.DESKTOP

    def request_shutdown(self) -> None:
        self._require(LaunchState.DESKTOP, LaunchState.BOOTING,
                      LaunchState.STARTING, action="请求关机")
        self.state = LaunchState.SHUTTING_DOWN

    def process_exited(self, exit_code: int) -> None:
        self._require(LaunchState.STARTING, LaunchState.BOOTING,
                      LaunchState.DESKTOP, LaunchState.SHUTTING_DOWN,
                      action="进程退出")
        if exit_code == 0 and self.state in (LaunchState.DESKTOP,
                                             LaunchState.SHUTTING_DOWN):
            self.state = LaunchState.STOPPED
        elif exit_code == 0:
            self.state = LaunchState.FAILED
            self.failure_reason = "Windows 在进桌面之前就退出了，未假装成功"
        else:
            self.state = LaunchState.FAILED
            self.failure_reason = f"引擎进程异常退出（退出码 {exit_code}）"
        self.pid = None

    def fail(self, reason: str) -> None:
        self._require(LaunchState.PREFLIGHT, LaunchState.STARTING,
                      LaunchState.BOOTING, LaunchState.DESKTOP,
                      LaunchState.SHUTTING_DOWN, action="标记失败")
        self.state = LaunchState.FAILED
        self.failure_reason = reason or "启动失败"
        self.pid = None

    def check_timeout(self, now: float) -> bool:
        """启动超时判定；超时转 FAILED 并返回 True。"""
        if self.state not in (LaunchState.STARTING, LaunchState.BOOTING):
            return False
        if self._started_at is None:
            return False
        if now - self._started_at > self.boot_timeout_seconds:
            self.state = LaunchState.FAILED
            self.failure_reason = (
                f"超过 {self.boot_timeout_seconds // 60} 分钟还没进桌面，"
                "已停止等待（可重试或换轻量镜像）")
            self.pid = None
            return True
        return False

    def reset(self) -> None:
        self._require(LaunchState.STOPPED, LaunchState.FAILED,
                      LaunchState.IDLE, action="重置会话")
        self.state = LaunchState.IDLE
        self.pid = None
        self.failure_reason = ""
        self._started_at = None


# ------------------------------------------------------------ 首页视图模型
@dataclass(frozen=True)
class HomeView:
    pages: tuple = UI_PAGES
    primary_label: str = "进入桌面"
    primary_enabled: bool = False
    grey_reason: str = ""        # 置灰必须写原因
    badge: str = ""              # x64 实验标等
    status_text: str = ""
    input_button_visible: bool = False


def home_view(profile: VmProfile | None, decision: EngineDecision | None,
              preflight: PreflightReport | None,
              session: LaunchSession) -> HomeView:
    """首页主按钮与状态文案；只有首页/设置两页，无刷机入口。"""
    if session.state is LaunchState.DESKTOP:
        return HomeView(primary_label="已在桌面", primary_enabled=False,
                        status_text="Windows 运行中",
                        input_button_visible=True)
    if session.busy:
        label = {LaunchState.PREFLIGHT: "检查中…",
                 LaunchState.STARTING: "启动中…",
                 LaunchState.BOOTING: "Windows 启动中…",
                 LaunchState.SHUTTING_DOWN: "关机中…"}[session.state]
        return HomeView(primary_label=label, primary_enabled=False,
                        grey_reason="正在处理，请稍等",
                        status_text=label)
    if profile is None:
        return HomeView(primary_enabled=False,
                        grey_reason="还没有 Windows，先选镜像安装",
                        status_text="未安装")
    badge = decision.badge if decision else ""
    if session.state is LaunchState.FAILED:
        return HomeView(primary_label="重试进入桌面",
                        primary_enabled=bool(preflight
                                             and preflight.can_launch),
                        grey_reason=(preflight.grey_reason
                                     if preflight and not preflight.can_launch
                                     else ""),
                        badge=badge,
                        status_text=session.failure_reason)
    if preflight is None or not preflight.can_launch:
        return HomeView(primary_enabled=False,
                        grey_reason=(preflight.grey_reason if preflight
                                     else "启动条件未核实"),
                        badge=badge, status_text="暂不能启动")
    return HomeView(primary_enabled=True, badge=badge,
                    status_text=f"{profile.name} 就绪")
