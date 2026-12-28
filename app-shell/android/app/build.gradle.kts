plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
}

android {
    namespace = "com.lyjandroid.windows"
    compileSdk = libs.versions.compileSdk.get().toInt()

    defaultConfig {
        // 包名已定版 com.lyjandroid.windows，发布后不可改。
        applicationId = "com.lyjandroid.windows"
        minSdk = libs.versions.minSdk.get().toInt()
        targetSdk = libs.versions.targetSdk.get().toInt()
        versionCode = 1
        versionName = "0.1.0-skeleton"
        // 引擎（QEMU/DroidVM/Wine）一律外部进程 + IPC，不随骨架塞进 APK；
        // Windows 镜像不打包、不进仓库，用户官方拉取或自备导入。
    }

    buildTypes {
        debug {
            // 自测包：结构验证不等于真机可用。
        }
        release {
            isMinifyEnabled = false
            // 正式签名密钥永不进仓库，构建时由本地/CI 密钥库注入；
            // 未注入前 release 不可分发，不要用 debug 签名冒充正式包。
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation(project(":core:model"))
    implementation(project(":core:launch"))
}
