#!/usr/bin/env python3
"""反馈诊断核心逻辑升级：脱敏预览判定 / 离线队列判定 / 错误码注入点登记。

规格见 docs/FEEDBACK.md（§1 预览确认、§3 离线队列、§4 错误码、§6 隐私红线）。
纯标准库、未真机验证：只做判定，不发送任何数据、不联网、不自动补发。
打包/基础脱敏/文件队列仍在 diagnostic_bundle.py，本模块在其上补三层判定：

1. 脱敏预览：字段白名单（白名单外一律不进预览）、敏感模式扫描与扩展脱敏、
   预览确认状态机（未确认不许发送，确认后改动自动失效，取消即丢弃）。
2. 离线队列：上限 20 条未发 / 50 MiB，只提醒不自动发，失败退避重试判定、
   过期只提醒不自动删 pending（sent 元数据才可清理）。
3. 错误码注入点登记：21 个已登记码与 usb/image/onboarding/safety/compatdb/
   lifecycle/display/netaudio/storage/input/router/drivers 各模块注入点对齐，
   登记表自校验（码集与 diagnostic_bundle.ERROR_CODES 一致、注入点唯一）。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

from diagnostic_bundle import AREA_BY_PREFIX, ERROR_CODES, FeedbackReport, log_tail, redact

UI_PAGES = ("home", "settings")  # 反馈入口在设置→反馈与诊断，不新增 Tab/刷机入口

# ---------------------------------------------------------------------------
# 1. 脱敏预览判定
# ---------------------------------------------------------------------------

# 白名单：与 docs/FEEDBACK.md §2 字段表 + Issue 模板对齐，白名单外字段不进预览
ALLOWED_FIELDS = (
    "bundle_id", "created_at", "app_version", "device_model", "android_version",
    "engine", "windows_version", "error_code", "description", "steps",
    "expected", "actual", "usb_devices", "log_tail",
)
# 红线字段（§6 绝不收集）：出现即排除并高亮提示，绝不进预览/诊断包
FORBIDDEN_FIELDS = {
    "password", "passwd", "pwd", "token", "secret", "api_key", "apikey",
    "cookie", "authorization", "imei", "imsi", "serial", "serial_number",
    "sn", "mac", "mac_address", "activation_key", "windows_key", "product_key",
    "precise_location", "location", "gps", "contacts", "file_content",
    "chat_history", "account", "username", "phone", "email", "id_card",
}
FIELD_LABELS = {
    "bundle_id": "反馈编号", "created_at": "创建时间", "app_version": "App 版本",
    "device_model": "机型", "android_version": "安卓版本", "engine": "引擎",
    "windows_version": "Windows 版本", "error_code": "错误码",
    "description": "现象描述", "steps": "复现步骤", "expected": "期望",
    "actual": "实际", "usb_devices": "USB 设备（仅 VID:PID）",
    "log_tail": "日志尾部（已脱敏）",
}
# 可由用户在预览页取消勾选 / 编辑的字段；其余结构化字段只读展示
TOGGLEABLE_FIELDS = {"log_tail", "usb_devices"}
EDITABLE_FIELDS = {"description", "steps", "expected", "actual"}

# 扩展敏感模式：(名称, 正则, 替换)；替换为 None 表示不可靠自动脱敏、必须拦截
_EXTRA_PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), None),
    ("activation_key",
     re.compile(r"\b(?:[A-Z0-9]{5}-){4}[A-Z0-9]{5}\b"), "[REDACTED-KEY]"),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b"),
     "[REDACTED-TOKEN]"),
    ("cn_id_card", re.compile(r"\b\d{17}[\dXx]\b"), "[REDACTED-ID]"),
    ("url_credential",
     re.compile(r"(?i)([?&](?:token|password|secret|api[_-]?key)=)[^&\s]+"),
     r"\1[REDACTED]"),
    ("geo_coordinate",
     re.compile(r"\b-?\d{1,3}\.\d{5,}\s*,\s*-?\d{1,3}\.\d{5,}\b"),
     "[REDACTED-LOCATION]"),
    ("windows_user_path",
     re.compile(r"(?i)([A-Z]:\\Users\\)[^\\\s]+"), r"\1[REDACTED]"),
    ("android_user_path",
     re.compile(r"(/storage/emulated/)\d+"), r"\1[REDACTED]"),
]
# 基础模式名（与 diagnostic_bundle._REDACT_PATTERNS 对应，仅用于扫描计数）
_BASE_SCAN = [
    ("credential_kv", re.compile(
        r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|authorization|cookie)\b\s*[:=]\s*\S+")),
    ("serial_kv", re.compile(r"(?i)\b(serial|sn|imei|imsi)\b\s*[:=]\s*\S+")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+")),
    ("email", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
    ("mac", re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")),
    ("ipv4", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
    ("phone", re.compile(r"\b1[3-9]\d{9}\b")),
    ("imei15", re.compile(r"\b\d{15}\b")),
]


@dataclass(frozen=True)
class SensitiveHit:
    pattern: str
    count: int
    blocking: bool  # True=不可靠自动脱敏，预览拦截，须用户手动删除


def scan_sensitive(text: str) -> tuple:
    """扫描敏感模式，返回命中清单（只报模式名与次数，不回显原文）。"""
    hits = []
    for name, pat, repl in _EXTRA_PATTERNS:
        n = len(pat.findall(text or ""))
        if n:
            hits.append(SensitiveHit(name, n, blocking=repl is None))
    for name, pat in _BASE_SCAN:
        n = len(pat.findall(text or ""))
        if n:
            hits.append(SensitiveHit(name, n, blocking=False))
    return tuple(hits)


def redact_extended(text: str) -> str:
    """扩展脱敏 = 扩展模式替换 + diagnostic_bundle 基础脱敏。

    private_key 等 blocking 模式不做替换（整段密钥无法靠正则可靠清除），
    由预览判定拦截、提示用户手动删除后再确认。
    """
    out = text or ""
    for _name, pat, repl in _EXTRA_PATTERNS:
        if repl is not None:
            out = pat.sub(repl, out)
    return redact(out)


@dataclass
class PreviewItem:
    field_name: str
    label: str
    value: str                 # 脱敏后展示值（预览页看到的就是将发送的）
    included: bool = True
    toggleable: bool = False
    editable: bool = False
    hits_before: tuple = ()    # 脱敏前命中（提示用户已自动遮掉什么）
    residual_hits: tuple = ()  # 脱敏后仍残留（blocking 残留 => 预览拦截）


@dataclass
class Preview:
    items: tuple
    excluded_fields: tuple     # (字段名, 原因) 白名单外/红线字段，已排除
    warnings: tuple            # 不拦截的提醒（如步骤未填、已自动脱敏）
    blockers: tuple            # 拦截项，非空不许确认发送

    @property
    def can_confirm(self) -> bool:
        return not self.blockers

    def included_items(self) -> tuple:
        return tuple(i for i in self.items if i.included)

    def fingerprint(self) -> str:
        """已勾选内容的指纹：确认后任何改动都会让指纹变化、确认失效。"""
        blob = "\n".join(f"{i.field_name}={i.value}" for i in self.included_items())
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def build_preview(report: FeedbackReport, log_text: str = "",
                  extra_fields: dict | None = None,
                  include_log: bool = True,
                  include_usb: bool = True) -> Preview:
    """构建脱敏预览：白名单过滤 -> 脱敏 -> 残留扫描 -> 拦截/提醒判定。"""
    report.validate()
    excluded, warnings, blockers = [], [], []
    for name in (extra_fields or {}):
        if name in FORBIDDEN_FIELDS:
            excluded.append((name, "隐私红线字段，绝不收集，已排除"))
        elif name not in ALLOWED_FIELDS:
            excluded.append((name, "不在字段白名单，已排除"))
    if excluded:
        warnings.append(f"有 {len(excluded)} 个字段不在白名单/属红线，已排除不发送")

    raw = {
        "bundle_id": report.bundle_id,
        "created_at": report.created_at,
        "app_version": report.app_version,
        "device_model": report.device_model,
        "android_version": report.android_version,
        "engine": report.engine,
        "windows_version": report.windows_version,
        "error_code": report.error_code,
        "description": report.description.strip(),
        "steps": report.steps.strip(),
        "expected": report.expected.strip(),
        "actual": report.actual.strip(),
        "usb_devices": ", ".join(report.usb_devices),
        "log_tail": log_tail(log_text) if log_text else "",
    }
    items = []
    for name in ALLOWED_FIELDS:
        value_raw = raw[name]
        hits_before = scan_sensitive(value_raw)
        value = redact_extended(value_raw)
        residual = scan_sensitive(value)
        included = True
        if name == "log_tail":
            included = bool(include_log and value_raw)
        if name == "usb_devices":
            included = bool(include_usb and value_raw)
        item = PreviewItem(
            field_name=name, label=FIELD_LABELS[name], value=value,
            included=included, toggleable=name in TOGGLEABLE_FIELDS,
            editable=name in EDITABLE_FIELDS,
            hits_before=hits_before, residual_hits=residual)
        items.append(item)
        if included:
            for hit in residual:
                if hit.blocking:
                    blockers.append(
                        f"{FIELD_LABELS[name]}含{hit.pattern}，无法自动脱敏，"
                        "请手动删除后再确认")
            redacted_names = [h.pattern for h in hits_before if not h.blocking]
            if redacted_names:
                warnings.append(
                    f"{FIELD_LABELS[name]}已自动脱敏：{', '.join(sorted(set(redacted_names)))}")
    if not raw["steps"]:
        warnings.append("复现步骤未填，建议补上方便定位（不拦截发送）")
    if not raw["log_tail"]:
        warnings.append("无日志尾部，定位信息较少（不拦截发送）")
    return Preview(tuple(items), tuple(excluded), tuple(warnings), tuple(blockers))


class PreviewState(Enum):
    COLLECTED = "collected"    # 已收集，未看预览
    PREVIEWING = "previewing"  # 预览中，未确认
    CONFIRMED = "confirmed"    # 已确认，可发送/入队
    CANCELLED = "cancelled"    # 已取消，丢弃不留队列
    QUEUED = "queued"          # 已确认后进离线队列
    SENT = "sent"              # 已确认后发送完成


class PreviewSession:
    """预览确认状态机：未确认不发送；确认后改动失效；取消即丢弃。"""

    def __init__(self, report: FeedbackReport, log_text: str = "",
                 extra_fields: dict | None = None):
        self.report = report
        self.log_text = log_text
        self.extra_fields = dict(extra_fields or {})
        self.include_log = True
        self.include_usb = True
        self.state = PreviewState.COLLECTED
        self._confirmed_fingerprint = ""
        self.discarded = False

    def preview(self) -> Preview:
        if self.state is PreviewState.CANCELLED:
            raise ValueError("已取消的反馈已丢弃，不能再预览")
        if self.state is PreviewState.COLLECTED:
            self.state = PreviewState.PREVIEWING
        return build_preview(self.report, self.log_text, self.extra_fields,
                             include_log=self.include_log,
                             include_usb=self.include_usb)

    def _invalidate_if_confirmed(self) -> None:
        if self.state is PreviewState.CONFIRMED:
            self.state = PreviewState.PREVIEWING
            self._confirmed_fingerprint = ""

    def edit_field(self, field_name: str, text: str) -> None:
        if self.state in (PreviewState.CANCELLED, PreviewState.QUEUED,
                          PreviewState.SENT):
            raise ValueError(f"{self.state.value} 状态不能编辑")
        if field_name not in EDITABLE_FIELDS:
            raise ValueError(f"{field_name} 不是预览页可编辑字段")
        setattr(self.report, field_name, text)
        self._invalidate_if_confirmed()

    def set_include(self, field_name: str, included: bool) -> None:
        if self.state in (PreviewState.CANCELLED, PreviewState.QUEUED,
                          PreviewState.SENT):
            raise ValueError(f"{self.state.value} 状态不能改勾选")
        if field_name not in TOGGLEABLE_FIELDS:
            raise ValueError(f"{field_name} 不是可取消勾选字段")
        if field_name == "log_tail":
            self.include_log = bool(included)
        else:
            self.include_usb = bool(included)
        self._invalidate_if_confirmed()

    def confirm(self) -> Preview:
        if self.state is PreviewState.CANCELLED:
            raise ValueError("已取消的反馈已丢弃，不能确认")
        preview = self.preview()
        if not preview.can_confirm:
            raise ValueError("预览有拦截项，不能确认发送：" + "；".join(preview.blockers))
        self._confirmed_fingerprint = preview.fingerprint()
        self.state = PreviewState.CONFIRMED
        return preview

    def cancel(self) -> None:
        if self.state in (PreviewState.QUEUED, PreviewState.SENT):
            raise ValueError(f"{self.state.value} 状态不能取消（已入队/已发送）")
        self.state = PreviewState.CANCELLED
        self.discarded = True
        self.log_text = ""          # 取消 = 丢弃本次收集，不留日志内容
        self._confirmed_fingerprint = ""

    @property
    def can_send(self) -> bool:
        if self.state is not PreviewState.CONFIRMED:
            return False
        return self.preview().fingerprint() == self._confirmed_fingerprint

    def assert_can_send(self) -> None:
        if self.state is PreviewState.CANCELLED:
            raise PermissionError("反馈已取消并丢弃，不能发送")
        if self.state is not PreviewState.CONFIRMED:
            raise PermissionError("未经用户在预览页确认，任何数据不离开设备")
        if not self.can_send:
            raise PermissionError("确认后内容已改动，须重新预览确认")

    def mark_queued(self) -> None:
        self.assert_can_send()
        self.state = PreviewState.QUEUED

    def mark_sent(self) -> None:
        self.assert_can_send()
        self.state = PreviewState.SENT


# ---------------------------------------------------------------------------
# 2. 离线队列判定（只提醒不自动发）
# ---------------------------------------------------------------------------

QUEUE_MAX_UNSENT = 20                       # docs/FEEDBACK.md §3 上限 20 条
QUEUE_MAX_BYTES = 50 * 1024 * 1024          # §3 上限 50 MiB
QUEUE_EXPIRE_MS = 30 * 24 * 3600 * 1000     # pending 超 30 天提醒（设计值，未真机调参）
SENT_META_KEEP_MS = 7 * 24 * 3600 * 1000    # sent 元数据保留 7 天后可清理
QUEUE_MAX_RETRIES = 5                       # 失败达此次数转人工关注，不再自动提醒重试
_BACKOFF_MS = (0, 3600_000, 6 * 3600_000, 24 * 3600_000, 72 * 3600_000)


def retry_backoff_ms(retries: int) -> int:
    """失败重试退避：第 1 次失败后 1h、2 次 6h、3 次 24h、4 次起封顶 72h。"""
    if retries <= 0:
        return 0
    return _BACKOFF_MS[min(retries, len(_BACKOFF_MS) - 1)]


class QueueStatus(Enum):
    PENDING = "pending"
    FAILED = "failed"
    SENT = "sent"


class QueueAction(Enum):
    REMIND = "remind"                    # 提醒用户点一下补发（不自动发）
    WAIT = "wait"                        # 退避中，暂不提醒
    EXPIRED_REMIND = "expired_remind"    # 过期提醒：补发或手动删，不自动删
    NEEDS_ATTENTION = "needs_attention"  # 重试耗尽，转人工关注
    PRUNE_SENT = "prune_sent"            # sent 元数据可清理
    NONE = "none"


@dataclass
class QueueItem:
    bundle_id: str
    error_code: str = "ENG-000"
    created_at_ms: int = 0
    status: QueueStatus = QueueStatus.PENDING
    retries: int = 0
    size_bytes: int = 0
    last_attempt_ms: int = 0

    @classmethod
    def from_meta(cls, meta: dict, size_bytes: int = 0) -> "QueueItem":
        """适配 diagnostic_bundle.OfflineQueue 的 .json 元数据。"""
        created = meta.get("created_at", "")
        try:
            created_ms = int(datetime.fromisoformat(
                str(created).replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            created_ms = 0
        return cls(bundle_id=str(meta.get("bundle_id", "")),
                   error_code=str(meta.get("error_code", "ENG-000")),
                   created_at_ms=created_ms,
                   status=QueueStatus(str(meta.get("status", "pending"))),
                   retries=int(meta.get("retries", 0)),
                   size_bytes=size_bytes,
                   last_attempt_ms=int(meta.get("last_attempt_ms", 0)))


@dataclass(frozen=True)
class ItemAssessment:
    bundle_id: str
    action: QueueAction
    reason: str
    next_remind_ms: int = 0
    auto_send: bool = False      # 恒 False：离线队列永不自动发送
    auto_delete: bool = False    # 仅 sent 元数据清理为 True，pending/failed 恒 False


def assess_item(item: QueueItem, now_ms: int) -> ItemAssessment:
    if item.status is QueueStatus.SENT:
        if now_ms - item.created_at_ms >= SENT_META_KEEP_MS:
            return ItemAssessment(item.bundle_id, QueueAction.PRUNE_SENT,
                                  "已发送元数据超保留期，可清理", auto_delete=True)
        return ItemAssessment(item.bundle_id, QueueAction.NONE, "已发送，保留期内")
    if item.retries >= QUEUE_MAX_RETRIES:
        return ItemAssessment(item.bundle_id, QueueAction.NEEDS_ATTENTION,
                              f"已失败 {item.retries} 次，不再自动提醒，请手动处理")
    if now_ms - item.created_at_ms >= QUEUE_EXPIRE_MS:
        return ItemAssessment(item.bundle_id, QueueAction.EXPIRED_REMIND,
                              "待发超 30 天，提醒补发或手动删除（不自动删）")
    if item.status is QueueStatus.FAILED and item.last_attempt_ms:
        next_ms = item.last_attempt_ms + retry_backoff_ms(item.retries)
        if now_ms < next_ms:
            return ItemAssessment(item.bundle_id, QueueAction.WAIT,
                                  "失败退避中，到时再提醒", next_remind_ms=next_ms)
    return ItemAssessment(item.bundle_id, QueueAction.REMIND,
                          "待补发，提醒用户点一下发送（不自动发）",
                          next_remind_ms=now_ms)


@dataclass(frozen=True)
class EnqueueDecision:
    allowed: bool
    reason: str
    prune_sent_ids: tuple = ()   # 允许入队前可先清理的 sent 元数据（最旧优先）


def enqueue_decision(items, new_bundle_id: str, new_size_bytes: int,
                     now_ms: int) -> EnqueueDecision:
    """入队判定：重复拒绝；未发满 20 拒绝（不自动删 pending）；超 50MiB
    先规划清理最旧 sent，仍超则拒绝并明示。"""
    items = tuple(items)
    if any(i.bundle_id == new_bundle_id for i in items):
        return EnqueueDecision(False, f"bundle_id {new_bundle_id} 已在队列，拒绝重复入队")
    unsent = [i for i in items if i.status is not QueueStatus.SENT]
    if len(unsent) >= QUEUE_MAX_UNSENT:
        return EnqueueDecision(
            False, f"离线队列已满（{QUEUE_MAX_UNSENT} 条待发），请先补发或手动删除")
    total = sum(i.size_bytes for i in items) + max(0, new_size_bytes)
    prune = []
    if total > QUEUE_MAX_BYTES:
        for item in sorted((i for i in items if i.status is QueueStatus.SENT),
                           key=lambda i: i.created_at_ms):
            if total <= QUEUE_MAX_BYTES:
                break
            prune.append(item.bundle_id)
            total -= item.size_bytes
        if total > QUEUE_MAX_BYTES:
            return EnqueueDecision(
                False, "离线队列超 50 MiB 且无 sent 可清理，请先补发待发反馈")
    return EnqueueDecision(True, "可入队（联网后只提醒，不自动发送）", tuple(prune))


@dataclass(frozen=True)
class QueueSummary:
    unsent_count: int
    total_bytes: int
    remind_ids: tuple
    expired_ids: tuple
    attention_ids: tuple
    prune_sent_ids: tuple
    next_remind_ms: int
    auto_send: bool = False


def queue_summary(items, now_ms: int) -> QueueSummary:
    items = tuple(items)
    assessments = [assess_item(i, now_ms) for i in items]
    remind = tuple(a.bundle_id for a in assessments
                   if a.action in (QueueAction.REMIND, QueueAction.EXPIRED_REMIND))
    expired = tuple(a.bundle_id for a in assessments
                    if a.action is QueueAction.EXPIRED_REMIND)
    attention = tuple(a.bundle_id for a in assessments
                      if a.action is QueueAction.NEEDS_ATTENTION)
    prune = tuple(a.bundle_id for a in assessments
                  if a.action is QueueAction.PRUNE_SENT)
    future = [a.next_remind_ms for a in assessments
              if a.action is QueueAction.WAIT and a.next_remind_ms > now_ms]
    return QueueSummary(
        unsent_count=sum(1 for i in items if i.status is not QueueStatus.SENT),
        total_bytes=sum(i.size_bytes for i in items),
        remind_ids=remind, expired_ids=expired, attention_ids=attention,
        prune_sent_ids=prune,
        next_remind_ms=min(future) if future else (now_ms if remind else 0))


# ---------------------------------------------------------------------------
# 3. 错误码注入点登记（与各模块对齐）
# ---------------------------------------------------------------------------

KNOWN_MODULES = {
    "usb", "image", "onboarding", "safety", "compatdb", "lifecycle",
    "display", "netaudio", "storage", "input", "router", "drivers", "feedback",
}


@dataclass(frozen=True)
class InjectionPoint:
    point_id: str    # 模块.函数/位置.情形，全局唯一
    module: str


@dataclass(frozen=True)
class ErrorCodeSpec:
    code: str
    meaning: str
    user_message: str
    owner_module: str
    next_step: str
    injection_points: tuple

    @property
    def area_label(self) -> str:
        return AREA_BY_PREFIX[self.code.split("-")[0]]


def _pts(*pairs) -> tuple:
    return tuple(InjectionPoint(pid, mod) for pid, mod in pairs)


# 与 docs/FEEDBACK.md §4 已登记表逐码对齐；新增码先登记文档再加这里，
# validate_registry 会校验码集与 diagnostic_bundle.ERROR_CODES 完全一致。
ERROR_CODE_REGISTRY = {spec.code: spec for spec in (
    ErrorCodeSpec("ENG-000", "未分类引擎问题", "出了点问题，已记录", "lifecycle",
                  "在描述里写清现象，附诊断包",
                  _pts(("lifecycle.LifecycleMachine.unclassified", "lifecycle"),
                       ("netaudio.assess_connectivity.offline", "netaudio"),
                       ("input.input_mapper.unclassified", "input"))),
    ErrorCodeSpec("ENG-001", "引擎进程启动失败/秒退", "Windows 没能启动", "onboarding",
                  "换镜像/引擎重试，仍失败附诊断包",
                  _pts(("onboarding.OnboardingFlow.fail_current.first_boot", "onboarding"),
                       ("onboarding.run_health_check.engine_unavailable", "onboarding"))),
    ErrorCodeSpec("ENG-002", "引擎运行中崩溃", "Windows 意外退出", "lifecycle",
                  "从恢复卡片重启，附崩溃前日志",
                  _pts(("lifecycle.LifecycleMachine.killed", "lifecycle"),
                       ("storage.assess_recovery.damaged", "storage"))),
    ErrorCodeSpec("ENG-003", "显示异常（黑屏/花屏/分辨率）", "画面不正常", "display",
                  "切分辨率档位/横竖屏重试",
                  _pts(("display.OrientationController.surface_error", "display"),
                       ("display.compute_viewport.invalid", "display"))),
    ErrorCodeSpec("ENG-004", "性能不可用（卡死/极慢）", "运行太慢", "storage",
                  "降性能档位/关后台，附温度与档位",
                  _pts(("storage.thermal_throttle.overheat", "storage"),
                       ("lifecycle.survival_promise.unmeasured", "lifecycle"))),
    ErrorCodeSpec("USB-000", "未分类 USB 问题", "USB 出了点问题", "usb",
                  "写清设备与模式，附 VID:PID",
                  _pts(("usb.ModeTable.assess.unknown_device", "usb"))),
    ErrorCodeSpec("USB-001", "UsbManager 授权被拒/超时", "没拿到 USB 授权", "usb",
                  "重新插拔并在授权弹窗点允许",
                  _pts(("usb.decide_authorization.denied", "usb"),
                       ("usb.DeviceSession.authorize.rejected", "usb"))),
    ErrorCodeSpec("USB-002", "设备枚举不到/模式切换后丢失", "设备没识别到", "usb",
                  "换线/换口，模式切换后等重枚举",
                  _pts(("usb.DeviceSession.attach.not_enumerated", "usb"),
                       ("usb.DeviceSession.expect_migration.timeout", "usb"))),
    ErrorCodeSpec("USB-003", "fd 直通失败（getfd/device_add）", "设备直通失败", "usb",
                  "附直通日志，注明引擎",
                  _pts(("usb.DeviceSession.bind.fd_passthrough_failed", "usb"))),
    ErrorCodeSpec("DRV-000", "未分类驱动问题", "驱动出了点问题", "drivers",
                  "写清设备模式与引擎",
                  _pts(("drivers.inf.unclassified", "drivers"),
                       ("onboarding.OnboardingFlow.fail_current.driver_inject", "onboarding"))),
    ErrorCodeSpec("DRV-001", "驱动签名拦截", "驱动被签名拦下", "drivers",
                  "注明 Windows 版本与驱动来源",
                  _pts(("drivers.inf.signature_blocked", "drivers"))),
    ErrorCodeSpec("DRV-002", "架构不匹配（x64 驱动进 ARM64 等）", "驱动版本不对", "drivers",
                  "换与引擎架构一致的驱动/引擎",
                  _pts(("drivers.inf.arch_mismatch", "drivers"),
                       ("safety.recommend_engine.driver_arch_blocked", "safety"))),
    ErrorCodeSpec("DRV-003", "虚拟 COM 口不出现/工具认不到口", "串口没出现", "usb",
                  "附设备模式与工具名",
                  _pts(("usb.virtual_com.not_present", "usb"))),
    ErrorCodeSpec("IMG-000", "未分类镜像问题", "镜像出了点问题", "image",
                  "写清镜像版本与来源",
                  _pts(("image.ImageRecord.unclassified", "image"),
                       ("lifecycle.assess_import.rejected", "lifecycle"))),
    ErrorCodeSpec("IMG-001", "官方镜像下载失败/中断", "下载没完成", "image",
                  "回微软官方页重新生成直链后断点续传",
                  _pts(("image.DirectLink.download_interrupted", "image"),
                       ("image.DirectLink.expired", "image"))),
    ErrorCodeSpec("IMG-002", "镜像哈希校验失败", "文件校验没通过", "image",
                  "删除后重新下载，不带病安装",
                  _pts(("image.verify_download.hash_mismatch", "image"))),
    ErrorCodeSpec("IMG-003", "导入镜像不识别/格式不支持", "这个镜像用不了", "image",
                  "确认是官方 ISO 且架构与引擎匹配",
                  _pts(("image.verify_import.unrecognized", "image"),
                       ("onboarding.OnboardingFlow.select_image.rejected", "onboarding"))),
    ErrorCodeSpec("CMP-000", "未分类兼容问题", "这个软件跑不了", "compatdb",
                  "写清软件名/版本/架构",
                  _pts(("compatdb.CompatDB.query.no_match", "compatdb"),
                       ("safety.ReminderGate.evaluate.unknown_exe", "safety"))),
    ErrorCodeSpec("CMP-001", "安装器失败（含 NSIS 完整性报错）", "安装没成功", "router",
                  "附安装器名/版本与报错截图文字",
                  _pts(("router.route.installer_failed", "router"),
                       ("compatdb.CompatDB.backfill_run_result.install_failed", "compatdb"))),
    ErrorCodeSpec("CMP-002", "能装不能运行/闪退", "打开就退出", "compatdb",
                  "附闪退日志尾部",
                  _pts(("compatdb.CompatDB.backfill_run_result.crash", "compatdb"))),
    ErrorCodeSpec("CMP-003", "能运行但核心功能缺失", "功能不全", "compatdb",
                  "写清缺失功能与操作步骤",
                  _pts(("compatdb.CompatDB.backfill_run_result.feature_missing", "compatdb"))),
)}

_INJECTION_INDEX = {pt.point_id: spec.code
                    for spec in ERROR_CODE_REGISTRY.values()
                    for pt in spec.injection_points}
FALLBACK_CODE = "ENG-000"


def resolve_injection(point_id: str) -> tuple:
    """注入点 -> (错误码规格, 是否已登记)。未登记不崩溃，回退 ENG-000 并标 False，
    调用方应在日志里提示补登记（docs/FEEDBACK.md §4 先登记再用）。"""
    code = _INJECTION_INDEX.get(point_id)
    if code is None:
        return ERROR_CODE_REGISTRY[FALLBACK_CODE], False
    return ERROR_CODE_REGISTRY[code], True


def codes_for_module(module: str) -> tuple:
    return tuple(sorted(spec.code for spec in ERROR_CODE_REGISTRY.values()
                        if spec.owner_module == module
                        or any(p.module == module for p in spec.injection_points)))


def validate_registry(registry: dict | None = None) -> list:
    """登记表自校验，返回问题清单（空=通过）。"""
    reg = ERROR_CODE_REGISTRY if registry is None else registry
    problems = []
    if set(reg) != set(ERROR_CODES):
        problems.append(
            f"码集与 diagnostic_bundle.ERROR_CODES 不一致："
            f"多 {sorted(set(reg) - ERROR_CODES)} 少 {sorted(ERROR_CODES - set(reg))}")
    seen_points = {}
    for code, spec in sorted(reg.items()):
        if spec.code != code:
            problems.append(f"{code}: 规格 code 字段不一致 {spec.code}")
        if not re.fullmatch(r"(ENG|USB|DRV|IMG|CMP)-\d{3}", code):
            problems.append(f"{code}: 格式应为 <类>-<三位序号>")
        elif spec.area_label != AREA_BY_PREFIX[code.split("-")[0]]:
            problems.append(f"{code}: area 标签与前缀不一致")
        if spec.owner_module not in KNOWN_MODULES:
            problems.append(f"{code}: 归属模块未知 {spec.owner_module}")
        if not spec.meaning.strip() or not spec.user_message.strip() \
                or not spec.next_step.strip():
            problems.append(f"{code}: 含义/用户一句话/下一步不能为空")
        if not spec.injection_points:
            problems.append(f"{code}: 无注入点登记")
        for pt in spec.injection_points:
            if pt.module not in KNOWN_MODULES:
                problems.append(f"{code}: 注入点 {pt.point_id} 模块未知 {pt.module}")
            if not pt.point_id.startswith(pt.module + "."):
                problems.append(f"{code}: 注入点 {pt.point_id} 应以模块名开头")
            if pt.point_id in seen_points:
                problems.append(
                    f"注入点 {pt.point_id} 重复登记（{seen_points[pt.point_id]} 与 {code}）")
            seen_points[pt.point_id] = code
    return problems
