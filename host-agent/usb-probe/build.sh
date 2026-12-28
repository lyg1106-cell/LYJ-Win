#!/bin/bash
# 纯命令行构建（无 Gradle）：aapt2 -> javac -> d8 -> zipalign -> apksigner
# 与 ../app/build.sh 同一套工具链（tools/jdk + tools/sdk），不碰 Vectras 构建目录
set -e
cd "$(dirname "$0")"
ROOT="$PWD/.."
export JAVA_HOME="$ROOT/tools/jdk"
export PATH="$JAVA_HOME/bin:$PATH"
SDK="$ROOT/tools/sdk"
BT="$SDK/build-tools/34.0.0"
ANDROID_JAR="$SDK/platforms/android-34/android.jar"
OUT="$PWD/build"
KS="$PWD/debug.keystore"  # 固定工程根：cd 到 build/dex 后 $PWD 会变，keystore 不能落进会被 rm 的 OUT
APK="$PWD/UsbProbe.apk"
rm -rf "$OUT" && mkdir -p "$OUT/res" "$OUT/classes" "$OUT/dex"

"$BT/aapt2" compile --dir res -o "$OUT/res.zip"
"$BT/aapt2" link -o "$OUT/base.apk" -I "$ANDROID_JAR" \
  --manifest AndroidManifest.xml "$OUT/res.zip" \
  --min-sdk-version 26 --target-sdk-version 34 --version-code 2 --version-name 0.1.1

find src -name '*.java' > "$OUT/sources.txt"
"$JAVA_HOME/bin/javac" -encoding UTF-8 -source 17 -target 17 \
  -cp "$ANDROID_JAR" -d "$OUT/classes" @"$OUT/sources.txt"

"$BT/d8" --lib "$ANDROID_JAR" --min-api 26 --output "$OUT/dex" \
  $(find "$OUT/classes" -name '*.class')

cd "$OUT/dex" && zip -q ../base.apk classes.dex && cd "$PWD"
"$BT/zipalign" -f 4 "$OUT/base.apk" "$OUT/aligned.apk"

# debug 签名：本地自动生成 debug.keystore（标准 android debug 口令，
# 非发布签名、keystore 本身不入库）；正式发布换自有签名密钥离线保管。
# 工具链路径 ROOT/tools 为本地布局，克隆后按本机 JDK/SDK 位置调整。
if [ ! -f "$KS" ]; then
  "$JAVA_HOME/bin/keytool" -genkeypair -keystore "$KS" -storepass android \
    -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 \
    -validity 10000 -dname "CN=UsbProbe,O=QijingWin,C=CN" >/dev/null 2>&1
fi

"$BT/apksigner" sign --ks "$KS" --ks-pass pass:android --key-pass pass:android \
  --out "$APK" "$OUT/aligned.apk"
"$BT/apksigner" verify --print-certs "$APK"
"$BT/aapt2" dump badging "$APK" | head -5
ls -la "$APK"
sha256sum "$APK"
