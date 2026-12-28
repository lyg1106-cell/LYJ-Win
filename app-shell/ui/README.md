# ui — 栖境Win 界面（Apple HIG）

包名 `com.lyjandroid.windows`。按 Apple Human Interface Guidelines（Clarity / Deference / Depth）重新设计。

- `docs/UI-DESIGN.md` — 设计规范：语义色 token、四季主题融入方式、字体层级、间距圆角、组件清单、深浅模式。
- `prototype.html` — 可交互高保真原型（单文件、无外部依赖，浏览器直接打开）：手机框内只留首页 / 设置两 Tab（刷机等工具不在外壳设入口，底层驱动/USB/COM 支持保留，用户进入 Windows 后用浏览器自行下载工具），大标题、分组卡片、毛玻璃 TabBar、四季主题切换、深浅模式切换；设置含输入区（默认触摸/鼠标、外接 USB/蓝牙/WiFi 键鼠、手势说明）；点「进入桌面」进 Windows 桌面演示画面，输入控制悬浮钮只在桌面画面显示（首页/设置不显示），菜单含触摸/鼠标切换、呼出/收起键盘、外接键鼠状态、回首页/设置小项。

原型为设计验证件，未真机验证；真机按规范用 Compose 重写，token 与原型 CSS 变量一一对应。
