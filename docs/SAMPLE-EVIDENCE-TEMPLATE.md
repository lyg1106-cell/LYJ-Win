# 样本证据模板（兼容性实测记录）

本模板供里程碑 0 的 M0-02 与后续兼容性实测套用：一条记录 =
**一个软件 × 一个版本 × 一个引擎档位 × 一次实测**，徽章组合
另含机型与 Windows 版本。规则源头是 `docs/COMPATIBILITY.md`，
字段与 `app-shell/compatdb/compatdb_core.py` 的 `CompatRecord`
一一对应；提交入口是 `.github/ISSUE_TEMPLATE/compatibility.yml`。
本文件只是模板与填写规则，**不含任何实测结论**；文末示例
明确标注为示例、非实测，不得当作兼容性证据引用。

## 红线（填写前先读）

- 刷机类样本与驱动实测**只用备用机**；主力机只做只读检查
  与桌面/探针验证。高风险动作（写入、解锁、降级）不在本
  模板授权范围内，须另行确认后才做，模板只记录结果。
- 证据脱敏：不记序列号、IMEI、账号、密码、激活密钥、
  文件内容；截图/录屏先遮账号与设备标识，日志先过一遍
  再贴。证据只放日志、截图、录屏、Issue 引用，不上传
  exe、ISO、专有驱动或用户数据。
- 未测只标「未测试」，不显示不支持、不推测成结论；预测与
  实测分开写，预测永远盖不过实测。
- x64（exe 或 Windows）全档标「实验」展示、不作卖点、
  未实测不进承诺名单。驱动文案按引擎分：原生引擎仅承诺
  已实测的 ARM64 驱动，完整驱动归真虚拟机，Wine 不承诺
  任何驱动。
- 未知 exe（不在兼容清单内）仅提醒不隔离，默认焦点
  「取消」，「先快照再运行」为推荐按钮；运行结果按本
  模板回填，审核通过后才进兼容清单。

## 一、空白模板（复制后逐项填写）

```markdown
### 样本实测记录
- record_id:            # 全局唯一，如 20261228-<软件>-<引擎>-01
- 软件名称 software_name:
- 软件版本 software_version:   # 精确版本，不写区间、不写「最新版」
- exe 文件名 exe_name:
- exe SHA-256 exe_sha256:      # 64 位十六进制；没有则留空并接受警告
- exe 架构 arch:               # x86 / x64 / arm64 / unknown
- 引擎 engine:                 # native_arm64_vm / qemu_x86 / wine_aux
- Windows 版本 windows_label:  # 如 Windows 10 x86 / Windows 11 ARM64
- 宿主机型 device_model:       # 机型（徽章组合必填）；芯片/内存/存储另注
- 宿主补充（不入 compatdb）:   # 芯片、内存、存储、Android 版本、栖境Win 版本/commit、QEMU 版本
- 记录类型 kind:               # measured（实测）/ predicted（预测）
- 结论 verdict:                # usable 已测可用 / partial 部分可用 / unsupported 不支持
- 核心动作 core_actions:       # 逐条写完成的核心动作与结果、耗时
- 限制/失败原因 limitations:   # partial/unsupported 必填，写清限制或定位原因
- 证据 evidence_refs:          # 日志/截图/录屏/Issue 链接，逐条列
- 预测依据 prediction_basis:   # 仅 predicted 必填；measured 应留空
- 需要内核驱动 needs_kernel_driver:  # true / false
- 驱动架构 driver_arch:        # 需要驱动时必填：x86 / x64 / arm64
- USB/COM 连机（不入 compatdb，判定参考）:  # 是否需要、模式、枚举结果
- 测试人 tester_id:
- 审核人 reviewer_id:          # 审核时填，与测试人不得相同
- 实测日期 tested_at:          # YYYY-MM-DD，不得在未来
- 提交日期 submitted_at:       # YYYY-MM-DD
- 样本来源与停止条件:          # 样本从哪来（官方下载/自备）、何时停手
```

## 二、字段对接 compatdb（校验规则）

