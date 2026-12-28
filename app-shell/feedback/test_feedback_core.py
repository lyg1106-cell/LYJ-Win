#!/usr/bin/env python3
"""feedback_core 自测：python3 test_feedback_core.py，全部通过退出码 0。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from diagnostic_bundle import FeedbackReport
from feedback_core import (
    ALLOWED_FIELDS, ERROR_CODE_REGISTRY, QUEUE_EXPIRE_MS, QUEUE_MAX_BYTES,
    QUEUE_MAX_UNSENT, PreviewSession, PreviewState, QueueAction, QueueItem,
    QueueStatus, assess_item, build_preview, codes_for_module,
    enqueue_decision, queue_summary, redact_extended, resolve_injection,
    retry_backoff_ms, scan_sensitive, validate_registry,
)

NOW = 1_800_000_000_000
DAY = 24 * 3600 * 1000
SECRETS = ["hunter2", "test@example.com", "13800138000", "ABCDE-12345-FGHIJ-67890-KLMNO",
           "110101199001011234", "zhangsan", "39.904200,116.407400"]


def make_report(**kw):
    base = dict(description="装微信报 NSIS Error", error_code="CMP-001",
                app_version="0.1.1 (2)", device_model="PLK110",
                android_version="17 (API 37)", engine="wine_aux",
                steps="打开安装包", expected="装上", actual="报错",
                usb_devices=["05C6:9008 edl"])
    base.update(kw)
    return FeedbackReport(**base)


def main() -> int:
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"{'PASS' if cond else 'FAIL'}  {name}")

    def raises(fn, exc=(ValueError, PermissionError)):
        try:
            fn()
            return False
        except exc:
            return True

    # --- 1. 脱敏预览判定 ---
    log = ("password=hunter2 mail test@example.com phone 13800138000\n"
           "key ABCDE-12345-FGHIJ-67890-KLMNO id 110101199001011234\n"
           "path C:\\Users\\zhangsan\\app.log at 39.904200,116.407400\n"
           "ERROR CMP-001 installer failed")
    red = redact_extended(log)
    check("扩展脱敏遮掉全部假秘密", all(s not in red for s in SECRETS))
    check("扩展脱敏保留错误码行", "CMP-001" in red)
    hits = {h.pattern for h in scan_sensitive(log)}
    check("扫描识别激活密钥/身份证/坐标",
          {"activation_key", "cn_id_card", "geo_coordinate"} <= hits)
    check("扫描不回显原文", all(s not in str(scan_sensitive(log)) for s in SECRETS))

    preview = build_preview(make_report(), log,
                            extra_fields={"imei": "860123456789012",
                                          "custom_note": "x", "app_version": "dup"})
    check("预览字段全在白名单", all(i.field_name in ALLOWED_FIELDS
                                   for i in preview.items)
          and [i.field_name for i in preview.items] == list(ALLOWED_FIELDS))
    excluded = dict(preview.excluded_fields)
    check("红线字段排除并说明", "imei" in excluded and "红线" in excluded["imei"])
    check("白名单外字段排除", "custom_note" in excluded)
    blob = "\n".join(i.value for i in preview.included_items())
    check("预览含勾选项无假秘密", all(s not in blob for s in SECRETS))
    check("脱敏提醒可见", any("已自动脱敏" in w for w in preview.warnings))
    check("正常预览可确认", preview.can_confirm and not preview.blockers)

    no_steps = build_preview(make_report(steps=""), "")
    check("步骤未填只提醒不拦截", no_steps.can_confirm
          and any("复现步骤未填" in w for w in no_steps.warnings))

    blocked = build_preview(make_report(), "-----BEGIN PRIVATE KEY-----\nabc")
    check("私钥拦截预览确认", not blocked.can_confirm and blocked.blockers)

    no_log = build_preview(make_report(), log, include_log=False)
    log_item = [i for i in no_log.items if i.field_name == "log_tail"][0]
    check("日志可取消勾选", not log_item.included and log_item.toggleable)

    # 状态机：未确认不发送
    session = PreviewSession(make_report(), log)
    check("初始未确认不可发", not session.can_send
          and raises(session.assert_can_send, PermissionError))
    session.preview()
    check("预览中仍不可发", session.state is PreviewState.PREVIEWING
          and not session.can_send)
    session.confirm()
    check("确认后可发", session.can_send and session.state is PreviewState.CONFIRMED)
    session.edit_field("description", "改过的描述")
    check("确认后编辑失效须重确认", not session.can_send
          and session.state is PreviewState.PREVIEWING)
    session.confirm()
    session.set_include("log_tail", False)
    check("确认后改勾选失效", not session.can_send)
    session.confirm()
    session.mark_queued()
    check("确认后可入队", session.state is PreviewState.QUEUED)
    check("入队后不可编辑/取消", raises(lambda: session.edit_field("steps", "x"))
          and raises(session.cancel))

    cancelled = PreviewSession(make_report(), log)
    cancelled.preview()
    cancelled.cancel()
    check("取消即丢弃不留日志", cancelled.discarded and cancelled.log_text == ""
          and not cancelled.can_send and raises(cancelled.confirm))
    check("不可编辑结构化字段", raises(
        lambda: PreviewSession(make_report()).edit_field("engine", "qemu_x86")))
    check("拦截项确认被拒", raises(
        lambda: PreviewSession(make_report(),
                               "-----BEGIN PRIVATE KEY-----").confirm()))

    # --- 2. 离线队列判定 ---
    check("退避递增封顶", retry_backoff_ms(0) == 0
          and retry_backoff_ms(1) == 3600_000
          and retry_backoff_ms(2) == 6 * 3600_000
          and retry_backoff_ms(99) == 72 * 3600_000)
    pending = QueueItem("a1", created_at_ms=NOW - DAY)
    a = assess_item(pending, NOW)
    check("待发只提醒不自动发", a.action is QueueAction.REMIND
          and not a.auto_send and not a.auto_delete)
    expired = assess_item(QueueItem("a2", created_at_ms=NOW - QUEUE_EXPIRE_MS), NOW)
    check("过期只提醒不自动删", expired.action is QueueAction.EXPIRED_REMIND
          and not expired.auto_delete and not expired.auto_send)
    waiting = assess_item(QueueItem("a3", created_at_ms=NOW - DAY,
                                    status=QueueStatus.FAILED, retries=1,
                                    last_attempt_ms=NOW), NOW)
    check("失败退避中等待", waiting.action is QueueAction.WAIT
          and waiting.next_remind_ms == NOW + 3600_000)
    due = assess_item(QueueItem("a4", created_at_ms=NOW - DAY,
                                status=QueueStatus.FAILED, retries=1,
                                last_attempt_ms=NOW - 2 * 3600_000), NOW)
    check("退避到期提醒重试", due.action is QueueAction.REMIND)
    exhausted = assess_item(QueueItem("a5", created_at_ms=NOW - DAY,
                                      status=QueueStatus.FAILED, retries=5,
                                      last_attempt_ms=NOW - 30 * DAY), NOW)
    check("重试耗尽转人工关注", exhausted.action is QueueAction.NEEDS_ATTENTION)
    prune = assess_item(QueueItem("a6", created_at_ms=NOW - 8 * DAY,
                                  status=QueueStatus.SENT), NOW)
    check("sent 元数据超期可清理", prune.action is QueueAction.PRUNE_SENT
          and prune.auto_delete)

    full = [QueueItem(f"b{i}", created_at_ms=NOW) for i in range(QUEUE_MAX_UNSENT)]
    check("未发满20拒绝入队", not enqueue_decision(full, "new", 10, NOW).allowed)
    check("重复 bundle_id 拒绝", not enqueue_decision(full[:1], "b0", 10, NOW).allowed)
    check("正常可入队", enqueue_decision(full[:1], "new", 10, NOW).allowed)
    big_sent = [QueueItem("s1", created_at_ms=NOW - DAY, status=QueueStatus.SENT,
                          size_bytes=QUEUE_MAX_BYTES)]
    decision = enqueue_decision(big_sent, "new", 1024, NOW)
    check("超容量先清最旧 sent", decision.allowed
          and decision.prune_sent_ids == ("s1",))
    big_pending = [QueueItem("p1", created_at_ms=NOW, size_bytes=QUEUE_MAX_BYTES)]
    check("超容量无 sent 可清则拒绝",
          not enqueue_decision(big_pending, "new", 1024, NOW).allowed)

    summary = queue_summary([pending, QueueItem("a2", created_at_ms=NOW - QUEUE_EXPIRE_MS),
                             QueueItem("a6", created_at_ms=NOW - 8 * DAY,
                                       status=QueueStatus.SENT)], NOW)
    check("队列汇总提醒/过期/清理", summary.unsent_count == 2
          and set(summary.remind_ids) == {"a1", "a2"}
          and summary.expired_ids == ("a2",)
          and summary.prune_sent_ids == ("a6",) and not summary.auto_send)
    meta_item = QueueItem.from_meta(
        {"bundle_id": "m1", "error_code": "USB-001",
         "created_at": "2026-12-28T07:00:00+00:00", "status": "failed",
         "retries": 2}, size_bytes=99)
    check("适配文件队列元数据", meta_item.bundle_id == "m1"
          and meta_item.status is QueueStatus.FAILED and meta_item.retries == 2
          and meta_item.created_at_ms > 0)

    # --- 3. 错误码注入点登记 ---
    check("登记表自校验通过", validate_registry() == [])
    check("登记 21 码", len(ERROR_CODE_REGISTRY) == 21)
    for point, code in [("usb.decide_authorization.denied", "USB-001"),
                        ("image.verify_download.hash_mismatch", "IMG-002"),
                        ("onboarding.OnboardingFlow.fail_current.first_boot", "ENG-001"),
                        ("safety.ReminderGate.evaluate.unknown_exe", "CMP-000"),
                        ("compatdb.CompatDB.backfill_run_result.crash", "CMP-002")]:
        spec, known = resolve_injection(point)
        check(f"注入点 {point} -> {code}", known and spec.code == code)
    spec, known = resolve_injection("usb.no_such_point")
    check("未登记注入点回退 ENG-000 不崩溃", not known and spec.code == "ENG-000")
    check("按模块查码 usb", {"USB-000", "USB-001", "USB-002", "USB-003",
                             "DRV-003"} <= set(codes_for_module("usb")))
    check("按模块查码 image", {"IMG-000", "IMG-001", "IMG-002", "IMG-003"}
          <= set(codes_for_module("image")))
    check("每码有用户一句话与下一步", all(
        s.user_message and s.next_step and s.injection_points
        for s in ERROR_CODE_REGISTRY.values()))
    broken = dict(ERROR_CODE_REGISTRY)
    broken.pop("CMP-003")
    check("登记表缺码被校验发现", validate_registry(broken) != [])

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
