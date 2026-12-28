// core/model：纯 Kotlin 判定层，零 Android 依赖，禁止 import android.*。
// 判定逻辑必须能在 JVM 单测里跑；其余 core/* 逐模块移植时同此约束。
plugins {
    alias(libs.plugins.kotlin.jvm)
}

kotlin {
    jvmToolchain(17)
}
