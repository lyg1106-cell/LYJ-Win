# integration — 全仓原型串联集成自测

仓库名 LYJ-Win。把各核心原型按真实使用顺序串起来跑合成场景，
只验跨模块口径一致，不代表真机可用（未真机验证）。

## 跑法

`python3 test_integration_chain.py`、`python3 test_integration_chain2.py`（纯标准库；CI 经
`scripts/ci_checks.py` 自动收录 app-shell 下全部 test_*.py）。

## 场景

1. 免 Root 全链：onboarding 体检（QEMU 卡推荐、原生卡置灰写原因）
   → image 目录/空间预检/ISO 校验回填 READY/镜像与系统盘分离
   → launch 引擎选择/QEMU argv/启动前检查（镜像未核实拦截，
   校验结论注入后放行）/首页两页 → unattended 阶段判定
   （进程活着不算进桌面）→ 进桌面输入钮才显示
   → basedrv 输入就绪全验 READY。
2. x64 实验标：目录、引擎决策、启动计划三处一致，驱动文案按引擎分。
3. 未知 exe 闭环：safety 提醒链弹窗（默认焦点取消、先快照推荐、
   回车等同取消零副作用、仅提醒不隔离）→ compatdb 未回填未知提醒
   → core_action 核心动作回填待审不自动通过 → 审核后进兼容清单。
4. 探针→里程碑0：probe G0–G5 全过+第二轮复现+证据齐 PASS
   → milestone 合成全过达成、未确认只进评估公开不自动公开；
   空证据未达成不公开。
5. 失败链不假成功：32 位体检硬失败、非 ISO 镜像不可安装、
   进桌面前退出算失败、探针 G3 不过总判定不 PASS。

## 缺口

- 全部合成信号：真机体检、真实 ISO、QEMU 进程、桌面到达信号、
  输入通道、USB fd、GitHub 仓库状态均未接平台层，未真机验证。
- 跨模块靠测试层手工注入结论（如 iso_exists=record.installable），
  正式 Kotlin 壳的模块间接口尚未定义，移植时以本文件场景为准绳。
- 第二轮（test_integration_chain2.py，35 项）已补串联：
  6. router→usb→safety/compatdb：USB 工具需求首选 QEMU、证书表
     不冒充签名、空库预测不冒充实测、x64 驱动实验标；usb 接入
     授权绑定模式迁移自动重绑、未知 pending 永不自动授权。
  7. display+input：进桌面横屏悬浮钮、触摸经 viewport 换算、
     黑边丢弃、蓝牙键鼠自动切鼠标拔出回触摸。
  8. netaudio：NAT/断网/桥接回退、麦克风拒绝不偷开、剪贴板
     默认关与防回声、共享只读越界拒绝。
  9. storage+lifecycle：空间拦截、快照回滚计划、被杀恢复卡
     不默认回滚、未实测不承诺保活、更新保留镜像。
  10. feedback：usb 诊断进报告、脱敏预览红线排除、未确认
      不可发、离线队列只提醒永不自动发、注入点回退 ENG-000。
- feedback 引擎口径已对齐三引擎（native_arm64_vm/qemu_x86/
  wine_aux/none），旧名读入归一；第二轮 feedback 场景用 qemu_x86 档。
