package com.lyjandroid.windows.core.image

import com.lyjandroid.windows.core.model.GuestArch
import java.net.URI

/**
 * 镜像管理契约：与 Python 原型 image/image_core.py 同判定 1:1 移植。
 * 纯 Kotlin、零 Android 依赖；不下载、不碰真实文件，时间戳与文件
 * 属性由平台层注入。架构复用 core/model 的 [GuestArch]，不另抄一份。
 *
 * 口径（2026-12-28 定）：
 * - 镜像从微软官方拉取、不打包进 APK；官方直链约 24 小时过期，
 *   过期回官方页重新生成，不缓存转发直链。
 * - 目录只列官方实际组合（Win11 无 x86、Win7 无 ARM64）；
 *   ARM64 推荐档，x64 全档标「实验」展示、不作卖点。
 * - 第三方/自备来源只提醒风险自担、不拦截；格式/哈希不对才拦截。
 * - ISO（只读）与 qcow2 系统盘分离存放、分离删除。
 * 未真机验证：目录大小为量级估计，真实大小/哈希以官方页当次公布为准。
 */

const val DIRECT_LINK_TTL_MS: Long = 24L * 3600 * 1000
const val DIRECT_LINK_EXPIRING_MS: Long = 3600L * 1000
const val SPACE_HEADROOM_BYTES: Long = 4L * 1024 * 1024 * 1024
const val SPACE_WARN_MARGIN_BYTES: Long = 2L * 1024 * 1024 * 1024
const val ISO_MIN_BYTES: Long = 512L * 1024 * 1024
const val ISO_MAX_BYTES: Long = 16L * 1024 * 1024 * 1024

private const val GIB: Long = 1024L * 1024 * 1024
private val SHA256_RE = Regex("^[0-9a-fA-F]{64}$")

enum class WindowsVersion(val wire: String, val displayName: String) {
    WIN7("win7", "Windows 7"),
    WIN10("win10", "Windows 10"),
    WIN11("win11", "Windows 11"),
    ;

    companion object {
        fun fromWire(wire: String?): WindowsVersion? =
            entries.firstOrNull { it.wire == wire }
    }
}

/** 目录一条：一个版本一个架构。大小为官方 ISO 量级估计。 */
data class CatalogEntry(
    val version: WindowsVersion,
    val arch: GuestArch,
    val approxIsoBytes: Long,
    val minDiskBytes: Long,
    val experimental: Boolean = false,
    val recommended: Boolean = false,
    val note: String = "",
) {
    val label: String
        get() = "${version.displayName} ${arch.wire}" +
            if (experimental) "（实验）" else ""
}

val CATALOG: List<CatalogEntry> = listOf(
    CatalogEntry(
        WindowsVersion.WIN11, GuestArch.ARM64, 6 * GIB, 64 * GIB,
        recommended = true,
        note = "推荐档：原生虚拟机近原生性能，x86 软件靠系统转译",
    ),
    CatalogEntry(
        WindowsVersion.WIN11, GuestArch.X64, 6 * GIB, 64 * GIB,
        experimental = true,
        note = "实验：免 Root QEMU 模拟，慢；驱动兼容面最全",
    ),
    CatalogEntry(
        WindowsVersion.WIN10, GuestArch.ARM64, 5 * GIB, 48 * GIB,
        experimental = true,
        note = "实验：官方 ARM64 镜像渠道有限，优先自备导入",
    ),
    CatalogEntry(
        WindowsVersion.WIN10, GuestArch.X64, 5 * GIB, 48 * GIB,
        experimental = true,
        note = "实验：免 Root QEMU 模拟；LTSC 更轻",
    ),
    CatalogEntry(
        WindowsVersion.WIN10, GuestArch.X86, 4 * GIB, 32 * GIB,
        note = "兼容档：32 位刷机工具/老驱动友好，内存上限低",
    ),
    CatalogEntry(
        WindowsVersion.WIN7, GuestArch.X64, 3 * GIB, 32 * GIB,
        experimental = true,
        note = "实验：已停止支持，老工具专用，不建议日常联网",
    ),
    CatalogEntry(
        WindowsVersion.WIN7, GuestArch.X86, 3 * GIB, 24 * GIB,
        note = "兼容档：老刷机工具/老驱动专用，已停止支持",
    ),
)

/** 查目录；无官方组合返回 null（UI 不展示、不假装有）。 */
fun catalogEntry(version: WindowsVersion, arch: GuestArch): CatalogEntry? =
    CATALOG.firstOrNull { it.version == version && it.arch == arch }

fun recommendedEntry(): CatalogEntry = CATALOG.first { it.recommended }

