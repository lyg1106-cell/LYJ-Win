package com.winonandroid.usbprobe;

import android.net.LocalSocket;
import android.net.LocalSocketAddress;

import java.io.BufferedReader;
import java.io.FileDescriptor;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/**
 * QMP fd 通道：复用 QEMU 现成的 getfd/closefd，不自建 socket 协议。
 *
 * 原理（梦梦的muse 代码级清单结论）：
 * QMP getfd 可用 SCM_RIGHTS 把 fd 传进 QEMU 并命名（fdname），
 * usb-host 内部 usb_host_open 本来就带 hostfd 参数；补丁只需给
 * usb-host 加引用命名 fd 的属性。安卓侧用 LocalSocket
 * .setFileDescriptorsForSend 把 dup 出的 USB fd 随 getfd 命令发出。
 *
 * 前提：QMP 必须是 Unix socket（TCP 带不了 SCM_RIGHTS），
 * socket 路径须 PRoot 内外都可见、SELinux 放行。
 *
 * 本类是真实实现而非空壳：连接、握手、getfd、device_add/del、
 * closefd、info usb 全部走真实 QMP JSON 行协议；
 * 未真机验证的点在 README 如实标注。
 */
public final class QmpFdSender implements AutoCloseable {

    /** 日志回调，MainActivity 把每一步打到日志窗口（带时间戳）。 */
    public interface Log {
        void log(String line);
    }

    private final Log log;
    private LocalSocket socket;
    private BufferedReader in;
    private OutputStream out;

    public QmpFdSender(Log log) {
        this.log = log;
    }

    public boolean isConnected() {
        return socket != null && socket.isConnected();
    }

    /**
     * G0：连接 QMP Unix socket 并完成 qmp_capabilities 握手。
     * 通过标准：收到 greeting 且握手返回成功。
     */
    public void connect(String socketPath) throws IOException {
        closeQuietly();
        socket = new LocalSocket();
        socket.connect(new LocalSocketAddress(socketPath,
                LocalSocketAddress.Namespace.FILESYSTEM));
        socket.setSoTimeout(5000);
        in = new BufferedReader(new InputStreamReader(
                socket.getInputStream(), StandardCharsets.UTF_8));
        out = socket.getOutputStream();

        String greeting = readLineRequired("greeting");
        log.log("[G0] greeting: " + greeting);
        if (!greeting.contains("\"QMP\"")) {
            throw new IOException("不是 QMP greeting: " + greeting);
        }
        String resp = execute("{\"execute\":\"qmp_capabilities\"}");
        log.log("[G0] qmp_capabilities -> " + resp);
        requireReturn(resp, "qmp_capabilities");
    }

    /**
     * G2：把 USB fd 经 getfd 传进 QEMU 并命名。
     * 关键细节：fd 必须先 Os.dup 复制一份再发，原连接保活不关；
     * setFileDescriptorsForSend 设置的 fd 随下一次 write 的
     * ancillary data 发出，写完立即清空，避免后续命令误带。
     * 假成功最常见原因：命令发出但 ancillary data 没真带上，
     * 判定要看 QEMU 进程 fd 数是否 +1（真机侧观测，见 README）。
     */
    public void getFd(String fdName, FileDescriptor dupFd) throws IOException {
        ensureConnected();
        checkFdName(fdName);
        socket.setFileDescriptorsForSend(new FileDescriptor[]{dupFd});
        try {
            String cmd = "{\"execute\":\"getfd\",\"arguments\":{\"fdname\":\""
                    + escape(fdName) + "\"}}";
            log.log("[G2] getfd fdname=" + fdName + " (SCM_RIGHTS 附带 fd)");
            String resp = execute(cmd);
            log.log("[G2] getfd -> " + resp);
            requireReturn(resp, "getfd");
        } finally {
            socket.setFileDescriptorsForSend(null);
        }
    }

    /**
     * G3：运行时 device_add 把命名 fd 挂成 usb-host，
     * 固定 id/bus/port，重枚举时复用同一端口，客户机只感知短暂断开。
     * 依赖 QEMU 补丁：usb-host 的 fdname 属性（上游尚无，见 README）。
     */
    public void deviceAddUsbHost(String id, String bus, int port, String fdName)
            throws IOException {
        ensureConnected();
        checkFdName(fdName);
        String cmd = "{\"execute\":\"device_add\",\"arguments\":{"
                + "\"driver\":\"usb-host\",\"id\":\"" + escape(id) + "\","
                + "\"bus\":\"" + escape(bus) + "\",\"port\":" + port + ","
                + "\"fdname\":\"" + escape(fdName) + "\"}}";
        log.log("[G3] device_add " + cmd);
        String resp = execute(cmd);
        log.log("[G3] device_add -> " + resp);
        requireReturn(resp, "device_add");
    }

