// core/safety：纯 Kotlin 判定层，零 Android 依赖，禁止 import android.*。
// 未知 exe 提醒判定 + 提醒链状态机，与 Python safety 原型同判定。
plugins {
    alias(libs.plugins.kotlin.jvm)
}

kotlin {
    jvmToolchain(17)
}
