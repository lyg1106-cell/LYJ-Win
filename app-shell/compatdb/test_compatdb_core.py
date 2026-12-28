#!/usr/bin/env python3
"""compatdb_core 自测（纯标准库，check 列表风格与同仓一致）。"""
import sys

from compatdb_core import (
    MAX_PENDING_PER_TESTER, UI_PAGES, UNKNOWN_EXE_DEFAULT_FOCUS,
    UNKNOWN_EXE_RECOMMENDED, CompatDB, CompatRecord, Engine, ExeArch,
    ExeQuery, HostCapability, MatchLevel, RecordKind, ReviewStatus,
    Verdict, normalize_name, normalize_version, validate_submission,
)

NOW = 1_800_000_000_000
DAY = 24 * 3600 * 1000
HASH_A = "a" * 64
HASH_B = "b" * 64
checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    if not cond:
        print(f"FAIL: {name}")


def rec(**kw):
    base = dict(record_id="r1", software_name="WeChat", software_version="4.0",
                arch=ExeArch.X86, engine=Engine.QEMU_X86,
                windows_label="Windows 10 x86", device_model="一加15",
                verdict=Verdict.USABLE, exe_sha256=HASH_A,
                core_actions=("登录并收发消息", "发送图片"),
                evidence_refs=("issue#12",), tester_id="tester1",
                tested_at_ms=NOW - DAY, submitted_at_ms=NOW)
    base.update(kw)
    return CompatRecord(**base)


def approved_db(*records):
    db = CompatDB()
    for r in records:
        s = db.submit(r, NOW)
        assert s.accepted, s
        rv = db.review(r.record_id, "reviewer1", True, NOW)
        assert rv.ok, rv
    return db


# ---- 归一与记录模型
check("名称归一去exe小写", normalize_name(" WeChat.EXE ") == "wechat")
check("版本归一去v", normalize_version("v4.0") == "4.0")
check("哈希小写化", rec(exe_sha256="A" * 64).exe_sha256 == HASH_A)
try:
    rec(exe_sha256="xyz")
    check("坏哈希构造拒绝", False)
except ValueError:
    check("坏哈希构造拒绝", True)
try:
    rec(reviewer_id="tester1")
    check("审核人=测试人构造拒绝", False)
except ValueError:
    check("审核人=测试人构造拒绝", True)
check("x64记录实验标", rec(arch=ExeArch.X64).experimental)
check("Win x64实验标", rec(windows_label="Windows 11 x64").experimental)
check("x86非实验", not rec().experimental)
check("指纹不含record_id", rec(record_id="x").fingerprint
      == rec(record_id="y").fingerprint)
check("90天内不 stale", not rec().is_stale(NOW))
check("超90天 stale", rec(tested_at_ms=NOW - 91 * DAY).is_stale(NOW))
check("预测展示带未实测", "未实测" in rec(
    kind=RecordKind.PREDICTED, prediction_basis="架构推断").display_verdict(NOW))

# ---- 提交校验（防灌水第一道）
check("合格实测校验过", validate_submission(rec(), NOW).ok)
check("实测未测试结论打回", not validate_submission(
    rec(verdict=Verdict.UNTESTED), NOW).ok)
check("实测无证据打回", not validate_submission(
    rec(evidence_refs=()), NOW).ok)
check("只打开主界面打回", not validate_submission(
    rec(core_actions=("打开主界面",)), NOW).ok)
check("可用无核心动作打回", not validate_submission(
    rec(core_actions=()), NOW).ok)
check("部分可用无限制打回", not validate_submission(
    rec(verdict=Verdict.PARTIAL), NOW).ok)
check("不支持无原因打回", not validate_submission(
    rec(verdict=Verdict.UNSUPPORTED, core_actions=()), NOW).ok)
check("未来实测日期打回", not validate_submission(
    rec(tested_at_ms=NOW + DAY), NOW).ok)
check("占位机型打回", not validate_submission(
    rec(device_model="未知"), NOW).ok)
check("无哈希只警告不打回", validate_submission(
    rec(exe_sha256=""), NOW).ok and validate_submission(
        rec(exe_sha256=""), NOW).warnings)
