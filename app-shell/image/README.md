# app-shell/image — 镜像管理核心逻辑（原型，未真机验证）

Windows 镜像官方拉取不打包进 APK、官方直链约 24 小时
过期、多版本目录、下载/导入校验、空间预检、镜像与虚拟
磁盘分离（2026-12-28 口径）。纯逻辑原型：不下载、不碰
真实文件、不解析 ISO，**未真机验证**；文件属性/卷标/
哈希/剩余空间由平台层注入，目录大小为量级估计、真实
大小与哈希以微软官方页当次公布为准。

## 语言选择

Python 原型（纯标准库），与 app-shell 现有模块一致。
移植 Kotlin 时 1:1 翻译：

| Python | Kotlin 移植 |
|---|---|
| `WindowsVersion` / `Arch` / `ImageSource` / `LinkState` / `SpaceVerdict` / `ImageState` | `enum class` |
| `CatalogEntry` / `DirectLink` / `VerifyResult` / `SpacePrecheck` / `ImageRecord` / `VirtualDiskRecord` | `data class`（校验逻辑进 `init`） |
| `catalog_entry` / `classify_source` / `verify_download` / `verify_import` / `precheck_space` / `validate_separation` / `plan_delete_*` | 同名顶层函数或 `object ImageCore` |
| 时间戳由调用方注入 | `System.currentTimeMillis()` 平台层取后传入，核心不读时钟（可测） |
| `ImageRecord` / `VirtualDiskRecord` 持久化 | 平台层落 DataStore/JSON，只存元数据不存镜像内容 |

## 内容

- `image_core.py`
  - **版本目录** `CATALOG` / `catalog_entry` /
    `recommended_entry`：Win7/10/11 × x86/x64/ARM64 只列
    官方实际存在的组合（Win11 无 x86、Win7 无 ARM64
    不列、不假装有）；Win11 ARM64 推荐档，**x64 全档
    标「实验」**展示不作卖点，Win10/7 x86 为兼容档
    （老刷机工具/驱动），Win7 明示已停止支持。
  - **官方来源判定** `classify_source` / `source_notice`：
    https + 微软官方域名（子域算、防 `evil-microsoft.com`
    仿冒）+ `.iso` 结尾才算官方直链，官方页/第三方/
    本地导入/不明分开；http 官方域名降第三方（明文可
    篡改）；第三方与自备只提醒风险自担、不拦截。
  - **24h 直链过期** `DirectLink`：生成时刻注入，
    有效/将过期（剩 <1h）/已过期三态；过期不开下、
    明示回微软官方页重新生成，不缓存转发直链。
  - **下载校验** `verify_download` / `download_progress`：
    大小与官方公布须一致（给了才比）、SHA-256 给了须
    一致；无官方哈希通过但提醒未经哈希确认；空文件/
    未下完判失败。**导入校验** `verify_import`：非
    `.iso`/太小/过大/非 ISO9660 拦截明示，未探测/无
    卷标只提醒，填了哈希须一致。
  - **空间预检** `precheck_space`：ISO（已本地不重复
    算）+ 虚拟磁盘（默认目录下限，小于下限拦截）+
    4GiB 余量一次算清；不足拦截明示还差多少，刚够
    提醒余量薄，不下到一半才失败。
  - **镜像/磁盘分离** `ImageRecord` / `VirtualDiskRecord` /
    `validate_separation` / `plan_delete_image` /
    `plan_delete_disk`：ISO 只读放 `images/`、qcow2
    可写放 `disks/`，同路径/串目录/扩展名错位拦截；
    校验通过才可安装；装完删 ISO 省空间不影响系统，
    安装中删 ISO 拦截；删系统盘须二次确认、镜像保留
    可重装。
- `test_image_core.py` — 自测 50 项：
  `python3 test_image_core.py`
- `image_verify_core.py` — 官方镜像校验核心（补齐上面
  「哈希/卷标靠注入」的缺口，仍未真机验证）：
  - **ISO9660 探测** `probe_iso_bytes` / `probe_iso_file`：
    扇区 16 起扫卷描述符，主卷描述符取卷标/系统标识/
    应用标识/块大小/卷声明大小，Joliet 补充描述符取
    UCS-2 卷标（显示优先），UDF 桥识别序列
    （BEA01/NSR03/TEA01）；文件版只 seek 读描述符扇区
    不整文件读入；畸形/截断/读不到不抛错、errors 明示。
  - **可启动探测**：El Torito 启动记录 + 启动目录解析，
    校验条目（0x55AA + 字校验和）不过不猜可启动；
    平台分 x86/efi 等（多平台走分节头），不可启动只
    提醒不拦截。
  - **卷标推断** `label_hints`：架构/语言/版本启发式
    （如 `CCCOMA_X64FRE_ZH-CN_DV9`），推不出不硬凑，
    永不作拦截依据，与所选目录条目冲突只提醒人工核对。
  - **SHA-256** `sha256_file` / `sha256_bytes` /
    `hash_matches`：1MiB 流式计算，进度回调可取消，
    取消/读错结果 `complete=False` 且无 digest，绝不
    报校验通过；填了期望哈希却没算完直接判失败。
  - **综合校验** `assess_image`（纯逻辑）/
    `verify_image_file`（文件版）/ `apply_to_record`：
    来源判定、下载/导入校验复用 `image_core`
    （`classify_source` / `verify_download` /
    `verify_import`），官方直链走下载口径、本地/第三
    方走导入口径（第三方只提醒不拦截）；报告合并来源
    提示、卷标、实验档明示、截断提醒；结论回填
    `ImageRecord` 转 READY/FAILED。
- `test_image_verify_core.py` — 自测 41 项（合成 ISO
  字节构造，不依赖真实镜像）：
  `python3 test_image_verify_core.py`

## 缺口（未做 / 待真机）

- 平台层未接：官方页跳转与直链抓取（须用户在官方页
  操作生成，不代抓）、下载器与断点续传、StatFs 剩余
  空间真读、镜像/磁盘真文件增删与记录持久化。
  SHA-256 计算与 ISO9660/卷标探测已在
  `image_verify_core.py` 原型实现（合成 ISO 自测），
  但未用真实微软镜像核对卷标/启动目录/声明大小，
  真机 SAF 文件流接入未做。
- 目录 `approx_iso_bytes` 为量级估计，官方换版后大小/
  哈希变化靠下载校验注入值纠正；Win10 ARM64 官方
  渠道、Win7 官方直链可得性未实测，目录标注为规格
  推断。
- 授权激活不在本模块：镜像合法来源判定不等于已授权，
  激活走用户自备密钥/数字权利，文案在 UI 层明示。
- 多镜像并存上限、镜像去重（同哈希复用）、下载限速/
  仅 WiFi 策略未做。
