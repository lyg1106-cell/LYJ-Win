# app-shell/feedback — 一键反馈与诊断包原型

规格与处理 SOP 见 [docs/FEEDBACK.md](../../docs/FEEDBACK.md)。
反馈入口在「设置 → 反馈与诊断」（UI 只留首页+设置，不新增 Tab）。

## 文件

- `diagnostic_bundle.py`：字段收集模型、基础日志脱敏、打包诊断包 zip、
  生成 GitHub Issue 正文/预填链接、文件离线队列。纯 Python 标准库，只生成不发送。
- `feedback_core.py`：核心逻辑升级（纯判定，不发送/不联网/不自动补发）——
  1. 脱敏预览判定：字段白名单（白名单外与隐私红线字段一律排除并说明）、
     敏感模式扫描（激活密钥/身份证/JWT/URL 凭据/精确坐标/Windows 与安卓用户路径
     等扩展模式 + 基础模式，只报模式名不回显原文）、扩展脱敏、私钥等不可靠
     自动脱敏内容拦截预览；预览确认状态机（收集→预览→确认→入队/发送，
     未确认不许发送，确认后编辑/改勾选自动失效须重确认，取消即丢弃不留日志）。
  2. 离线队列判定：未发上限 20 条 / 50 MiB（满则拒绝入队、不自动删 pending，
     超容量先规划清理最旧 sent）、只提醒不自动发（`auto_send` 恒 False）、
     失败退避重试（1h/6h/24h/72h 封顶，失败 5 次转人工关注）、
     pending 超 30 天过期只提醒补发或手动删（不自动删）、sent 元数据 7 天可清理；
     `QueueItem.from_meta` 适配 `diagnostic_bundle.OfflineQueue` 的元数据。
  3. 错误码注入点登记：21 个已登记码（ENG/USB/DRV/IMG/CMP）与
     usb/image/onboarding/safety/compatdb/lifecycle/display/netaudio/storage/
     input/router/drivers 各模块注入点对齐，每码含含义、用户一句话、下一步；
     `validate_registry` 自校验码集与 `diagnostic_bundle.ERROR_CODES` 一致、
     注入点全局唯一且以模块名开头；未登记注入点回退 `ENG-000` 不崩溃。
- 引擎字段三引擎口径 `native_arm64_vm`/`qemu_x86`/`wine_aux`/`none`
  （x64 客户机同属 `qemu_x86` 另标实验），旧名读入归一、不新产出。
- `test_diagnostic_bundle.py`：打包/脱敏/队列自测。
- `test_feedback_core.py`：预览/队列判定/注入点登记自测。

## 运行

```bash
python3 test_diagnostic_bundle.py        # 自测，全部通过退出码 0
python3 test_feedback_core.py            # 自测，全部通过退出码 0
python3 diagnostic_bundle.py --demo --out /tmp/feedback-demo   # 假数据跑全流程
```

## Kotlin 移植对照（真机接入时）

| Python 原型 | Kotlin / Android |
|---|---|
| `build_preview` / `PreviewItem` | 预览页 Compose 列表，勾选/编辑状态 hoisting |
| `PreviewSession` 状态机 | ViewModel 状态流，确认后改动失效、取消丢弃 |
| `scan_sensitive` / `redact_extended` | 同正则表移植，收集端日志先行脱敏 |
| `assess_item` / `enqueue_decision` / `queue_summary` | WorkManager 只发提醒通知，用户点开才补发 |
| `ERROR_CODE_REGISTRY` / `resolve_injection` | 各模块抛错处带注入点常量，UI 弹窗显示码+一句话+反馈按钮 |

## 状态与缺口

原型已自测通过，未真机验证。未做：App 内按钮/脱敏预览页 UI、host-agent 提供
`usb_devices`、队列提醒通知与补发跳转、错误码注入点在各模块真代码中的埋点
（本登记表为规格对齐，模块原型尚未抛带码错误）、仓库 owner/repo 配置、
过期/退避/保留期阈值真机调参（30 天/7 天/5 次为设计值）。
以上未完成前不宣称一键反馈可用。
