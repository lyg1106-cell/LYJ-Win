#!/usr/bin/env python3
"""image_verify_core 自测：python3 test_image_verify_core.py，
全部通过退出码 0。合成 ISO 字节构造，不依赖真实镜像。"""
import hashlib
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from image_core import (Arch, ImageRecord, ImageSource, ImageState,
                        WindowsVersion, catalog_entry)
from image_verify_core import (SECTOR_BYTES, IsoProbe, apply_to_record,
                               assess_image, hash_matches, label_hints,
                               probe_iso_bytes, probe_iso_file,
                               sha256_bytes, sha256_file, verify_image_file)

checks = []


def check(name, cond):
    checks.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'}  {name}")


def sector(fill=0):
    return bytearray([fill]) * SECTOR_BYTES


def both16(v):
    return v.to_bytes(2, "little") + v.to_bytes(2, "big")


def both32(v):
    return v.to_bytes(4, "little") + v.to_bytes(4, "big")


def descriptor(dtype, label="", joliet=False, boot_lba=None):
    s = sector()
    s[0] = dtype
    s[1:6] = b"CD001"
    s[6] = 1
    if dtype in (1, 2):
        s[8:40] = b"WIN32".ljust(32, b" ")
        if joliet:
            raw = label.encode("utf-16-be")[:32]
            s[40:40 + len(raw)] = raw
            s[88:91] = b"%/E"
        else:
            s[40:72] = label.encode()[:32].ljust(32, b" ")
        s[80:88] = both32(3000000)          # 卷扇区数
        s[120:124] = both16(1)
        s[124:128] = both16(1)
        s[128:132] = both16(SECTOR_BYTES)
        s[574:702] = b"MICROSOFT CORPORATION".ljust(128, b" ")
    if dtype == 0:
        s[7:39] = b"EL TORITO SPECIFICATION".ljust(32, b"\x00")
        s[71:75] = (boot_lba or 0).to_bytes(4, "little")
    return bytes(s)


def boot_catalog(platforms=(0xEF,)):
    """校验条目 + 每平台一个可启动条目（多平台走分节头）。"""
    out = bytearray()
    val = bytearray(32)
    val[0] = 1
    val[1] = platforms[0]
    val[30] = 0x55
    val[31] = 0xAA
    words = [int.from_bytes(val[i:i + 2], "little")
             for i in range(0, 32, 2)]
    fix = (-sum(words)) & 0xFFFF
    val[28:30] = fix.to_bytes(2, "little")
    out += val
    for i, p in enumerate(platforms):
        if i > 0:
            head = bytearray(32)
            head[0] = 0x91
            head[1] = p
            out += head
        e = bytearray(32)
        e[0] = 0x88
        e[8:12] = (25).to_bytes(4, "little")
        out += e
    return bytes(out).ljust(SECTOR_BYTES, b"\x00")


def build_iso(label="CCCOMA_X64FRE_ZH-CN_DV9", joliet_label=None,
              platforms=(0xEF,), udf=False, boot=True):
    secs = [bytes(sector())] * 16
    if udf:
        for ident in (b"BEA01", b"NSR03", b"TEA01"):
            s = sector()
            s[1:6] = ident
            secs.append(bytes(s))
    catalog_lba = 16 + (3 if udf else 0) + 4
    if boot:
        secs.append(descriptor(0, boot_lba=catalog_lba))
    secs.append(descriptor(1, label))
    if joliet_label:
        secs.append(descriptor(2, joliet_label, joliet=True))
    secs.append(descriptor(255))
    while len(secs) < catalog_lba:
        secs.append(bytes(sector()))
    if boot:
        secs.append(boot_catalog(platforms))
    return b"".join(secs)


GIB = 1024 ** 3
ISO = build_iso(joliet_label="Win11_23H2_x64", udf=True)
H = hashlib.sha256(ISO).hexdigest()

