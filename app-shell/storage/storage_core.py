#!/usr/bin/env python3
"""栖境Win 存储/快照/性能档位核心逻辑原型（纯逻辑，未真机验证）。

语言选择：Python 原型（纯标准库），与 app-shell 现有模块
（feedback/router/icons/input/display/netaudio）一致，先把镜像
参数生成、空间判定、快照链、备份校验、损坏恢复决策、性能
档位与温控降档跑通自测；逻辑无平台调用、时间戳由调用方注入，
移植 Kotlin 时按类/枚举 1:1 翻译（见 README 移植对照表）。

对应口径（2026-12-28 定，梦梦的muse 存储/快照/备份规格）：
- qcow2 稀疏（预分配关）、cluster 默认、压缩不默认（性能优先）；
  控制器按 ARM64 驱动可得性定：virtio-blk 优先，
  回退 NVMe / SATA（安装可识别）。
- 快照外部 overlay 两层：日常 overlay、关键完整备份；自动点
  在系统/驱动更新等熔断变更前打，滚动保留 N 个，手动不自动删。
- 损坏三级：check 修复（先拷贝留底）→ 快照回滚 → 备份还原，
  都没有就明示重装、不可恢复，不给虚假希望；不静默删数据。
- 空间不足拦截大写入，不写坏镜像；实际/虚拟双显示。
- 性能三档（省电/均衡/性能）按宿主核数/内存分配，温控降档，
  宿主始终留余量，不把手机拖死。

本模块只生成参数与状态判定，不调 Android API、不起 QEMU、
不碰真实文件，未真机验证；阈值（空间/链层/档位）为设计规格。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

GIB = 1024 ** 3
MIB = 1024 ** 2


def format_bytes(n: int) -> str:
    """人话大小：实际/虚拟双显示用（设置页镜像与存储区）。"""
    if n < 0:
        raise ValueError(f"大小不能为负: {n}")
    if n >= GIB:
        return f"{n / GIB:.1f} GiB"
    if n >= MIB:
        return f"{n / MIB:.0f} MiB"
    if n >= 1024:
        return f"{n / 1024:.0f} KiB"
    return f"{n} B"


# ------------------------------------------------------------------ 镜像规格
class DiskController(Enum):
    VIRTIO_BLK = "virtio-blk-pci"   # 首选，需 virtio-win ARM64 驱动核实
    NVME = "nvme"                   # 回退，Windows inbox 驱动
    SATA = "sata"                   # 最后回退（ahci + ide-hd），安装可识别


class CacheMode(Enum):
    WRITETHROUGH = "writethrough"   # 默认：断电保守，性能让步
    WRITEBACK = "writeback"         # 性能档可选，断电风险明示
    NONE = "none"                   # 直通宿主缓存策略，高级选项


MIN_VIRTUAL_GIB = 16        # 低于此装不下 Windows + 更新，不给建
RECOMMENDED_VIRTUAL_GIB = 64


@dataclass(frozen=True)
class ImageSpec:
    """一块 qcow2 系统盘的规格（只描述，不创建）。"""
    path: str
    virtual_size_gib: int = RECOMMENDED_VIRTUAL_GIB
    controller: DiskController = DiskController.VIRTIO_BLK
    cache: CacheMode = CacheMode.WRITETHROUGH
    cluster_size_kib: int = 64          # qcow2 默认
    preallocation: bool = False         # 关=稀疏，用多少占多少
    compression: bool = False           # 不默认，性能优先

    def __post_init__(self):
        if not self.path.endswith(".qcow2") or "\n" in self.path:
            raise ValueError(f"镜像路径须以 .qcow2 结尾: {self.path}")
        if self.virtual_size_gib < MIN_VIRTUAL_GIB:
            raise ValueError(
                f"虚拟容量至少 {MIN_VIRTUAL_GIB} GiB"
                f"（装 Windows 与更新）: {self.virtual_size_gib}")
        if self.cluster_size_kib not in (4, 8, 16, 32, 64, 128, 256,
                                         512, 1024, 2048):
            raise ValueError(
                f"cluster_size 须为 4..2048 的 2 的幂 KiB: "
                f"{self.cluster_size_kib}")

    @property
    def virtual_size_bytes(self) -> int:
        return self.virtual_size_gib * GIB


def qemu_img_create_args(spec: ImageSpec,
                         backing_path: str = "") -> list:
    """qemu-img create 参数（列表形式，平台层 exec 不拼 shell）。

    backing_path 非空 = 建外部 overlay（快照新层），虚拟容量
    继承 backing，不再传大小。
    """
    opts = [f"compat=1.1",
            f"cluster_size={spec.cluster_size_kib * 1024}",
            "lazy_refcounts=on",
            f"preallocation={'full' if spec.preallocation else 'off'}"]
    if spec.compression:
        opts.append("compression_type=zlib")
    args = ["qemu-img", "create", "-f", "qcow2", "-o", ",".join(opts)]
    if backing_path:
        args += ["-b", backing_path, "-F", "qcow2", spec.path]
    else:
        args += [spec.path, f"{spec.virtual_size_gib}G"]
    return args


def qemu_drive_args(spec: ImageSpec, active_path: str = "") -> list:
    """QEMU -drive/-device 参数；active_path=当前可写层（快照顶层）。"""
    path = active_path or spec.path
    drive = (f"file={path},format=qcow2,if=none,id=drive0,"
             f"cache={spec.cache.value},discard=unmap,"
             f"detect-zeroes=unmap")
    args = ["-drive", drive]
    if spec.controller is DiskController.VIRTIO_BLK:
        args += ["-device", "virtio-blk-pci,drive=drive0"]
    elif spec.controller is DiskController.NVME:
        args += ["-device", "nvme,drive=drive0,serial=qijingwin0"]
    else:
        args += ["-device", "ahci,id=ahci0",
                 "-device", "ide-hd,drive=drive0,bus=ahci0.0"]
    return args


def qemu_img_resize_args(spec: ImageSpec, new_size_gib: int) -> list:
    """扩容（只许扩不许缩，缩容有丢数据风险不提供）。"""
    if new_size_gib <= spec.virtual_size_gib:
        raise ValueError(
            f"只许扩容不许缩容: {spec.virtual_size_gib} -> {new_size_gib}")
    return ["qemu-img", "resize", spec.path, f"{new_size_gib}G"]


EXPAND_GUIDANCE = ("扩容后进 Windows「磁盘管理」把 C 盘扩展到新空间；"
                   "没扩分区前 Windows 里看到的容量不变。")


# -------------------------------------------------------------- 空间阈值判定
class SpaceLevel(Enum):
    OK = "ok"
    WARN = "warn"       # 提醒清理/扩容，但不拦
    BLOCK = "block"     # 拦截大写入，防写坏镜像


WARN_FREE_BYTES = 8 * GIB     # 宿主剩余低于此提醒
BLOCK_FREE_BYTES = 2 * GIB    # 低于此拦截（留系统与日志余量）


@dataclass(frozen=True)
class SpaceReport:
    level: SpaceLevel
    free_bytes: int
    virtual_bytes: int
    actual_bytes: int
    notices: tuple = ()

    @property
    def display(self) -> str:
        """设置页双显示：实际占用 / 虚拟容量。"""
        return (f"已占 {format_bytes(self.actual_bytes)} / "
                f"虚拟 {format_bytes(self.virtual_bytes)}，"
                f"手机剩余 {format_bytes(self.free_bytes)}")


def assess_space(free_bytes: int, virtual_bytes: int,
                 actual_bytes: int,
                 pending_write_bytes: int = 0) -> SpaceReport:
    """空间判定：不足拦截不写坏，超额承诺（稀疏）明示。

    pending_write_bytes = 即将写入的大文件/更新大小，写入后
    剩余低于 BLOCK 线就拦截，先让用户清理而不是写一半失败。
    """
    for name, v in (("free_bytes", free_bytes),
                    ("virtual_bytes", virtual_bytes),
                    ("actual_bytes", actual_bytes),
                    ("pending_write_bytes", pending_write_bytes)):
        if v < 0:
            raise ValueError(f"{name} 不能为负: {v}")
    notices = []
    level = SpaceLevel.OK
    remaining_after = free_bytes - pending_write_bytes
    if remaining_after < BLOCK_FREE_BYTES:
        level = SpaceLevel.BLOCK
        notices.append(
            f"手机剩余空间不足（剩 {format_bytes(free_bytes)}），"
            "已拦截这次写入以免写坏 Windows 镜像；"
            "请先清理空间或删除旧快照/备份再重试。")
    elif free_bytes < WARN_FREE_BYTES:
        level = SpaceLevel.WARN
        notices.append(
            f"手机剩余空间偏低（剩 {format_bytes(free_bytes)}），"
            "Windows 更新和装软件可能失败，建议清理或扩容。")
    # 稀疏超额承诺：虚拟盘长满所需空间超过当前剩余
    growth_needed = virtual_bytes - actual_bytes
    if growth_needed > free_bytes and level is SpaceLevel.OK:
        level = SpaceLevel.WARN
        notices.append(
            "虚拟盘是稀疏的、用多少占多少；若在 Windows 里把盘"
            f"写满还需 {format_bytes(growth_needed)}，"
            f"超过手机当前剩余 {format_bytes(free_bytes)}，"
            "写满前会先被拦截，不会写坏。")
    if virtual_bytes and actual_bytes / virtual_bytes >= 0.9:
        if level is SpaceLevel.OK:
            level = SpaceLevel.WARN
        notices.append("Windows 盘内已用超过九成，建议在 Windows 里"
                       "清理或在设置里扩容。")
    return SpaceReport(level, free_bytes, virtual_bytes,
                       actual_bytes, tuple(notices))


def can_write(report: SpaceReport) -> bool:
    return report.level is not SpaceLevel.BLOCK


# ------------------------------------------------------------------ 快照链
class SnapshotKind(Enum):
    MANUAL = "manual"   # 用户手动打，永不自动删
    AUTO = "auto"       # 熔断变更前自动打，滚动保留 N 个


class AutoSnapshotTrigger(Enum):
    SYSTEM_UPDATE = "system_update"
    DRIVER_UPDATE = "driver_update"
    RISKY_CHANGE = "risky_change"   # 改引擎/控制器/驱动等熔断变更


MAX_CHAIN_DEPTH = 8       # 链层上限：到顶必须先合并再打新快照
MERGE_WARN_DEPTH = 6      # 到此提醒合并（链越长性能越差、越脆弱）
DEFAULT_AUTO_KEEP = 3


@dataclass(frozen=True)
class Snapshot:
    """一个已冻结的层：打快照 = 冻结当前可写层 + 新建 overlay。"""
    snap_id: str
    name: str
    kind: SnapshotKind
    created_at: float           # 调用方注入（epoch 秒）
    frozen_path: str            # 被冻结为只读 backing 的层文件
    note: str = ""
    consistent: bool = True     # True=关机/同步一致；False=崩溃一致


@dataclass(frozen=True)
class RollbackPlan:
    target: Snapshot
    discard_snapshots: tuple    # 目标之后、将被丢弃的快照
    discard_files: tuple        # 将被删除的层文件（含当前可写层）
    new_overlay_path: str       # 回滚后新建的可写层
    requires_confirmation: bool
    notice: str


@dataclass(frozen=True)
class PrunePlan:
    """自动快照滚动清理计划：只删自动、手动永不动。"""
    to_delete: tuple            # Snapshot（最旧在前）
    requires_merge: bool        # 删中间层须先 qemu-img commit 合并
    notice: str


def _overlay_name(base_path: str, seq: int) -> str:
    stem = base_path[:-len(".qcow2")]
    return f"{stem}.ov{seq}.qcow2"


class SnapshotChain:
    """外部 overlay 链模型：base + 冻结层… + 当前可写层。

    只做链的账本与计划生成，不碰文件；平台层按返回的参数
    执行 qemu-img 并在成功后回填。回滚/删除都必须二次确认，
    计划里明示丢弃范围，绝不静默删数据。
    """

    def __init__(self, base_path: str):
        if not base_path.endswith(".qcow2"):
            raise ValueError(f"基础镜像须 .qcow2: {base_path}")
        self.base_path = base_path
        self.snapshots: list = []
        self.current_path = base_path   # 当前可写层
        self._seq = 0

    @property
    def depth(self) -> int:
        """链层数 = 冻结层 + 当前可写层。"""
        return len(self.snapshots) + 1

    def backing_chain(self) -> list:
        """从底到顶的层文件清单（诊断包/合并用）。"""
        return [s.frozen_path for s in self.snapshots] + [self.current_path]

    def merge_advice(self) -> str:
        if self.depth >= MAX_CHAIN_DEPTH:
            return ("快照链已达上限，必须先合并（qemu-img commit "
                    "把上层并入下层）才能再打快照。")
        if self.depth >= MERGE_WARN_DEPTH:
            return ("快照链偏长，读写性能与可靠性下降，"
                    "建议合并旧快照或删除不用的自动快照。")
        return ""

    def create_snapshot(self, name: str, kind: SnapshotKind,
                        created_at: float, note: str = "",
                        consistent: bool = True) -> tuple:
        """打快照：冻结当前层、新建 overlay。返回 (Snapshot, 参数)。

        一致性：关机或客户机同步后打 = consistent；运行中硬打
        = 崩溃一致，回滚后 Windows 可能要磁盘检查，明示标注。
        """
        if not name.strip():
            raise ValueError("快照名不能为空")
        if self.depth >= MAX_CHAIN_DEPTH:
            raise ValueError(self.merge_advice())
        self._seq += 1
        snap = Snapshot(snap_id=f"s{self._seq}", name=name.strip(),
                        kind=kind, created_at=created_at,
                        frozen_path=self.current_path, note=note,
                        consistent=consistent)
        new_overlay = _overlay_name(self.base_path, self._seq)
        spec = ImageSpec(path=new_overlay)
        args = qemu_img_create_args(spec, backing_path=self.current_path)
        self.snapshots.append(snap)
        self.current_path = new_overlay
        return snap, args

    def _index_of(self, snap_id: str) -> int:
        for i, s in enumerate(self.snapshots):
            if s.snap_id == snap_id:
                return i
        raise ValueError(f"快照不存在: {snap_id}")

    def rollback_plan(self, snap_id: str) -> RollbackPlan:
        """回滚计划：丢弃目标之后的全部层，目标层上新建可写层。"""
        idx = self._index_of(snap_id)
        target = self.snapshots[idx]
        discard_snaps = tuple(self.snapshots[idx + 1:])
        discard_files = tuple(
            [s.frozen_path for s in discard_snaps] + [self.current_path])
        notice = (
            f"回滚到「{target.name}」后，该快照之后的所有改动"
            f"（含 {len(discard_snaps)} 个快照与当前状态）将被丢弃，"
            "不可恢复。")
        if not target.consistent:
            notice += ("该快照是运行中打的（崩溃一致），回滚后 "
                       "Windows 可能先做磁盘检查。")
        return RollbackPlan(
            target=target, discard_snapshots=discard_snaps,
            discard_files=discard_files,
            new_overlay_path=_overlay_name(self.base_path, self._seq + 1),
            requires_confirmation=True, notice=notice)

    def apply_rollback(self, plan: RollbackPlan,
                       confirmed: bool = False) -> list:
        """执行回滚账本（平台层删文件+建 overlay）；未确认拒绝。"""
        if not confirmed:
            raise ValueError("回滚会丢弃数据，必须二次确认")
        idx = self._index_of(plan.target.snap_id)
        self.snapshots = self.snapshots[:idx + 1]
        self._seq += 1
        self.current_path = plan.new_overlay_path
        spec = ImageSpec(path=self.current_path)
        return qemu_img_create_args(
            spec, backing_path=plan.target.frozen_path)

    def prune_auto_plan(self, keep: int = DEFAULT_AUTO_KEEP) -> PrunePlan:
        """滚动保留最近 keep 个自动快照，超出的最旧自动快照待删。

        手动快照永不进清理名单。删中间冻结层不能直接删文件，
        须先 qemu-img commit 合并到下层（requires_merge）。
        """
        if keep < 0:
            raise ValueError(f"保留数不能为负: {keep}")
        autos = [s for s in self.snapshots
                 if s.kind is SnapshotKind.AUTO]
        excess = autos[:max(0, len(autos) - keep)]
        if not excess:
            return PrunePlan((), False, "自动快照未超保留数，无需清理。")
        return PrunePlan(
            tuple(excess), True,
            f"将合并删除 {len(excess)} 个最旧自动快照"
            f"（保留最近 {keep} 个，手动快照不动）；"
            "删除前先合并层数据，不直接删文件。")

    def apply_prune(self, plan: PrunePlan,
                    confirmed: bool = False) -> None:
        if not confirmed:
            raise ValueError("删除快照必须二次确认")
        drop = {s.snap_id for s in plan.to_delete}
        for s in plan.to_delete:
            if s.kind is SnapshotKind.MANUAL:
                raise ValueError(f"手动快照不许自动清理: {s.name}")
        self.snapshots = [s for s in self.snapshots
                          if s.snap_id not in drop]


def should_auto_snapshot(trigger: AutoSnapshotTrigger,
                         enabled: bool = True) -> bool:
    """熔断变更（系统/驱动更新、改引擎等）前自动打点，可在设置关。"""
    return enabled and trigger in (
        AutoSnapshotTrigger.SYSTEM_UPDATE,
        AutoSnapshotTrigger.DRIVER_UPDATE,
        AutoSnapshotTrigger.RISKY_CHANGE)


# ------------------------------------------------------------------ 备份清单
class VerifyState(Enum):
    UNVERIFIED = "unverified"   # 没校验过，不算可信备份
    PASSED = "passed"           # 校验和对上（且抽查还原过才算数）
    FAILED = "failed"           # 校验和对不上，禁止当恢复源默默用


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass
class BackupManifest:
    """完整备份的元数据（与备份文件同目录存放，导出时一并带走）。"""
    backup_id: str
    created_at: float
    app_version: str
    virtual_size_gib: int
    actual_bytes: int
    sha256: str = ""                    # 空=还没算校验和
    source_snapshot_id: str = ""
    verify_state: VerifyState = VerifyState.UNVERIFIED
    verified_at: float = 0.0

    def __post_init__(self):
        if not self.backup_id.strip():
            raise ValueError("backup_id 不能为空")
        if self.sha256 and not _SHA256_RE.match(self.sha256):
            raise ValueError("sha256 须为 64 位小写十六进制")
        if self.virtual_size_gib < MIN_VIRTUAL_GIB:
            raise ValueError("备份虚拟容量异常")
        if self.actual_bytes < 0:
            raise ValueError("actual_bytes 不能为负")

    @property
    def is_trusted(self) -> bool:
        """可信备份 = 校验通过且有校验和；没验过不算备份。"""
        return (self.verify_state is VerifyState.PASSED
                and bool(self.sha256))

    def mark_verified(self, passed: bool, at: float) -> VerifyState:
        """校验状态机：未验/失败/通过都可（重）校验，结果如实落账。"""
        if not self.sha256:
            raise ValueError("还没算校验和，不能标记校验结果")
        self.verify_state = (VerifyState.PASSED if passed
                             else VerifyState.FAILED)
        self.verified_at = at
        return self.verify_state

    def to_dict(self) -> dict:
        return {
            "backup_id": self.backup_id,
            "created_at": self.created_at,
            "app_version": self.app_version,
            "virtual_size_gib": self.virtual_size_gib,
            "actual_bytes": self.actual_bytes,
            "sha256": self.sha256,
            "source_snapshot_id": self.source_snapshot_id,
            "verify_state": self.verify_state.value,
            "verified_at": self.verified_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "BackupManifest":
        return cls(
            backup_id=d["backup_id"], created_at=d["created_at"],
            app_version=d["app_version"],
            virtual_size_gib=d["virtual_size_gib"],
            actual_bytes=d["actual_bytes"], sha256=d.get("sha256", ""),
            source_snapshot_id=d.get("source_snapshot_id", ""),
            verify_state=VerifyState(d.get("verify_state", "unverified")),
            verified_at=d.get("verified_at", 0.0))


def qemu_img_check_args(path: str, repair: bool = False) -> list:
    """镜像完整性检查；repair=True 只修元数据泄漏类轻微问题。"""
    args = ["qemu-img", "check"]
    if repair:
        args += ["-r", "leaks"]
    args.append(path)
    return args


# -------------------------------------------------------------- 损坏三级恢复
class DamageLevel(Enum):
    NONE = "none"
    METADATA = "metadata"        # check 报错但可修（元数据/泄漏）
    FILESYSTEM = "filesystem"    # 修复无效或客户机文件系统损坏
    TOTAL = "total"              # 镜像不可读/丢失


class RecoveryAction(Enum):
    NONE = "none"
    REPAIR_IN_PLACE = "repair_in_place"          # 一级：留底后修复
    ROLLBACK_SNAPSHOT = "rollback_snapshot"      # 二级：快照回滚
    RESTORE_BACKUP = "restore_backup"            # 三级：可信备份还原
    RESTORE_UNVERIFIED = "restore_unverified"    # 只有未验备份，冒险
    REINSTALL = "reinstall"                      # 无路可走，明示重装


@dataclass(frozen=True)
class RecoveryPlan:
    level: int                  # 0 无损坏，1/2/3 三级
    action: RecoveryAction
    steps: tuple
    data_loss_notice: str
    requires_confirmation: bool


def assess_recovery(damage: DamageLevel, has_snapshot: bool,
                    has_trusted_backup: bool,
                    has_unverified_backup: bool = False) -> RecoveryPlan:
    """损坏三级决策表：能修不回滚、能回滚不还原、没有就明说。

    不静默删数据：每级都写清数据损失与确认要求；未校验备份
    只能作为冒险选项明示，绝不冒充可信恢复源。
    """
    if damage is DamageLevel.NONE:
        return RecoveryPlan(0, RecoveryAction.NONE,
                            ("镜像检查通过，无需恢复。",), "", False)
    if damage is DamageLevel.METADATA:
        return RecoveryPlan(
            1, RecoveryAction.REPAIR_IN_PLACE,
            ("先把镜像文件拷贝一份留底（修复失败还能退回）。",
             "运行 qemu-img check -r leaks 修复元数据。",
             "修复后重新 check 并试启动；仍失败则升级到快照回滚。"),
            "修复只动元数据，正常情况下不丢 Windows 内数据。",
            True)
    # FILESYSTEM / TOTAL：修复这条路走不通
    if has_snapshot:
        return RecoveryPlan(
            2, RecoveryAction.ROLLBACK_SNAPSHOT,
            ("回滚到最近一个完好快照（回滚计划里明示丢弃范围）。",
             "回滚后启动 Windows 并检查数据。"),
            "快照之后的所有改动将丢失。", True)
    if has_trusted_backup:
        return RecoveryPlan(
            3, RecoveryAction.RESTORE_BACKUP,
            ("用已校验通过的完整备份还原镜像（先核对校验和）。",
             "还原后启动 Windows 并检查数据。"),
            "备份时间点之后的所有改动将丢失。", True)
    if has_unverified_backup:
        return RecoveryPlan(
            3, RecoveryAction.RESTORE_UNVERIFIED,
            ("只有未校验的备份：先算校验和并试还原到临时位置，"
             "能启动再替换正式镜像。",
             "还原失败则只能重装。"),
            "该备份从未校验通过，可能本身已损坏；"
            "备份时间点之后的改动将丢失。", True)
    return RecoveryPlan(
        3, RecoveryAction.REINSTALL,
        ("没有可用快照、没有可信备份，镜像数据不可恢复。",
         "重新下载官方镜像安装 Windows（旧镜像文件保留，"
         "不自动删除，用户确认后再清理）。"),
        "原 Windows 内数据不可恢复。", True)


# ------------------------------------------------------------------ 性能档位
class PerfTier(Enum):
    POWER_SAVER = "power_saver"
    BALANCED = "balanced"
    PERFORMANCE = "performance"

    @property
    def rank(self) -> int:
        return {PerfTier.POWER_SAVER: 0, PerfTier.BALANCED: 1,
                PerfTier.PERFORMANCE: 2}[self]


def _tier_by_rank(rank: int) -> PerfTier:
    rank = max(0, min(2, rank))
    return (PerfTier.POWER_SAVER, PerfTier.BALANCED,
            PerfTier.PERFORMANCE)[rank]


class EngineKind(Enum):
    # 三引擎统一口径：与 safety/launch/compatdb/router/basedrv 同名同值
    NATIVE_ARM64_VM = "native_arm64_vm"  # Root+硬件虚拟化 Win ARM64，近原生
    QEMU_X86 = "qemu_x86"                # 免 Root QEMU 真 Windows，TCG 慢且费电（x64 实验标）
    WINE_AUX = "wine_aux"                # Wine 辅助，无虚拟机/内核/驱动层


@dataclass(frozen=True)
class HostSpec:
    cpu_cores: int
    ram_gib: int

    def __post_init__(self):
        if self.cpu_cores < 2:
            raise ValueError(f"宿主核数异常: {self.cpu_cores}")
        if self.ram_gib < 4:
            raise ValueError(f"宿主内存异常: {self.ram_gib} GiB")


@dataclass(frozen=True)
class Allocation:
    tier: PerfTier
    vcpus: int
    ram_gib: int
    host_reserve_ram_gib: int
    notices: tuple = ()


def recommend_tier(host: HostSpec, engine: EngineKind) -> PerfTier:
    """默认档推荐：模拟引擎费电费热不默认性能；小内存不硬撑。"""
    if host.ram_gib < 8 or host.cpu_cores < 6:
        return PerfTier.POWER_SAVER
    if engine is not EngineKind.NATIVE_ARM64_VM:
        # QEMU TCG 费电费热、Wine 无虚拟机，均不默认性能档
        return PerfTier.BALANCED
    return PerfTier.BALANCED if host.ram_gib < 12 else PerfTier.PERFORMANCE


def allocate(host: HostSpec, tier: PerfTier,
             engine: EngineKind = EngineKind.NATIVE_ARM64_VM) -> Allocation:
    """按档位分配 vCPU/内存，宿主始终留余量（系统+外壳+刷机代理）。"""
    cores, ram = host.cpu_cores, host.ram_gib
    if tier is PerfTier.POWER_SAVER:
        vcpus = max(2, min(4, cores // 4))
        guest_ram = max(2, min(4, ram // 4))
    elif tier is PerfTier.BALANCED:
        vcpus = max(2, min(6, cores // 2))
        guest_ram = max(3, min(8, ram * 3 // 8))
    else:
        vcpus = max(2, min(8, cores - 2))
        guest_ram = max(4, min(16, ram // 2))
    reserve = max(4, ram // 4)          # 宿主保留：系统与外壳
    usable = ram - reserve
    notices = []
    if guest_ram >= usable:
        guest_ram = max(2, usable)
        notices.append(
            f"内存已按宿主余量封顶为 {guest_ram} GiB"
            f"（给安卓系统留 {reserve} GiB），"
            "档位再高也不会把手机内存吃光。")
    if engine is EngineKind.WINE_AUX:
        notices.append("Wine 辅助无虚拟机，本分配仅作资源上限参考，"
                       "不承诺桌面与驱动。")
    if engine is EngineKind.QEMU_X86 and tier is PerfTier.PERFORMANCE:
        notices.append("x64 模拟引擎性能档发热耗电明显，"
                       "长时间运行会自动温控降档。")
    if ram < 8:
        notices.append("手机内存偏小，Windows 体验会打折，"
                       "建议关掉后台大应用再启动。")
    return Allocation(tier, vcpus, guest_ram, reserve, tuple(notices))


def qemu_perf_args(alloc: Allocation, engine: EngineKind) -> list:
    """QEMU 性能参数：核数/内存/加速器（平台层拼进完整命令）。"""
    if engine is EngineKind.WINE_AUX:
        raise ValueError("Wine 辅助无虚拟机，不生成 QEMU 参数")
    args = ["-smp", str(alloc.vcpus), "-m", f"{alloc.ram_gib}G"]
    if engine is EngineKind.NATIVE_ARM64_VM:
        args += ["-accel", "kvm", "-cpu", "host"]
    else:
        # 多线程 TCG；cpu 型号待真机按兼容实测锁定，先用 qemu64
        args += ["-accel", "tcg,thread=multi", "-cpu", "qemu64"]
    return args


def apply_power_policy(tier: PerfTier, battery_saver: bool,
                       charging: bool) -> tuple:
    """省电模式让步：开省电且没充电时最高均衡，明示不偷偷降。"""
    if battery_saver and not charging and tier.rank > 1:
        return (PerfTier.BALANCED,
                "手机省电模式开启且未充电，Windows 已降到均衡档；"
                "充电或关省电后恢复。")
    return tier, ""


# -------------------------------------------------------------- 温控降档
class ThermalState(Enum):
    NORMAL = "normal"
    WARM = "warm"           # 限 CPU 上限，不降档
    HOT = "hot"             # 降一档
    CRITICAL = "critical"   # 直接省电档 + 提示保存


def thermal_from_android_status(status: int) -> ThermalState:
    """Android PowerManager 热状态 0..6 映射（平台层喂数）。"""
    if status <= 1:
        return ThermalState.NORMAL
    if status == 2:
        return ThermalState.WARM
    if status == 3:
        return ThermalState.HOT
    return ThermalState.CRITICAL


class ThermalController:
    """温控降档状态机：降档立即、升档防抖（连续两次低温才升）。

    降档只动有效档位与 CPU 上限，不杀 Windows、不丢会话；
    临界状态明示用户保存，绝不静默关机。
    """

    _CPU_CAP = {ThermalState.NORMAL: 100, ThermalState.WARM: 75,
                ThermalState.HOT: 60, ThermalState.CRITICAL: 40}
    _TIER_DROP = {ThermalState.NORMAL: 0, ThermalState.WARM: 0,
                  ThermalState.HOT: 1, ThermalState.CRITICAL: 99}

    def __init__(self, base_tier: PerfTier):
        self.base_tier = base_tier
        self.state = ThermalState.NORMAL
        self._cool_streak = 0     # 连续低于当前状态的读数次数

    @property
    def effective_tier(self) -> PerfTier:
        drop = self._TIER_DROP[self.state]
        if drop >= 99:
            return PerfTier.POWER_SAVER
        return _tier_by_rank(self.base_tier.rank - drop)

    @property
    def cpu_cap_percent(self) -> int:
        return self._CPU_CAP[self.state]

    def update(self, reading: ThermalState) -> dict:
        """喂一次热状态读数，返回平台指令 dict。"""
        order = [ThermalState.NORMAL, ThermalState.WARM,
                 ThermalState.HOT, ThermalState.CRITICAL]
        cur, new = order.index(self.state), order.index(reading)
        changed = False
        notice = ""
        if new > cur:
            # 升温：立即降档
            self.state = reading
            self._cool_streak = 0
            changed = True
            if reading is ThermalState.CRITICAL:
                notice = ("手机过热，Windows 已降到省电档；"
                          "请先保存正在编辑的文件，"
                          "降温后会自动恢复。")
            elif reading is ThermalState.HOT:
                notice = "手机发热，Windows 已自动降一档，降温后恢复。"
        elif new < cur:
            # 降温：连续两次才升一格，防抖
            self._cool_streak += 1
            if self._cool_streak >= 2:
                self.state = order[cur - 1]
                self._cool_streak = 0
                changed = True
                if self.state is ThermalState.NORMAL:
                    notice = "温度已恢复，Windows 性能档已还原。"
        else:
            self._cool_streak = 0
        return {
            "thermal_state": self.state.value,
            "effective_tier": self.effective_tier.value,
            "cpu_cap_percent": self.cpu_cap_percent,
            "changed": changed,
            "notice": notice,
        }