enum class ImageSource(val wire: String) {
    OFFICIAL_DIRECT("official_direct"),
    OFFICIAL_PAGE("official_page"),
    THIRD_PARTY("third_party"),
    LOCAL_IMPORT("local_import"),
    UNKNOWN("unknown"),
    ;

    companion object {
        fun fromWire(wire: String?): ImageSource? =
            entries.firstOrNull { it.wire == wire }
    }
}

private val OFFICIAL_SUFFIXES = listOf(".microsoft.com", ".microsoftonline.com")
private val OFFICIAL_HOSTS = setOf("microsoft.com", "aka.ms", "go.microsoft.com")

private fun isOfficialHost(host: String): Boolean {
    val h = host.lowercase().trimEnd('.')
    return h in OFFICIAL_HOSTS || OFFICIAL_SUFFIXES.any { h.endsWith(it) }
}

/**
 * 判定镜像来源。本地路径优先；URL 须 https 且官方域名才算官方，
 * http 官方域名降为第三方（明文可被篡改）。防 evil-microsoft.com
 * 仿冒靠后缀点界。畸形 URL 判 UNKNOWN，不抛错。
 */
fun classifySource(url: String = "", localPath: String = ""): ImageSource {
    if (localPath.isNotEmpty()) return ImageSource.LOCAL_IMPORT
    if (url.isEmpty()) return ImageSource.UNKNOWN
    val uri = try {
        URI(url)
    } catch (e: Exception) {
        return ImageSource.UNKNOWN
    }
    val scheme = uri.scheme?.lowercase() ?: return ImageSource.UNKNOWN
    val host = uri.host ?: return ImageSource.UNKNOWN
    if (scheme != "http" && scheme != "https") return ImageSource.UNKNOWN
    if (scheme == "https" && isOfficialHost(host)) {
        val path = uri.path ?: ""
        return if (path.lowercase().endsWith(".iso")) {
            ImageSource.OFFICIAL_DIRECT
        } else {
            ImageSource.OFFICIAL_PAGE
        }
    }
    return ImageSource.THIRD_PARTY
}

fun sourceNotice(source: ImageSource): String = when (source) {
    ImageSource.OFFICIAL_DIRECT -> "微软官方直链，约 24 小时过期"
    ImageSource.OFFICIAL_PAGE -> "微软官方下载页，在页面生成直链后下载"
    ImageSource.THIRD_PARTY ->
        "非微软官方链接，完整性与授权风险自担；建议改走官方页或自备校验哈希"
    ImageSource.LOCAL_IMPORT -> "自备镜像，来源与授权自担"
    ImageSource.UNKNOWN -> "来源不明，请确认链接或改走官方页"
}

enum class LinkState(val wire: String) {
    VALID("valid"),
    EXPIRING("expiring"),
    EXPIRED("expired"),
}

/** 官方直链：建模即校验须为微软官方 https ISO 链接。 */
data class DirectLink(
    val url: String,
    val issuedAtMs: Long,
    val ttlMs: Long = DIRECT_LINK_TTL_MS,
) {
    init {
        require(classifySource(url) == ImageSource.OFFICIAL_DIRECT) {
            "直链须为微软官方 https ISO 链接"
        }
        require(ttlMs > 0) { "ttl 须为正" }
    }

    val expiresAtMs: Long get() = issuedAtMs + ttlMs

    fun state(nowMs: Long): LinkState {
        val remain = expiresAtMs - nowMs
        return when {
            remain <= 0 -> LinkState.EXPIRED
            remain < DIRECT_LINK_EXPIRING_MS -> LinkState.EXPIRING
            else -> LinkState.VALID
        }
    }

    fun remainingMs(nowMs: Long): Long = maxOf(0L, expiresAtMs - nowMs)

    /** (能不能开下, 人话原因)。过期不开下，明示回官方页。 */
    fun canStartDownload(nowMs: Long): Pair<Boolean, String> =
        when (state(nowMs)) {
            LinkState.EXPIRED ->
                false to "官方直链已过期（约 24 小时），回微软官方页重新生成"
            LinkState.EXPIRING ->
                true to "直链即将过期，尽快下完；中断后需回官方页重新生成"
            LinkState.VALID -> true to "直链有效"
        }
}

data class VerifyResult(
    val ok: Boolean,
    val reasons: List<String> = emptyList(),
    val warnings: List<String> = emptyList(),
) {
    val summary: String
        get() = if (ok) {
            "校验通过" + if (warnings.isNotEmpty()) {
                "；" + warnings.joinToString("；")
            } else {
                ""
            }
        } else {
            "校验失败：" + reasons.joinToString("；")
        }
}

