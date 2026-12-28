# droidvm-pack — Root 增强档

## 职责

硬件虚拟化（Gunyah/crosvm/EDK2）跑 Windows 11 ARM64、Prism 跑 x64 用户态、VirtIO 驱动、USB 直通验证。

## 边界

必须 Root 且限支持的 SoC；ARM64 客机装不上 x64 内核驱动，驱动走 ARM64 替代/宿主代理。

## 当前状态

验证清单已成；未在目标机型冒烟。
