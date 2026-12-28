# app-shell/milestone — 里程碑 0 出口评审与公开前检查（原型，未真机验证）

出口判定层（对应里程碑 0 的 M0-15）：出口四条逐条判定、
M0-01–M0-14 任务证据与依赖一致性、公开前检查、达成与
可公开分开判。出口标准以 `docs/MILESTONE0.md` 为准，
先私有/达成后评估公开/仓库名 `LYJ-Win` 以
`docs/DECISIONS.md` 为准，本模块不改标准。纯逻辑原型：
不跑真机、不连 GitHub、不扫真实仓库、不改可见性、
不推送，真机证据/探针结论/扫描与复查结果由平台层与
评审人采集注入，**未真机验证**。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块一致。移植
Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `TriState` / `TaskStatus` / `Criterion` / `CriterionVerdict` / `ExitVerdict` / `PublicDecision` / `RepoVisibility` / `RiskLevel` | `enum class` |
| `TaskEvidence` / `DesktopEvidence` / `InputEvidence` / `ProbeEvidence` / `CoreActionEvidence` / `MilestoneEvidence` / `SecretScan` / `PrePublicChecks` / `CriterionResult` / `CheckResult` / `ExitAssessment` | `data class`（校验进 `init`） |
| `assess_exit` / `diagnostic_summary` / `generate_exit_report` | 同名顶层函数或 `object Milestone0Core` |
| `AcceptanceSession` | 同名 class + `StateFlow`；证据由平台层喂入 |

## 内容

- `milestone0_core.py`
  - **定版常量** `REPO_NAME="LYJ-Win"`（2026-12-28 项目
    负责人定，原建议名作废）、软件名「栖境Win」、包名
    `com.lyjandroid.windows`、备选名「栖境桌面」。
  - **任务表** `TASK_DEPENDENCIES`：M0-01–M0-15 依赖
    与 `docs/MILESTONE0.md` 一致；出口达成要求
    M0-01–M0-14 全过，M0-15 是本评审本身不自证；
    标通过必须给证据引用，依赖未过却标过判证据不一致
    不采信；证据引用疑似含凭据原文构造期拒绝。
  - **出口四条**：桌面（免 Root、x86 主线、截图+日志
    在档，x64 实验冒烟不替代）、输入（钮只进桌面后
    显示、触摸/鼠标/键盘各验一次、外接状态如实）、
    探针（G0–G5 全过+第二轮复现+证据四样+fd 四时点）、
    核心动作（完成+证据归档+回填兼容口径+实测非预测+
    样本在备用机）。已核实不成立判失败，没探出来判
    证据不全，不冒充通过。
  - **公开前检查** `PrePublicChecks`：仓库名须
    `LYJ-Win`、可见性核实、密钥扫描（只记命中数与
    类别不记原文，没扫不算干净）、禁用文件入库数
    （没查不当 0）、GPL-3.0-or-later+DCO、上游署名、
    商标复查与风险等级（高风险无 48 小时切备选名
    预案拦截）、包名风险已知悉、已知限制覆盖
    性能/x64/USB/驱动、README 定位如实、x64 实验标、
    驱动文案按引擎分、反馈入口在设置页、无微软文件。
  - **总判定** `assess_exit`：未达成→不公开只报缺口；
    达成但检查未全过→暂不公开逐项修；达成+检查全过
    →只进入评估公开，等负责人另行确认；确认齐备→
    可手动转公开。永不自动公开，确认不能绕过检查。
    达成前仓库已 public、或已公开无确认记录，标
    违规项并要求先处理。
  - **报告与摘要** `generate_exit_report` 结论先行、
    只写判定与缺口并标注未真机；`diagnostic_summary`
    只记判定与计数，不记路径/序列号/凭据。
  - **验收清单** `AcceptanceSession`：M0-15 八项，
    默认未测不冒充，标通过必须给证据。
- `test_milestone0_core.py`：自测（全过评估/确认手动
  公开、空证据、四条过/失败/不全、任务依赖不一致、
  公开前逐项拦截、提前公开违规、报告摘要、验收清单）。

## 缺口（未真机，如实标注）

- 平台层未接：真机证据真采集与归档核验、探针结论
  与 probe/ 模块真调用、GitHub 仓库可见性真查询、
  全仓密钥扫描真执行、商标检索真结果均未接；本
  模块只判注入的合成/采集信号，证据引用真伪靠
  评审人核原件。
- 仓库 `LYJ-Win` 是否已建成、是否 private、是否已
  推送，本模块不查也不断言；判定输入须以实查结果
  注入，未核实一律 UNKNOWN 拦截公开。
- 已知限制覆盖只查主题关键词，文案是否如实、商标
  风险等级是否准确靠人工评审；报告不替代法律意见。
- 与 compatdb/ 回填、feedback/ 诊断包为口径对齐，
  未做跨模块真调用；转公开后的首屏复查未建模。
