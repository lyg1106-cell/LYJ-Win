# app-shell/router — exe 分流器核心逻辑（原型，未真机验证）

静态解析 PE 并推荐引擎、查兼容清单合并结论
（2026-12-28 口径，与 safety/compatdb 一致）。纯逻辑
原型：不运行目标程序、不验签名真伪、不联网，
**未真机验证**。旧版 PocketNT/Wine/QEMU/host-native
四路评级已退役，统一三引擎口径。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块一致。
移植 Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `ExeArch` / `Engine` | `enum class`（与 safety/compatdb 共用） |
| `PeInfo` / `DllDependency` / `Requirement` / `HostCapability` / `EngineCandidate` / `RouteDecision` | `data class`（校验进 `init`） |
| `parse_pe_bytes` / `parse_pe_file` / `derive_requirement` / `recommend` / `assess` | 同名顶层函数或 `object RouterCore`；文件读取走 SAF/Uri，字节数组入核心 |
| `to_safety_*` / `build_compat_query` / `query_compat` | 同进程直接构造 safety/compatdb 类型，鸭子适配层消失 |
| SHA-256（hashlib） | `MessageDigest`，全量哈希与 compatdb 精确匹配同口径 |

## 内容

- `router_core.py`
  - **PE 解析判定** `parse_pe_bytes` / `parse_pe_file`：
    架构 x86/x64/ARM64（ARM32/IA64 等无对应档按未知
    +警告）、子系统（GUI/控制台/Native 等）、DLL 标志、
    导入与延迟导入 DLL 清单、导入函数名（上限截断）、
    DLL 依赖归类 system/bundled/unknown（unknown 不等于
    缺失）、版本资源 ProductName/FileVersion/CompanyName、
    全量 SHA-256、overlay、.NET CLR、证书表存在性。
    畸形/截断不抛错，`error`/`warnings` 明示。
  - **签名口径**：只判证书表有没有，`present_unverified`
    不冒充签名有效；喂 safety 按 UNKNOWN（不计提醒
    因子），平台层真验签后才可传 VALID。
  - **需求推导** `derive_requirement`：驱动需求分确认
    （.sys 本体/Native 子系统/内核导入/同目录 .sys 已
    解析）与疑似（同目录 .sys 未解析/.sys 字符串/
    CreateService 导入），疑似不冒充确认；WinUSB/
    libusb/COM/adb-fastboot/9008/MTK/SetupAPI+CfgMgr
    特征推 USB 直通需求，依据逐条留痕。
  - **引擎推荐** `recommend` / `assess`：镜像 safety
    分流——x86/x64 内核驱动绑 QEMU、ARM64 驱动绑
    原生、Wine 装不了 .sys、USB 连机首选 QEMU、
    未知架构默认真虚拟机、x64 全档实验标、WPF/.NET
    GUI 不首选 Wine、疑似驱动绑真虚拟机兜底并明示
    核实、安装包 overlay 大只给预测并提醒解包重测
    （测载荷不测外壳）。宿主不可用引擎跳过并写原因，
    无引擎可承诺时明示不假装能跑。
  - **兼容清单对接** `build_compat_query` / `query_compat`
    / `assess(compat_result=...)`：哈希+名称版本+架构
    注入 compatdb 查询；实测命中盖规则预测（primary
    用实测引擎、`confidence=measured`、未知提醒免除）；
    已测不支持 primary 置空明示但 `can_still_try`
    不堵死；未命中维持预测。未知 exe 仅提醒不隔离，
    默认焦点「取消」、先快照为推荐，与 safety/compatdb
    同常量。
  - **safety 适配** `to_safety_requirement` /
    `to_safety_profile`：鸭子类型注入 safety 模块构造，
    疑似驱动架构未定死时以 USB 兜底绑 QEMU 并明示。
- `exe_router.py`：CLI 入口（`--json` / `--root` /
  `--hw-virt` / `--prefer-speed`），`parse_pe`/`route`
  兼容包装（引擎名为新口径）。
- `test_router_core.py`：49 项自测，PE 样本全部合成
  构造（架构/子系统/导入/延迟导入/版本资源/证书表/
  overlay/畸形），并真接 safety/compatdb 验证适配与
  合并口径。

## 缺口

- 未真机验证；特征检测为静态推断，字符串 hint 是弱
  证据，疑似驱动须解析同目录 .sys 或真机核实后定版。
- 签名真伪未验（Authenticode 验签归平台层）；导入
  函数名上限 512 截断；版本资源只取 StringFileInfo
  三字段，VarFileInfo/翻译表未解析。
- 兼容清单种子数据未灌入时查询恒走预测；分流结果
  UI（首页卡）未做；解包安装器载荷、MSI 解析未做。
- DLL 依赖 unknown 归类不判缺失，运行时缺 DLL 的
  定位归引擎层日志与反馈诊断。
