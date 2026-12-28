// core/launch：纯 Kotlin 启动契约层，零 Android 依赖，禁止 import android.*。
// 两页壳最小启动链：配置校验/QEMU argv/启动前检查/状态机/首页视图，
// 与 Python launch 原型同判定；引擎与三态契约复用 core/model，不再抄一份。
plugins {
    alias(libs.plugins.kotlin.jvm)
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation(project(":core:model"))
}
