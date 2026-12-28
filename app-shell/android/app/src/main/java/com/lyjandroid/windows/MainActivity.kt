package com.lyjandroid.windows

import android.app.Activity
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView

/**
 * 栖境Win 单 Activity 壳骨架（未编译、未真机验证）。
 *
 * 口径：UI 只留「首页」「设置」两页，无刷机页/软件页/工具箱入口；
 * 输入控制悬浮钮只在 Windows 桌面画面显示，首页/设置不显示；
 * 底层驱动/USB/COM 支持不在 UI 明面，需要的人进 Windows 后
 * 自己用浏览器下载工具。未知 exe 仅提醒不隔离，默认焦点「取消」
 * 由 core/safety 移植后在弹窗层强制，本骨架不实现弹窗。
 *
 * 本文件只是占位壳：不启动引擎、不冒充 Windows 桌面已跑通。
 * 真实现按 docs/KOTLIN-SHELL.md 移植 core/* 与 platform/ 接线。
 */
class MainActivity : Activity() {

    private lateinit var body: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        body = TextView(this).apply {
            textSize = 16f
            setPadding(48, 48, 48, 48)
        }
        val home = Button(this).apply {
            text = "首页"
            setOnClickListener { showHome() }
        }
        val settings = Button(this).apply {
            text = "设置"
            setOnClickListener { showSettings() }
        }
        val nav = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(home)
            addView(settings)
        }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(nav)
            addView(body)
        }
        setContentView(root)
        showHome()
    }

    private fun showHome() {
        // 首页占位：环境状态/引擎卡/镜像/进入桌面待 core 移植后接线。
        // 体检不通过对应卡置灰并写人话原因；x64 档标「实验」展示。
        body.text = "栖境Win 首页（骨架，未接引擎）\n" +
            "环境状态：未核实\n" +
            "引擎：ARM64 原生（须 Root+硬件虚拟化）/ x86·x64 免 Root QEMU（x64 实验）\n" +
            "镜像：从微软官方拉取或导入自备，不打包进 APK"
    }

    private fun showSettings() {
        // 设置占位：外观四季/输入/镜像存储/反馈与诊断（唯一反馈入口）。
        body.text = "栖境Win 设置（骨架）\n" +
            "外观：四季图标/深浅模式\n" +
            "输入：默认触摸/鼠标、外接 USB/蓝牙/WiFi 键鼠\n" +
            "反馈与诊断：生成后脱敏预览，用户确认才发送"
    }
}
