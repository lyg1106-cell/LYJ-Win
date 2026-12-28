#!/usr/bin/env python3
"""栖境Win 可替换四季图标系统（原型，纯标准库）。

包名（applicationId）：com.lyjandroid.windows

原理（安卓真机）：
- AndroidManifest 里声明 4 个 <activity-alias>，每个 alias 指向主 Activity，
  各自带 android:icon（季节图标）与 android:label「栖境Win」；
  同一时刻只启用一个 alias（其余 android:enabled="false"）。
- 运行时用 PackageManager.setComponentEnabledSetting() 启用目标 alias、
  禁用其余三个（DONT_KILL_APP），桌面图标随之切换。
- 注意：部分桌面（Launcher）刷新有延迟，甚至需重启桌面/等缓存过期；
  切换瞬间图标可能短暂消失，属系统行为，App 内要给用户提示。
- 自动模式：按月份选季节（3-5春 6-8夏 9-11秋 12-2冬）；
  手动覆盖优先于自动，用户在设置里选定后不再自动切换。
"""
from __future__ import annotations
import argparse, json
from datetime import date

PACKAGE = "com.lyjandroid.windows"

SEASONS = {
    "spring": {"label": "春", "elements": "樱花、嫩芽", "icon": "spring.webp", "alias": ".MainActivitySpring"},
    "summer": {"label": "夏", "elements": "太阳、海浪", "icon": "summer.webp", "alias": ".MainActivitySummer"},
    "autumn": {"label": "秋", "elements": "枫叶", "icon": "autumn.webp", "alias": ".MainActivityAutumn"},
    "winter": {"label": "冬", "elements": "雪花、冰晶", "icon": "winter.webp", "alias": ".MainActivityWinter"},
}

def season_for_month(month: int) -> str:
    if month in (3, 4, 5): return "spring"
    if month in (6, 7, 8): return "summer"
    if month in (9, 10, 11): return "autumn"
    if month in (12, 1, 2): return "winter"
    raise ValueError(f"month out of range: {month}")

def resolve_season(month: int | None = None, manual: str | None = None) -> str:
    """手动覆盖优先；否则按月份（默认当月）自动选。"""
    if manual is not None:
        if manual not in SEASONS:
            raise ValueError(f"unknown season: {manual}")
        return manual
    return season_for_month(month if month is not None else date.today().month)

def manifest_fragment(active: str, package: str = PACKAGE,
                      target: str = ".MainActivity") -> str:
    """生成 activity-alias 清单片段：默认只启用 active 当季。"""
    if active not in SEASONS:
        raise ValueError(f"unknown season: {active}")
    lines = [f'<!-- 栖境Win 四季图标 activity-alias（包名 {package}，默认启用 {active}）-->']
    for key, info in SEASONS.items():
        enabled = "true" if key == active else "false"
        lines += [
            f'<activity-alias',
            f'    android:name="{info["alias"]}"',
            f'    android:targetActivity="{target}"',
            f'    android:enabled="{enabled}"',
            f'    android:exported="true"',
            f'    android:icon="@mipmap/ic_launcher_{key}"',
            f'    android:label="栖境Win">',
            f'    <intent-filter>',
            f'        <action android:name="android.intent.action.MAIN" />',
            f'        <category android:name="android.intent.category.LAUNCHER" />',
            f'    </intent-filter>',
            f'</activity-alias>',
        ]
    return "\n".join(lines)

def switch_plan(active: str) -> dict:
    """运行时切换计划：启用 active、禁用其余（对应 PackageManager 调用）。"""
    return {"enable": SEASONS[active]["alias"],
            "disable": [v["alias"] for k, v in SEASONS.items() if k != active],
            "flags": "DONT_KILL_APP"}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="栖境Win 四季图标切换")
    ap.add_argument("--month", type=int, default=None)
    ap.add_argument("--manual", choices=list(SEASONS), default=None, help="手动覆盖季节")
    ap.add_argument("--manifest", action="store_true", help="输出 activity-alias 片段")
    a = ap.parse_args()
    s = resolve_season(a.month, a.manual)
    print(json.dumps({"package": PACKAGE, "season": s, **SEASONS[s], "plan": switch_plan(s)}, ensure_ascii=False, indent=2))
    if a.manifest:
        print(manifest_fragment(s))
