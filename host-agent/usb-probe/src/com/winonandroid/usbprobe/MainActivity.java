package com.winonandroid.usbprobe;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbDeviceConnection;
import android.hardware.usb.UsbInterface;
import android.hardware.usb.UsbManager;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.system.Os;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.FileDescriptor;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * USB fd 直通最小探针（梦梦的muse 探针设计 G0-G5）。
 *
 * 只验证一件事：安卓 App 拿到的 adb 设备 fd，经 QMP getfd 进
 * QEMU、device_add fdname 后，客户机 Windows 能用 adb 连上。
 * 不做编排、不做自动授权、不做模式切换，全部手动触发，
 * 六道门逐门判定，前门不过不进后门：
 *   G0 QMP 连接握手（按钮二前置自动做）
 *   G1 授权打开（按钮一）
 *   G2 getfd 传 fd（按钮二）
 *   G3 device_add 挂载（按钮二续）
 *   G4 客户机 adb 连通（人工在客户机里验，见 README）
 *   G5 清理复现（按钮二第二次点击）
 */
public final class MainActivity extends Activity {

    private static final String ACTION_USB_PERMISSION =
            "com.winonandroid.usbprobe.USB_PERMISSION";
    // fdname 必须字母开头：monitor_add_fd 拒绝数字开头名（与裸 fd 语法冲突）
    private static final String FD_NAME = "usbprobe0";
    private static final String DEV_ID = "usbhost0";
    private static final String XHCI_BUS = "xhci0.0";
    private static final int XHCI_PORT = 1;

    private UsbManager usbManager;
    private TextView logView;
    private ScrollView logScroll;
    private EditText socketPathInput;
    private Button btnOpen;
    private Button btnSend;

    private UsbDevice targetDevice;
    private UsbDeviceConnection connection; // 原连接保活，绝不提前关
    private QmpFdSender qmp;
    private boolean attached;              // G3 已挂载，按钮二再点走 G5
    private PowerManager.WakeLock wakeLock;

    private final SimpleDateFormat timeFmt =
            new SimpleDateFormat("HH:mm:ss.SSS", Locale.CHINA);

    private final BroadcastReceiver usbReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            String action = intent.getAction();
            if (ACTION_USB_PERMISSION.equals(action)) {
                UsbDevice device = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                boolean granted = intent.getBooleanExtra(
                        UsbManager.EXTRA_PERMISSION_GRANTED, false);
                log("[G1] 授权结果 granted=" + granted
                        + (device != null ? " " + describe(device) : ""));
                if (granted && device != null) {
                    openDevice(device);
                } else {
                    log("[G1] 判定失败：用户拒绝或设备为空，不循环弹窗，"
                            + "下次点按钮一可重新授权");
                }
            } else if (UsbManager.ACTION_USB_DEVICE_ATTACHED.equals(action)) {
                UsbDevice device = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                log("[USB] 插入 " + (device != null ? describe(device) : "?"));
            } else if (UsbManager.ACTION_USB_DEVICE_DETACHED.equals(action)) {
                UsbDevice device = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                log("[USB] 拔出 " + (device != null ? describe(device) : "?")
                        + "（直通会话失效，需重跑 G1-G3）");
                attached = false;
                updateButtons();
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        usbManager = (UsbManager) getSystemService(USB_SERVICE);
        qmp = new QmpFdSender(this::log);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(16);
        root.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("USB fd 直通探针（G0-G5）");
        title.setTextSize(20);
        title.setTextColor(0xFFE8EEF7);
        root.addView(title);

        TextView hint = new TextView(this);
        hint.setText("按钮一过 G1（授权打开），按钮二过 G0+G2+G3，"
                + "再点一次按钮二做 G5 清理。G4 在客户机里人工验。");
        hint.setTextColor(0xFF9FB2CC);
        root.addView(hint);

        socketPathInput = new EditText(this);
        socketPathInput.setText("/data/local/tmp/qmp.sock");
        socketPathInput.setHint("QMP Unix socket 路径（PRoot 内外可见）");
        socketPathInput.setTextColor(0xFFE8EEF7);
        socketPathInput.setHintTextColor(0xFF5F718C);
        root.addView(socketPathInput);

        btnOpen = new Button(this);
        btnOpen.setText("① 授权打开设备（G1）");
        btnOpen.setOnClickListener(v -> onOpenClicked());
        root.addView(btnOpen);

        btnSend = new Button(this);
        btnSend.setText("② getfd + device_add（G0/G2/G3）");
        btnSend.setOnClickListener(v -> onSendClicked());
        root.addView(btnSend);

        logView = new TextView(this);
        logView.setTextColor(0xFFC7D5EA);
        logView.setTextSize(12);
        logView.setTypeface(android.graphics.Typeface.MONOSPACE);
        logScroll = new ScrollView(this);
        logScroll.addView(logView);
        root.addView(logScroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        setContentView(root);

        IntentFilter filter = new IntentFilter(ACTION_USB_PERMISSION);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED);
        filter.addAction(UsbManager.ACTION_USB_DEVICE_DETACHED);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(usbReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(usbReceiver, filter);
        }

        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        if (pm != null) {
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,
                    "usbprobe:passthrough");
            wakeLock.setReferenceCounted(false);
        }

