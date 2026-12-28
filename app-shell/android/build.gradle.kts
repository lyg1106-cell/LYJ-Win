// 根构建脚本：插件版本统一走 gradle/libs.versions.toml，禁止散落硬编码。
plugins {
    alias(libs.plugins.android.application) apply false
    alias(libs.plugins.android.library) apply false
    alias(libs.plugins.kotlin.android) apply false
    alias(libs.plugins.kotlin.jvm) apply false
}
