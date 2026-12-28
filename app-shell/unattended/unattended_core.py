#!/usr/bin/env python3
"""栖境Win 无人值守安装/首启核心逻辑原型（纯逻辑，未真机验证）。

Python 原型（纯标准库），与 app-shell 现有模块一致；无平台
调用、不起进程、不碰真实文件，安装阶段信号/时间戳由调用方
注入，移植 Kotlin 时按类/枚举 1:1 翻译（见 README）。

对应口径（2026-12-28 定）与里程碑 0 的 M0-08：
- 镜像从微软官方拉取或用户导入，不打包分发微软文件；本
  模块只生成我们自己的应答文件（autounattend.xml 文本），
  不含任何微软二进制/镜像/驱动，产品密钥不内置、不生成、
  不猜测——用户自备密钥才写入，且只进应答文件、不进日志
  与诊断摘要。
- 无人值守装到可登录桌面：分区/选镜像/跳过 OOBE/本地
  账户/首次登录清理应答文件，首启进桌面后触发自动快照
  （M0-08 验收：真机进桌面证据+首启自动快照）。
- 阶段判定不猜：信号没探出来（None）就是 UNKNOWN，不许
  拿「进程还活着/时间够久」冒充进桌面；桌面到达只认明确
  信号（guest agent 桌面就绪或等价平台信号）。
- 超时不无限转圈、不自动杀：分阶段预算（设计值，TCG 慢
  先给足，待真机调参），无进展先警告、超预算停原地明示
  原因与下一步；恢复不无限重试，半成品盘删除重建、镜像
  永远保留不动，首启阶段中断从系统盘继续不重装
  （onboarding/ 回退口径）。
- x64 全档实验标展示；驱动文案按引擎分（原生仅已测、
  完整归虚拟机），本模块只声明驱动注入路径，不承诺驱动
  可用性。未知 exe 仅提醒不隔离、默认焦点「取消」与本
  模块无关但口径一致，不在此放宽。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum
from xml.sax.saxutils import escape as _xml_escape

UI_PAGES = ("home", "settings")     # 两页 UI，无刷机入口
PACKAGE_ID = "com.lyjandroid.windows"
ANSWER_FILE_NAME = "autounattend.xml"
# 输入悬浮钮只进 Windows 桌面后显示，安装中不显示
INPUT_BUTTON_VISIBLE_STAGES = ("desktop_ready",)


# ------------------------------------------------------------ 版本/架构
class WindowsVersion(Enum):
    # 与 image.WindowsVersion 同名同值，移植时共用一份枚举
    WIN7 = "win7"
    WIN10 = "win10"
    WIN11 = "win11"


class Arch(Enum):
    # 与 image.Arch 同名同值
    X86 = "x86"
    X64 = "x64"
    ARM64 = "arm64"

    @property
    def processor_architecture(self) -> str:
        """应答文件 component 的 processorArchitecture 取值。"""
        return {Arch.X86: "x86", Arch.X64: "amd64",
                Arch.ARM64: "arm64"}[self]

    @property
    def experimental(self) -> bool:
        """x64 全档实验标展示、不作卖点（P0 口径）。"""
        return self is Arch.X64


# 官方实际存在的组合才支持（与 image.CATALOG 一致）：
# Win11 无 x86、Win7 无 ARM64，不假装能装。
SUPPORTED_COMBOS = frozenset({
    (WindowsVersion.WIN11, Arch.ARM64),
    (WindowsVersion.WIN11, Arch.X64),
    (WindowsVersion.WIN10, Arch.ARM64),
    (WindowsVersion.WIN10, Arch.X64),
    (WindowsVersion.WIN10, Arch.X86),
    (WindowsVersion.WIN7, Arch.X64),
    (WindowsVersion.WIN7, Arch.X86),
})


# ------------------------------------------------------------ 安装配置
_USERNAME_BAD = re.compile(r'[\s"/\\\[\]:;|=,+*?<>@]')
_RESERVED_USERNAMES = frozenset({
    "administrator", "guest", "defaultaccount", "wdagutilityaccount",
    "system", "con", "prn", "aux", "nul",
})
_COMPUTER_NAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,13}[A-Za-z0-9])?$")
_LOCALE_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}$")
_TIMEZONE_RE = re.compile(r"^[A-Za-z0-9 _+\-]{3,64}$")
_PRODUCT_KEY_RE = re.compile(
    r"^[A-Za-z0-9]{5}(-[A-Za-z0-9]{5}){4}$")
# 驱动注入路径：客户机内路径（盘符或 UNC），拒引号/换行防注入
_DRIVER_PATH_RE = re.compile(r"^([A-Za-z]:\\|\\\\)[^\"<>\r\n]{1,200}$")


@dataclass(frozen=True)
class InstallConfig:
    """无人值守安装配置。校验在构造期完成，非法直接抛错，
    不生成半成品应答文件。密码/密钥只存本对象与应答文件，
    repr 与摘要一律脱敏（见 redacted_summary）。"""
    version: WindowsVersion
    arch: Arch
    image_index: int = 1                 # install.wim/esd 映像序号
    username: str = "QijingWin"
    password: str = ""                   # 空=无密码本地账户（明示风险）
    computer_name: str = "QIJINGWIN"
    locale: str = "zh-CN"
    timezone: str = "China Standard Time"
    product_key: str = ""                # 仅用户自备；空=不写入、不激活承诺
    driver_paths: tuple = ()             # 客户机内驱动注入目录（virtio 等）
    disk_size_gib: int = 64              # 仅做下限校验，分区走整盘
    wipe_disk: bool = True               # 无人值守默认整盘重分区
    bypass_win11_checks: bool = True     # LabConfig 跳 TPM/安全启动等
    delete_answer_file_on_logon: bool = True

    def __post_init__(self):
        if (self.version, self.arch) not in SUPPORTED_COMBOS:
            raise ValueError(
                f"{self.version.value}/{self.arch.value} 无官方镜像组合，"
                "不假装能装")
        if not isinstance(self.image_index, int) or self.image_index < 1:
            raise ValueError("image_index 须为 >=1 的整数（映像序号）")
        name = self.username.strip()
        if not name or len(name) > 20 or _USERNAME_BAD.search(name):
            raise ValueError(f"用户名不合法：{self.username!r}")
        if name.lower() in _RESERVED_USERNAMES:
            raise ValueError(f"用户名为系统保留名：{self.username!r}")
        if not _COMPUTER_NAME_RE.match(self.computer_name):
            raise ValueError(
                f"计算机名须 1-15 位字母数字连字符：{self.computer_name!r}")
        if not _LOCALE_RE.match(self.locale):
            raise ValueError(f"区域格式不合法（形如 zh-CN）：{self.locale!r}")
        if not _TIMEZONE_RE.match(self.timezone):
            raise ValueError(f"时区名不合法：{self.timezone!r}")
        if self.product_key and not _PRODUCT_KEY_RE.match(self.product_key):
            raise ValueError("产品密钥格式不合法（5 组 5 位）；"
                             "不内置、不生成密钥，只接受用户自备")
        for p in self.driver_paths:
            if not _DRIVER_PATH_RE.match(p):
                raise ValueError(f"驱动注入路径不合法：{p!r}")
        if self.disk_size_gib < 24:
            raise ValueError("虚拟磁盘下限 24 GiB（与 image 目录下限对齐）")
        if "\n" in self.password or "\r" in self.password:
            raise ValueError("密码不得含换行")

    @property
    def experimental(self) -> bool:
        return self.arch.experimental

    @property
    def badge(self) -> str:
        return "实验" if self.experimental else ""

    @property
    def warnings(self) -> tuple:
        """明示风险，不静默：无密码、Win11 跳硬件检查、Win7 停更。"""
        out = []
        if not self.password:
            out.append("本地账户无密码：进桌面后请在 Windows 里自行设密码")
        if self.version is WindowsVersion.WIN11 and self.bypass_win11_checks:
            out.append("已跳过 TPM/安全启动等硬件检查（虚拟机无此硬件），"
                       "不代表微软支持该配置")
        if self.version is WindowsVersion.WIN7:
            out.append("Windows 7 已停止支持：老工具专用，不建议日常联网")
        if not self.product_key:
            out.append("未写入产品密钥：系统激活由用户自行处理，"
                       "本软件不提供密钥")
        return tuple(out)

    def redacted_summary(self) -> dict:
        """诊断/日志用摘要：密码与密钥永不出现，只报有没有。"""
        return {
            "version": self.version.value,
            "arch": self.arch.value,
            "experimental": self.experimental,
            "image_index": self.image_index,
            "username": self.username,
            "password_set": bool(self.password),
            "product_key_set": bool(self.product_key),
            "computer_name": self.computer_name,
            "locale": self.locale,
            "timezone": self.timezone,
            "driver_paths": list(self.driver_paths),
            "wipe_disk": self.wipe_disk,
        }


# ------------------------------------------------------------ 应答文件生成
def _c(tag: str, arch: Arch, body: str) -> str:
    return (f'    <component name="{tag}" '
            f'processorArchitecture="{arch.processor_architecture}" '
            'publicKeyToken="31bf3856ad364e35" language="neutral" '
            'versionScope="nonSxS">\n'
            f"{body}"
            "    </component>\n")


def _disk_configuration(cfg: InstallConfig) -> str:
    """整盘 GPT：EFI 260MiB + MSR 16MiB + Windows 占满剩余。
    wipe_disk=False 时不生成分区段（保留现有分区，安装器
    目标分区须由平台层另行确认，本模块不猜）。"""
    if not cfg.wipe_disk:
        return ""
    return (
        "      <DiskConfiguration>\n"
        "        <WillShowUI>OnError</WillShowUI>\n"
        "        <Disk wcm:action=\"add\">\n"
        "          <DiskID>0</DiskID>\n"
        "          <WillWipeDisk>true</WillWipeDisk>\n"
        "          <CreatePartitions>\n"
        "            <CreatePartition wcm:action=\"add\">\n"
        "              <Order>1</Order><Type>EFI</Type><Size>260</Size>\n"
        "            </CreatePartition>\n"
        "            <CreatePartition wcm:action=\"add\">\n"
        "              <Order>2</Order><Type>MSR</Type><Size>16</Size>\n"
        "            </CreatePartition>\n"
        "            <CreatePartition wcm:action=\"add\">\n"
        "              <Order>3</Order><Type>Primary</Type>"
        "<Extend>true</Extend>\n"
        "            </CreatePartition>\n"
        "          </CreatePartitions>\n"
        "          <ModifyPartitions>\n"
        "            <ModifyPartition wcm:action=\"add\">\n"
        "              <Order>1</Order><PartitionID>1</PartitionID>"
        "<Format>FAT32</Format><Label>System</Label>\n"
        "            </ModifyPartition>\n"
        "            <ModifyPartition wcm:action=\"add\">\n"
        "              <Order>2</Order><PartitionID>3</PartitionID>"
        "<Format>NTFS</Format><Label>Windows</Label>"
        "<Letter>C</Letter>\n"
        "            </ModifyPartition>\n"
        "          </ModifyPartitions>\n"
        "        </Disk>\n"
        "      </DiskConfiguration>\n")


def _win11_bypass_commands(cfg: InstallConfig) -> str:
    """Win11 硬件检查跳过（LabConfig）+ 本地账户（BypassNRO）。
    只在 Win11 且开关开启时生成；Win7/10 不写无意义键值。"""
    if cfg.version is not WindowsVersion.WIN11 \
            or not cfg.bypass_win11_checks:
        return ""
    keys = ("BypassTPMCheck", "BypassSecureBootCheck",
            "BypassRAMCheck", "BypassStorageCheck", "BypassCPUCheck")
    cmds = []
    for i, key in enumerate(keys, start=1):
        cmds.append(
            f'        <RunSynchronousCommand wcm:action="add">'
            f"<Order>{i}</Order><Path>reg add "
            "HKLM\\SYSTEM\\Setup\\LabConfig "
            f"/v {key} /t REG_DWORD /d 1 /f</Path>"
            "</RunSynchronousCommand>\n")
    cmds.append(
        f'        <RunSynchronousCommand wcm:action="add">'
        f"<Order>{len(keys) + 1}</Order><Path>reg add "
        "HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE "
        "/v BypassNRO /t REG_DWORD /d 1 /f</Path>"
        "</RunSynchronousCommand>\n")
    return "      <RunSynchronous>\n" + "".join(cmds) \
        + "      </RunSynchronous>\n"


def generate_answer_file(cfg: InstallConfig) -> str:
    """生成 autounattend.xml 全文（我们自己的文本，不含微软文件）。

    三个 pass：windowsPE（区域/分区/选映像/驱动路径/跳硬件
    检查）、specialize（计算机名/时区）、oobeSystem（跳 OOBE、
    本地账户、自动登录一次、首次登录清理应答文件）。
    所有用户输入经 XML 转义；密码明文只出现在此文件内，
    首次登录命令默认删除 Panther 副本，介质副本由平台层
    在装完后移除（见 AnswerFilePlan）。"""
    arch = cfg.arch
    loc = _xml_escape(cfg.locale)
    driver_paths = ""
    if cfg.driver_paths:
        entries = "".join(
            f'        <PathAndCredentials wcm:action="add" '
            f'wcm:keyValue="{i}"><Path>{_xml_escape(p)}</Path>'
            "</PathAndCredentials>\n"
            for i, p in enumerate(cfg.driver_paths, start=1))
        driver_paths = ("      <DriverPaths>\n" + entries
                        + "      </DriverPaths>\n")
    product_key = ""
    if cfg.product_key:
        product_key = ("        <ProductKey><Key>"
                       f"{_xml_escape(cfg.product_key.upper())}</Key>"
                       "<WillShowUI>OnError</WillShowUI></ProductKey>\n")
    install_to = ""
    if cfg.wipe_disk:
        install_to = ("        <InstallTo><DiskID>0</DiskID>"
                      "<PartitionID>3</PartitionID></InstallTo>\n")
    pe_body = (
        driver_paths
        + "      <ImageInstall><OSImage>\n"
        "        <InstallFrom><MetaData wcm:action=\"add\">"
        "<Key>/IMAGE/INDEX</Key>"
        f"<Value>{cfg.image_index}</Value></MetaData></InstallFrom>\n"
        + install_to
        + "        <WillShowUI>OnError</WillShowUI>\n"
        "      </OSImage></ImageInstall>\n"
        + _disk_configuration(cfg)
        + "      <UserData>\n"
        "        <AcceptEula>true</AcceptEula>\n"
        + product_key
        + "      </UserData>\n"
        + _win11_bypass_commands(cfg))
    specialize_body = (
        f"      <ComputerName>{_xml_escape(cfg.computer_name)}"
        "</ComputerName>\n"
        f"      <TimeZone>{_xml_escape(cfg.timezone)}</TimeZone>\n")
    password_xml = ""
    if cfg.password:
        password_xml = ("<Password><Value>"
                        f"{_xml_escape(cfg.password)}</Value>"
                        "<PlainText>true</PlainText></Password>")
    first_logon = ""
    if cfg.delete_answer_file_on_logon:
        # 清理 Panther 应答文件副本，避免密码/密钥长期留在盘上
        first_logon = (
            "      <FirstLogonCommands>\n"
            '        <SynchronousCommand wcm:action="add">'
            "<Order>1</Order><CommandLine>cmd /c del /q "
            "C:\\Windows\\Panther\\unattend.xml "
            "C:\\Windows\\Panther\\autounattend.xml 2&gt;nul"
            "</CommandLine><Description>栖境Win 清理应答文件副本"
            "</Description></SynchronousCommand>\n"
            "      </FirstLogonCommands>\n")
    oobe_body = (
        "      <OOBE>\n"
        "        <HideEULAPage>true</HideEULAPage>\n"
        "        <HideLocalAccountScreen>true</HideLocalAccountScreen>\n"
        "        <HideOEMRegistrationScreen>true"
        "</HideOEMRegistrationScreen>\n"
        "        <HideOnlineAccountScreens>true"
        "</HideOnlineAccountScreens>\n"
        "        <HideWirelessSetupInOOBE>true"
        "</HideWirelessSetupInOOBE>\n"
        "        <NetworkLocation>Home</NetworkLocation>\n"
        "        <ProtectYourPC>3</ProtectYourPC>\n"
        "      </OOBE>\n"
        "      <UserAccounts><LocalAccounts>\n"
        '        <LocalAccount wcm:action="add">'
        f"{password_xml}"
        f"<Name>{_xml_escape(cfg.username)}</Name>"
        "<Group>Administrators</Group></LocalAccount>\n"
        "      </LocalAccounts></UserAccounts>\n"
        "      <AutoLogon>\n"
        f"        <Username>{_xml_escape(cfg.username)}</Username>\n"
        + (f"        <Password><Value>{_xml_escape(cfg.password)}"
           "</Value><PlainText>true</PlainText></Password>\n"
           if cfg.password else "")
        + "        <Enabled>true</Enabled><LogonCount>1</LogonCount>\n"
        "      </AutoLogon>\n"
        + first_logon)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<unattend xmlns="urn:schemas-microsoft-com:unattend" '
        'xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">\n'
        '  <settings pass="windowsPE">\n'
        + _c("Microsoft-Windows-International-Core-WinPE", arch,
             "      <SetupUILanguage><UILanguage>" + loc
             + "</UILanguage></SetupUILanguage>\n"
             f"      <InputLocale>{loc}</InputLocale>\n"
             f"      <SystemLocale>{loc}</SystemLocale>\n"
             f"      <UILanguage>{loc}</UILanguage>\n"
             f"      <UserLocale>{loc}</UserLocale>\n")
        + _c("Microsoft-Windows-Setup", arch, pe_body)
        + "  </settings>\n"
        '  <settings pass="specialize">\n'
        + _c("Microsoft-Windows-Shell-Setup", arch, specialize_body)
        + "  </settings>\n"
        '  <settings pass="oobeSystem">\n'
        + _c("Microsoft-Windows-Shell-Setup", arch, oobe_body)
        + "  </settings>\n"
        "</unattend>\n")


@dataclass(frozen=True)
class AnswerFilePlan:
    """应答文件落位计划：平台层照此写介质、装完移除。
    content 含密码/密钥明文，禁止进日志/诊断包；对外只给
    sha256 与脱敏摘要。"""
    file_name: str
    content: str
    sha256: str
    placement: str          # 落位说明（介质根目录等）
    cleanup: str            # 装完清理动作
    warnings: tuple = ()

    def redacted_summary(self) -> dict:
        return {"file_name": self.file_name, "sha256": self.sha256,
                "placement": self.placement, "cleanup": self.cleanup,
                "warnings": list(self.warnings)}


def plan_answer_file(cfg: InstallConfig) -> AnswerFilePlan:
    content = generate_answer_file(cfg)
    return AnswerFilePlan(
        file_name=ANSWER_FILE_NAME,
        content=content,
        sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        placement=("写入独立应答介质（虚拟软盘/第二 ISO）根目录，"
                   "安装时与官方 ISO 同时挂载；不改官方 ISO、"
                   "不打包微软文件"),
        cleanup=("进桌面后卸载应答介质并删除介质文件；客户机内 "
                 "Panther 副本由首次登录命令清理"),
        warnings=cfg.warnings)


# ------------------------------------------------------------ 阶段判定
class InstallStage(Enum):
    PREPARE = "prepare"                # 备介质/建盘（宿主侧）
    WINDOWS_PE = "windows_pe"          # WinPE 分区/选映像
    APPLY_IMAGE = "apply_image"        # 展开映像到系统盘
    SPECIALIZE_OOBE = "specialize_oobe"  # 首启 specialize+OOBE
    FIRST_LOGON = "first_logon"        # 首次登录/清理/驱动收尾
    DESKTOP_READY = "desktop_ready"    # 可登录桌面（完成）
    UNKNOWN = "unknown"                # 信号不足，不猜


STAGE_LABEL = {
    InstallStage.PREPARE: "准备安装介质",
    InstallStage.WINDOWS_PE: "安装环境启动中",
    InstallStage.APPLY_IMAGE: "正在展开系统映像",
    InstallStage.SPECIALIZE_OOBE: "首次启动配置中",
    InstallStage.FIRST_LOGON: "首次登录收尾中",
    InstallStage.DESKTOP_READY: "已进入 Windows 桌面",
    InstallStage.UNKNOWN: "阶段未核实",
}
STAGE_ORDER = (
    InstallStage.PREPARE, InstallStage.WINDOWS_PE,
    InstallStage.APPLY_IMAGE, InstallStage.SPECIALIZE_OOBE,
    InstallStage.FIRST_LOGON, InstallStage.DESKTOP_READY,
)
# 分阶段超时预算（秒，设计规格未真机调参）：QEMU TCG 慢，
# 给足但有上限，超预算停原地明示不无限转圈。
STAGE_BUDGET_SECONDS = {
    InstallStage.PREPARE: 10 * 60,
    InstallStage.WINDOWS_PE: 45 * 60,
    InstallStage.APPLY_IMAGE: 120 * 60,
    InstallStage.SPECIALIZE_OOBE: 90 * 60,
    InstallStage.FIRST_LOGON: 45 * 60,
    InstallStage.DESKTOP_READY: 0,     # 完成态无预算
    InstallStage.UNKNOWN: 15 * 60,     # 长时间判不出阶段也明示
}
# 无进展警告阈值：阶段内信号/日志这么久没变化先提醒用户
NO_PROGRESS_WARN_SECONDS = 15 * 60


@dataclass(frozen=True)
class StageSignals:
    """平台层注入的阶段信号；None=没探出来（不许当已发生）。
    desktop_ready 只认明确信号（guest agent 报告桌面就绪/
    资源管理器进程+可交互），进程活着、画面有像素都不算。"""
    media_prepared: bool | None = None      # 应答介质+系统盘就绪
    setup_process_alive: bool | None = None  # 安装/首启进程在跑
    pe_marker_seen: bool | None = None       # WinPE 阶段标记
    apply_progress_seen: bool | None = None  # 映像展开进度标记
    specialize_marker_seen: bool | None = None
    first_logon_marker_seen: bool | None = None
    desktop_ready: bool | None = None
    setup_failed: bool | None = None         # 安装器明确报错


@dataclass(frozen=True)
class StageVerdict:
    stage: InstallStage
    reason: str
    failed: bool = False


def classify_stage(sig: StageSignals) -> StageVerdict:
    """按最靠后的明确信号判定阶段；全无信号=UNKNOWN 不猜。
    失败信号优先于一切（哪怕同时报桌面就绪也先按失败停
    原地核对，不假装成功）。"""
    if sig.setup_failed:
        return StageVerdict(InstallStage.UNKNOWN,
                            "安装器明确报错，停原地明示回退", failed=True)
    if sig.desktop_ready:
        return StageVerdict(InstallStage.DESKTOP_READY,
                            "桌面就绪信号已确认")
    if sig.first_logon_marker_seen:
        return StageVerdict(InstallStage.FIRST_LOGON, "首次登录标记已见")
    if sig.specialize_marker_seen:
        return StageVerdict(InstallStage.SPECIALIZE_OOBE,
                            "specialize/OOBE 标记已见")
    if sig.apply_progress_seen:
        return StageVerdict(InstallStage.APPLY_IMAGE, "映像展开进度已见")
    if sig.pe_marker_seen:
        return StageVerdict(InstallStage.WINDOWS_PE, "WinPE 标记已见")
    if sig.media_prepared:
        return StageVerdict(InstallStage.PREPARE,
                            "介质已备、安装环境尚未报告启动")
    return StageVerdict(
        InstallStage.UNKNOWN,
        "阶段信号未探出来，不猜进度；进程活着也不算进桌面")


# ------------------------------------------------------------ 超时判定
class TimeoutVerdict(Enum):
    OK = "ok"
    NO_PROGRESS_WARN = "no_progress_warn"  # 先提醒，不自动杀
    TIMED_OUT = "timed_out"                # 停原地明示，交恢复判定


@dataclass(frozen=True)
class TimeoutReport:
    verdict: TimeoutVerdict
    stage: InstallStage
    elapsed_seconds: float
    budget_seconds: int
    message: str
    next_step: str = ""


def check_timeout(stage: InstallStage, elapsed_seconds: float,
                  since_last_progress_seconds: float | None = None
                  ) -> TimeoutReport:
    """分阶段超时判定。完成态永不超时；负数时间抛错不猜。
    超时不自动杀进程/删盘，只给判定，恢复动作另行决定。"""
    if elapsed_seconds < 0:
        raise ValueError("elapsed_seconds 不得为负")
    if since_last_progress_seconds is not None \
            and since_last_progress_seconds < 0:
        raise ValueError("since_last_progress_seconds 不得为负")
    budget = STAGE_BUDGET_SECONDS[stage]
    if stage is InstallStage.DESKTOP_READY:
        return TimeoutReport(TimeoutVerdict.OK, stage, elapsed_seconds,
                             budget, "已进桌面，无超时判定")
    if elapsed_seconds > budget:
        return TimeoutReport(
            TimeoutVerdict.TIMED_OUT, stage, elapsed_seconds, budget,
            f"「{STAGE_LABEL[stage]}」超过预算 {budget // 60} 分钟，"
            "停原地明示，不无限等待、不假装进桌面",
            next_step="按恢复判定选择继续等待/重试/重建系统盘，"
                      "官方 ISO 保留不动")
    if since_last_progress_seconds is not None \
            and since_last_progress_seconds > NO_PROGRESS_WARN_SECONDS:
        return TimeoutReport(
            TimeoutVerdict.NO_PROGRESS_WARN, stage, elapsed_seconds,
            budget,
            f"「{STAGE_LABEL[stage]}」已 "
            f"{int(since_last_progress_seconds // 60)} 分钟无进展信号，"
            "先提醒不自动终止（TCG 慢，可能是正常展开）",
            next_step="可继续等待到阶段预算上限，或手动停止后走恢复判定")
    return TimeoutReport(TimeoutVerdict.OK, stage, elapsed_seconds,
                         budget, f"「{STAGE_LABEL[stage]}」进行中")


# ------------------------------------------------------------ 恢复判定
class RecoveryAction(Enum):
    RETRY_STAGE = "retry_stage"            # 原地重试本阶段
    RESUME_FROM_DISK = "resume_from_disk"  # 从系统盘继续首启，不重装
    REBUILD_DISK = "rebuild_disk"          # 半成品盘删除重建，ISO 保留
    RESTORE_SNAPSHOT = "restore_snapshot"  # 回滚首启快照（须确认）
    MANUAL_CHOICE = "manual_choice"        # 交用户选，不自动动盘


MAX_AUTO_RETRIES = 2   # 自动重试上限，超了交用户，不无限循环


@dataclass(frozen=True)
class RecoveryPlan:
    action: RecoveryAction
    reason: str
    keep_iso: bool = True                 # 永远保留官方 ISO
    requires_confirmation: bool = False   # 动盘动作须用户确认
    auto: bool = False                    # 是否可自动执行


def decide_recovery(stage: InstallStage, attempts: int,
                    snapshot_available: bool | None = None
                    ) -> RecoveryPlan:
    """失败/超时后的恢复判定（onboarding 回退口径）：
    PE/展开阶段失败=半成品盘，删除重建（须确认）；首启/
    首次登录中断=从系统盘继续不重装；重试超上限交用户；
    快照可用性未核实（None）不许当有快照。"""
    if attempts < 0:
        raise ValueError("attempts 不得为负")
    if stage is InstallStage.DESKTOP_READY:
        return RecoveryPlan(
            RecoveryAction.MANUAL_CHOICE,
            "已进桌面，无安装恢复动作；异常走 lifecycle 恢复卡片")
    if attempts >= MAX_AUTO_RETRIES:
        if snapshot_available:
            return RecoveryPlan(
                RecoveryAction.RESTORE_SNAPSHOT,
                f"已重试 {attempts} 次仍失败，可回滚首启快照或重装，"
                "由用户确认，不自动动盘",
                requires_confirmation=True)
        return RecoveryPlan(
            RecoveryAction.MANUAL_CHOICE,
            f"已重试 {attempts} 次仍失败，停自动重试交用户选"
            "重装/换镜像/查诊断包，不无限循环",
            requires_confirmation=True)
    if stage in (InstallStage.PREPARE, InstallStage.WINDOWS_PE,
                 InstallStage.APPLY_IMAGE):
        return RecoveryPlan(
            RecoveryAction.REBUILD_DISK,
            "映像展开未完成，系统盘为半成品：删除重建后重装，"
            "官方 ISO 保留不动",
            requires_confirmation=True)
    if stage in (InstallStage.SPECIALIZE_OOBE,
                 InstallStage.FIRST_LOGON):
        return RecoveryPlan(
            RecoveryAction.RESUME_FROM_DISK,
            "系统已展开，首启中断从系统盘继续，不重装",
            auto=True)
    return RecoveryPlan(
        RecoveryAction.RETRY_STAGE,
        "阶段未核实：先重新探测阶段信号再决定，不盲目删盘重装",
        auto=True)


# ------------------------------------------------------------ 安装会话
class SessionState(Enum):
    IDLE = "idle"
    INSTALLING = "installing"
    DESKTOP = "desktop"
    FAILED = "failed"


@dataclass
class InstallSession:
    """无人值守安装会话：阶段推进只向前（信号回退不倒退
    展示）、进桌面只认明确信号、首启快照只触发一次、
    checkpoint 落盘/恢复（被杀后按阶段走恢复判定，不猜）。"""
    state: SessionState = SessionState.IDLE
    stage: InstallStage = InstallStage.PREPARE
    attempts: int = 0
    snapshot_triggered: bool = False
    failure_reason: str = ""
    _stage_started_at: float | None = field(default=None, repr=False)
    _last_progress_at: float | None = field(default=None, repr=False)

    @property
    def done(self) -> bool:
        return self.state is SessionState.DESKTOP

    @property
    def input_button_visible(self) -> bool:
        """输入悬浮钮只进桌面后显示，安装中不显示。"""
        return self.stage.value in INPUT_BUTTON_VISIBLE_STAGES \
            and self.state is SessionState.DESKTOP

    @property
    def progress_label(self) -> str:
        """只报阶段名，不编造阶段内百分比。"""
        if self.state is SessionState.FAILED:
            return f"安装失败：{self.failure_reason}"
        return STAGE_LABEL[self.stage]

    def start(self, now: float) -> None:
        if self.state is not SessionState.IDLE:
            raise ValueError(f"会话状态 {self.state.value} 不能重复开始")
        self.state = SessionState.INSTALLING
        self.stage = InstallStage.PREPARE
        self._stage_started_at = now
        self._last_progress_at = now

    def observe(self, sig: StageSignals, now: float) -> StageVerdict:
        """喂入阶段信号。阶段只向前推进；UNKNOWN 信号不倒退
        已确认阶段；失败信号转 FAILED 停原地；桌面信号转
        DESKTOP 并标记首启快照待触发（只一次）。"""
        if self.state is not SessionState.INSTALLING:
            raise ValueError(f"会话状态 {self.state.value} 不接受阶段信号")
        verdict = classify_stage(sig)
        if verdict.failed:
            self.state = SessionState.FAILED
            self.failure_reason = verdict.reason
            return verdict
        if verdict.stage is InstallStage.UNKNOWN:
            return verdict     # 没探出来：保持已确认阶段，不猜不倒退
        cur = STAGE_ORDER.index(self.stage)
        new = STAGE_ORDER.index(verdict.stage)
        if new > cur:
            self.stage = verdict.stage
            self._stage_started_at = now
            self._last_progress_at = now
        elif new == cur:
            self._last_progress_at = now
        # new < cur：旧信号迟到，忽略不倒退
        if verdict.stage is InstallStage.DESKTOP_READY:
            self.state = SessionState.DESKTOP
        return verdict

    def check_timeout(self, now: float) -> TimeoutReport:
        if self._stage_started_at is None:
            raise ValueError("会话未开始，无超时判定")
        since_progress = None
        if self._last_progress_at is not None:
            since_progress = now - self._last_progress_at
        report = check_timeout(self.stage, now - self._stage_started_at,
                               since_progress)
        if report.verdict is TimeoutVerdict.TIMED_OUT \
                and self.state is SessionState.INSTALLING:
            self.state = SessionState.FAILED
            self.failure_reason = report.message
        return report

    def process_exited(self, exit_code: int | None) -> None:
        """进桌面前安装进程退出（哪怕退出码 0）算失败，
        不假装装完（launch 口径）。"""
        if self.state is SessionState.INSTALLING:
            self.state = SessionState.FAILED
            self.failure_reason = (
                f"进桌面前安装进程退出（退出码 {exit_code}），"
                "停原地明示回退")

    def take_snapshot_trigger(self) -> bool:
        """进桌面后首启自动快照触发器：只返回 True 一次。"""
        if self.state is SessionState.DESKTOP \
                and not self.snapshot_triggered:
            self.snapshot_triggered = True
            return True
        return False

    def recovery_plan(self, snapshot_available: bool | None = None
                      ) -> RecoveryPlan:
        return decide_recovery(self.stage, self.attempts,
                               snapshot_available)

    def to_dict(self) -> dict:
        return {"state": self.state.value, "stage": self.stage.value,
                "attempts": self.attempts,
                "snapshot_triggered": self.snapshot_triggered,
                "failure_reason": self.failure_reason}

    @classmethod
    def from_dict(cls, data: dict) -> "InstallSession":
        """冷启动恢复 checkpoint；损坏/非法值抛错，由调用方
        回退重新探测，不猜状态。恢复后阶段计时重新起算，
        阶段本身保留（首启中断从系统盘继续）。"""
        try:
            state = SessionState(data["state"])
            stage = InstallStage(data["stage"])
            attempts = int(data["attempts"])
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"安装 checkpoint 损坏：{exc}") from exc
        if attempts < 0:
            raise ValueError("安装 checkpoint 损坏：attempts 为负")
        if state is SessionState.DESKTOP \
                and stage is not InstallStage.DESKTOP_READY:
            raise ValueError("安装 checkpoint 损坏：桌面态阶段不一致")
        return cls(state=state, stage=stage, attempts=attempts,
                   snapshot_triggered=bool(data.get("snapshot_triggered")),
                   failure_reason=str(data.get("failure_reason", "")))