check("预测无依据打回", not validate_submission(rec(
    kind=RecordKind.PREDICTED, evidence_refs=()), NOW).ok)
check("预测有依据过", validate_submission(rec(
    kind=RecordKind.PREDICTED, evidence_refs=(),
    prediction_basis="x86无驱动，QEMU兼容优先"), NOW).ok)
check("ARM64驱动报QEMU打回", not validate_submission(rec(
    needs_kernel_driver=True, driver_arch=ExeArch.ARM64), NOW).ok)
check("x86驱动报Wine打回", not validate_submission(rec(
    engine=Engine.WINE_AUX, needs_kernel_driver=True,
    driver_arch=ExeArch.X86), NOW).ok)

# ---- 提交管线：待审/去重/限额/疑似灌水
db = CompatDB()
s = db.submit(rec(), NOW)
check("提交进待审不自动通过", s.accepted and s.status == "pending"
      and db.status_of("r1") is ReviewStatus.PENDING)
check("待审不进查询", not db.query(
    ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
    HostCapability(), NOW).in_compat_list)
s2 = db.submit(rec(record_id="r2"), NOW)
check("同指纹换id去重", not s2.accepted and s2.status == "duplicate"
      and s2.duplicate_of == "r1")
check("同record_id去重", db.submit(rec(), NOW).status == "duplicate")
bad = db.submit(rec(record_id="bad", evidence_refs=()), NOW)
check("校验不过不进队列", not bad.accepted
      and bad.status == "rejected_validation"
      and db.status_of("bad") is None)
db2 = CompatDB()
for i in range(MAX_PENDING_PER_TESTER):
    db2.submit(rec(record_id=f"p{i}", software_name=f"App{i}",
                   exe_sha256=f"{i:064x}", evidence_refs=(f"ev{i}",)), NOW)
over = db2.submit(rec(record_id="over", software_name="AppX",
                      exe_sha256="f" * 64, evidence_refs=("evx",)), NOW)
check("待审上限限流", not over.accepted and over.status == "rate_limited")
db3 = CompatDB()
db3.submit(rec(record_id="e1"), NOW)
spam = db3.submit(rec(record_id="e2", software_name="QQ",
                      exe_sha256=HASH_B), NOW)
check("同证据多软件警告", spam.accepted
      and any("疑似灌水" in w for w in spam.warnings))

# ---- 审核：审核人≠测试人、打回保留、不可重复审
check("测试人自审拒绝", not db.review("r1", "tester1", True, NOW).ok)
rv = db.review("r1", "reviewer1", True, NOW)
check("他人审核通过", rv.ok and db.status_of("r1") is ReviewStatus.APPROVED)
check("重复审核拒绝", not db.review("r1", "reviewer1", True, NOW).ok)
db4 = CompatDB()
db4.submit(rec(record_id="rj"), NOW)
check("打回状态", db4.review("rj", "reviewer1", False, NOW).ok
      and db4.status_of("rj") is ReviewStatus.REJECTED)
check("打回后原样重投去重", db4.submit(
    rec(record_id="rj2"), NOW).status == "duplicate")
check("打回不进查询", not db4.query(
    ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
    HostCapability(), NOW).in_compat_list)
check("审核不存在记录拒绝", not db4.review("nope", "rev", True, NOW).ok)

# ---- 查询：哈希/名称版本/异版本/未知
db = approved_db(rec())
q = db.query(ExeQuery("wechat.exe", "v4.0", HASH_A, ExeArch.X86),
             HostCapability(), NOW)
check("哈希命中进兼容清单", q.in_compat_list
      and q.match_level is MatchLevel.HASH and not q.unknown_exe)
check("哈希命中推荐实测引擎", q.recommended_engine is Engine.QEMU_X86
      and q.verdict_label == "已测可用" and q.record_ids == ("r1",))
q = db.query(ExeQuery("WeChat", "4.0", "", ExeArch.X86),
             HostCapability(), NOW)
check("名称版本命中", q.in_compat_list
      and q.match_level is MatchLevel.NAME_VERSION)
q = db.query(ExeQuery("WeChat", "5.0", HASH_B, ExeArch.X86),
             HostCapability(), NOW)
