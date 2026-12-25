#!/bin/bash
# builds mediahold.dex on this Mac and puts it (base64) into ../voiced.py between the MEDIAHOLD marks
set -e
cd "$(dirname "$0")"
SDK=${ANDROID_HOME:-$HOME/Library/Android/sdk}; JAR=$SDK/platforms/android-35/android.jar; D8=$SDK/build-tools/35.0.0/d8
T=$(mktemp -d); trap 'rm -r "$T"' EXIT
javac -nowarn --release 11 -cp "$JAR" -d "$T" MediaHold.java
"$D8" --release --min-api 31 --lib "$JAR" --output "$T" "$T"/*.class
cp "$T/classes.dex" mediahold.dex
python3 - <<'P'
import base64, re
b = base64.b64encode(open("mediahold.dex", "rb").read()).decode()
s = open("../voiced.py").read()
new, n = re.subn(r'(MEDIAHOLD_DEX = """)[^"]*(""")', lambda m: m[1] + "\n" + "\n".join(b[i:i+120] for i in range(0, len(b), 120)) + "\n" + m[2], s)
if n: open("../voiced.py", "w").write(new)
print("dex %d bytes, voiced.py %s" % (len(b) * 3 // 4, "updated" if n else "has no mark yet"))
P
