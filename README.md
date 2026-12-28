# 栖境Win

在安卓上运行真 Windows 系统的自研开源项目，后续发布到 GitHub 开源社区，慢慢迭代更新优化。

- **软件名**：栖境Win
- **仓库名**：`LYJ-Win`
- **包名（applicationId）**：`com.lyjandroid.windows`

> **当前状态：未成品。** 本仓库是项目骨架与设计文档，尚无可日常使用的完整产品。真机验证、USB 直通、驱动落地均在进行中，未实测的功能一律标注未验证，不承诺可用。

## 项目定位

- **真 Windows 系统**：目标是安卓里启动 Windows 桌面环境，Windows 里能装/识别驱动、能运行刷机工具箱 exe，常用软件（电脑版 QQ、微信、Edge/Chrome、Office/WPS、7-Zip 等）都要支持；追求接近真 Windows 的功能与体验。
- **免 Root 优先**：先攻免 Root 路线（QEMU 全系统模拟跑 x86/x64 Windows、用户态兼容层辅助）；实在不行再用 Root 硬件虚拟化（Gunyah/DroidVM 路线跑 Windows 11 ARM64）补齐性能。两条都做，用户选着用。
- **底层驱动支持（不在 UI 明面）**：adb/fastboot、9008/EDL、MTK 等模式的驱动/USB/COM 支持是核心验收项，不是附带功能；但 UI 只留「首页」和「设置」两页，刷机等工具不在外壳做入口/页面/Tab，需要的人自己在 Windows 系统里用浏览器下载工具使用。驱动文案按引擎分：原生/兼容环境只承诺已实测驱动，完整驱动归真虚拟机；ARM64 Windows 只能装 ARM64 驱动，x64 驱动只能进 x64 虚拟机。
- **多版本镜像**：适配多个 Windows 版本（Windows 11 ARM64 主力、Windows 11/10 x64 实验档、旧版本导入档）。x64 档保留展示并标「实验」徽章，README/商店不作卖点宣传。**镜像从微软官方拉取，本仓库不打包、不分发 Windows 本体**；也支持用户导入自有 ISO/VHDX。授权由用户自备或使用评估版。
- **自研开源**：GPL-3.0-or-later，贡献采用 DCO（Developer Certificate of Origin，提交须 Signed-off-by）。参考上游开源项目（PocketNT、Vectras、QEMU、DroidVM、Winlator 等）时按各自许可证给源码、署名；自研部分独立迭代。

## 模块

| 目录 | 职责 |
|---|---|
| `app-shell/` | 安卓外壳：只留首页（启动 Windows/环境状态/镜像）与设置（外观四季/深浅/输入/反馈诊断）两页；输入控制悬浮钮只在 Windows 桌面显示；刷机工具不内置入口，底层支持保留 |
| `compat-core/` | 用户态兼容层与 exe 分流器（判定走兼容层还是真虚拟机） |
| `host-agent/` | 安卓宿主代理：UsbManager 授权、USB 协议代理、虚拟 COM/WinUSB 桥、编排状态机 |
| `qemu-pack/` | 免 Root 真 Windows 档：QEMU 构建、fd 直通补丁、性能预设 |
| `droidvm-pack/` | Root 增强档：硬件虚拟化、Windows 11 ARM64、VirtIO 驱动 |
| `drivers/` | 自写驱动包：ARM64 INF-only WinUSB/usbser、虚拟 COM、驱动预装清单 |
| `docs/` | 架构、路线图、兼容性徽章规则 |

## 路线图（里程碑）

详见 [docs/ROADMAP.md](docs/ROADMAP.md)。概要：样本实测 → QEMU 三档可演示 → 宿主代理 v1 → 免 Root 双引擎 → DroidVM Root 档 → 整合发布。每阶段有验收门槛，未过只读验证不开写入类功能。

## 构建说明（占位）

构建系统尚未接通：各模块的真实构建命令待代码迁入后补齐，CI 目前只做占位检查（见 `.github/workflows/ci.yml`）。不要按本节尝试构建成品。

## 参与

见 [CONTRIBUTING.md](CONTRIBUTING.md)。兼容性实测报告请用 `.github/ISSUE_TEMPLATE/compatibility.yml`，徽章规则见 [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md)。

## 产品口径（P0 拍板，2026-12-28）

1. **x64 实验标展示**：x64 兼容版卡片保留、标「实验」徽章，不隐藏；README/商店不作卖点。
2. **驱动按引擎分文案**：原生/兼容环境只承诺已实测驱动；完整驱动（内核驱动、刷机驱动）归真虚拟机。
3. **未知 exe 仅提醒不隔离**：不在兼容清单内的 exe 运行时只弹提醒（未验证、风险自担），不隔离、不拦截，用户确认后照常运行。
4. **许可证**：GPL-3.0-or-later + DCO。
5. **品牌名**：继续用「栖境Win」，备选「栖境桌面」待命；商标检索不过 / 收到投诉 / 商店拒审任一触发，48 小时内切换为「栖境桌面」。
6. **三处补设计**：体检不通过对应卡置灰并写明原因；输入控制悬浮钮（见第 8 条）；USB 模式变化沿用记住的归属（底层行为，不在 UI 明面设入口）。
7. **UI 只留两页（2026-12-28 主人定）**：只留「首页」和「设置」；刷机等功能不在明面做入口/页面/Tab，底层驱动/USB/COM 支持照常做，需要的人自己在 Windows 系统里用浏览器下载工具使用。
8. **输入控制（2026-12-28 主人定）**：取消圆圈加号悬浮钮，改输入控制钮（触摸/鼠标模式切换、呼出/收起键盘、外接 USB/蓝牙/WiFi 键盘鼠标状态，也支持直接触摸）；只在进入 Windows 桌面/运行画面后显示，首页/设置不显示；下载/刷机中隐藏菜单「回首页」防误触。

## 许可证

GPL-3.0-or-later，见 [LICENSE](LICENSE)；贡献者以 DCO 签署确认来源（见 CONTRIBUTING.md）。Windows 本体、厂商驱动与工具箱 exe 不在本仓库分发范围内，用户自备并遵守其各自条款。
