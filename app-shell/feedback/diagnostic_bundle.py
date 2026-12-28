#!/usr/bin/env python3
"""诊断包原型：收集字段 -> 脱敏 -> 打包 zip -> 生成 GitHub Issue 正文/链接 -> 离线队列。

规格见 docs/FEEDBACK.md。纯标准库，无网络请求：只生成链接，不发送任何数据。
App 接入时把 collect 的输入换成真实 Build/引擎/日志数据，脱敏与打包逻辑共用。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.parse
import uuid
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# --- 错误码（与 docs/FEEDBACK.md §4 登记表同步，新增先登记再加这里） ---
ERROR_CODES = {
    "ENG-000", "ENG-001", "ENG-002", "ENG-003", "ENG-004",
    "USB-000", "USB-001", "USB-002", "USB-003",
    "DRV-000", "DRV-001", "DRV-002", "DRV-003",
    "IMG-000", "IMG-001", "IMG-002", "IMG-003",
    "CMP-000", "CMP-001", "CMP-002", "CMP-003",
}
AREA_BY_PREFIX = {
    "ENG": "area:engine", "USB": "area:usb", "DRV": "area:driver",
    "IMG": "area:image", "CMP": "area:compat",
}
# 三引擎口径（与 safety/launch/compatdb 的 Engine 同名同值）+ none=未进引擎。
# x64 客户机同属 qemu_x86 档（实验标由 windows_version/徽章表达，不另设引擎档）。
ENGINES = {"native_arm64_vm", "qemu_x86", "wine_aux", "none"}
# 旧诊断包/旧 Issue 表单的引擎名 -> 现行口径，读入时归一，不再新产出旧名。
ENGINE_ALIASES = {
    "compat": "wine_aux",            # 旧兼容层档
    "qemu-x86": "qemu_x86",
    "qemu-x64": "qemu_x86",          # x64 客户机同档，实验标另行表达
    "qemu_x64": "qemu_x86",
    "droidvm-arm64": "native_arm64_vm",
    "native-arm64": "native_arm64_vm",
    "native_arm64": "native_arm64_vm",
    "wine": "wine_aux",
}


def normalize_engine(engine: str) -> str:
    """引擎名归一到三引擎口径；未知值原样返回，交 validate 拒绝。"""
    e = str(engine).strip()
    return ENGINE_ALIASES.get(e, e)
LOG_TAIL_LINES = 200
LOG_TAIL_MAX_BYTES = 64 * 1024
ISSUE_BODY_MAX_CHARS = 6000

# --- 脱敏（docs/FEEDBACK.md §6） ---
_REDACT_PATTERNS = [
    # 键值类凭据
    (re.compile(r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|authorization|cookie)\b(\s*[:=]\s*)\S+"),
     r"\1\2[REDACTED]"),
    # 序列号类
    (re.compile(r"(?i)\b(serial|sn|imei|imsi)\b(\s*[:=]\s*)\S+"), r"\1\2[REDACTED]"),
    # Bearer token
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+"), "Bearer [REDACTED]"),
    # 邮箱
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[REDACTED-EMAIL]"),
    # MAC 地址
    (re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"), "[REDACTED-MAC]"),
    # IPv4
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[REDACTED-IP]"),
    # 手机号（中国大陆 11 位）与 IMEI（15 位），长数字串一并遮
    (re.compile(r"\b1[3-9]\d{9}\b"), "[REDACTED-PHONE]"),
    (re.compile(r"\b\d{15}\b"), "[REDACTED-IMEI]"),
    # 路径中的用户名段
    (re.compile(r"(/home/)[^/\s]+"), r"\1[REDACTED]"),
    (re.compile(r"(/Users/)[^/\s]+"), r"\1[REDACTED]"),
]


def redact(text: str) -> str:
    """对日志/描述做自动脱敏。收集端不应写入凭据，此为最后一道。"""
    for pat, repl in _REDACT_PATTERNS:
        text = pat.sub(repl, text)
    return text


def log_tail(log_text: str, lines: int = LOG_TAIL_LINES,
             max_bytes: int = LOG_TAIL_MAX_BYTES) -> str:
    tail = "\n".join(log_text.splitlines()[-lines:])
    encoded = tail.encode("utf-8", "replace")
    if len(encoded) > max_bytes:
        tail = encoded[-max_bytes:].decode("utf-8", "ignore")
        tail = "[...日志过长，已截断...]\n" + tail
    return tail


@dataclass
class FeedbackReport:
    description: str
    error_code: str = "ENG-000"
    app_version: str = "unknown"
    device_model: str = "unknown"
    android_version: str = "unknown"
    engine: str = "none"
    windows_version: str = "none"
    steps: str = ""
    expected: str = ""
    actual: str = ""
    usb_devices: list = field(default_factory=list)  # 只放 VID:PID 与模式名
    bundle_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def validate(self) -> None:
        if not self.description.strip():
            raise ValueError("description 不能为空")
        if self.error_code not in ERROR_CODES:
            raise ValueError(f"未登记的错误码: {self.error_code}（先在 docs/FEEDBACK.md §4 登记）")
        self.engine = normalize_engine(self.engine)
        if self.engine not in ENGINES:
            raise ValueError(f"未知引擎: {self.engine}，可选 {sorted(ENGINES)}")
        for dev in self.usb_devices:
            if not re.fullmatch(r"[0-9A-Fa-f]{4}:[0-9A-Fa-f]{4}( .+)?", str(dev)):
                raise ValueError(f"usb_devices 只许 VID:PID 形式，收到: {dev!r}")

    @property
    def area_label(self) -> str:
        return AREA_BY_PREFIX[self.error_code.split("-")[0]]


def issue_title(report: FeedbackReport) -> str:
    return f"[{report.error_code}] {report.description.strip()[:60]} ({report.bundle_id})"


def issue_body(report: FeedbackReport, redacted_log: str) -> str:
    """生成 Issue 正文 markdown，字段与 .github/ISSUE_TEMPLATE/feedback.yml 对齐。"""
    log_excerpt = "\n".join(redacted_log.splitlines()[-50:])
    body = f"""### 现象描述
{redact(report.description.strip())}