# ---- ISO9660 探测
p = probe_iso_bytes(ISO)
check("探测ISO9660成功", p.is_iso9660 and not p.errors)
check("PVD卷标", p.volume_label == "CCCOMA_X64FRE_ZH-CN_DV9")
check("Joliet卷标优先显示", p.display_label == "Win11_23H2_x64")
check("系统与应用标识", p.system_id == "WIN32"
      and "MICROSOFT" in p.application_id)
check("块大小与声明大小", p.logical_block_size == SECTOR_BYTES
      and p.declared_bytes == 3000000 * SECTOR_BYTES)
check("UDF桥探测", p.has_udf)
check("ElTorito EFI可启动", p.bootable and p.boot_platforms == ("efi",))
p2 = probe_iso_bytes(build_iso(platforms=(0x00, 0xEF)))
check("双平台x86+efi", p2.boot_platforms == ("x86", "efi"))
p3 = probe_iso_bytes(build_iso(boot=False))
check("无启动记录不可启动", p3.is_iso9660 and not p3.bootable)
bad_cat = bytearray(build_iso())
bad_cat[-SECTOR_BYTES + 30] = 0x00        # 破坏 0x55AA
check("启动目录校验不过不猜可启动",
      not probe_iso_bytes(bytes(bad_cat)).bootable)
check("垃圾数据不抛错判非ISO",
      not probe_iso_bytes(b"\x00" * 40000).is_iso9660)
check("太小文件判非ISO", not probe_iso_bytes(b"tiny").is_iso9660)
check("空数据判非ISO", not probe_iso_bytes(b"").is_iso9660)
trunc = probe_iso_bytes(ISO[:17 * SECTOR_BYTES])
check("截断在描述符区仍可探PVD或明示",
      trunc.is_iso9660 or trunc.errors)

# ---- 卷标推断
h = label_hints("CCCOMA_X64FRE_ZH-CN_DV9")
check("卷标推断x64+zh-cn", h.arch is Arch.X64 and h.language == "zh-cn")
h = label_hints("Win11_23H2_Chinese_Simplified_Arm64")
check("卷标推断ARM64+Win11+中文",
      h.arch is Arch.ARM64 and h.version is WindowsVersion.WIN11
      and h.language == "zh-cn")
h = label_hints("SOMETHING_ELSE")
check("卷标推不出不硬凑", h.arch is None and h.version is None
      and h.language == "")
check("空卷标推断全空", label_hints("").arch is None)

# ---- SHA-256
check("sha256已知向量", sha256_bytes(b"abc").digest ==
      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
check("hash_matches大小写不敏感", hash_matches(H.upper(), H))
check("hash_matches格式不对为False", not hash_matches("xyz", H)
      and not hash_matches("", H) and not hash_matches(H, ""))

with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, "win.iso")
    with open(path, "wb") as f:
        f.write(ISO)
    pf = probe_iso_file(path)
    check("文件探测与字节探测一致", pf.is_iso9660
          and pf.volume_label == p.volume_label and pf.bootable)
    check("文件不存在明示不抛错",
          not probe_iso_file(os.path.join(td, "no.iso")).is_iso9660)
    hf = sha256_file(path, chunk_bytes=4096)
    check("流式哈希与整块一致", hf.complete and hf.digest == H
          and hf.bytes_hashed == len(ISO))
    seen = []
    hc = sha256_file(path, chunk_bytes=4096,
                     progress=lambda d, t: seen.append((d, t)) or False)
    check("取消哈希不完整无digest", not hc.complete and hc.digest == ""
          and seen and seen[-1][1] == len(ISO))
    check("哈希不存在文件明示",
          not sha256_file(os.path.join(td, "no.iso")).complete)

    # ---- 文件版综合校验：官方直链口径
    official = ("https://software.download.prss.microsoft.com/dbazure/"
                "Win11.iso?t=abc")
    rep = verify_image_file(path, source_url=official,
                            expected_sha256=H,
                            expected_bytes=len(ISO))
    check("官方直链校验通过可安装", rep.installable
          and rep.source is ImageSource.OFFICIAL_DIRECT)
    check("报告带卷标与来源提示", "卷标" in rep.summary
          and "官方直链" in rep.summary)
    rep = verify_image_file(path, source_url=official,
                            expected_sha256="b" * 64)
    check("官方哈希不一致拦截", not rep.installable
          and any("SHA-256" in r for r in rep.result.reasons))
    rep = verify_image_file(path, source_url=official,
                            expected_bytes=len(ISO) + 1)
    check("官方大小不一致拦截", not rep.installable)
    rep = verify_image_file(path, source_url=official,
                            expected_sha256=H,
                            progress=lambda d, t: False)
    check("取消哈希且填了期望哈希不报通过", not rep.installable)
    # 本地导入口径：合成 ISO 太小，按导入口径应被大小拦截明示
    rep = verify_image_file(path)
    check("本地导入太小拦截明示", not rep.installable
          and rep.source is ImageSource.LOCAL_IMPORT
          and any("太小" in r for r in rep.result.reasons))

