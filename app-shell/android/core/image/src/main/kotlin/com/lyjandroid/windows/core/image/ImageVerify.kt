package com.lyjandroid.windows.core.image

import com.lyjandroid.windows.core.model.GuestArch
import java.io.IOException
import java.io.InputStream
import java.security.MessageDigest

/**
 * 官方镜像校验契约：与 Python 原型 image/image_verify_core.py
 * 同判定 1:1 移植。ISO9660/Joliet/UDF 卷描述符探测、El Torito
 * 可启动探测、卷标启发式推断、SHA-256 流式计算、综合校验报告。
 *
 * 口径：来源判定复用 [classifySource] 不另立一套；卷标推断只是
 * 启发式提示、未实测，永不作拦截依据，冲突只提醒人工核对；
 * 哈希未算完（取消/读错）绝不报校验通过；x64 实验档报告明示。
 * 平台文件 IO（SAF/ContentResolver）不在此层：核心只吃字节与流，
 * Python 的 probe_iso_file/sha256_file/verify_image_file 对应平台层
 * 打开流后调 [probeIsoBytes]/[sha256Stream]/[assessImage]。
 * 未真机验证：未用真实微软镜像核对卷标/启动目录。
 */

const val SECTOR_BYTES: Int = 2048
const val FIRST_DESCRIPTOR_SECTOR: Int = 16
const val MAX_DESCRIPTOR_SECTORS: Int = 64
const val MAX_BOOT_ENTRIES: Int = 64
const val HASH_CHUNK_BYTES: Int = 1024 * 1024

private val SHA256_RE = Regex("^[0-9a-fA-F]{64}$")
private val UDF_IDS = listOf("BEA01", "NSR02", "NSR03", "TEA01")
private val JOLIET_ESCAPES = listOf("%/@", "%/C", "%/E")

data class IsoProbe(
    val isIso9660: Boolean,
    val volumeLabel: String = "",
    val jolietLabel: String = "",
    val systemId: String = "",
    val applicationId: String = "",
    val logicalBlockSize: Int = 0,
    val volumeSpaceSectors: Long = 0,
    val declaredBytes: Long = 0,
    val bootable: Boolean = false,
    val bootPlatforms: List<String> = emptyList(),
    val hasUdf: Boolean = false,
    val errors: List<String> = emptyList(),
) {
    val displayLabel: String get() = jolietLabel.ifEmpty { volumeLabel }
}

private fun both16(b: ByteArray, off: Int): Int =
    if (off + 2 <= b.size) {
        (b[off].toInt() and 0xFF) or ((b[off + 1].toInt() and 0xFF) shl 8)
    } else {
        0
    }

private fun both32(b: ByteArray, off: Int): Long =
    if (off + 4 <= b.size) {
        (0..3).sumOf { ((b[off + it].toInt() and 0xFF).toLong()) shl (8 * it) }
    } else {
        0
    }

private fun ascii(b: ByteArray, from: Int, until: Int): String {
    if (from >= b.size) return ""
    val slice = b.copyOfRange(from, minOf(until, b.size))
    return String(slice, Charsets.US_ASCII).trim(' ', '\u0000')
}

private class Descriptors(
    val pvd: ByteArray?,
    val jolietLabel: String,
    val bootCatalogLba: Long?,
    val hasUdf: Boolean,
    val sawDescriptor: Boolean,
)

private fun parseDescriptors(sectors: List<ByteArray>): Descriptors {
    var pvd: ByteArray? = null
    var joliet = ""
    var bootLba: Long? = null
    var hasUdf = false
    var saw = false
    for (sec in sectors) {
        if (sec.size < SECTOR_BYTES) break
        val ident = ascii(sec, 1, 6)
        if (ident in UDF_IDS) {
            hasUdf = true
            saw = true
            continue
        }
        if (ident != "CD001") break
        saw = true
        when (sec[0].toInt() and 0xFF) {
            255 -> break
            1 -> if (pvd == null) pvd = sec
            2 -> {
                val esc = ascii(sec, 88, 120)
                if (JOLIET_ESCAPES.any { it in esc }) {
                    joliet = try {
                        String(sec.copyOfRange(40, 72), Charsets.UTF_16BE)
                            .trim(' ', '\u0000')
                    } catch (e: Exception) {
                        ""
                    }
                }
            }
            0 -> if (ascii(sec, 7, 39).startsWith("EL TORITO")) {
                bootLba = both32(sec, 71)
            }
        }
    }
    return Descriptors(pvd, joliet, bootLba, hasUdf, saw)
}

