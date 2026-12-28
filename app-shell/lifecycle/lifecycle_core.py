#!/usr/bin/env python3
"""栖境Win 后台保活+更新迁移核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块
（input/display/netaudio/storage/safety/feedback）一致，先把
后台状态机与更新/迁移判定跑通自测；无平台调用、时间戳与
空间/哈希结果由调用方注入，移植 Kotlin 时按类/枚举 1:1
翻译（见 README 移植对照表）。

对应口径（2026-12-28 定）：
- UI 只留首页+设置；Windows 会话切后台/锁屏要保活，被系统
  杀掉后回来给恢复卡片，不静默假装没事；电池白名单只
  引导用户去系统设置，不替用户改设置。
- 应用更新保留镜像/设置（数据与程序分离），更新前先校验
  签名与哈希，校验不过拦截不装；更新失败回滚到旧版，
  不许静默覆盖、不许把镜像弄丢。
- 镜像导出/导入带清单+哈希校验，哈希不符拦截；空间不足
  中断后可恢复续传/重试，不留半成品冒充完成。

本模块只做判定与状态机，不起前台服务、不装 APK、不拷
文件、不算哈希，未真机验证；存活/被杀/空间/校验结果由
平台层注入。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_GIB = 1024 ** 3

# 保活承诺口径：只承诺实测档位，未实测不许对外承诺时长
SURVIVAL_TIERS_MINUTES = (1, 10, 30, 60)
# 更新/导入预留空间：包体+解压+回滚副本，低于此拦截
UPDATE_SPACE_RESERVE_BYTES = 1 * _GIB
# 导入镜像预留：镜像实际占用外再留快照/临时余量
IMPORT_SPACE_RESERVE_BYTES = 2 * _GIB


def _valid_sha256(value: str) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.match(value))


# ------------------------------------------------------------ 后台状态机
class SessionPhase(Enum):
    IDLE = "idle"                    # 没在跑 Windows
    FOREGROUND = "foreground"        # Windows 前台运行
    BACKGROUND = "background"        # 切后台，保活中
    SCREEN_LOCKED = "screen_locked"  # 锁屏，保活中
    KILLED = "killed"                # 被系统杀掉，待恢复决策
    RECOVERING = "recovering"        # 正在恢复会话


class LifecycleEvent(Enum):
    START_SESSION = "start_session"
    APP_BACKGROUND = "app_background"
    APP_FOREGROUND = "app_foreground"
    SCREEN_OFF = "screen_off"
    SCREEN_ON = "screen_on"
    PROCESS_KILLED = "process_killed"      # 平台层发现进程没了/冷启动带未关会话标记
    RECOVERY_ACCEPTED = "recovery_accepted"
    RECOVERY_DECLINED = "recovery_declined"
    SESSION_STOPPED = "session_stopped"    # 用户主动关 Windows


class RecoveryAction(Enum):
    NONE = "none"
    RESUME_SESSION = "resume_session"        # 会话还活着，直接回去
    SHOW_RECOVERY_CARD = "show_recovery_card"  # 被杀，给恢复卡片让用户选
    RESTART_FROM_IMAGE = "restart_from_image"  # 从镜像重新开机
    DISCARD_AND_IDLE = "discard_and_idle"    # 用户放弃恢复


@dataclass(frozen=True)
class SessionSnapshot:
    """切后台/锁屏/被杀时要留住的会话状态（平台层持久化）。"""
    image_id: str
    engine: str
    started_at: int          # epoch 秒，调用方注入
    guest_dirty: bool        # 客户机有未落盘写入（被杀恢复要提示磁盘检查）
    has_snapshot: bool       # 有可用快照可回滚
    download_in_progress: bool = False  # 后台下载中（保活理由更强）

    def __post_init__(self):
        if not self.image_id:
            raise ValueError("image_id 不能为空")
        if not self.engine:
            raise ValueError("engine 不能为空")


@dataclass(frozen=True)
class Transition:
    phase: SessionPhase
    action: RecoveryAction
    keep_alive: bool          # 是否应保持前台服务/保活
    message: str              # 给用户的人话（空=不用提示）
    accepted: bool = True     # False=非法转移被拒，状态不变


# 合法转移表：(当前, 事件) -> (下一, 动作, 保活, 文案)
_TRANSITIONS = {
    (SessionPhase.IDLE, LifecycleEvent.START_SESSION):
        (SessionPhase.FOREGROUND, RecoveryAction.NONE, True, ""),
    (SessionPhase.FOREGROUND, LifecycleEvent.APP_BACKGROUND):
        (SessionPhase.BACKGROUND, RecoveryAction.NONE, True,
         "Windows 已切到后台继续运行"),
    (SessionPhase.BACKGROUND, LifecycleEvent.APP_FOREGROUND):
        (SessionPhase.FOREGROUND, RecoveryAction.RESUME_SESSION, True, ""),
    (SessionPhase.FOREGROUND, LifecycleEvent.SCREEN_OFF):
        (SessionPhase.SCREEN_LOCKED, RecoveryAction.NONE, True, ""),
    (SessionPhase.BACKGROUND, LifecycleEvent.SCREEN_OFF):
        (SessionPhase.SCREEN_LOCKED, RecoveryAction.NONE, True, ""),
    (SessionPhase.SCREEN_LOCKED, LifecycleEvent.SCREEN_ON):
        (SessionPhase.BACKGROUND, RecoveryAction.NONE, True, ""),
    (SessionPhase.SCREEN_LOCKED, LifecycleEvent.APP_FOREGROUND):
        (SessionPhase.FOREGROUND, RecoveryAction.RESUME_SESSION, True, ""),
    (SessionPhase.FOREGROUND, LifecycleEvent.PROCESS_KILLED):
        (SessionPhase.KILLED, RecoveryAction.SHOW_RECOVERY_CARD, False,
         "Windows 会话被系统结束了，可从镜像恢复"),
    (SessionPhase.BACKGROUND, LifecycleEvent.PROCESS_KILLED):
        (SessionPhase.KILLED, RecoveryAction.SHOW_RECOVERY_CARD, False,
         "Windows 会话在后台被系统结束了，可从镜像恢复"),
    (SessionPhase.SCREEN_LOCKED, LifecycleEvent.PROCESS_KILLED):
        (SessionPhase.KILLED, RecoveryAction.SHOW_RECOVERY_CARD, False,
         "Windows 会话在锁屏期间被系统结束了，可从镜像恢复"),
    (SessionPhase.KILLED, LifecycleEvent.RECOVERY_ACCEPTED):
        (SessionPhase.RECOVERING, RecoveryAction.RESTART_FROM_IMAGE, True,
         "正在从镜像恢复 Windows"),
    (SessionPhase.KILLED, LifecycleEvent.RECOVERY_DECLINED):
        (SessionPhase.IDLE, RecoveryAction.DISCARD_AND_IDLE, False, ""),
    (SessionPhase.RECOVERING, LifecycleEvent.START_SESSION):
        (SessionPhase.FOREGROUND, RecoveryAction.NONE, True, ""),
    (SessionPhase.RECOVERING, LifecycleEvent.PROCESS_KILLED):
        (SessionPhase.KILLED, RecoveryAction.SHOW_RECOVERY_CARD, False,
         "恢复中又被系统结束了，可再次恢复"),
}
# 用户主动关机：任何运行态都可回 IDLE，不弹恢复卡片
for _p in (SessionPhase.FOREGROUND, SessionPhase.BACKGROUND,
           SessionPhase.SCREEN_LOCKED, SessionPhase.KILLED,
           SessionPhase.RECOVERING):
    _TRANSITIONS[(_p, LifecycleEvent.SESSION_STOPPED)] = (
        SessionPhase.IDLE, RecoveryAction.NONE, False, "")


class LifecycleMachine:
    """后台/锁屏/被杀状态机。非法转移拒绝且状态不变，明示原因。"""

    def __init__(self, phase: SessionPhase = SessionPhase.IDLE,
                 snapshot: SessionSnapshot | None = None):
        self.phase = phase
        self.snapshot = snapshot
        self.killed_count = 0
        self.last_killed_at: int | None = None

    @property
    def session_active(self) -> bool:
        return self.phase not in (SessionPhase.IDLE,)

    def handle(self, event: LifecycleEvent, now: int = 0,
               snapshot: SessionSnapshot | None = None) -> Transition:
        if snapshot is not None:
            self.snapshot = snapshot
        key = (self.phase, event)
        if key not in _TRANSITIONS:
            return Transition(self.phase, RecoveryAction.NONE,
                              self.phase in (SessionPhase.FOREGROUND,
                                             SessionPhase.BACKGROUND,
                                             SessionPhase.SCREEN_LOCKED,
                                             SessionPhase.RECOVERING),
                              f"当前状态 {self.phase.value} 不能处理 "
                              f"{event.value}，已忽略",
                              accepted=False)
        nxt, action, keep, msg = _TRANSITIONS[key]
        if event is LifecycleEvent.PROCESS_KILLED:
            self.killed_count += 1
            self.last_killed_at = now
        if nxt is SessionPhase.IDLE:
            self.snapshot = None
        self.phase = nxt
        return Transition(nxt, action, keep, msg)


@dataclass(frozen=True)
class RecoveryCard:
    """被杀恢复卡片决策：给用户看什么、能选什么。"""
    show: bool
    title: str
    body: str
    options: tuple[str, ...]     # ("恢复 Windows", "先不恢复") 等
    warn_disk_check: bool        # guest_dirty 时提示开机磁盘检查
    offer_snapshot_rollback: bool
    data_loss_note: str          # 如实说清可能丢什么，不许含糊


def recovery_card(machine: LifecycleMachine) -> RecoveryCard:
    if machine.phase is not SessionPhase.KILLED:
        return RecoveryCard(False, "", "", (), False, False, "")
    snap = machine.snapshot
    dirty = bool(snap and snap.guest_dirty)
    has_snap = bool(snap and snap.has_snapshot)
    options = ["恢复 Windows", "先不恢复"]
    if has_snap:
        options.insert(1, "回滚到快照再恢复")
    return RecoveryCard(
        show=True,
        title="Windows 会话被系统结束了",
        body="镜像和文件都在，恢复后重新开机；"
             + ("上次有未保存的写入，开机可能要跑磁盘检查。"
                if dirty else "上次状态已落盘。"),
        options=tuple(options),
        warn_disk_check=dirty,
        offer_snapshot_rollback=has_snap,
        data_loss_note=("未保存的文档/下载进度可能丢失，已保存文件不受影响"
                        if dirty else "已保存文件不受影响"),
    )


# ------------------------------------------------------------ 电池白名单引导
class BatteryGuide(Enum):
    NONE = "none"                # 已在白名单/没被杀过，不打扰
    SUGGEST = "suggest"          # 建议去设置（被杀过一次）
    STRONGLY_SUGGEST = "strongly_suggest"  # 反复被杀，强提示


@dataclass(frozen=True)
class BatteryGuideDecision:
    guide: BatteryGuide
    message: str
    open_settings_intent: str    # 平台层跳系统设置的标识；空=不跳
    modifies_settings: bool = False  # 铁律：只引导，永不替用户改设置


def battery_guide(*, whitelisted: bool, killed_count: int,
                  download_in_progress: bool = False) -> BatteryGuideDecision:
    """只引导不改设置：已白名单或从没被杀不打扰；被杀才提示。"""
    if whitelisted:
        return BatteryGuideDecision(BatteryGuide.NONE, "", "")
    if killed_count <= 0 and not download_in_progress:
        return BatteryGuideDecision(BatteryGuide.NONE, "", "")
    if killed_count >= 2:
        return BatteryGuideDecision(
            BatteryGuide.STRONGLY_SUGGEST,
            "Windows 已多次在后台被系统结束。把栖境Win 加入电池"
            "优化白名单（系统设置里手动选「不优化」）能明显减少"
            "被杀；我们不会替你改系统设置。",
            "android.settings.IGNORE_BATTERY_OPTIMIZATION_SETTINGS")
    return BatteryGuideDecision(
        BatteryGuide.SUGGEST,
        "Windows 在后台被系统结束了。可以把栖境Win 加入电池"
        "优化白名单（系统设置里手动选「不优化」）；"
        "我们不会替你改系统设置。",
        "android.settings.IGNORE_BATTERY_OPTIMIZATION_SETTINGS")


def survival_promise(measured_tiers_minutes: tuple[int, ...]) -> str:
    """保活承诺只按实测档位说；没实测不许承诺时长。"""
    ok = [t for t in SURVIVAL_TIERS_MINUTES if t in measured_tiers_minutes]
    if not ok:
        return "后台保活时长未实测，不承诺；被杀后可从镜像恢复"
    best = max(ok)
    label = f"{best // 60} 小时" if best >= 60 else f"{best} 分钟"
    return f"实测后台/锁屏可保活至少 {label}（以本机实测档位为准）"


# ------------------------------------------------------------ 更新判定
class UpdateVerdict(Enum):
    PROCEED = "proceed"                    # 可更新
    BLOCK_SIGNATURE = "block_signature"    # 签名不符，拦截
    BLOCK_HASH = "block_hash"              # 哈希不符，拦截
    BLOCK_DOWNGRADE = "block_downgrade"    # 降级覆盖，拦截
    BLOCK_SPACE = "block_space"            # 空间不足，拦截
    BLOCK_SESSION_RUNNING = "block_session_running"  # Windows 跑着，先关会话
    ALREADY_LATEST = "already_latest"


@dataclass(frozen=True)
class UpdatePackage:
    version_code: int
    version_name: str
    sha256: str                 # 发布清单里的期望哈希
    size_bytes: int
    signature_matches: bool     # 平台层验签结果（与现装同签名）
    downloaded_sha256: str = ""  # 下载完实算哈希；空=还没下完

    def __post_init__(self):
        if self.version_code <= 0:
            raise ValueError("version_code 必须为正")
        if not _valid_sha256(self.sha256):
            raise ValueError("sha256 必须是 64 位十六进制")
        if self.size_bytes <= 0:
            raise ValueError("size_bytes 必须为正")
        if self.downloaded_sha256 and not _valid_sha256(self.downloaded_sha256):
            raise ValueError("downloaded_sha256 必须是 64 位十六进制")


@dataclass(frozen=True)
class UpdateDecision:
    verdict: UpdateVerdict
    message: str
    preserve_images: bool = True    # 更新永不动镜像/设置
    preserve_settings: bool = True
    need_rollback_copy: bool = True  # 更新前留旧版回滚副本


def assess_update(pkg: UpdatePackage, *, installed_version_code: int,
                  free_bytes: int, session_running: bool) -> UpdateDecision:
    """更新拦截判定：签名/哈希/降级/空间/会话，任一不过不装。

    顺序：已最新 → 降级 → 签名 → 哈希 → 会话 → 空间。
    签名哈希是安全红线，排在体验项前面。
    """
    if pkg.version_code == installed_version_code:
        return UpdateDecision(UpdateVerdict.ALREADY_LATEST, "已是最新版本")
    if pkg.version_code < installed_version_code:
        return UpdateDecision(
            UpdateVerdict.BLOCK_DOWNGRADE,
            "更新包版本比已装的旧，已拦截，不降级覆盖")
    if not pkg.signature_matches:
        return UpdateDecision(
            UpdateVerdict.BLOCK_SIGNATURE,
            "更新包签名与已装版本不一致，已拦截不安装")
    if not pkg.downloaded_sha256:
        return UpdateDecision(
            UpdateVerdict.BLOCK_HASH,
            "更新包还没下载完整（无实算哈希），不安装")
    if pkg.downloaded_sha256.lower() != pkg.sha256.lower():
        return UpdateDecision(
            UpdateVerdict.BLOCK_HASH,
            "更新包哈希校验不通过，已拦截不安装，请重新下载")
    if session_running:
        return UpdateDecision(
            UpdateVerdict.BLOCK_SESSION_RUNNING,
            "Windows 正在运行，先关机/保存会话再更新，镜像不会丢")
    need = pkg.size_bytes * 2 + UPDATE_SPACE_RESERVE_BYTES
    if free_bytes < need:
        return UpdateDecision(
            UpdateVerdict.BLOCK_SPACE,
            f"空间不足：更新需约 {need // _GIB}GiB（含回滚副本），"
            f"当前可用 {free_bytes // _GIB}GiB，已拦截")
    return UpdateDecision(
        UpdateVerdict.PROCEED,
        "校验通过可更新；镜像与设置保留，旧版留回滚副本")


class UpdateOutcome(Enum):
    SUCCESS = "success"
    INSTALL_FAILED = "install_failed"
    FIRST_LAUNCH_CRASH = "first_launch_crash"
    DATA_CHECK_FAILED = "data_check_failed"  # 更新后镜像/设置自检不过


@dataclass(frozen=True)
class RollbackDecision:
    rollback: bool
    message: str
    keep_images: bool = True
    silent_overwrite: bool = False  # 铁律：静默覆盖判失败，永不静默


def assess_rollback(outcome: UpdateOutcome, *,
                    rollback_copy_available: bool) -> RollbackDecision:
    """更新失败回滚决策：失败必回滚或明示，无副本不许假装成功。"""
    if outcome is UpdateOutcome.SUCCESS:
        return RollbackDecision(False, "更新成功，镜像与设置已保留")
    if rollback_copy_available:
        return RollbackDecision(
            True, "更新未成功，已回滚到旧版本；镜像与设置未动")
    return RollbackDecision(
        False,
        "更新未成功且无回滚副本：明示失败，镜像与设置仍在，"
        "请从官方渠道重装同签名版本，不要卸载（卸载会删数据）")


# ------------------------------------------------------------ 镜像导出/导入迁移
@dataclass(frozen=True)
class ImageManifest:
    """导出包清单：导入时逐项核对，哈希不符拦截。"""
    image_id: str
    format: str                  # qcow2 / raw
    virtual_bytes: int
    actual_bytes: int            # 导出文件实际大小
    sha256: str
    app_version_code: int        # 导出时的应用版本
    created_at: int = 0

    def __post_init__(self):
        if not self.image_id:
            raise ValueError("image_id 不能为空")
        if self.format not in ("qcow2", "raw"):
            raise ValueError("format 只支持 qcow2/raw")
        if self.virtual_bytes <= 0 or self.actual_bytes <= 0:
            raise ValueError("容量必须为正")
        if self.actual_bytes > self.virtual_bytes and self.format == "qcow2":
            raise ValueError("qcow2 实际占用不应大于虚拟容量")
        if not _valid_sha256(self.sha256):
            raise ValueError("sha256 必须是 64 位十六进制")

    def to_dict(self) -> dict:
        return {"image_id": self.image_id, "format": self.format,
                "virtual_bytes": self.virtual_bytes,
                "actual_bytes": self.actual_bytes, "sha256": self.sha256,
                "app_version_code": self.app_version_code,
                "created_at": self.created_at}

    @classmethod
    def from_dict(cls, d: dict) -> "ImageManifest":
        return cls(image_id=d["image_id"], format=d["format"],
                   virtual_bytes=int(d["virtual_bytes"]),
                   actual_bytes=int(d["actual_bytes"]), sha256=d["sha256"],
                   app_version_code=int(d["app_version_code"]),
                   created_at=int(d.get("created_at", 0)))


class ImportVerdict(Enum):
    PROCEED = "proceed"
    BLOCK_HASH = "block_hash"
    BLOCK_SPACE = "block_space"
    BLOCK_ID_CONFLICT = "block_id_conflict"   # 同 id 已存在，不静默覆盖
    BLOCK_INCOMPLETE = "block_incomplete"     # 文件没拷完/大小不符
    RESUME = "resume"                          # 中断可续传


@dataclass(frozen=True)
class ImportDecision:
    verdict: ImportVerdict
    message: str
    silent_overwrite: bool = False


def assess_import(manifest: ImageManifest, *, file_bytes: int,
                  computed_sha256: str, free_bytes: int,
                  existing_image_ids: tuple[str, ...] = (),
                  partial_bytes: int = 0) -> ImportDecision:
    """导入校验：不完整→续传/拦截，哈希不符拦截，id 冲突不覆盖。"""
    if manifest.image_id in existing_image_ids:
        return ImportDecision(
            ImportVerdict.BLOCK_ID_CONFLICT,
            "已有同名镜像，已拦截不覆盖；请改名导入或先删除旧镜像")
    if file_bytes < manifest.actual_bytes:
        if partial_bytes > 0 and partial_bytes == file_bytes:
            return ImportDecision(
                ImportVerdict.RESUME,
                f"导入中断在 {file_bytes} 字节，可续传剩余部分，"
                "续完重新校验哈希")
        return ImportDecision(
            ImportVerdict.BLOCK_INCOMPLETE,
            "导入文件不完整（大小小于清单），不导入半成品")
    if file_bytes != manifest.actual_bytes:
        return ImportDecision(
            ImportVerdict.BLOCK_INCOMPLETE,
            "导入文件大小与清单不符，不导入")
    if not computed_sha256 or computed_sha256.lower() != manifest.sha256.lower():
        return ImportDecision(
            ImportVerdict.BLOCK_HASH,
            "镜像哈希校验不通过，已拦截不导入")
    need = manifest.actual_bytes + IMPORT_SPACE_RESERVE_BYTES
    if free_bytes < need:
        return ImportDecision(
            ImportVerdict.BLOCK_SPACE,
            f"空间不足：导入需约 {need // _GIB}GiB（含余量），"
            f"当前可用 {free_bytes // _GIB}GiB，已拦截")
    return ImportDecision(ImportVerdict.PROCEED,
                          "校验通过可导入；导入后先开机自检再算完成")


class TransferPhase(Enum):
    IDLE = "idle"
    COPYING = "copying"
    VERIFYING = "verifying"
    INTERRUPTED = "interrupted"   # 空间不足/被杀/断电中断
    DONE = "done"
    FAILED = "failed"


@dataclass
class TransferState:
    """导出/导入传输状态：中断留进度可恢复，半成品永不标完成。"""
    total_bytes: int
    done_bytes: int = 0
    phase: TransferPhase = TransferPhase.IDLE
    interrupt_reason: str = ""

    def __post_init__(self):
        if self.total_bytes <= 0:
            raise ValueError("total_bytes 必须为正")

    @property
    def progress(self) -> float:
        return self.done_bytes / self.total_bytes

    @property
    def resumable(self) -> bool:
        return (self.phase is TransferPhase.INTERRUPTED
                and 0 < self.done_bytes < self.total_bytes)

    def advance(self, nbytes: int) -> None:
        if self.phase not in (TransferPhase.COPYING, TransferPhase.IDLE):
            raise ValueError(f"{self.phase.value} 状态不能继续拷贝")
        if nbytes < 0 or self.done_bytes + nbytes > self.total_bytes:
            raise ValueError("拷贝进度越界")
        self.phase = TransferPhase.COPYING
        self.done_bytes += nbytes
        if self.done_bytes == self.total_bytes:
            self.phase = TransferPhase.VERIFYING  # 拷完先校验，不直接完成

    def interrupt(self, reason: str) -> None:
        if self.phase is TransferPhase.DONE:
            raise ValueError("已完成的传输不能中断")
        self.phase = TransferPhase.INTERRUPTED
        self.interrupt_reason = reason

    def resume(self) -> None:
        if not self.resumable:
            raise ValueError("当前状态不可续传")
        self.phase = TransferPhase.COPYING
        self.interrupt_reason = ""

    def verify(self, ok: bool) -> TransferPhase:
        if self.phase is not TransferPhase.VERIFYING:
            raise ValueError("只有校验阶段能出校验结果")
        self.phase = TransferPhase.DONE if ok else TransferPhase.FAILED
        return self.phase

    def restart_from_scratch(self) -> None:
        """校验失败/不可续传时从头来，进度清零明示。"""
        self.done_bytes = 0
        self.phase = TransferPhase.IDLE
        self.interrupt_reason = ""
