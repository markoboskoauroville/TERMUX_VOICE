#!/usr/bin/env python3
"""The media pauses while the phone's voice speaks and plays again after (Marko, 25.12.2026). Reads the real phone:
dumpsys media_session (the player's state) and dumpsys audio (focus), before, during and after a reading.

  test_media_pause.py --serial emulator-5554            all cases, with the test player test.tone (tests/toneplayer)
  test_media_pause.py --serial S --package com.aspiro.tidal --live     only watches: his own player, one spoken sentence;
                                                        presses nothing, the player must already be playing (or paused)
"""
import argparse, io, json, math, re, struct, subprocess, sys, time, urllib.request, wave

a = argparse.ArgumentParser()
a.add_argument("--serial", required=True); a.add_argument("--package", default="test.tone")
a.add_argument("--live", action="store_true"); a.add_argument("--port", type=int, default=28840)
A = a.parse_args()
FAIL = []

def sh(cmd):
    return subprocess.run(["adb", "-s", A.serial, "shell", cmd], capture_output=True, text=True, timeout=20).stdout

def state():
    """PLAYING / PAUSED of the player's session"""
    for part in re.split(r"\n(?=\s+package=)", sh("dumpsys media_session")):
        if part.strip().startswith("package=" + A.package):
            m = re.search(r"state=PlaybackState \{state=(\w+)", part)
            if m:
                return m[1]
    return "NONE"

def focus():
    s = sh("dumpsys audio").split("Audio Focus stack entries", 1)[-1].split("No external focus", 1)[0]
    return re.findall(r"pack: (\S+)", s)

def call(path, data=None, headers={}):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (A.port, path), data=data, headers=headers)
    return json.loads(urllib.request.urlopen(r, timeout=8).read())

def tone(sec):
    b = io.BytesIO(); w = wave.open(b, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(b"".join(struct.pack("<h", int(500 * math.sin(i / 8))) for i in range(int(16000 * sec)))); w.close()
    return b.getvalue()

def speak(n=1, sec=3):
    if A.live:
        call("/say", json.dumps({"text": "This is a test. Your music waits while I speak, and then it plays again.", "from": "test"}).encode())
    else:
        for _ in range(n):
            call("/play", tone(sec), {"X-From": "test"})

def watch(limit=45, tail=3.0):
    """[(seconds, player state, voice sounding)], until `tail` seconds after the reading"""
    out, t0, ended, began = [], time.time(), None, False
    while time.time() - t0 < limit:
        sp, st = call("/health")["speaking"], state()
        began |= sp
        out.append((round(time.time() - t0, 2), st, sp))
        if began and not sp:
            ended = ended or time.time()
            if time.time() - ended > tail:
                break
        else:
            ended = None
    return out

def check(name, ok, detail):
    print(("PASS " if ok else "FAIL ") + name + ": " + detail)
    if not ok:
        FAIL.append(name)

def changes(w):
    c = [w[0]]
    for x in w[1:]:
        if x[1:] != c[-1][1:]:
            c.append(x)
    return " | ".join("%.1fs %s%s" % (t, s, " +voice" if v else "") for t, s, v in c)

def playing_case(name, **kw):
    if state() != "PLAYING":
        return check(name, False, "the player does not play before the test (%s)" % state())
    speak(**kw); w = watch()
    end = max([t for t, _, v in w if v], default=0)
    during, states = [s for _, s, v in w if v], [s for _, s, _ in w]
    pauses = sum(1 for x, y in zip(states, states[1:]) if x == "PLAYING" and y == "PAUSED")
    back = next((t - end for t, s, v in w if t > end and s == "PLAYING"), None)
    check(name, "PAUSED" in during and pauses == 1 and back is not None and back <= 2.0 and states[-1] == "PLAYING",
          "pauses %d, back %s after the voice [%s] focus after %s" % (pauses, "%.1fs" % back if back is not None else "NEVER", changes(w), focus()))

def paused_case(name):
    speak(); w = watch()
    check(name, all(s != "PLAYING" for _, s, _ in w), changes(w))

def start(stubborn=False):
    sh("am start -n test.tone/.Main --ez stubborn %s" % ("true" if stubborn else "false")); time.sleep(1.5)

subprocess.run(["adb", "-s", A.serial, "forward", "tcp:%d" % A.port, "tcp:8840"], capture_output=True)
print("voiced", call("/health").get("version", "without a version"), "on", A.serial)
if A.live:
    (playing_case if state() == "PLAYING" else paused_case)("live, %s was %s" % (A.package, state()))
else:
    start(); playing_case("1 playing before")
    start(); playing_case("2 three readings in a row, one pause", n=3, sec=2)
    start(stubborn=True); playing_case("3 a player that ignores focus: media key")
    start(); sh("cmd media_session dispatch pause"); time.sleep(1); paused_case("4 paused before = still paused")
    start(); speak(sec=20); time.sleep(3); mid = state()
    try:
        call("/quit", b"")
    except Exception:
        pass
    time.sleep(3)
    check("5 the voice dies in the middle", mid == "PAUSED" and state() == "PLAYING", "during %s, 3 s after its death %s" % (mid, state()))
subprocess.run(["adb", "-s", A.serial, "forward", "--remove", "tcp:%d" % A.port], capture_output=True)
sys.exit(1 if FAIL else 0)
