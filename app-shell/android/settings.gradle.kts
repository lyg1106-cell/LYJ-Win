// 栖境Win（仓库 LYJ-Win）安卓壳工程骨架。
// 状态：骨架落仓，未编译、未真机验证；版本选型待首次构建实测锁定。
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "LYJ-Win"
// 只含壳本体与已移植的纯 Kotlin 层；其余 core/* 按 docs/KOTLIN-SHELL.md
// 逐模块移植时再加入，禁止一次性全量引入未移植模块。
include(":app")
include(":core:model")
include(":core:safety")
include(":core:launch")
include(":core:image")
