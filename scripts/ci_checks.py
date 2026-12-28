#!/usr/bin/env python3
"""栖境Win CI 检查：仓库卫生 + Python 自测全套 + 口径一致性 grep。

本地与 GitHub Actions 跑同一脚本：python3 scripts/ci_checks.py
全部通过退出码 0；任一失败打印 FAIL 明细并以 1 退出。
注意：只验证核心逻辑原型与文档口径，不代表真机可用。
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
failures = []


def check(name, cond, detail=""):
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"  {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(name)


def read(rel):
    p = ROOT / rel
    return p.read_text(encoding="utf-8", errors="ignore") if p.exists() else ""


# ---- 1. 关键文件存在
for rel in ["README.md", "LICENSE", "CONTRIBUTING.md",
            "docs/ARCHITECTURE.md", "docs/ROADMAP.md",
            "docs/COMPATIBILITY.md", "docs/DECISIONS.md"]:
    check(f"关键文件存在 {rel}", (ROOT / rel).is_file())

# ---- 2. 无镜像/凭据入库（只看 git 跟踪文件；无 git 时跳过并明示）
try:
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=30,
    ).stdout.splitlines()
except Exception:
    tracked = []
if tracked:
    bad = [f for f in tracked
           if re.search(r"\.(iso|img|qcow2|vhd|vhdx|jks|keystore|apk|exe)$", f, re.I)]
    check("无镜像/凭据/APK/exe 入库", not bad, f"命中: {bad}")
else:
    print("SKIP  无镜像/凭据入库（git ls-files 无输出）")

# ---- 3. 口径一致性（正向关键词必须在位）
readme = read("README.md")
decisions = read("docs/DECISIONS.md")
check("口径 品牌栖境Win", "栖境Win" in readme)
check("口径 两页UI 首页+设置", "首页" in readme and "设置" in readme)
check("口径 x64实验标", "实验" in readme and "x64" in readme)
check("口径 GPL-3.0-or-later", "GPL-3.0-or-later" in readme)
check("口径 未知exe仅提醒不隔离+默认焦点取消",
      "仅提醒不隔离" in decisions and "默认焦点「取消」" in decisions)
check("口径 包名 com.lyjandroid.windows",
      any("com.lyjandroid.windows" in read(f) for f in
          ["README.md", "docs/ARCHITECTURE.md", "docs/DECISIONS.md"]))

# ---- 4. 口径一致性（反口径残留不得出现；CHANGELOG 历史记录除外）
NEGATIVE = ["默认焦点「先快照」", "默认焦点为先快照", "强制隔离", "必须隔离"]
hits = []
for p in ROOT.rglob("*"):
    if not p.is_file() or ".git" in p.parts or "__pycache__" in p.parts:
        continue
    if p.suffix.lower() not in {".md", ".py", ".yml", ".yaml", ".sh", ".java", ".xml", ".inf", ".html"}:
        continue
    if p.name == "CHANGELOG.md" or p.resolve() == Path(__file__).resolve():
        continue
    text = p.read_text(encoding="utf-8", errors="ignore")
    for pat in NEGATIVE:
        if pat in text:
            hits.append(f"{p.relative_to(ROOT)}: {pat}")
check("口径 无反口径残留", not hits, f"命中: {hits}")

# ---- 5. Python 自测全套（app-shell + host-agent 下全部 test_*.py 逐个真跑）
tests = sorted((ROOT / "app-shell").rglob("test_*.py")) \
    + sorted((ROOT / "host-agent").rglob("test_*.py"))
check("自测文件存在", len(tests) > 0, "app-shell/host-agent 下无 test_*.py")
for t in tests:
    rel = t.relative_to(ROOT)
    try:
        r = subprocess.run([sys.executable, str(t)], cwd=t.parent,
                           capture_output=True, text=True, timeout=300)
        tail = (r.stdout.strip().splitlines() or [""])[-1]
        check(f"自测 {rel}", r.returncode == 0,
              f"exit={r.returncode} tail={tail} err={r.stderr.strip()[-300:]}")
        if r.returncode == 0:
            print(f"      {tail}")
    except subprocess.TimeoutExpired:
        check(f"自测 {rel}", False, "超时 300s")

print()
if failures:
    print(f"CI 检查失败 {len(failures)} 项: {failures}")
    sys.exit(1)
print("CI 检查全部通过（核心逻辑原型+文档口径；未真机验证）")