        log("探针就绪。先启动带 qemu-xhci + QMP Unix socket 的客户机，"
                + "插目标设备（开 USB 调试），再点按钮一。");
        listDevices();
        updateButtons();
    }

    @Override
    protected void onDestroy() {
        try { unregisterReceiver(usbReceiver); } catch (IllegalArgumentException ignored) {}
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        if (qmp != null) qmp.close();
        if (connection != null) connection.close();
        super.onDestroy();
    }

    // ---- G1 ----

    private void onOpenClicked() {
        UsbDevice device = pickTargetDevice();
        if (device == null) {
            log("[G1] 判定失败：没枚举到目标设备。查 OTG 线/供电，"
                    + "device_filter 是否覆盖该 VID/PID");
            listDevices();
            return;
        }
        targetDevice = device;
        log("[G1] 目标设备 " + describe(device));
        if (usbManager.hasPermission(device)) {
            log("[G1] 已有授权（默认处理应用自动授权或此前已授），直接打开");
            openDevice(device);
            return;
        }
        // FLAG_MUTABLE：系统要往 Intent 里填 EXTRA_DEVICE/GRANTED
        PendingIntent pi = PendingIntent.getBroadcast(this, 0,
                new Intent(ACTION_USB_PERMISSION).setPackage(getPackageName()),
                PendingIntent.FLAG_MUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        log("[G1] 请求授权（应弹窗一次）…");
        usbManager.requestPermission(device, pi);
    }

    private void openDevice(UsbDevice device) {
        if (connection != null) {
            connection.close();
            connection = null;
        }
        connection = usbManager.openDevice(device);
        if (connection == null) {
            log("[G1] 判定失败：openDevice 返回空。多为设备被其他 App 占用"
                    + "或形态不对，关掉占用方后重试");
            return;
        }
        int fd = connection.getFileDescriptor();
        StringBuilder ifaces = new StringBuilder();
        for (int i = 0; i < device.getInterfaceCount(); i++) {
            UsbInterface itf = device.getInterface(i);
            ifaces.append(String.format(Locale.US, " [%d]=%02X/%02X/%02X",
                    i, itf.getInterfaceClass(), itf.getInterfaceSubclass(),
                    itf.getInterfaceProtocol()));
        }
        log("[G1] openDevice 成功 fd=" + fd + " 接口:" + ifaces);
        if (fd <= 0) {
            log("[G1] 判定失败：fd<=0，先修 App 层再往后走");
            return;
        }
        log("[G1] 通过。原连接保活不关，按钮二会 dup 一份 fd 发出");
        updateButtons();
    }

    // ---- G0/G2/G3 与 G5 ----

    private void onSendClicked() {
        if (attached) {
            runAsync(this::cleanupG5);
            return;
        }
        if (connection == null) {
            log("[G2] 前置未过：先点按钮一过 G1");
            return;
        }
        runAsync(this::sendFdG0G2G3);
    }

    private void sendFdG0G2G3() {
        String path = socketPathInput.getText().toString().trim();
        try {
            if (!qmp.isConnected()) {
                log("[G0] 连接 QMP " + path + " …");
                qmp.connect(path);
                log("[G0] 通过：greeting + qmp_capabilities 成功。"
                        + "客户机 xHCI 无叹号请人工确认");
            }
            // dup 一份再发：QEMU 侧关闭/断开不影响原连接
            FileDescriptor dup = dupUsbFd(connection.getFileDescriptor());
            log("[G2] Os.dup 完成，发送 fdname=" + FD_NAME);
            qmp.getFd(FD_NAME, dup);
            log("[G2] getfd 返回成功。真判定看 QEMU 进程 fd 数是否 +1"
                    + "（假成功最常见：ancillary data 没带上）");
            long t0 = System.currentTimeMillis();
            qmp.deviceAddUsbHost(DEV_ID, XHCI_BUS, XHCI_PORT, FD_NAME);
            long dt = System.currentTimeMillis() - t0;
            log("[G3] device_add 成功，耗时 " + dt + "ms（目标 5 秒内客户机出现设备）");
            qmp.infoUsb();
            log("[G3] 待人工确认：客户机设备管理器硬件 ID 一致、"
                    + "WinUSB 绑定无 Code 28/52。未知设备是 INF 没覆盖，"
                    + "不算补丁失败，单独记录");
            log("[G4] 下一步人工验：客户机 adb devices -> 目标点允许 -> "
                    + "shell getprop -> push 10MB 校验一致才算过");
            attached = true;
            if (wakeLock != null && !wakeLock.isHeld()) wakeLock.acquire(60 * 60 * 1000L);
        } catch (Exception e) {
            log("[判定失败] " + e.getClass().getSimpleName() + ": " + e.getMessage());
            log("定位：连不上查 socket 路径 PRoot 内外可见性/SELinux；"
                    + "fdname 找不到查 G2 是否真带 ancillary data；"
                    + "wrap_sys_device/claim 失败查 QEMU 补丁与设备占用");
        }
        runOnUiThread(this::updateButtons);
    }

    private void cleanupG5() {
        try {
            qmp.deviceDel(DEV_ID);
            // 命名 fd 已被 device_add 消费，closefd 同名必然失败属预期，
            // closeFd 只记日志不抛错；泄漏判定看 QEMU fd 数回基线
            boolean namedFdStillThere = qmp.closeFd(FD_NAME);
            log("[G5] device_del 完成，closefd "
                    + (namedFdStillThere ? "成功（命名 fd 未被消费，异常路径）"
                                         : "预期失败（命名 fd 已被 device_add 消费）")
                    + "。判定：客户机设备消失、QEMU fd 数回基线"
                    + "（基线/getfd 后/device_add 后/device_del 后四时点对比）；"
                    + "整套 G1-G4 重跑第二轮全过才算探针通过");
            log("[G5] 拔线状态再点按钮二应明确报错、不崩溃不假成功");
        } catch (Exception e) {
            log("[G5] 清理失败: " + e.getMessage() + "（device_del 失败才到这里；查 QEMU fd 数是否回基线判泄漏）");
        } finally {
            attached = false;
            if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
            runOnUiThread(this::updateButtons);
        }
    }

    /**
     * UsbDeviceConnection.getFileDescriptor() 给的是 int，
     * Os.dup / setFileDescriptorsForSend 要 FileDescriptor 对象。
     * 用反射把 int 装进 FileDescriptor.descriptor 再 dup
     * （libusb 安卓侧同款做法）；反射被隐藏 API 拦时抛错明示，
     * 备选是 native 层 dup 后经 JNI 回传，探针阶段先走反射。
     */
    private static FileDescriptor dupUsbFd(int rawFd) throws Exception {
        FileDescriptor wrapper = new FileDescriptor();
        java.lang.reflect.Field field =
                FileDescriptor.class.getDeclaredField("descriptor");
        field.setAccessible(true);
        field.setInt(wrapper, rawFd);
        return Os.dup(wrapper);
    }

    // ---- 辅助 ----

    /** 优先选 adb 接口设备，其次 fastboot/9008/MTK，最后任意一台。 */
    private UsbDevice pickTargetDevice() {
        HashMap<String, UsbDevice> devices = usbManager.getDeviceList();
        UsbDevice fallback = null;
        for (UsbDevice d : devices.values()) {
            if (fallback == null) fallback = d;
            for (int i = 0; i < d.getInterfaceCount(); i++) {
                UsbInterface itf = d.getInterface(i);
                if (itf.getInterfaceClass() == 0xFF
                        && itf.getInterfaceSubclass() == 0x42
                        && itf.getInterfaceProtocol() == 0x01) {
                    return d; // adb 形态，探针首选
                }
            }
        }
        return fallback;
    }

    private void listDevices() {
        HashMap<String, UsbDevice> devices = usbManager.getDeviceList();
        if (devices.isEmpty()) {
            log("[USB] 当前无设备");
            return;
        }
        for (Map.Entry<String, UsbDevice> e : devices.entrySet()) {
            log("[USB] " + e.getKey() + " " + describe(e.getValue())
                    + " 已授权=" + usbManager.hasPermission(e.getValue()));
        }
    }

    private static String describe(UsbDevice d) {
        return String.format(Locale.US, "%04X:%04X %s 接口数=%d",
                d.getVendorId(), d.getProductId(),
                d.getProductName() != null ? d.getProductName() : "",
                d.getInterfaceCount());
    }

    private void updateButtons() {
        btnSend.setText(attached
                ? "② 清理 device_del + closefd（G5）"
                : "② getfd + device_add（G0/G2/G3）");
        btnSend.setEnabled(connection != null || attached);
    }

    private void runAsync(Runnable r) {
        new Thread(r, "usb-probe").start();
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }

    private void log(String line) {
        String stamped = timeFmt.format(new Date()) + " " + line;
        runOnUiThread(() -> {
            logView.append(stamped + "\n");
            logScroll.post(() -> logScroll.fullScroll(ScrollView.FOCUS_DOWN));
        });
    }
}
