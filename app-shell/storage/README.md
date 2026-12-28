# app-shell/storage — 存储/快照/性能档位核心逻辑（原型，未真机验证）

qcow2 稀疏、外部 overlay 快照回滚、完整备份校验、损坏三级
恢复、空间不足拦截；性能三档按宿主核数/内存分配、温控降档
（梦梦的muse 存储/快照/备份规格，2026-12-28）。本模块是
纯逻辑原型：只生成参数与状态判定，不调 Android API、不起
QEMU、不碰真实文件，**未真机验证**，阈值（空间红线/链层
上限/档位数值）为设计规格、待真机调参。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块
（feedback / router / icons / input / display / netaudio）一致。
移植 Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `DiskController` / `CacheMode` / `SpaceLevel` / `SnapshotKind` / `AutoSnapshotTrigger` / `VerifyState` / `DamageLevel` / `RecoveryAction` / `PerfTier` / `EngineKind` / `ThermalState` | `enum class` |
| `ImageSpec` / `SpaceReport` / `Snapshot` / `RollbackPlan` / `PrunePlan` / `BackupManifest` / `RecoveryPlan` / `HostSpec` / `Allocation` | `data class`（校验逻辑进 `init`） |
| `qemu_img_create_args` / `qemu_drive_args` / `assess_space` / `assess_recovery` / `allocate` / `recommend_tier` / `qemu_perf_args` | 同名顶层函数或 `object StorageCore`；参数列表直接喂 `ProcessBuilder`，不拼 shell |
| `SnapshotChain` / `ThermalController` | 同名 class；返回的指令 dict 改 sealed class，由平台层执行删文件/建 overlay/调档 |
| `BackupManifest.to_dict/from_dict` | `kotlinx.serialization` 或手写 JSON，字段名不变 |
| 时间戳由调用方注入 | `System.currentTimeMillis()` 在平台层取后传入，核心逻辑不读时钟（可测） |

## 内容

- `storage_core.py`
  - **镜像规格** `ImageSpec` / `qemu_img_create_args` /
    `qemu_drive_args`：qcow2 稀疏（预分配关）、cluster 64K
    默认、压缩不默认（性能优先）、默认 64GiB（下限 16GiB）；
    控制器 virtio-blk 首选、NVMe/SATA 回退（inbox 驱动、
    安装可识别）；缓存默认 writethrough 断电保守，
    discard/detect-zeroes unmap 回收空间；overlay 建层
    参数带 backing 不带容量；扩容只许扩不许缩，附客户机
    扩分区指引文案。
  - **空间判定** `assess_space` / `can_write`：实际/虚拟/
    剩余三数双显示；剩余 <8GiB 提醒、<2GiB（或大写入后
    跌破）拦截并明示，先清理再重试、不写坏镜像；稀疏
    超额承诺（虚拟长满所需 > 剩余）明示；盘内九成提醒。
  - **快照链** `SnapshotChain`：外部 overlay 模型——打
    快照冻结当前可写层为只读 backing 并新建 overlay；
    回滚先出计划（丢弃其后快照与当前层、二次确认、明示
    不可恢复，崩溃一致快照额外提示磁盘检查），未确认
    拒绝执行；自动快照（系统/驱动更新等熔断变更前）
    滚动保留默认 3 个、只删最旧自动、手动永不动，删
    中间层须先 `qemu-img commit` 合并不直接删文件；
    链深 ≥6 提醒合并、≥8 到顶拒绝再打。
  - **备份清单** `BackupManifest`：版本/时间/虚拟容量/
    实际大小/SHA-256/来源快照/校验状态；校验状态机
    未验→通过/失败可复验，没算校验和不许标记；只有
    校验通过才算可信备份（没验过不算备份）；dict 往返
    供落盘/导出。
  - **损坏三级恢复** `assess_recovery`：一级元数据损坏
    先拷贝留底再 `qemu-img check -r leaks` 修复；二级
    文件系统损坏回滚最近快照；三级完整备份还原；只有
    未验备份时冒险选项明示风险；无快照无备份明示重装、
    数据不可恢复、旧镜像不自动删除。每级写清数据损失
    与确认要求，不静默删数据。
  - **性能档位** `allocate` / `recommend_tier` /
    `qemu_perf_args`：省电/均衡/性能三档按宿主核数/内存
    分配 vCPU 与内存（如 8 核 16G → 2/4/6 核、4/6/8GiB），
    宿主保留至少 4GiB 或四分之一内存，封顶明示；小机器
    默认省电、x64 模拟引擎不默认性能档且发热明示；
    原生 `-accel kvm -cpu host`、模拟 `tcg,thread=multi`；
    手机省电模式未充电时最高均衡、明示不偷偷降。
  - **温控降档** `ThermalController`：安卓热状态 0..6
    映射正常/微热（限 CPU 75% 不降档）/发热（降一档）/
    过热（直降省电、限 40%、提示先保存）；降档立即、
    升档防抖（连续两次低温才升一格）；不杀 Windows、
    不丢会话、不静默关机。
- `test_storage_core.py` — 自测 73 项：
  `python3 test_storage_core.py`

## 缺口（未做 / 待真机）

- 平台层未接：qemu-img/QEMU 参数真下发、快照删层与
  commit 合并真执行、备份拷贝与校验和计算、空间余量
  真读取（StatFs）、热状态真监听（PowerManager）、
  CPU 上限真执行（cgroup/线程亲和）、省电模式真感知。
- 阈值未真机调参：空间 8/2GiB 红线、链层 6/8、档位
  核数/内存公式、温控映射与防抖次数，都要按真机帧率/
  发热/耗电实测校准；大核/小核异构调度未做。
- 增量备份未做（首版完整备份为主，规格口径）；备份
  加密、异地/云端备份、备份抽查真实还原流程未做，
  校验目前只有校验和一层。
- 快照一致性靠调用方标注，客户机同步（qemu-guest-agent
  fsfreeze）通道未接；内部快照（单文件便携）未做，
  与外部 overlay 二选一待定版。
- 镜像损坏判定输入（DamageLevel）靠平台层解析
  `qemu-img check` 输出，未写解析器；trim/discard 真实
  回收效果、扩容后客户机分区自动扩展未验证。
