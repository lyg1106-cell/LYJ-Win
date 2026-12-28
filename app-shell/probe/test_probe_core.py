#!/usr/bin/env python3
"""probe_core 自测：python3 test_probe_core.py，
全部通过退出码 0。合成证据构造，不依赖真机/QEMU/USB 设备。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from probe_core import (ALL_EVIDENCE, EXECUTION_ORDER, PUSH_BYTES,
                        AdbState, CloseFdResult, EvidenceKind, FdCounts,
                        G0Evidence, G1Evidence, G2Evidence, G3ErrorKind,
                        G3Evidence, G4Evidence, G5Evidence, Gate,
                        GateVerdict, ProbeSession, QmpTransport,
                        RoundEvidence, TriState, assess_fd_counts,
                        assess_gate, assess_probe, assess_round,
                        validate_fdname)

V, F, U = TriState.VERIFIED, TriState.FAILED, TriState.UNKNOWN
checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def raises(fn):
    try:
        fn()
        return False
    except ValueError:
        return True


def g0(**kw):
    base = dict(greeting=V, capabilities_ok=V, guest_xhci_ok=V,
                transport=QmpTransport.UNIX_SOCKET)
    base.update(kw)
    return G0Evidence(**base)


def g1(**kw):
    base = dict(dialog_count=1, fd_value=42, vid_pid_match=V,
                adb_interface_present=V)
    base.update(kw)
    return G1Evidence(**base)


def g2(**kw):
    base = dict(fdname="usbprobe0", getfd_success=V,
                fd_counts=FdCounts(baseline=20, after_getfd=21))
    base.update(kw)
    return G2Evidence(**base)


def g3(**kw):
    base = dict(device_add_success=V, appear_seconds=2.0,
                hardware_id_match=V, winusb_bound=V, driver_code=0,
                info_usb_visible=V, unknown_device=F,
                fdname_patch_present=V, error_kind=G3ErrorKind.NONE)
    base.update(kw)
    return G3Evidence(**base)


def g4(**kw):
    base = dict(adb_state=AdbState.DEVICE, shell_echo_match=V,
                push_bytes=PUSH_BYTES, push_hash_match=V)
    base.update(kw)
    return G4Evidence(**base)


def g5(**kw):
    base = dict(device_del_success=V, device_gone=V,
                fd_counts=FdCounts(20, 21, 21, 20),
                closefd_result=CloseFdResult.EXPECTED_FAILURE,
                second_round_pass=V, fdname_reused_same=V,
                duplicate_name_error=F, unplug_explicit_error=V,
                unplug_crashed=F)
    base.update(kw)
    return G5Evidence(**base)


def round1(over=None):
    gates = {Gate.G0: g0(), Gate.G1: g1(), Gate.G2: g2(),
             Gate.G3: g3(), Gate.G4: g4(), Gate.G5: g5()}
    gates.update(over or {})
    return RoundEvidence(1, gates, ALL_EVIDENCE)


def round2(over=None):
    gates = {Gate.G1: g1(), Gate.G2: g2(), Gate.G3: g3(), Gate.G4: g4()}
    gates.update(over or {})
    return RoundEvidence(2, gates, ALL_EVIDENCE)


# ---- fdname 校验
check("fdname usbprobe0 合法", validate_fdname("usbprobe0"))
check("fdname 数字开头不合法", not validate_fdname("0probe"))
check("fdname 空/注入不合法",
      not validate_fdname("") and not validate_fdname('a";evil'))

# ---- fd 四时点
fd = assess_fd_counts(FdCounts(20, 21, 21, 20))
check("fd四时点正常 delta+1/持有/回基线/无泄漏",
      fd.getfd_delta == 1 and fd.add_held is V
      and fd.back_to_baseline is V and fd.leak is F)
fd = assess_fd_counts(FdCounts(20, 21, 21, 21))
check("fd未回基线判泄漏", fd.leak is V and fd.back_to_baseline is F)
fd = assess_fd_counts(FdCounts(20, 20, 20, 20))
check("fd getfd后没增加 delta0", fd.getfd_delta == 0)
fd = assess_fd_counts(FdCounts())
check("fd没记录全 UNKNOWN 不猜",
      fd.getfd_delta is None and fd.leak is U)
fd = assess_fd_counts(FdCounts(20, 21, 21, 19))
check("fd低于基线不可比不判泄漏", fd.leak is U)
check("fd负数构造拒绝", raises(lambda: FdCounts(baseline=-1)))

# ---- G0
check("G0 全过", assess_gate(Gate.G0, g0()).passed)
check("G0 TCP 判失败（带不了SCM_RIGHTS）",
      assess_gate(Gate.G0, g0(transport=QmpTransport.TCP)).verdict
      is GateVerdict.FAIL)
r = assess_gate(Gate.G0, G0Evidence())
check("G0 无证据判不全不冒充",
      r.verdict is GateVerdict.INCOMPLETE and len(r.missing) == 4)
check("G0 xHCI叹号判失败带下一步",
      assess_gate(Gate.G0, g0(guest_xhci_ok=F)).verdict is GateVerdict.FAIL)

# ---- G1
check("G1 全过", assess_gate(Gate.G1, g1()).passed)
check("G1 弹窗0次判失败查device_filter",
      assess_gate(Gate.G1, g1(dialog_count=0)).verdict is GateVerdict.FAIL)
check("G1 弹窗2次判失败",
      assess_gate(Gate.G1, g1(dialog_count=2)).verdict is GateVerdict.FAIL)
check("G1 fd为负判失败",
      assess_gate(Gate.G1, g1(fd_value=-1)).verdict is GateVerdict.FAIL)
check("G1 无adb接口判失败",
      assess_gate(Gate.G1, g1(adb_interface_present=F)).verdict
      is GateVerdict.FAIL)

# ---- G2 防假成功
check("G2 全过", assess_gate(Gate.G2, g2()).passed)
r = assess_gate(Gate.G2, g2(fd_counts=FdCounts(20, 20)))
check("G2 QMP成功但fd没增加判假成功失败",
      r.verdict is GateVerdict.FAIL
      and any("假成功" in x for x in r.reasons))
r = assess_gate(Gate.G2, g2(fd_counts=FdCounts(20, 23)))
check("G2 fd增加不止1判不全重测",
      r.verdict is GateVerdict.INCOMPLETE)
check("G2 fdname数字开头判失败",
      assess_gate(Gate.G2, g2(fdname="0abc")).verdict is GateVerdict.FAIL)
check("G2 没记fd数判不全",
      assess_gate(Gate.G2, g2(fd_counts=FdCounts())).verdict
      is GateVerdict.INCOMPLETE)

# ---- G3 预期失败/未知设备/真失败分开
check("G3 全过", assess_gate(Gate.G3, g3()).passed)
r = assess_gate(Gate.G3, g3(error_kind=G3ErrorKind.PROPERTY_MISSING,
                            fdname_patch_present=F))
check("G3 无补丁属性不存在判预期失败非bug",
      r.verdict is GateVerdict.EXPECTED_FAIL)
r = assess_gate(Gate.G3, g3(error_kind=G3ErrorKind.PROPERTY_MISSING,
                            fdname_patch_present=V))
check("G3 声称有补丁却属性不存在判真失败",
      r.verdict is GateVerdict.FAIL)
r = assess_gate(Gate.G3, g3(unknown_device=V))
check("G3 未知设备判单独记录不算补丁失败",
      r.verdict is GateVerdict.INCONCLUSIVE)
check("G3 Code52判失败",
      assess_gate(Gate.G3, g3(driver_code=52)).verdict is GateVerdict.FAIL)
check("G3 Code28判失败",
      assess_gate(Gate.G3, g3(driver_code=28)).verdict is GateVerdict.FAIL)
check("G3 超5秒出现判失败",
      assess_gate(Gate.G3, g3(appear_seconds=9.0)).verdict
      is GateVerdict.FAIL)
check("G3 libusb没开判失败带构建开关下一步",
      assess_gate(Gate.G3, g3(error_kind=G3ErrorKind.DRIVER_MISSING))
      .verdict is GateVerdict.FAIL)

# ---- G4
check("G4 全过", assess_gate(Gate.G4, g4()).passed)
check("G4 unauthorized判失败",
      assess_gate(Gate.G4, g4(adb_state=AdbState.UNAUTHORIZED)).verdict
      is GateVerdict.FAIL)
r = assess_gate(Gate.G4, g4(adb_state=AdbState.OFFLINE))
check("G4 offline判失败回G3",
      r.verdict is GateVerdict.FAIL
      and any("G3" in s for s in r.next_steps))
check("G4 push哈希不一致判失败",
      assess_gate(Gate.G4, g4(push_hash_match=F)).verdict
      is GateVerdict.FAIL)
check("G4 push样本非10MB判不全",
      assess_gate(Gate.G4, g4(push_bytes=1024)).verdict
      is GateVerdict.INCOMPLETE)

# ---- G5
check("G5 全过（closefd预期失败不算泄漏）",
      assess_gate(Gate.G5, g5()).passed)
check("G5 fd泄漏判失败",
      assess_gate(Gate.G5, g5(fd_counts=FdCounts(20, 21, 21, 21)))
      .verdict is GateVerdict.FAIL)
check("G5 拔线崩溃判失败",
      assess_gate(Gate.G5, g5(unplug_crashed=V)).verdict
      is GateVerdict.FAIL)
check("G5 fdname重名判失败不许换名绕过",
      assess_gate(Gate.G5, g5(duplicate_name_error=V)).verdict
      is GateVerdict.FAIL)
check("G5 第二轮未过判失败",
      assess_gate(Gate.G5, g5(second_round_pass=F)).verdict
      is GateVerdict.FAIL)

# ---- 整轮：前门不过后门 BLOCKED
r = assess_round(round1({Gate.G2: g2(fd_counts=FdCounts(20, 20))}))
check("整轮 G2假成功挡住G3-G5",
      r.first_blocking is Gate.G2
      and r.results[Gate.G3].verdict is GateVerdict.BLOCKED
      and r.results[Gate.G3].blocked_by is Gate.G2
      and r.results[Gate.G1].passed and r.results[Gate.G0].passed)
check("执行序 G1先于G0", EXECUTION_ORDER[:2] == (Gate.G1, Gate.G0))
r = assess_round(RoundEvidence(1, {Gate.G1: g1()}, frozenset()))
check("整轮缺门证据判不全并挡后门、缺证据四样汇总",
      r.first_blocking is Gate.G0
      and r.results[Gate.G2].verdict is GateVerdict.BLOCKED
      and "probe_log" in r.missing_evidence)
check("证据类型与门不符抛错",
      raises(lambda: assess_gate(Gate.G0, g1())))

# ---- 总判定
a = assess_probe(round1(), round2())
check("总判定 六门全过+第二轮复现+证据齐=PASS", a.passed)
check("总判定摘要脱敏无序列号路径",
      a.diagnostic_summary()["verdict"] == "pass"
      and "serial" not in str(a.diagnostic_summary()).lower())
a = assess_probe(round1())
check("总判定 无第二轮不算通过",
      a.verdict is GateVerdict.INCOMPLETE and a.rerun_from is Gate.G5)
a = assess_probe(RoundEvidence(1, round1().gates,
                               frozenset({EvidenceKind.PROBE_LOG})),
                 round2())
check("总判定 证据四样不齐不算通过",
      a.verdict is GateVerdict.INCOMPLETE
      and "adb_output" in a.missing_evidence)
a = assess_probe(round1({Gate.G3: g3(
    error_kind=G3ErrorKind.PROPERTY_MISSING, fdname_patch_present=F)}),
    round2())
check("总判定 G3预期失败原样上抛从G3重跑",
      a.verdict is GateVerdict.EXPECTED_FAIL and a.rerun_from is Gate.G3)
a = assess_probe(round1(), round2({Gate.G4: g4(
    adb_state=AdbState.OFFLINE)}))
check("总判定 第二轮失败不算复现成功",
      not a.passed and a.rerun_from is Gate.G4)
a = assess_probe(round1(), round2({Gate.G2: g2(fdname="other0")}))
check("总判定 第二轮换fdname不算复现",
      a.verdict is GateVerdict.FAIL and a.rerun_from is Gate.G2)
a = assess_probe(round1({Gate.G5: g5(second_round_pass=U)}), round2())
check("总判定 G5记录与第二轮实证对不上判不全",
      a.verdict is GateVerdict.INCOMPLETE)

# ---- 会话状态机
s = ProbeSession()
check("会话 首门是G1", s.next_gate is Gate.G1)
check("会话 越序记G2抛错", raises(lambda: s.record(Gate.G2, g2())))
s.record(Gate.G1, g1())
s.record(Gate.G0, g0())
r = s.record(Gate.G2, g2(fd_counts=FdCounts(20, 20)))
check("会话 G2失败后下一门仍是G2不进G3",
      not r.passed and s.next_gate is Gate.G2)
s.rerun_from(Gate.G2)
check("会话 从G2重跑清G2及之后保留G1/G0",
      s.next_gate is Gate.G2 and Gate.G1 in s.results
      and Gate.G2 not in s.results)
s.record(Gate.G2, g2())
s.record(Gate.G3, g3())
s.record(Gate.G4, g4())
s.record(Gate.G5, g5())
check("会话 六门全过", s.all_passed and s.next_gate is None)

print()
failed = [n for n, ok in checks if not ok]
print(f"{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