| 模板字段 | compatdb 字段 | 必填与校验（`validate_submission` 口径） |
|---|---|---|
| record_id | `record_id` | 必填、全局唯一；换 id 原样重投仍算重复（指纹不含 id） |
| 软件名称 | `software_name` | 必填，不能是占位符（未知/test/待定等）；匹配时去 `.exe`、小写归一 |
| 软件版本 | `software_version` | 必填精确版本；`v` 前缀归一；版本区间匹配未做 |
| exe 文件名 | `exe_name` | 建议填；名称+版本匹配的辅助 |
| exe SHA-256 | `exe_sha256` | 建议填，64 位十六进制；缺失只警告（同名异包可能误配），有则哈希精确匹配最强 |
| exe 架构 | `arch` | `x86`/`x64`/`arm64`/`unknown`；x64 自动带实验标 |
| 引擎 | `engine` | `native_arm64_vm`（Root+硬件虚拟化 Win ARM64）/`qemu_x86`（免 Root QEMU 真 Windows，x86/x64 客户机同属此档，x64 另标实验）/`wine_aux`（Wine 辅助，无驱动层） |
| Windows 版本 | `windows_label` | 必填；含 x64 自动带实验标 |
| 宿主机型 | `device_model` | 必填（徽章组合），不能是占位符 |
| 记录类型 | `kind` | `measured`/`predicted`；预测展示带「预测…（未实测）」 |
| 结论 | `verdict` | `usable`/`partial`/`unsupported`；实测记录不能是 `untested`（未测不建记录，只在矩阵标未测试） |
| 核心动作 | `core_actions` | usable/partial 必填；只写「打开主界面/能打开/启动成功」类浅动作会被打回 |
| 限制/失败原因 | `limitations` | partial/unsupported 必填：部分可用写清限制，不支持定位原因 |
| 证据 | `evidence_refs` | 实测必填（日志/截图/录屏/Issue 引用）；预测附证据仍按未实测展示 |
| 预测依据 | `prediction_basis` | 预测必填（架构/驱动/上游资料）；实测应留空，带了只警告忽略 |
| 内核驱动 | `needs_kernel_driver` + `driver_arch` | 需要驱动必须给驱动架构；ARM64 驱动只能原生引擎、x86/x64 驱动只能 QEMU、Wine 不能报驱动实测，填错组合直接打回 |
| 测试人/审核人 | `tester_id` / `reviewer_id` | 测试人必填；审核人不得与测试人相同 |
| 实测/提交日期 | `tested_at_ms` / `submitted_at_ms` | 实测日期必填且不在未来；提交时间必填。模板写日期，入库时转毫秒时间戳 |
| 宿主补充、USB/COM、样本来源 | —（不入 compatdb） | 只作审核与复现参考；USB 需求在查询侧是 `ExeQuery.needs_usb_passthrough`，不进记录 |

审核口径（与 compatdb 一致）：提交一律待审、**无自动通过**；
同指纹去重（含被打回的）；单测试人待审上限 5、24h 提交
上限 10；同一证据刷多个软件会被警告疑似灌水；同组合
（软件×版本×引擎×Win×机型）异结论转「待复测」不静默
覆盖；新实测取代旧记录须显式点名，旧记录保留历史不删；
实测超过 90 天转「待复测」。

## 三、核心动作怎么写（判定依据）

只打开主界面不算通过。按样本类别至少完成并记录：

- **常用软件**：安装 → 登录 → 收发/打开文件 → 一个核心
  功能，各步结果与耗时；登录只记成功与否，不记账号。
- **工具箱/刷机工具**：只在备用机上做；记录设备枚举、
  模式切换后重枚举、完整流程走到哪一步、失败定位。
  驱动须设备真正工作，只显示安装成功不算；架构不匹配、
  签名不通过要拦截并记录。写入类动作须另行确认，未
  确认只做到只读/握手步并写明停在哪。
- **USB 探针类**：证据四样齐全才算闭环——探针日志、
  QMP 记录、设备管理器截图、adb 输出（门定义以
  `host-agent/usb-probe/README.md` 为准，本模板不改门
  标准）；fd 数四时点判定一并归档，防假成功。
- **失败记录**：写清失败在哪一步、错误码/报错原文
  （脱敏后）、已排除什么；定位不了就写「未定位」，
  结论只能是 partial/unsupported 并写限制，不猜原因。

## 四、证据链接规则

- 每条实测记录至少一条证据引用；矩阵里每个非「未测试」
  格子必须能点到对应记录（record_id）或证据链接，
  **无链接的格子一律按未测试处理**，不凭口头结论填格。
- 证据命名建议：`<record_id>-<类型>-<序号>`，如
  `20261228-example-qemu_x86-01-log-01`；链接失效或
  证据被删，该格降级回「待复测」并保留历史。
- 证据真伪与脱敏由审核人核；模板与 compatdb 校验只判
  结构口径，不判证据真伪。

## 五、兼容性矩阵（骨架，未填实测）

行 = 样本（软件×版本），列 = 四个环境。引擎三档中 QEMU
按客户机架构拆两列，x64 列全档实验标。格子只填实测
结论 + 记录链接；预测不进矩阵（预测单独走 predicted
记录展示）。下表 9 行为样本槽位，全部未测试，实测后
逐格替换为「结论（record_id 链接）」：