check("异版本只参考不进清单", not q.in_compat_list and q.unknown_exe
      and q.verdict_label == "未测试"
      and q.match_level is MatchLevel.NAME_ONLY)
q = db.query(ExeQuery("UnknownApp", "1.0", HASH_B, ExeArch.X64),
             HostCapability(), NOW)
check("未知x64实验标+预测QEMU", q.unknown_exe and q.experimental
      and q.badge == "实验" and q.recommended_engine is Engine.QEMU_X86
      and q.verdict_label == "未测试")
check("未知exe默认焦点取消", q.default_focus == "cancel"
      and q.recommended_choice == "snapshot_first")
q = db.query(ExeQuery("Tool", "1.0", "", ExeArch.ARM64),
             HostCapability(root_available=True, hw_virt_available=True), NOW)
check("ARM64预测原生", q.recommended_engine is Engine.NATIVE_ARM64_VM)
q = db.query(ExeQuery("Tool", "1.0", "", ExeArch.ARM64),
             HostCapability(), NOW)
check("无Root ARM64回退Wine标注", q.recommended_engine is Engine.WINE_AUX
      and any("未实测" in r for r in q.reasons))
q = db.query(ExeQuery("FlashTool", "1.0", "", ExeArch.X86,
                      needs_kernel_driver=True, driver_arch=ExeArch.X86),
             HostCapability(root_available=True, hw_virt_available=True), NOW)
check("x86驱动定死QEMU", q.recommended_engine is Engine.QEMU_X86
      and "完整驱动" in q.driver_note)
q = db.query(ExeQuery("FlashTool", "1.0", "", ExeArch.ARM64,
                      needs_kernel_driver=True, driver_arch=ExeArch.ARM64),
             HostCapability(), NOW)
check("ARM64驱动无原生明示无引擎", q.recommended_engine is None
      and any("不假装" in r for r in q.reasons))
q = db.query(ExeQuery("Tool", "1.0", "", ExeArch.UNKNOWN),
             HostCapability(), NOW)
check("未知架构默认真虚拟机", q.recommended_engine is Engine.QEMU_X86)

# ---- 实测优先于预测；预测被回填取代
pred = rec(record_id="pred", kind=RecordKind.PREDICTED,
           engine=Engine.WINE_AUX, evidence_refs=(),
           prediction_basis="轻量软件预测 Wine 可跑", tester_id="tester2")
db = approved_db(pred)
q = db.query(ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
             HostCapability(), NOW)
check("只有预测不进清单", not q.in_compat_list and q.verdict_label == "未测试"
      and q.recommended_engine is Engine.WINE_AUX)
meas = rec(record_id="meas", engine=Engine.WINE_AUX, tester_id="tester3",
           evidence_refs=("issue#99",))
db.submit(meas, NOW)
rv = db.review("meas", "reviewer1", True, NOW)
check("实测通过取代同组合预测", "pred" in rv.superseded_ids
      and db.status_of("pred") is ReviewStatus.SUPERSEDED)
q = db.query(ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
             HostCapability(), NOW)
check("回填后进清单", q.in_compat_list and q.verdict_label == "已测可用")
# 预测结论再好盖不过实测不支持
db = approved_db(
    rec(record_id="no", verdict=Verdict.UNSUPPORTED, core_actions=(),
        limitations="登录组件崩溃，已定位"),
    rec(record_id="yes-pred", kind=RecordKind.PREDICTED,
        engine=Engine.WINE_AUX, evidence_refs=(), tester_id="tester2",
        prediction_basis="预测 Wine 可跑"))
q = db.query(ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
             HostCapability(), NOW)
check("实测不支持优先于预测可用", q.known_unsupported
      and not q.in_compat_list and q.verdict_label == "不支持")

# ---- 冲突与待复测、取代闭环
db = approved_db(rec(record_id="c1"))
s = db.submit(rec(record_id="c2", verdict=Verdict.UNSUPPORTED,
                  core_actions=(), limitations="新固件下登录失败",
                  tester_id="tester2", evidence_refs=("issue#20",)), NOW)
