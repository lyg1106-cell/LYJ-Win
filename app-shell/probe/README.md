# app-shell/probe — USB fd 直通探针 G0–G5 证据判定（原型，未真机验证）

探针真机执行后的证据判定层：六道门逐门判定、fd 数
四时点、第二轮复现与证据四样总判定（对应里程碑 0 的
M0-11 G0–G2、M0-12 G3、M0-13 G4–G5）。门定义以
`host-agent/usb-probe/README.md` 为准，本模块不改门
标准。纯逻辑原型：不枚举 USB、不申请授权、不连 QMP、
不传 fd、不起进程，探针日志/QMP 返回/fd 数/客户机
状态由平台层真机采集后注入，**未真机验证**。
探针通过只证明 fd 直通闭环，不证明模式切换、MTK
时序、自动授权（那是编排层验收）。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块一致。移植
Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `TriState` / `Gate` / `GateVerdict` / `EvidenceKind` / `QmpTransport` / `G3ErrorKind` / `AdbState` / `CloseFdResult` | `enum class` |
| `GateSpec` / `FdCounts` / `FdAssessment` / `G0Evidence`–`G5Evidence` / `GateResult` / `RoundEvidence` / `RoundResult` / `ProbeAssessment` | `data class`（校验进 `init`） |
| `validate_fdname` / `assess_fd_counts` / `assess_gate` / `assess_round` / `assess_probe` | 同名顶层函数或 `object ProbeCore` |
| `ProbeSession` | 同名 class + `StateFlow`；真机证据由平台层喂入 |

## 内容

- `probe_core.py`
  - **门规格** `GATE_SPECS`：G0 QMP 握手、G1 授权
    打开、G2 getfd、G3 device_add、G4 adb 连通、
    G5 清理复现的标题/里程碑单号/通过标准/每门
    至少要留的证据。执行序 `EXECUTION_ORDER` 为
    G1→G0→G2→G3→G4→G5（按钮一先过 G1，按钮二
    连做 G0+G2+G3），门号不等于执行序；前门不过
    后门 `BLOCKED` 不判定、不跳门。
  - **三态信号** `TriState`：已核实/已核实不成立/
    没探出来。没探出来一律判证据不全，不猜、
    不当成功；缺证据不冒充通过。
  - **fdname 校验** `validate_fdname`：字母开头
    （monitor 拒绝数字开头），与探针
    `checkFdName` 同口径，非法在发命令前拦。
  - **fd 四时点** `FdCounts`/`assess_fd_counts`：
    基线/getfd 后/device_add 后/device_del 后。
    getfd 后恰好 +1 才算真带 ancillary data，
    成功但没增加判假成功，增加不止 1 判不可比
    重测；泄漏只看 device_del 后回不回基线，
    低于基线判不可比不硬判。
  - **单门判定** `assess_gate`：G0 拒 TCP（带不了
    SCM_RIGHTS）；G1 弹窗恰好一次、fd>0、VID/PID
    一致、接口 FF/42/01；G2 防假成功；G3 把
    预期失败（无 fdname 补丁报属性不存在，非
    探针 bug）、未知设备（INF 没覆盖，单独记录
    不算补丁失败）、真失败（Code 28/52、超 5 秒、
    libusb 没开）三者分开；G4 adb 状态/shell
    回显/push 10MB 哈希，offline 回 G3；G5
    closefd 同名预期失败不算泄漏、第二轮复用
    同名不许换名绕过、拔线明确报错不崩溃。
    每门失败带人话原因与下一步（探针 README
    排障口径）。
  - **整轮/总判定** `assess_round`/`assess_probe`：
    按执行序逐门挡门；总判定须 G0–G5 全过 +
    第二轮 G1–G4 复现（第二轮给了 G0 证据一并
    判定）+ 证据四样（探针日志/QMP 记录/设备
    管理器截图/adb 输出）齐；G5 记录与第二轮
    实证对账、fdname 两轮同名对账，对不上不
    冒充通过；未过明示从哪门重跑。
  - **会话状态机** `ProbeSession`：越序记录抛错，
    失败后下一门仍是失败门，`rerun_from` 清该门
    及之后记录保留已过前门。
  - **脱敏摘要** `diagnostic_summary`：只记门号/
    判定/缺失证据，不记序列号、IMEI、socket
    路径与文件路径。
- `test_probe_core.py`：自测 58 项（fdname、fd 四
  时点、六门过/失败/不全、预期失败与未知设备
  分流、整轮挡门、总判定复现与证据四样、会话
  状态机）。

## 缺口（未真机，如实标注）

- 平台层未接：探针日志/QMP 返回真解析、QEMU 进程
  fd 数真采集（/proc 读取权限与 PRoot 内外可见性）、
  客户机设备出现/Code/info usb 真信号、adb 输出
  真解析、证据四样附件归档均未接；本模块只判
  注入的合成/采集信号。
- G3 在 QEMU fdname 补丁落地前必然预期失败，
  本判定层已按预期失败分流，但补丁 apply/编译/
  真机 G3 均未跑；5 秒出现时限、push 10MB 为
  探针规格值，TCG 慢速下是否要放宽待真机校准。
- 第二轮范围按探针 README 取 G1–G4（G0 含在
  按钮二、给了证据一并判），与里程碑出口
  「G0–G5 全过且第二轮复现」的对齐口径待
  M0-13 真跑时确认。
- 与 usb/ 编排（模式表/授权绑定/迁移）、feedback/
  诊断包的衔接为口径对齐，未做跨模块真调用；
  判定结果回填兼容口径的格式未对接。