| 样本槽位（软件×版本，实测时填精确版本） | QEMU x86 客户机 | QEMU x64 客户机（实验档） | 原生 ARM64 虚拟机 | Wine 辅助 |
|---|---|---|---|---|
| S01 常用软件 A（安装/登录/收发） | 未测试 | 未测试 | 未测试 | 未测试 |
| S02 常用软件 B（安装/登录/核心功能） | 未测试 | 未测试 | 未测试 | 未测试 |
| S03 浏览器下载并安装一个工具 | 未测试 | 未测试 | 未测试 | 未测试 |
| S04 adb/fastboot 形态工具 | 未测试 | 未测试 | 未测试 | 未测试 |
| S05 MTK 类工具（备用机） | 未测试 | 未测试 | 未测试 | 未测试 |
| S06 高通 9008 类工具（备用机） | 未测试 | 未测试 | 未测试 | 未测试 |
| S07 三星 Odin 类工具（备用机） | 未测试 | 未测试 | 未测试 | 未测试 |
| S08 通用工具箱样本 | 未测试 | 未测试 | 未测试 | 未测试 |
| S09 办公/文档类常用软件 | 未测试 | 未测试 | 未测试 | 未测试 |

矩阵填写规则：

- 一格 = 一条已审核实测记录的展示；同格多机型多记录时
  逐条列机型，不合并成一句「可用」。
- 结论用词与 compatdb 展示一致：已测可用 / 部分可用 /
  不支持 / 未测试 / 待复测（超 90 天或同组合冲突）。
- 降级公示并保留历史：新结论取代旧结论时旧格内容进
  历史，不静默覆盖。
- 驱动类格子按引擎分文案：原生列只写已实测 ARM64
  驱动，完整驱动结论只出现在 QEMU 列，Wine 列不写
  驱动结论。

## 六、与 Issue 表单的对接

`.github/ISSUE_TEMPLATE/compatibility.yml` 字段映射：
宿主机型→`device_model`（芯片/内存/存储进宿主补充）、
引擎档位→`engine`、Windows 版本→`windows_label`、
被测对象与版本→`software_name`+`software_version`、
核心动作与结果→`core_actions`+`limitations`、
结论→`verdict`、证据→`evidence_refs`。表单未覆盖的
`record_id`、exe 哈希/架构、驱动需求、测试人/日期在
审核入库时按本模板补齐。已知对接缺口：表单引擎选项
「免Root QEMU（x64实验档）」与 compatdb 的 `qemu_x86`
一档（含 x86/x64 客户机）口径不完全对齐，入库时以
`windows_label` 架构判实验标，表单文案待复核时再改。

## 七、填写示例（示例，非实测）

> 以下整段是**填写示例**：软件、机型、日期、链接均为
> 虚构占位，未在任何真机上测过，不得引用为兼容性
> 结论，不得填入矩阵。

```markdown
### 样本实测记录（示例，非实测）
- record_id: EXAMPLE-0001
- 软件名称 software_name: 示例软件 ExampleApp
- 软件版本 software_version: 1.0.0
- exe 文件名 exe_name: ExampleApp-Setup.exe
- exe SHA-256 exe_sha256: （示例留空，真实提交建议填 64 位哈希）
- exe 架构 arch: x86
- 引擎 engine: qemu_x86
- Windows 版本 windows_label: Windows 10 x86
- 宿主机型 device_model: 示例机型（虚构）
- 宿主补充（不入 compatdb）: 示例芯片 / 12GiB / 256GiB，栖境Win 示例版本
- 记录类型 kind: measured
- 结论 verdict: partial
- 核心动作 core_actions: 安装完成（示例耗时）；登录成功；
  发送一条文本消息成功；文件发送未完成（见限制）
- 限制/失败原因 limitations: 示例限制：大文件发送超时，
  原因未定位
- 证据 evidence_refs: https://example.invalid/EXAMPLE-0001-log-01
  （示例链接，不存在）
- 预测依据 prediction_basis: （实测留空）
- 需要内核驱动 needs_kernel_driver: false
- 驱动架构 driver_arch: （不需要驱动，留空）
- USB/COM 连机: 不需要
- 测试人 tester_id: example-tester
- 审核人 reviewer_id: example-reviewer
- 实测日期 tested_at: 2026-12-28（示例日期）
- 提交日期 submitted_at: 2026-12-28（示例日期）
- 样本来源与停止条件: 示例：官方下载；写入类动作未做
```

矩阵示例行（同样非实测）：S01 示例软件 ExampleApp 1.0.0
在 QEMU x86 列填「部分可用（EXAMPLE-0001）」，其余列
保持未测试——真实填写时 record_id 须换成已审核的真实
记录并附可达证据链接。

## 提交前自查

- [ ] 软件×版本×引擎×机型四要素齐全，版本是精确版本
- [ ] 核心动作写的是真动作，不是只打开主界面
- [ ] partial/unsupported 已写限制/失败定位
- [ ] 证据链接可达且已脱敏（无序列号/IMEI/账号/密钥）
- [ ] 刷机/驱动样本确在备用机上做，写入动作已另行确认
- [ ] x64 已标实验；驱动结论与引擎对得上
- [ ] 测试人、实测日期已填；审核人将由他人担任