### 复现步骤
{redact(report.steps.strip()) or '（未填）'}

### 期望 / 实际
- 期望：{redact(report.expected.strip()) or '（未填）'}
- 实际：{redact(report.actual.strip()) or '（未填）'}

### 环境
| 字段 | 值 |
|---|---|
| bundle_id | `{report.bundle_id}` |
| error_code | `{report.error_code}` |
| app_version | {report.app_version} |
| device_model | {report.device_model} |
| android_version | {report.android_version} |
| engine | {report.engine} |
| windows_version | {report.windows_version} |
| usb_devices | {', '.join(report.usb_devices) or '（无）'} |
| created_at | {report.created_at} |

### 日志尾部（已脱敏，全量见诊断包附件）
```text
{log_excerpt or '（无日志）'}
```

- [x] 我已在预览页确认以上内容，诊断包 zip 已导出并将作为附件上传
"""
    if len(body) > ISSUE_BODY_MAX_CHARS:
        body = body[:ISSUE_BODY_MAX_CHARS] + "\n\n（正文过长已截断，全量见诊断包附件）\n"
    return body


def issue_url(report: FeedbackReport, body: str, owner: str = "OWNER",
              repo: str = "REPO") -> str:
    """生成预填 Issue 链接。owner/repo 定名建仓后由配置注入，不硬编码假地址。"""
    params = urllib.parse.urlencode({
        "title": issue_title(report),
        "body": body,
        "labels": f"feedback,{report.area_label},triage",
    })
    return f"https://github.com/{owner}/{repo}/issues/new?{params}"


def build_bundle(report: FeedbackReport, log_text: str, out_dir: Path) -> Path:
    """打包诊断包 zip，返回路径。日志与描述入包前脱敏。"""
    report.validate()
    out_dir.mkdir(parents=True, exist_ok=True)
    redacted_log = redact(log_tail(log_text))
    body = issue_body(report, redacted_log)
    env = {k: getattr(report, k) for k in
           ("app_version", "device_model", "android_version", "engine",
            "windows_version", "usb_devices")}
    files = {
        "report.md": body,
        "env.json": json.dumps(env, ensure_ascii=False, indent=2),
        "logs/redacted.log": redacted_log,
    }
    manifest = {
        **asdict(report),
        "description": redact(report.description),
        "steps": redact(report.steps),
        "files": {name: hashlib.sha256(content.encode()).hexdigest()
                  for name, content in files.items()},
    }
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2)
    zip_path = out_dir / f"qijingwin-feedback-{report.bundle_id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return zip_path


# --- 离线队列（docs/FEEDBACK.md §3） ---
class OfflineQueue:
    MAX_ITEMS = 20

    def __init__(self, queue_dir: Path):
        self.dir = Path(queue_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def enqueue(self, zip_path: Path, report: FeedbackReport) -> Path:
        pending = [m for m in self.list() if m["status"] == "pending"]
        if len(pending) >= self.MAX_ITEMS:
            raise RuntimeError(f"离线队列已满（{self.MAX_ITEMS} 条待发），请先补发")
        dest = self.dir / Path(zip_path).name
        dest.write_bytes(Path(zip_path).read_bytes())
        meta = {"bundle_id": report.bundle_id, "error_code": report.error_code,
                "created_at": report.created_at, "status": "pending", "retries": 0,
                "zip": dest.name}
        (self.dir / f"{report.bundle_id}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return dest

    def list(self) -> list:
        items = []
        for meta_file in sorted(self.dir.glob("*.json")):
            items.append(json.loads(meta_file.read_text(encoding="utf-8")))
        return items

    def mark(self, bundle_id: str, status: str) -> None:
        meta_file = self.dir / f"{bundle_id}.json"
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        meta["status"] = status
        if status == "failed":
            meta["retries"] += 1
        meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        if status == "sent":
            (self.dir / meta["zip"]).unlink(missing_ok=True)


def _demo(out_dir: Path) -> int:
    report = FeedbackReport(
        description="装电脑版微信报 NSIS Error",
        error_code="CMP-001", app_version="0.1.1 (2)",
        device_model="PLK110", android_version="17 (API 37)",
        engine="wine_aux", windows_version="none",
        steps="打开微信安装包 -> 下一步",
        expected="正常安装", actual="弹 NSIS integrity check failed",
        usb_devices=["05C6:9008 edl"],
    )
    fake_log = "\n".join(
        [f"line {i} normal" for i in range(300)]
        + ["installer failed password=hunter2 token: abc123",
           "user mail test@example.com phone 13800138000 imei 860123456789012",
           "path /home/zhangsan/app.log mac AA:BB:CC:DD:EE:FF ip 192.168.1.5"])
    zip_path = build_bundle(report, fake_log, out_dir)
    body = issue_body(report, redact(log_tail(fake_log)))
    print(f"bundle: {zip_path}")
    print(f"title: {issue_title(report)}")
    print(f"issue_url: {issue_url(report, body)[:160]}...")
    queue = OfflineQueue(out_dir / "queue")
    queue.enqueue(zip_path, report)
    print(f"queue: {queue.list()}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="诊断包原型（只生成，不发送）")
    parser.add_argument("--demo", action="store_true", help="用假数据跑一遍全流程")
    parser.add_argument("--out", default=".", help="输出目录")
    args = parser.parse_args(argv)
    if args.demo:
        return _demo(Path(args.out))
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
