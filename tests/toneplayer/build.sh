#!/bin/bash
# the test player, only for the emulator: ./build.sh -> $OUT/tone.apk (debug key)
set -e
cd "$(dirname "$0")"; SDK=${ANDROID_HOME:-$HOME/Library/Android/sdk}; JAR=$SDK/platforms/android-35/android.jar; BT=$SDK/build-tools/35.0.0
OUT=${OUT:-$(mktemp -d)}; mkdir -p "$OUT/c"
javac -nowarn --release 11 -cp "$JAR" -d "$OUT/c" src/test/tone/*.java
"$BT/d8" --min-api 31 --lib "$JAR" --output "$OUT" $(find "$OUT/c" -name '*.class')
"$BT/aapt2" link -I "$JAR" --manifest AndroidManifest.xml --min-sdk-version 31 --target-sdk-version 35 -o "$OUT/u.apk"
(cd "$OUT" && zip -q u.apk classes.dex)
"$BT/zipalign" -f 4 "$OUT/u.apk" "$OUT/a.apk"
"$BT/apksigner" sign --ks ~/.android/debug.keystore --ks-pass pass:android --out "$OUT/tone.apk" "$OUT/a.apk"
echo "$OUT/tone.apk"