private fun parseBootCatalog(data: ByteArray): List<String> {
    if (data.size < 64) return emptyList()
    if (data[0].toInt() != 1 ||
        (data[30].toInt() and 0xFF) != 0x55 ||
        (data[31].toInt() and 0xFF) != 0xAA
    ) {
        return emptyList()
    }
    var sum = 0
    for (i in 0 until 32 step 2) sum += both16(data, i)
    if (sum and 0xFFFF != 0) return emptyList()

    fun platformName(p: Int): String = when (p) {
        0x00 -> "x86"
        0xEF -> "efi"
        0x01 -> "ppc"
        0x02 -> "mac"
        else -> "platform-0x%02x".format(p)
    }

    val platforms = mutableListOf<String>()
    var current = data[1].toInt() and 0xFF
    val entries = minOf(data.size / 32, MAX_BOOT_ENTRIES)
    for (i in 1 until entries) {
        val off = i * 32
        when (data[off].toInt() and 0xFF) {
            0x90, 0x91 -> current = data[off + 1].toInt() and 0xFF
            0x88 -> {
                val name = platformName(current)
                if (name !in platforms) platforms += name
            }
            else -> if ((0 until 32).all { data[off + it].toInt() == 0 }) break
        }
    }
    return platforms
}

private fun probeFrom(
    sectors: List<ByteArray>,
    bootCatalog: ByteArray,
): IsoProbe {
    val d = parseDescriptors(sectors)
    val pvd = d.pvd ?: run {
        val err = when {
            d.hasUdf && !d.sawDescriptor ->
                "只有 UDF 识别序列、无 ISO9660 主卷描述符"
            sectors.isNotEmpty() && sectors[0].size >= SECTOR_BYTES ->
                "扇区 16 不是 ISO9660 卷描述符（CD001）"
            else -> "文件太小，读不到 ISO9660 卷描述符（扇区 16）"
        }
        return IsoProbe(isIso9660 = false, hasUdf = d.hasUdf, errors = listOf(err))
    }
    val block = both16(pvd, 128).takeIf { it != 0 } ?: SECTOR_BYTES
    val space = both32(pvd, 80)
    val platforms = if (d.bootCatalogLba != null && bootCatalog.isNotEmpty()) {
        parseBootCatalog(bootCatalog)
    } else {
        emptyList()
    }
    return IsoProbe(
        isIso9660 = true,
        volumeLabel = ascii(pvd, 40, 72),
        jolietLabel = d.jolietLabel,
        systemId = ascii(pvd, 8, 40),
        applicationId = ascii(pvd, 574, 702),
        logicalBlockSize = block,
        volumeSpaceSectors = space,
        declaredBytes = space * block,
        bootable = platforms.isNotEmpty(),
        bootPlatforms = platforms,
        hasUdf = d.hasUdf,
    )
}

/**
 * 从内存字节探测（data 至少含扇区 16 起的描述符区；启动目录
 * 若在 data 范围内一并解析）。畸形不抛错。真机大文件由平台层
 * 只读描述符扇区+启动目录扇区后拼字节喂入，不整文件读入。
 */
fun probeIsoBytes(data: ByteArray): IsoProbe {
    val start = FIRST_DESCRIPTOR_SECTOR * SECTOR_BYTES
    if (data.size <= start) {
        return IsoProbe(
            isIso9660 = false,
            errors = listOf("文件太小，读不到 ISO9660 卷描述符（扇区 16）"),
        )
    }
    val sectors = mutableListOf<ByteArray>()
    for (i in 0 until MAX_DESCRIPTOR_SECTORS) {
        val off = start + i * SECTOR_BYTES
        if (off + SECTOR_BYTES > data.size) break
        val sec = data.copyOfRange(off, off + SECTOR_BYTES)
        sectors += sec
        if ((sec[0].toInt() and 0xFF) == 255 && ascii(sec, 1, 6) == "CD001") break
    }
    val d = parseDescriptors(sectors)
    var catalog = ByteArray(0)
    val lba = d.bootCatalogLba
    if (lba != null) {
        val off = lba * SECTOR_BYTES
        if (off >= 0 && off < data.size) {
            catalog = data.copyOfRange(
                off.toInt(),
                minOf(off.toInt() + SECTOR_BYTES, data.size),
            )
        }
    }
    return probeFrom(sectors, catalog)
}