private fun normHash(h: String): String = h.trim().lowercase()

/**
 * 下载完成校验：大小给了须一致；哈希给了须一致；没给哈希
 * 只提醒不判失败；空文件判失败。
 */
fun verifyDownload(
    expectedBytes: Long = 0,
    actualBytes: Long = 0,
    expectedSha256: String = "",
    actualSha256: String = "",
): VerifyResult {
    val reasons = mutableListOf<String>()
    val warnings = mutableListOf<String>()
    when {
        actualBytes <= 0 -> reasons += "文件为空或未下载"
        expectedBytes > 0 && actualBytes != expectedBytes -> reasons +=
            "大小不一致：官方 $expectedBytes 字节，实际 $actualBytes 字节" +
            "（可能未下完或链接已换版）"
        expectedBytes <= 0 -> warnings += "无官方大小可比对，仅按哈希/格式判定"
    }
    val exp = normHash(expectedSha256)
    val act = normHash(actualSha256)
    if (exp.isNotEmpty()) {
        when {
            !SHA256_RE.matches(exp) -> reasons += "官方哈希格式异常，无法校验"
            act.isEmpty() -> reasons += "未计算本地哈希，校验未完成"
            act != exp -> reasons += "SHA-256 不一致，文件损坏或被篡改，勿安装"
        }
    } else {
        warnings += "无官方哈希可比对，完整性未经哈希确认"
    }
    return VerifyResult(reasons.isEmpty(), reasons, warnings)
}

/** (百分比 0-100, 是否下完)。总量未知返回 (-1, false)。 */
fun downloadProgress(downloadedBytes: Long, totalBytes: Long): Pair<Int, Boolean> {
    if (totalBytes <= 0) return -1 to false
    val done = downloadedBytes.coerceIn(0, totalBytes)
    return (done * 100 / totalBytes).toInt() to (downloadedBytes >= totalBytes)
}

/**
 * 自备 ISO 导入校验：扩展名/大小/ISO9660 不对拦截；
 * [isIso9660] 为 null=未探测，只提醒；来源本身不拦截。
 */
fun verifyImport(
    filename: String,
    sizeBytes: Long,
    isIso9660: Boolean? = null,
    volumeLabel: String = "",
    expectedSha256: String = "",
    actualSha256: String = "",
): VerifyResult {
    val reasons = mutableListOf<String>()
    val warnings = mutableListOf<String>()
    if (!filename.lowercase().endsWith(".iso")) {
        reasons += "不是 .iso 文件，请选 Windows 安装镜像"
    }
    when {
        sizeBytes < ISO_MIN_BYTES ->
            reasons += "文件太小，不像完整 Windows 镜像（可能选错文件）"
        sizeBytes > ISO_MAX_BYTES ->
            reasons += "文件过大，超出 Windows 镜像合理范围，请核对"
    }
    when (isIso9660) {
        false -> reasons += "不是 ISO9660 镜像格式，无法挂载安装"
        null -> warnings += "未做 ISO9660 格式探测，挂载时再确认"
        true -> Unit
    }
    if (volumeLabel.isEmpty()) warnings += "无卷标，版本/架构需安装时确认"
    val exp = normHash(expectedSha256)
    val act = normHash(actualSha256)
    when {
        exp.isNotEmpty() && act.isNotEmpty() && exp != act ->
            reasons += "SHA-256 与所填不一致，文件可能损坏"
        exp.isNotEmpty() && act.isEmpty() ->
            warnings += "填了哈希但未计算本地哈希，未比对"
    }
    return VerifyResult(reasons.isEmpty(), reasons, warnings)
}

enum class SpaceVerdict(val wire: String) {
    OK("ok"),
    TIGHT("tight"),
    BLOCKED("blocked"),
}

data class SpacePrecheck(
    val verdict: SpaceVerdict,
    val neededBytes: Long,
    val freeBytes: Long,
    val message: String,
) {
    val shortfallBytes: Long get() = maxOf(0L, neededBytes - freeBytes)
}

private fun gib1(bytes: Long): String =
    String.format(java.util.Locale.US, "%.1f", bytes.toDouble() / GIB)