# ---- 纯逻辑综合校验（注入真实量级大小）
entry11arm = catalog_entry(WindowsVersion.WIN11, Arch.ARM64)
entry11x64 = catalog_entry(WindowsVersion.WIN11, Arch.X64)
rep = assess_image(filename="win.iso", size_bytes=6 * GIB, probe=p,
                   sha256=H, expected_sha256=H,
                   local_path="images/win.iso")
check("自备导入校验通过", rep.installable
      and rep.source is ImageSource.LOCAL_IMPORT)
rep = assess_image(filename="win.iso", size_bytes=6 * GIB, probe=p,
                   sha256=H,
                   source_url="https://mirror.example.com/win.iso")
check("第三方只提醒不拦截", rep.installable
      and rep.source is ImageSource.THIRD_PARTY
      and any("非微软官方" in w for w in rep.warnings))
rep = assess_image(filename="win.iso", size_bytes=6 * GIB, probe=p,
                   sha256=H, entry=entry11arm)
check("卷标架构与所选不一致只提醒", rep.installable
      and any("不一致" in w for w in rep.warnings))
rep = assess_image(filename="win.iso", size_bytes=6 * GIB, probe=p,
                   sha256=H, entry=entry11x64)
check("x64实验档报告明示", any("实验档" in w for w in rep.warnings))
rep = assess_image(filename="win.iso", size_bytes=6 * GIB,
                   probe=IsoProbe(is_iso9660=False,
                                  errors=("扇区 16 不是 CD001",)),
                   sha256=H,
                   source_url="https://download.microsoft.com/win.iso")
check("官方链但非ISO格式拦截带原因", not rep.installable
      and any("ISO9660" in r for r in rep.result.reasons))
rep = assess_image(filename="win.iso", size_bytes=6 * GIB, probe=p3,
                   sha256=H)
check("不可启动只提醒", rep.installable
      and any("可启动" in w for w in rep.warnings))
rep = assess_image(filename="win.iso", size_bytes=1024, probe=p,
                   sha256=H)
check("小于卷声明大小提醒截断",
      any("截断" in w for w in rep.warnings))

# ---- 回填镜像记录
rec = ImageRecord(image_id="img1", entry=entry11x64,
                  source=ImageSource.OFFICIAL_DIRECT,
                  path="images/win11.iso")
rep = assess_image(filename="win.iso", size_bytes=6 * GIB, probe=p,
                   sha256=H, expected_sha256=H,
                   source_url="https://download.microsoft.com/win.iso",
                   expected_bytes=6 * GIB)
state = apply_to_record(rec, rep)
check("回填记录READY可安装", state is ImageState.READY
      and rec.installable and rec.sha256 == H
      and rec.size_bytes == 6 * GIB)
rec2 = ImageRecord(image_id="img2", entry=entry11x64,
                   source=ImageSource.LOCAL_IMPORT,
                   path="images/bad.iso")
rep = assess_image(filename="bad.iso", size_bytes=6 * GIB,
                   probe=IsoProbe(is_iso9660=False), sha256=H)
check("回填记录FAILED不可安装",
      apply_to_record(rec2, rep) is ImageState.FAILED
      and not rec2.installable)

failed = [n for n, ok in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
sys.exit(1 if failed else 0)