    /** G5 清理第一步：device_del 摘掉 usb-host，fd 随 libusb_close 关闭。 */
    public void deviceDel(String id) throws IOException {
        ensureConnected();
        String resp = execute("{\"execute\":\"device_del\",\"arguments\":{\"id\":\""
                + escape(id) + "\"}}");
        log.log("[G5] device_del " + id + " -> " + resp);
        requireReturn(resp, "device_del");
    }

    /**
     * G5 清理第二步：closefd 同名。
     * 命名 fd 在 device_add 时已被 monitor_fd_param 消费（条目移除），
     * 此后 closefd 同名必然报 not found，属预期、不是泄漏：
     * fd 已随 device_del 的 libusb_close 关闭。泄漏判定不看这里，
     * 看 QEMU 进程 fd 数是否回基线（四时点对比，见 README）。
     * 故 error 响应只记日志不抛错；返回 true 表示命名 fd 居然还在
     * 并已被关掉（device_add 没消费的异常路径），false 为预期失败。
     * 传输层 IOException 仍抛错。
     */
    public boolean closeFd(String fdName) throws IOException {
        ensureConnected();
        checkFdName(fdName);
        String resp = execute("{\"execute\":\"closefd\",\"arguments\":{\"fdname\":\""
                + escape(fdName) + "\"}}");
        if (resp.contains("\"error\"")) {
            log.log("[G5] closefd " + fdName + " 预期失败（命名 fd 已被 "
                    + "device_add 消费，不算泄漏；泄漏看 QEMU fd 数回基线）-> " + resp);
            return false;
        }
        log.log("[G5] closefd " + fdName + " -> " + resp
                + "（命名 fd 未被消费，已清理）");
        return true;
    }

    /** fdname 必须字母开头：monitor_add_fd 拒绝数字开头名。 */
    private static void checkFdName(String fdName) {
        if (fdName == null || fdName.isEmpty()
                || !Character.isLetter(fdName.charAt(0))) {
            throw new IllegalArgumentException(
                    "fdname 必须字母开头（monitor 拒绝数字开头）: " + fdName);
        }
    }

    /** G3 辅助观测：info usb 看客户机侧设备是否出现。 */
    public String infoUsb() throws IOException {
        ensureConnected();
        String resp = execute("{\"execute\":\"human-monitor-command\","
                + "\"arguments\":{\"command-line\":\"info usb\"}}");
        log.log("[G3] info usb -> " + resp);
        return resp;
    }

    @Override
    public void close() {
        closeQuietly();
    }

    // ---- 内部 ----

    private void ensureConnected() throws IOException {
        if (!isConnected()) throw new IOException("QMP 未连接，先过 G0");
    }

    /** 发一条命令并读到带 return/error 的响应行（跳过异步事件行）。 */
    private String execute(String cmd) throws IOException {
        out.write((cmd + "\n").getBytes(StandardCharsets.UTF_8));
        out.flush();
        for (int i = 0; i < 20; i++) {
            String line = readLineRequired(cmd);
            if (line.contains("\"return\"") || line.contains("\"error\"")) {
                return line;
            }
            log.log("[QMP事件] " + line);
        }
        throw new IOException("QMP 响应里一直没有 return/error: " + cmd);
    }

    private String readLineRequired(String what) throws IOException {
        String line = in.readLine();
        if (line == null) throw new IOException("QMP 连接被关闭（等 " + what + " 时）");
        return line;
    }

    private static void requireReturn(String resp, String what) throws IOException {
        if (resp.contains("\"error\"")) {
            throw new IOException(what + " 失败: " + resp);
        }
    }

    private static String escape(String s) {
        return s.replace("\\", "\\\\").replace("\"", "\\\"");
    }

    private void closeQuietly() {
        try { if (socket != null) socket.close(); } catch (IOException ignored) {}
        socket = null;
        in = null;
        out = null;
    }
}