check("冲突提交时预警", s.accepted and s.conflict_with == ("c1",))
rv = db.review("c2", "reviewer1", True, NOW)
check("冲突通过转待复测提示", rv.ok and "待复测" in rv.reason)
q = db.query(ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
             HostCapability(), NOW)
check("冲突查询不承诺可用", q.conflict and not q.in_compat_list
      and "待复测" in q.verdict_label)
s = db.submit(rec(record_id="c3", tester_id="tester3",
                  evidence_refs=("issue#21",),
                  core_actions=("登录收发消息复测通过",)), NOW)
rv = db.review("c3", "reviewer1", True, NOW, supersedes=("c1", "c2"))
check("复测取代旧冲突记录", rv.ok
      and db.status_of("c1") is ReviewStatus.SUPERSEDED
      and db.status_of("c2") is ReviewStatus.SUPERSEDED)
q = db.query(ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
             HostCapability(), NOW)
check("取代后恢复承诺", q.in_compat_list and not q.conflict)
db.submit(rec(record_id="other", software_name="QQ", exe_sha256=HASH_B,
              tester_id="tester9", evidence_refs=("issue#22",)), NOW)
check("不能取代异软件记录", not db.review(
    "other", "reviewer1", True, NOW, supersedes=("c3",)).ok)
# 过期实测转待复测
db = approved_db(rec(record_id="old", tested_at_ms=NOW - 100 * DAY))
q = db.query(ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
             HostCapability(), NOW)
check("过期实测待复测不进清单", not q.in_compat_list
      and "待复测" in q.verdict_label)

# ---- 部分可用/宿主不可用/回填闭环
db = approved_db(rec(record_id="part", verdict=Verdict.PARTIAL,
                     limitations="语音通话无声"))
q = db.query(ExeQuery("WeChat", "4.0", HASH_A, ExeArch.X86),
             HostCapability(), NOW)
check("部分可用进清单带限制", q.in_compat_list
      and q.verdict_label == "部分可用"
      and any("语音通话无声" in r for r in q.reasons))
db = approved_db(rec(record_id="nat", engine=Engine.NATIVE_ARM64_VM,
                     arch=ExeArch.ARM64, windows_label="Windows 11 ARM64"))
q = db.query(ExeQuery("WeChat", "4.0", HASH_A, ExeArch.ARM64),
             HostCapability(), NOW)
check("实测引擎宿主不可用不假装", not q.in_compat_list
      and any("不可用" in r for r in q.reasons))
db = CompatDB()
q0 = db.query(ExeQuery("NewApp", "2.0", HASH_B, ExeArch.X86),
              HostCapability(), NOW)
s = db.backfill_run_result(
    record_id="bf1", software_name="NewApp", software_version="2.0",
    exe_sha256=HASH_B, arch=ExeArch.X86, engine=Engine.QEMU_X86,
    windows_label="Windows 10 x86", device_model="一加15",
    verdict=Verdict.USABLE, core_actions=("完成核心流程",),
    limitations="", evidence_refs=("diag#1",), tester_id="tester1",
    now_ms=NOW)
q1 = db.query(ExeQuery("NewApp", "2.0", HASH_B, ExeArch.X86),
              HostCapability(), NOW)
check("回填前未知回填待审仍未知", q0.unknown_exe and s.accepted
      and q1.unknown_exe and not q1.in_compat_list)
db.review("bf1", "reviewer1", True, NOW)
q2 = db.query(ExeQuery("NewApp", "2.0", HASH_B, ExeArch.X86),
              HostCapability(), NOW)
check("回填审核后进清单闭环", q2.in_compat_list and not q2.unknown_exe)
check("审计留痕", [e.action for e in db.audit] == ["submit", "approve"])

# ---- 口径常量
check("两页UI", UI_PAGES == ("home", "settings"))
check("未知exe口径常量", UNKNOWN_EXE_DEFAULT_FOCUS == "cancel"
      and UNKNOWN_EXE_RECOMMENDED == "snapshot_first")

passed = sum(1 for _, c in checks if c)
print(f"\n{passed}/{len(checks)} 通过")
sys.exit(0 if passed == len(checks) else 1)