/** 卷标推断（启发式、未实测）：只作提示，不作拦截依据。 */
data class LabelHints(
    val arch: GuestArch? = null,
    val language: String = "",
    val version: WindowsVersion? = null,
)

private val LANG_RE = Regex(
    "(?<![A-Z])(ZH-CN|ZH-TW|EN-US|EN-GB|JA-JP|KO-KR|DE-DE|FR-FR|ES-ES|RU-RU)(?![A-Z])",
)

fun labelHints(label: String): LabelHints {
    val up = label.uppercase()
    val arch = when {
        "ARM64" in up -> GuestArch.ARM64
        "X64" in up || "AMD64" in up -> GuestArch.X64
        "X86" in up || "I386" in up -> GuestArch.X86
        else -> null
    }
    var language = LANG_RE.find(up)?.groupValues?.get(1)?.lowercase() ?: ""
    if (language.isEmpty() && "CHINESE_SIMPLIFIED" in up) language = "zh-cn"
    val version = when {
        "WIN11" in up || "WINDOWS 11" in up -> WindowsVersion.WIN11
        "WIN10" in up || "WINDOWS 10" in up -> WindowsVersion.WIN10
        "WIN7" in up || "WINDOWS 7" in up -> WindowsVersion.WIN7
        else -> null
    }
    return LabelHints(arch, language, version)
}

data class HashResult(
    val digest: String = "",
    val bytesHashed: Long = 0,
    val complete: Boolean = false,
    val error: String = "",
)

private fun ByteArray.toHex(): String =
    joinToString("") { "%02x".format(it.toInt() and 0xFF) }

fun sha256Bytes(data: ByteArray): HashResult = HashResult(
    digest = MessageDigest.getInstance("SHA-256").digest(data).toHex(),
    bytesHashed = data.size.toLong(),
    complete = true,
)

/**
 * 流式算 SHA-256。[progress] 返回 false 表示用户取消
 * （complete=false、digest 为空）；读错不抛错、明示 error。
 * 流的打开/关闭归平台层，此处不 close。
 */
fun sha256Stream(
    input: InputStream,
    totalBytes: Long = -1,
    chunkBytes: Int = HASH_CHUNK_BYTES,
    progress: ((done: Long, total: Long) -> Boolean)? = null,
): HashResult {
    require(chunkBytes > 0) { "chunk_bytes 须为正" }
    val digest = MessageDigest.getInstance("SHA-256")
    val buf = ByteArray(chunkBytes)
    var done = 0L
    try {
        while (true) {
            val n = input.read(buf)
            if (n < 0) break
            if (n == 0) continue
            digest.update(buf, 0, n)
            done += n
            if (progress != null && !progress(done, totalBytes)) {
                return HashResult(
                    bytesHashed = done, complete = false,
                    error = "用户取消哈希计算",
                )
            }
        }
    } catch (e: IOException) {
        return HashResult(
            bytesHashed = done, complete = false,
            error = "读文件失败：${e.message ?: e}",
        )
    }
    return HashResult(digest.digest().toHex(), done, complete = true)
}

/** 哈希比对：格式不对或任一为空一律 false，不猜。 */
fun hashMatches(expected: String, actual: String): Boolean {
    val exp = expected.trim().lowercase()
    val act = actual.trim().lowercase()
    return SHA256_RE.matches(exp) && exp == act
}

