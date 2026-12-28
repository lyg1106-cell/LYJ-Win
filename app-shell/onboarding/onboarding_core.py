#!/usr/bin/env python3
"""栖境Win 首次启动引导核心逻辑原型（纯逻辑，未真机验证）。

Python 原型（纯标准库），与 app-shell 现有模块一致；无平台
调用、不下载、不碰真实文件，设备探测结果/时间戳由调用方
注入，移植 Kotlin 时按类/枚举 1:1 翻译（见 README 对照表）。

对应口径（2026-12-28 定）：
- UI 只留首页+设置两页；首次引导挂在首页流程内，不新增
  Tab/页面。刷机等功能不放明面，引导里不出现工具箱入口。
- 体检不通过对应卡置灰并写原因（Iggy P0 补设计）：架构/
  内存/存储是硬门槛，Root/硬件虚拟化只决定原生引擎卡
  是否可用（免 Root 优先，QEMU 路不因无 Root 置灰），
  无网络只置灰「下载镜像」，本地导入照常可用。
- 引导链：体检→选镜像→下载/导入→建盘→驱动注入→首启→
  进桌面；每步可中断，checkpoint 落盘后冷启动恢复到
  中断步；失败明示回退动作，不留半成品冒充完成。
- 与 image/ 口径一致：镜像官方拉取不打包、x64 实验标、
  镜像与系统盘分离；与 safety/ 一致：未知 exe 提醒默认
  焦点「取消」、先快照为推荐；与 lifecycle/ 一致：被杀/
  中断回来给恢复决策，不静默假装没事；与 input/ 一致：
  输入悬浮钮只进 Windows 桌面后显示，引导/首页/设置不显。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

_GIB = 1024 ** 3

# 体检阈值（设计规格，未真机调参）
RAM_FAIL_BYTES = 4 * _GIB        # 低于此真 Windows 跑不起来
RAM_WARN_BYTES = 6 * _GIB        # 够跑但要关后台/选轻量版本
STORAGE_FAIL_BYTES = 16 * _GIB   # 系统盘下限（storage/ 口径）
STORAGE_WARN_BYTES = 32 * _GIB   # ISO+系统盘+快照余量偏紧

# 两页 UI 与安全口径常量（与 ui/safety/input 模块同源口径）
UI_PAGES = ("home", "settings")
UNKNOWN_EXE_DEFAULT_FOCUS = "cancel"        # 默认焦点取消，零副作用
UNKNOWN_EXE_RECOMMENDED = "snapshot_first"  # 先快照为推荐按钮


# ------------------------------------------------------------ 体检判定
class CheckItem(Enum):
    ARCH = "arch"            # CPU 架构/ABI
    MEMORY = "memory"        # 总内存
    STORAGE = "storage"      # 可用存储
    ROOT = "root"            # Root 可用性（非硬门槛）
    HW_VIRT = "hw_virt"      # 硬件虚拟化（非硬门槛）
    NETWORK = "network"      # 网络（只影响下载）


class CheckStatus(Enum):
    PASS = "pass"
    WARN = "warn"        # 能继续，但明示代价/限制
    FAIL = "fail"        # 硬门槛不过，对应卡置灰
    UNKNOWN = "unknown"  # 平台层没探出来，明示未核实不假装通过


@dataclass(frozen=True)
class DeviceProbe:
    """平台层探测结果注入；None=没探出来（不许当通过）。"""
    abi: str = ""                       # 如 arm64-v8a / armeabi-v7a
    total_ram_bytes: int = 0
    free_storage_bytes: int = 0
    root_available: bool | None = None
    hw_virt_available: bool | None = None
    network_available: bool | None = None


@dataclass(frozen=True)
class CheckResult:
    item: CheckItem
    status: CheckStatus
    reason: str          # 人话原因，置灰时直接展示在卡上
    action: str = ""     # 用户下一步能做什么（""=无需动作）


class EngineOption(Enum):
    # 与 safety.Engine 同名同值，移植时共用一份枚举
    NATIVE_ARM64_VM = "native_arm64_vm"
    QEMU_X86 = "qemu_x86"
    WINE_AUX = "wine_aux"  # 三引擎统一口径；Wine 无桌面，不出引擎卡


@dataclass(frozen=True)
class EngineCard:
    """首页引擎/版本卡：置灰必须写原因，不许只灰不说。"""
    engine: EngineOption
    enabled: bool
    grey_reason: str = ""        # enabled 时为空
    experimental: bool = False   # x64/QEMU 档实验标展示
    recommended: bool = False
    note: str = ""


@dataclass(frozen=True)
class HealthReport:
    checks: tuple                # tuple[CheckResult]，六项齐全
    cards: tuple                 # tuple[EngineCard]
    can_proceed: bool            # 至少一条引擎路能走
    download_enabled: bool       # 无网络只置灰下载
    import_enabled: bool         # 本地导入不依赖网络
    summary: str

    def check(self, item: CheckItem) -> CheckResult:
        return next(c for c in self.checks if c.item is item)

    def card(self, engine: EngineOption) -> EngineCard:
        return next(c for c in self.cards if c.engine is engine)


def _arch_check(abi: str) -> CheckResult:
    a = (abi or "").lower()
    if "arm64" in a or "aarch64" in a:
        return CheckResult(CheckItem.ARCH, CheckStatus.PASS,
                           "64 位 ARM 处理器，两条引擎路都可评估")
    if "x86_64" in a or "amd64" in a:
        return CheckResult(CheckItem.ARCH, CheckStatus.WARN,
                           "x86_64 设备（多为模拟器/平板），原生 ARM64 "
                           "引擎不可用，QEMU 路可评估",
                           "真机体验以 ARM64 手机为准")
    if a:
        return CheckResult(CheckItem.ARCH, CheckStatus.FAIL,
                           f"架构 {abi} 不支持：需要 64 位 ARM 设备",
                           "换一台 arm64-v8a 设备再装")
    return CheckResult(CheckItem.ARCH, CheckStatus.UNKNOWN,
                       "没探出处理器架构，未核实",
                       "重启应用重新体检；仍探不出先别继续")


def _memory_check(ram: int) -> CheckResult:
    if ram <= 0:
        return CheckResult(CheckItem.MEMORY, CheckStatus.UNKNOWN,
                           "没探出总内存，未核实", "重启应用重新体检")
    gib = ram / _GIB
    if ram < RAM_FAIL_BYTES:
        return CheckResult(CheckItem.MEMORY, CheckStatus.FAIL,
                           f"内存 {gib:.0f}GB 太小，真 Windows 跑不起来"
                           "（至少 4GB）", "换内存更大的设备")
    if ram < RAM_WARN_BYTES:
        return CheckResult(CheckItem.MEMORY, CheckStatus.WARN,
                           f"内存 {gib:.0f}GB 偏紧，建议选轻量版本"
                           "（Win10 LTSC/x86），用时关后台应用")
    return CheckResult(CheckItem.MEMORY, CheckStatus.PASS,
                       f"内存 {gib:.0f}GB，够跑真 Windows")


def _storage_check(free: int) -> CheckResult:
    if free <= 0:
        return CheckResult(CheckItem.STORAGE, CheckStatus.UNKNOWN,
                           "没探出可用存储，未核实", "重启应用重新体检")
    gib = free / _GIB
    if free < STORAGE_FAIL_BYTES:
        return CheckResult(CheckItem.STORAGE, CheckStatus.FAIL,
                           f"可用空间 {gib:.0f}GB 不够建系统盘"
                           "（至少预留 16GB）",
                           "清理空间后重新体检")
    if free < STORAGE_WARN_BYTES:
        return CheckResult(CheckItem.STORAGE, CheckStatus.WARN,
                           f"可用空间 {gib:.0f}GB 偏紧，镜像+系统盘+"
                           "快照余量有限，装完建议删 ISO 省空间")
    return CheckResult(CheckItem.STORAGE, CheckStatus.PASS,
                       f"可用空间 {gib:.0f}GB，够镜像与系统盘")


def _root_check(root: bool | None) -> CheckResult:
    if root is True:
        return CheckResult(CheckItem.ROOT, CheckStatus.PASS,
                           "已 Root，原生虚拟机路可评估（仍需硬件虚拟化）")
    if root is False:
        return CheckResult(CheckItem.ROOT, CheckStatus.WARN,
                           "未 Root：走免 Root 的 QEMU 真 Windows 路，"
                           "不用为装 Windows 去 Root")
    return CheckResult(CheckItem.ROOT, CheckStatus.UNKNOWN,
                       "Root 状态未核实：按免 Root 路走，不影响继续")


def _virt_check(virt: bool | None) -> CheckResult:
    if virt is True:
        return CheckResult(CheckItem.HW_VIRT, CheckStatus.PASS,
                           "硬件虚拟化可用，原生引擎近原生性能")
    if virt is False:
        return CheckResult(CheckItem.HW_VIRT, CheckStatus.WARN,
                           "硬件虚拟化不可用：原生引擎置灰，"
                           "QEMU 模拟路照常（慢，实验标）")
    return CheckResult(CheckItem.HW_VIRT, CheckStatus.UNKNOWN,
                       "硬件虚拟化未核实：原生引擎先置灰，"
                       "QEMU 路照常继续")


def _network_check(net: bool | None) -> CheckResult:
    if net is True:
        return CheckResult(CheckItem.NETWORK, CheckStatus.PASS,
                           "有网络，可从微软官方下载镜像")
    if net is False:
        return CheckResult(CheckItem.NETWORK, CheckStatus.WARN,
                           "无网络：「下载镜像」置灰，"
                           "可先导入自备 ISO 继续",
                           "联网后可再下载官方镜像")
    return CheckResult(CheckItem.NETWORK, CheckStatus.UNKNOWN,
                       "网络状态未核实：下载前会再确认，导入不受影响")


def run_health_check(probe: DeviceProbe) -> HealthReport:
    """六项体检→引擎卡置灰判定。硬门槛只有架构/内存/存储。"""
    checks = (_arch_check(probe.abi), _memory_check(probe.total_ram_bytes),
              _storage_check(probe.free_storage_bytes),
              _root_check(probe.root_available),
              _virt_check(probe.hw_virt_available),
              _network_check(probe.network_available))
    by = {c.item: c for c in checks}
    hard_fail = [c for c in checks if c.status is CheckStatus.FAIL]
    arch_unknown = by[CheckItem.ARCH].status is CheckStatus.UNKNOWN

    # 原生卡：arm64 + Root + 硬件虚拟化三者齐，缺一置灰写清缺什么
    native_missing = []
    if by[CheckItem.ARCH].status is not CheckStatus.PASS:
        native_missing.append("需要 64 位 ARM 设备")
    if probe.root_available is not True:
        native_missing.append("需要 Root" if probe.root_available is False
                              else "Root 状态未核实")
    if probe.hw_virt_available is not True:
        native_missing.append("硬件虚拟化不可用"
                              if probe.hw_virt_available is False
                              else "硬件虚拟化未核实")
    if hard_fail:
        native_missing.append("先解决体检硬门槛：" +
                              "；".join(c.reason for c in hard_fail))
    native = EngineCard(
        EngineOption.NATIVE_ARM64_VM, enabled=not native_missing,
        grey_reason="；".join(native_missing),
        recommended=not native_missing,
        note="推荐档：Win11 ARM64 近原生性能；驱动仅承诺已实测的 ARM64 驱动")

    # QEMU 卡：免 Root 优先路，只被硬门槛/架构未知拦
    qemu_missing = []
    if arch_unknown:
        qemu_missing.append("架构未核实，重新体检后再选")
    if hard_fail:
        qemu_missing.append("先解决体检硬门槛：" +
                            "；".join(c.reason for c in hard_fail))
    qemu = EngineCard(
        EngineOption.QEMU_X86, enabled=not qemu_missing,
        grey_reason="；".join(qemu_missing), experimental=True,
        recommended=bool(native_missing) and not qemu_missing,
        note="实验：免 Root QEMU 真 Windows，慢；完整驱动归真虚拟机，"
             "x86/x64 内核驱动可装")

    cards = (native, qemu)
    can = any(c.enabled for c in cards)
    download = can and probe.network_available is True
    if not can:
        summary = "体检没通过：" + "；".join(
            c.reason for c in hard_fail or checks
            if c.status in (CheckStatus.FAIL, CheckStatus.UNKNOWN))
    elif native.enabled:
        summary = "体检通过：推荐原生 ARM64 引擎，QEMU 路作备选"
    else:
        summary = ("体检通过：走免 Root QEMU 真 Windows（实验标，慢）；"
                   "原生引擎置灰原因见卡片")
    return HealthReport(checks=checks, cards=cards, can_proceed=can,
                        download_enabled=download, import_enabled=can,
                        summary=summary)


# ------------------------------------------------------------ 引导状态机
class Step(Enum):
    HEALTH = "health"              # 体检
    CHOOSE_IMAGE = "choose_image"  # 选镜像（版本/引擎/来源）
    ACQUIRE_IMAGE = "acquire_image"  # 下载或导入镜像
    CREATE_DISK = "create_disk"    # 建虚拟磁盘
    INJECT_DRIVERS = "inject_drivers"  # 驱动注入（virtio 等）
    FIRST_BOOT = "first_boot"      # 首启装系统
    DESKTOP = "desktop"            # 进 Windows 桌面（完成）


STEP_ORDER = tuple(Step)
STEP_LABEL = {
    Step.HEALTH: "体检", Step.CHOOSE_IMAGE: "选镜像",
    Step.ACQUIRE_IMAGE: "下载/导入镜像", Step.CREATE_DISK: "建系统盘",
    Step.INJECT_DRIVERS: "注入驱动", Step.FIRST_BOOT: "首次启动装系统",
    Step.DESKTOP: "进入 Windows 桌面",
}
# 每步失败回退动作（明示给用户，不静默、不留半成品冒充完成）
STEP_ROLLBACK = {
    Step.HEALTH: "停在体检页，置灰卡写原因；解决后重新体检，不进下一步",
    Step.CHOOSE_IMAGE: "回到选镜像，已下载/已导入的镜像保留不动",
    Step.ACQUIRE_IMAGE: "保留已下部分可断点续传；导入失败不删用户原 ISO，"
                        "校验不过明示重下/换文件",
    Step.CREATE_DISK: "半成品系统盘标记未完成并删除重建，镜像保留不动",
    Step.INJECT_DRIVERS: "驱动注入可重跑（幂等）；反复失败回退到建盘后"
                          "快照，不带病首启",
    Step.FIRST_BOOT: "系统盘保留，可重试首启；多次失败明示可选重装"
                     "（删系统盘重建，镜像保留）",
    Step.DESKTOP: "已进桌面，无回退；异常走 lifecycle 恢复卡片",
}
# 中断（被杀/关应用）后恢复动作
STEP_RESUME = {
    Step.HEALTH: "重新体检（探测结果不落盘复用）",
    Step.CHOOSE_IMAGE: "回到选镜像，上次选择已保留",
    Step.ACQUIRE_IMAGE: "断点续传下载 / 重新校验导入文件，不从头下",
    Step.CREATE_DISK: "半成品盘删除重建，不接着写半成品",
    Step.INJECT_DRIVERS: "重跑驱动注入（幂等）",
    Step.FIRST_BOOT: "从系统盘继续首启，不重装",
    Step.DESKTOP: "直接回桌面（lifecycle 会话恢复）",
}


class ImageSourceChoice(Enum):
    DOWNLOAD_OFFICIAL = "download_official"  # 微软官方拉取（image/ 口径）
    IMPORT_LOCAL = "import_local"            # 自备 ISO 导入


@dataclass(frozen=True)
class FailureInfo:
    step: Step
    reason: str
    rollback: str        # 明示回退动作
    retryable: bool = True


@dataclass
class OnboardingFlow:
    """引导状态机。平台层每完成一步调 complete_current() 并
    把 to_dict() 落盘；冷启动 from_dict() 恢复中断步。"""
    step: Step = Step.HEALTH
    completed: tuple = ()                 # tuple[Step]
    engine: EngineOption | None = None
    image_source: ImageSourceChoice | None = None
    image_label: str = ""                 # 如 Windows 11 arm64（实验）
    failure: FailureInfo | None = None
    interrupted: bool = False             # 冷启动恢复时置位，明示用户

    # -- 展示口径 ------------------------------------------------
    @property
    def done(self) -> bool:
        return self.step is Step.DESKTOP and Step.DESKTOP in self.completed

    @property
    def progress_percent(self) -> int:
        return round(100 * len(self.completed) / len(STEP_ORDER))

    @property
    def input_button_visible(self) -> bool:
        """输入悬浮钮只进 Windows 桌面后显示（input/ 口径）；
        引导全程、首页、设置均不显示。"""
        return self.done

    def surface_hint(self) -> str:
        if self.done:
            return "已在 Windows 桌面：输入钮显示，可切触摸/鼠标、呼键盘"
        return (f"引导中（{STEP_LABEL[self.step]}），挂在首页流程内，"
                "无新增 Tab；输入钮进桌面后才显示")

    # -- 推进 ----------------------------------------------------
    def select_image(self, engine: EngineOption,
                     source: ImageSourceChoice, label: str,
                     health: HealthReport) -> None:
        """选镜像步登记选择；置灰引擎/无网下载直接拒绝并给原因。"""
        if self.step is not Step.CHOOSE_IMAGE:
            raise ValueError(f"当前在{STEP_LABEL[self.step]}，不能选镜像")
        card = health.card(engine)
        if not card.enabled:
            raise ValueError(f"该引擎卡已置灰：{card.grey_reason}")
        if source is ImageSourceChoice.DOWNLOAD_OFFICIAL \
                and not health.download_enabled:
            raise ValueError("无网络：「下载镜像」已置灰，"
                             "改选导入自备 ISO 或联网后重试")
        self.engine, self.image_source, self.image_label = engine, source, label
        self.failure = None

    def complete_current(self) -> Step:
        """当前步完成→进下一步；桌面步完成即引导结束。"""
        if self.step is Step.CHOOSE_IMAGE and self.engine is None:
            raise ValueError("还没选镜像/引擎，不能进下一步")
        if self.step not in self.completed:
            self.completed = self.completed + (self.step,)
        self.failure = None
        self.interrupted = False
        idx = STEP_ORDER.index(self.step)
        if idx + 1 < len(STEP_ORDER):
            self.step = STEP_ORDER[idx + 1]
        return self.step

    def fail_current(self, reason: str, retryable: bool = True) -> FailureInfo:
        """当前步失败：停在原地明示回退，不跳步、不假装完成。"""
        self.failure = FailureInfo(step=self.step, reason=reason,
                                   rollback=STEP_ROLLBACK[self.step],
                                   retryable=retryable)
        return self.failure

    def retry(self) -> str:
        """失败后重试当前步，返回恢复动作说明。"""
        if self.failure is None:
            raise ValueError("当前没有失败记录，无需重试")
        if not self.failure.retryable:
            raise ValueError(f"此失败不可直接重试：{self.failure.rollback}")
        self.failure = None
        return STEP_RESUME[self.step]

    def back_to(self, step: Step) -> None:
        """回退到已完成步重选（如换镜像）；其后完成标记清除，
        镜像/系统盘文件处置由平台层按 STEP_ROLLBACK 执行。"""
        if step not in self.completed and step is not self.step:
            raise ValueError(f"还没走到{STEP_LABEL[step]}，不能回退到那里")
        keep = STEP_ORDER.index(step)
        self.completed = tuple(s for s in self.completed
                               if STEP_ORDER.index(s) < keep)
        self.step = step
        self.failure = None
        if keep <= STEP_ORDER.index(Step.CHOOSE_IMAGE):
            self.engine = self.image_source = None
            self.image_label = ""

    # -- 中断恢复 --------------------------------------------------
    def checkpoint(self) -> dict:
        """落盘用 checkpoint（平台层存文件/Preferences）。"""
        return {
            "version": 1,
            "step": self.step.value,
            "completed": [s.value for s in self.completed],
            "engine": self.engine.value if self.engine else None,
            "image_source": self.image_source.value if self.image_source else None,
            "image_label": self.image_label,
        }

    @classmethod
    def restore(cls, data: dict) -> "OnboardingFlow":
        """冷启动恢复：回到中断步并置 interrupted 明示用户；
        checkpoint 损坏直接抛错，平台层回退到重新体检，
        不许猜状态接着装。"""
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValueError("引导 checkpoint 版本不对，重新体检开始")
        try:
            step = Step(data["step"])
            completed = tuple(Step(s) for s in data.get("completed", []))
            engine = EngineOption(data["engine"]) if data.get("engine") else None
            source = (ImageSourceChoice(data["image_source"])
                      if data.get("image_source") else None)
        except (KeyError, ValueError) as e:
            raise ValueError(f"引导 checkpoint 损坏，重新体检开始：{e}") from e
        # 完成标记必须是从头连续的前缀，否则状态不可信
        expect = STEP_ORDER[:len(completed)]
        if completed != expect:
            raise ValueError("引导 checkpoint 步序不连续，重新体检开始")
        flow = cls(step=step, completed=completed, engine=engine,
                   image_source=source,
                   image_label=data.get("image_label", ""))
        flow.interrupted = not flow.done
        return flow

    def resume_hint(self) -> str:
        if self.done:
            return STEP_RESUME[Step.DESKTOP]
        if self.interrupted:
            return (f"上次引导中断在「{STEP_LABEL[self.step]}」，"
                    f"恢复动作：{STEP_RESUME[self.step]}")
        return f"当前步：{STEP_LABEL[self.step]}"
