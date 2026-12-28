#!/usr/bin/env python3
"""image_core 自测：python3 test_image_core.py，全部通过退出码 0。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from image_core import (CATALOG, Arch, DirectLink, ImageRecord,
                        ImageSource, ImageState, LinkState, SpaceVerdict,
                        VirtualDiskRecord, WindowsVersion, catalog_entry,
                        classify_source, download_progress, plan_delete_disk,
                        plan_delete_image, precheck_space, recommended_entry,
                        source_notice, validate_separation, verify_download,
                        verify_import)

checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def raises(fn):
    try:
        fn()
        return False
    except ValueError:
        return True


GIB = 1024 ** 3
H = "a" * 64

# ---- 版本目录
check("目录七条组合", len(CATALOG) == 7)
check("推荐档Win11ARM64", recommended_entry().version is WindowsVersion.WIN11
      and recommended_entry().arch is Arch.ARM64
      and not recommended_entry().experimental)
check("x64全标实验", all(e.experimental for e in CATALOG
                         if e.arch is Arch.X64))
check("Win11无x86不列", catalog_entry(WindowsVersion.WIN11, Arch.X86) is None)
check("Win7无ARM64不列", catalog_entry(WindowsVersion.WIN7, Arch.ARM64) is None)
check("Win10x86兼容档非实验",
      not catalog_entry(WindowsVersion.WIN10, Arch.X86).experimental)
check("实验标进标签", "实验" in catalog_entry(
    WindowsVersion.WIN11, Arch.X64).label)

# ---- 官方来源判定
check("官方直链判定", classify_source(
    "https://software-download.microsoft.com/db/Win11.iso?t=1")
    is ImageSource.OFFICIAL_DIRECT)
check("官方页判定", classify_source(
    "https://www.microsoft.com/zh-cn/software-download/windows11")
    is ImageSource.OFFICIAL_PAGE)
check("官方子域算官方", classify_source(
    "https://download.microsoft.com/x.iso") is ImageSource.OFFICIAL_DIRECT)
check("仿冒域名不算官方", classify_source(
    "https://evil-microsoft.com/Win11.iso") is ImageSource.THIRD_PARTY)
check("http官方降第三方", classify_source(
    "http://software-download.microsoft.com/Win11.iso")
    is ImageSource.THIRD_PARTY)
check("第三方链接判定", classify_source(
    "https://example.com/Win11.iso") is ImageSource.THIRD_PARTY)
check("本地导入优先", classify_source(
    "https://example.com/x.iso", local_path="/sdcard/Win11.iso")
    is ImageSource.LOCAL_IMPORT)
check("空来源不明", classify_source() is ImageSource.UNKNOWN)
check("第三方提示风险自担", "风险自担" in source_notice(ImageSource.THIRD_PARTY))

# ---- 24h 直链过期
t0 = 1_700_000_000_000
link = DirectLink("https://software-download.microsoft.com/db/Win11.iso",
                  issued_at_ms=t0)
check("直链24h有效期", link.expires_at_ms - t0 == 24 * 3600 * 1000)
check("刚生成有效可下", link.state(t0) is LinkState.VALID
      and link.can_start_download(t0)[0])
check("剩半小时将过期", link.state(t0 + 23.5 * 3600 * 1000)
      is LinkState.EXPIRING and link.can_start_download(
          t0 + 23.5 * 3600 * 1000)[0])
check("过24h过期不可下", link.state(t0 + 24 * 3600 * 1000)
      is LinkState.EXPIRED
      and not link.can_start_download(t0 + 25 * 3600 * 1000)[0]
      and "重新生成" in link.can_start_download(t0 + 25 * 3600 * 1000)[1])
check("剩余时间不为负", link.remaining_ms(t0 + 99 * 3600 * 1000) == 0)
check("非官方直链拒绝建模", raises(lambda: DirectLink(
    "https://example.com/Win11.iso", issued_at_ms=t0)))

# ---- 下载校验
ok = verify_download(expected_bytes=6 * GIB, actual_bytes=6 * GIB,
                     expected_sha256=H, actual_sha256=H.upper())
check("大小哈希全对通过", ok.ok and not ok.warnings)
check("大小不一致失败", not verify_download(
    expected_bytes=6 * GIB, actual_bytes=5 * GIB).ok)
check("哈希不一致失败勿安装", not verify_download(
    actual_bytes=6 * GIB, expected_sha256=H,
    actual_sha256="b" * 64).ok)
check("未下完空文件失败", not verify_download(actual_bytes=0).ok)
no_hash = verify_download(expected_bytes=6 * GIB, actual_bytes=6 * GIB)
check("无哈希通过但提醒", no_hash.ok and no_hash.warnings)
check("有官方哈希未算本地失败", not verify_download(
    actual_bytes=6 * GIB, expected_sha256=H).ok)
check("进度百分比与下完", download_progress(3 * GIB, 6 * GIB) == (50, False)
      and download_progress(6 * GIB, 6 * GIB) == (100, True)
      and download_progress(1, 0) == (-1, False))

# ---- 自备 ISO 导入校验
imp = verify_import(filename="Win11.iso", size_bytes=6 * GIB,
                    is_iso9660=True, volume_label="CCCOMA_X64FRE")
check("自备ISO正常通过", imp.ok)
check("非iso扩展名拦截", not verify_import(
    filename="Win11.zip", size_bytes=6 * GIB, is_iso9660=True).ok)
check("太小拦截选错文件", not verify_import(
    filename="a.iso", size_bytes=10 * 1024 ** 2, is_iso9660=True).ok)
check("过大拦截", not verify_import(
    filename="a.iso", size_bytes=20 * GIB, is_iso9660=True).ok)
check("非ISO9660拦截", not verify_import(
    filename="a.iso", size_bytes=6 * GIB, is_iso9660=False).ok)
check("未探测只提醒不拦截", verify_import(
    filename="a.iso", size_bytes=6 * GIB).ok)
check("导入哈希不一致拦截", not verify_import(
    filename="a.iso", size_bytes=6 * GIB, is_iso9660=True,
    expected_sha256=H, actual_sha256="b" * 64).ok)

# ---- 空间预检
entry = recommended_entry()  # ISO~6GiB + 盘64GiB + 余量4GiB = 74GiB
check("空间充足通过", precheck_space(entry, free_bytes=128 * GIB).verdict
      is SpaceVerdict.OK)
tight = precheck_space(entry, free_bytes=75 * GIB)
check("空间刚够提醒", tight.verdict is SpaceVerdict.TIGHT)
blocked = precheck_space(entry, free_bytes=40 * GIB)
check("空间不足拦截明示差额", blocked.verdict is SpaceVerdict.BLOCKED
      and blocked.shortfall_bytes == 34 * GIB and "还差" in blocked.message)
check("ISO已本地不重复算", precheck_space(
    entry, free_bytes=70 * GIB, iso_already_local=True).verdict
    is not SpaceVerdict.BLOCKED)
check("磁盘小于下限拦截", precheck_space(
    entry, free_bytes=256 * GIB, disk_bytes=16 * GIB).verdict
    is SpaceVerdict.BLOCKED)

# ---- 镜像/磁盘分离
img = ImageRecord(image_id="img1", entry=entry,
                  source=ImageSource.OFFICIAL_DIRECT,
                  path="/data/qijing/images/win11-arm64.iso",
                  size_bytes=6 * GIB, sha256=H)
check("未校验不可安装", not img.installable)
img.mark_verified(ok)
check("校验通过可安装", img.installable and img.state is ImageState.READY)
bad = ImageRecord(image_id="img2", entry=entry,
                  source=ImageSource.THIRD_PARTY,
                  path="/data/qijing/images/bad.iso")
bad.mark_verified(verify_download(actual_bytes=0))
check("校验失败不可安装", not bad.installable
      and bad.state is ImageState.FAILED)
disk = VirtualDiskRecord(disk_id="disk1",
                         path="/data/qijing/disks/win11.qcow2",
                         capacity_bytes=64 * GIB,
                         installed_from_image_id="img1", installed=True)
check("分离校验通过", validate_separation(img, disk).ok)
same = VirtualDiskRecord(disk_id="d2", path=img.path,
                         capacity_bytes=64 * GIB)
check("同路径分离校验失败", not validate_separation(img, same).ok)
wrong_dir = VirtualDiskRecord(disk_id="d3",
                              path="/data/qijing/images/win11.qcow2",
                              capacity_bytes=64 * GIB)
check("磁盘进镜像目录拦截", not validate_separation(img, wrong_dir).ok)
can, msg = plan_delete_image(img, [disk])
check("装完删ISO不影响系统", can and "不受影响" in msg)
installing = VirtualDiskRecord(disk_id="d4",
                               path="/data/qijing/disks/new.qcow2",
                               capacity_bytes=64 * GIB,
                               installed_from_image_id="img1",
                               installed=False)
check("安装中删ISO拦截", not plan_delete_image(img, [installing])[0])
can, msg = plan_delete_disk(disk)
check("删系统盘须二次确认镜像保留", can and "二次确认" in msg
      and "镜像保留" in msg)

passed = sum(1 for _, c in checks if c)
print(f"\n{passed}/{len(checks)} 通过")
sys.exit(0 if passed == len(checks) else 1)