data class ImageVerifyReport(
    val source: ImageSource,
    val notice: String,
    val probe: IsoProbe,
    val hints: LabelHints,
    val sizeBytes: Long,
    val sha256: String,
    val result: VerifyResult,
    val warnings: List<String> = emptyList(),
) {
    val installable: Boolean get() = result.ok

    val summary: String
        get() {
            val bits = mutableListOf(notice)
            if (probe.displayLabel.isNotEmpty()) {
                bits += "卷标 ${probe.displayLabel}"
            }
            bits += result.summary
            if (warnings.isNotEmpty()) {
                bits += "提醒：" + warnings.joinToString("；")
            }
            return bits.joinToString("；")
        }
}

/**
 * 纯逻辑综合校验：官方直链/官方页走下载校验口径，
 * 本地导入/第三方/不明走导入校验口径（来源只提醒）。
 */
fun assessImage(
    filename: String,
    sizeBytes: Long,
    probe: IsoProbe,
    sha256: String = "",
    hashComplete: Boolean = true,
    sourceUrl: String = "",
    localPath: String = "",
    expectedSha256: String = "",
    expectedBytes: Long = 0,
    entry: CatalogEntry? = null,
): ImageVerifyReport {
    val source = classifySource(sourceUrl, localPath)
    val warnings = mutableListOf<String>()
    if (source == ImageSource.THIRD_PARTY || source == ImageSource.UNKNOWN) {
        warnings += sourceNotice(source)
    }
    var hash = sha256
    if (!hashComplete) {
        warnings += "哈希未算完（取消或读错），完整性未确认"
        hash = ""
    }
    val hints = labelHints(probe.displayLabel)
    if (entry != null) {
        if (entry.experimental) {
            warnings += "${entry.label} 为实验档，模拟运行较慢"
        }
        if (hints.arch != null && hints.arch != entry.arch) {
            warnings += "卷标推断架构 ${hints.arch.wire} 与所选 " +
                "${entry.arch.wire} 不一致（推断未实测，请人工核对）"
        }
        if (hints.version != null && hints.version != entry.version) {
            warnings += "卷标推断版本 ${hints.version.wire} 与所选 " +
                "${entry.version.wire} 不一致（推断未实测，请人工核对）"
        }
    }
    if (probe.isIso9660 && !probe.bootable) {
        warnings += "未探测到 El Torito 可启动记录，可能无法从此镜像启动安装"
    }
    if (probe.declaredBytes != 0L && sizeBytes != 0L &&
        sizeBytes < probe.declaredBytes
    ) {
        warnings += "文件大小小于卷声明大小，可能未下完/已截断"
    }

    var result = if (source == ImageSource.OFFICIAL_DIRECT ||
        source == ImageSource.OFFICIAL_PAGE
    ) {
        val r = verifyDownload(
            expectedBytes = expectedBytes, actualBytes = sizeBytes,
            expectedSha256 = expectedSha256, actualSha256 = hash,
        )
        if (!probe.isIso9660) {
            val extra = "不是 ISO9660 镜像格式，无法挂载安装" +
                if (probe.errors.isNotEmpty()) {
                    "（" + probe.errors.joinToString("；") + "）"
                } else {
                    ""
                }
            VerifyResult(false, listOf(extra) + r.reasons, r.warnings)
        } else {
            r
        }
    } else {
        verifyImport(
            filename = filename.ifEmpty { localPath },
            sizeBytes = sizeBytes,
            isIso9660 = probe.isIso9660,
            volumeLabel = probe.displayLabel,
            expectedSha256 = expectedSha256,
            actualSha256 = hash,
        )
    }
    if (!hashComplete && expectedSha256.isNotEmpty()) {
        result = VerifyResult(
            ok = false,
            reasons = result.reasons + "哈希未算完，无法与期望哈希比对",
            warnings = result.warnings,
        )
    }
    return ImageVerifyReport(
        source = source,
        notice = sourceNotice(source),
        probe = probe,
        hints = hints,
        sizeBytes = sizeBytes,
        sha256 = hash,
        result = result,
        warnings = warnings,
    )
}

/** 把校验报告回填镜像记录：大小/哈希落记录，状态转 READY/FAILED。 */
fun applyToRecord(record: ImageRecord, report: ImageVerifyReport): ImageState {
    record.sizeBytes = report.sizeBytes
    if (report.sha256.isNotEmpty()) record.sha256 = report.sha256
    return record.markVerified(report.result)
}