/** 下载+安装前空间预检：ISO（已本地不算）+系统盘+余量一次算清。 */
fun precheckSpace(
    entry: CatalogEntry,
    freeBytes: Long,
    diskBytes: Long = 0,
    isoAlreadyLocal: Boolean = false,
    headroomBytes: Long = SPACE_HEADROOM_BYTES,
): SpacePrecheck {
    val disk = if (diskBytes != 0L) diskBytes else entry.minDiskBytes
    if (disk < entry.minDiskBytes) {
        return SpacePrecheck(
            SpaceVerdict.BLOCKED, entry.minDiskBytes, freeBytes,
            "虚拟磁盘 ${disk / GIB}GiB 小于该版本下限 " +
                "${entry.minDiskBytes / GIB}GiB，请调大",
        )
    }
    val needed = disk + headroomBytes +
        if (isoAlreadyLocal) 0 else entry.approxIsoBytes
    if (freeBytes < needed) {
        return SpacePrecheck(
            SpaceVerdict.BLOCKED, needed, freeBytes,
            "空间不足：需约 ${gib1(needed)}GiB，剩余 ${gib1(freeBytes)}GiB，" +
                "还差 ${gib1(needed - freeBytes)}GiB；清理后再试",
        )
    }
    if (freeBytes - needed < SPACE_WARN_MARGIN_BYTES) {
        return SpacePrecheck(
            SpaceVerdict.TIGHT, needed, freeBytes,
            "空间刚够，装完余量很薄，快照/更新可能受限",
        )
    }
    return SpacePrecheck(SpaceVerdict.OK, needed, freeBytes, "空间充足")
}

enum class ImageState(val wire: String) {
    DOWNLOADING("downloading"),
    VERIFYING("verifying"),
    READY("ready"),
    FAILED("failed"),
    EXPIRED_LINK("expired_link"),
    ;

    companion object {
        fun fromWire(wire: String?): ImageState? =
            entries.firstOrNull { it.wire == wire }
    }
}

/** 安装镜像（ISO，只读）：与虚拟磁盘分离存放/删除。 */
data class ImageRecord(
    val imageId: String,
    val entry: CatalogEntry,
    val source: ImageSource,
    val path: String,
    var sizeBytes: Long = 0,
    var sha256: String = "",
    var state: ImageState = ImageState.DOWNLOADING,
) {
    fun markVerified(result: VerifyResult): ImageState {
        state = if (result.ok) ImageState.READY else ImageState.FAILED
        return state
    }

    val installable: Boolean get() = state == ImageState.READY
}

/** 虚拟磁盘（qcow2，可写）：装好的系统在这，删 ISO 不影响。 */
data class VirtualDiskRecord(
    val diskId: String,
    val path: String,
    val capacityBytes: Long,
    val installedFromImageId: String = "",
    val installed: Boolean = false,
)

/** 分离校验：路径不同、目录分开、扩展名各归各，防误删/写坏。 */
fun validateSeparation(
    image: ImageRecord,
    disk: VirtualDiskRecord,
): VerifyResult {
    val reasons = mutableListOf<String>()
    val ip = image.path.replace('\\', '/')
    val dp = disk.path.replace('\\', '/')
    if (ip == dp) reasons += "镜像与虚拟磁盘同路径，会互相覆盖"
    if ("/images/" !in ip && !ip.startsWith("images/")) {
        reasons += "镜像不在 images/ 目录"
    }
    if ("/disks/" !in dp && !dp.startsWith("disks/")) {
        reasons += "虚拟磁盘不在 disks/ 目录"
    }
    if (!ip.lowercase().endsWith(".iso")) reasons += "镜像文件不是 .iso"
    if (!dp.lowercase().endsWith(".qcow2")) reasons += "虚拟磁盘不是 .qcow2"
    if (disk.installedFromImageId.isNotEmpty() &&
        disk.installedFromImageId != image.imageId
    ) {
        reasons += "磁盘溯源镜像与所给镜像不一致"
    }
    return VerifyResult(reasons.isEmpty(), reasons)
}

/** 删 ISO 计划：安装中的盘正用它则拦截；已装系统不受影响。 */
fun planDeleteImage(
    image: ImageRecord,
    disks: List<VirtualDiskRecord>,
): Pair<Boolean, String> {
    val installing = disks.any {
        it.installedFromImageId == image.imageId && !it.installed
    }
    if (installing) {
        return false to "有系统正在用此镜像安装，装完或取消安装后再删"
    }
    return true to "可删除镜像释放约 ${gib1(image.sizeBytes)}GiB，" +
        "已装好的 Windows 不受影响"
}

/** 删系统盘计划：删盘=删整个 Windows，须二次确认，镜像保留。 */
fun planDeleteDisk(disk: VirtualDiskRecord): Pair<Boolean, String> =
    if (disk.installed) {
        true to "将删除整个已装 Windows 及其中数据，须二次确认；" +
            "安装镜像保留，可重新安装"
    } else {
        true to "删除未装完的虚拟磁盘，安装镜像保留"
    }
