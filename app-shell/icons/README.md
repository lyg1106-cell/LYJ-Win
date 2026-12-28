# 栖境Win 四季图标（可替换）

软件名：**栖境Win**，包名 `com.lyjandroid.windows`。图标做成可替换的四季 Windows 图标，每个突出对应季节元素；
用户可手动换，也可按月份自动换季。

| 文件 | 季节 | 元素 | 尺寸 | 自动启用月份 |
|---|---|---|---|---|
| `spring.webp` | 春 | 樱花、嫩芽 | 1600×1600 | 3–5 月 |
| `summer.webp` | 夏 | 太阳、海浪 | 1600×1600 | 6–8 月 |
| `autumn.webp` | 秋 | 枫叶 | 1600×1600 | 9–11 月 |
| `winter.webp` | 冬 | 雪花、冰晶 | 1600×1600 | 12–2 月 |

（同目录 `media-generation-qijingwin-*.webp` 为生成原件，保留备查；正式引用用上表短名。）

## 替换方式（安卓真机原理）

1. 打包时把四张图做成 `res/mipmap-*/ic_launcher_spring|summer|autumn|winter`
   （建议再出自适应图标 foreground/background 分层版，webp 母版在此目录）。
2. `AndroidManifest.xml` 声明 4 个 `<activity-alias>`，各指向主 Activity、
   各带季节 `android:icon` 与标签「栖境Win」，同一时刻只启用一个。
   清单片段由 `icon_switcher.py --manifest` 生成。
3. 运行时切换：`PackageManager.setComponentEnabledSetting()` 启用目标 alias、
   禁用其余三个，带 `DONT_KILL_APP`，桌面图标随之更换。
4. 自动模式按月份选季节；用户手动选定后以手动为准，不再自动切换。
5. 注意：部分桌面刷新有延迟、切换瞬间图标可能短暂消失，属系统行为，
   App 设置页需提示用户稍等或重启桌面。

## 原型

`icon_switcher.py`（纯标准库）：季节判定、手动覆盖、清单片段生成、切换计划。

```bash
python3 icon_switcher.py                 # 当月季节
python3 icon_switcher.py --month 10      # 指定月份
python3 icon_switcher.py --manual winter --manifest
```

状态：原型未真机验证；图标母版已生成，mipmap 分档与自适应图标待打包阶段做。
