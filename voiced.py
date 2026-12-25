#!/usr/bin/env python3
"""voiced: tiny voice daemon for Termux. Plays audio POSTed from the Mac. Stdlib only."""
import base64, hashlib, hmac, io, re, stat, http.server, ipaddress, json, os, queue, shutil, socket, subprocess, sys, threading, time, urllib.request, urllib.error

VERSION = 1            # whole numbers, from 25.12.2026; the daemon updates itself to a higher one
PORT = 8840
HOME = os.path.expanduser("~")
PREFIX = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
TMP = os.path.join(PREFIX, "tmp")
LOG = os.path.join(HOME, ".voiced.log")
TS = ipaddress.ip_network("100.64.0.0/10")
Q = queue.Queue()
CUR = {"p": None}
LOCK = threading.Lock()

def log(m):
    try:
        with open(LOG, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + m + "\n")
    except Exception:
        pass

def player(path):
    if shutil.which("play-audio"):
        return ["play-audio", path]
    if shutil.which("termux-media-player"):
        return ["termux-media-player", "play", path]
    if shutil.which("mpv"):
        return ["mpv", "--no-video", "--really-quiet", path]
    return None

VOICES = {"en": "en-US-AvaNeural", "hr": "hr-HR-GabrijelaNeural"}
KEYFILE = os.path.join(HOME, ".voiced", "speechify.keys")
OLDKEY = os.path.join(HOME, ".voiced", "speechify.key")
RAW = "https://raw.githubusercontent.com/markoboskoauroville/TERMUX_VOICE/main/voiced.py"
SPEECHIFY = "https://api.sws.speechify.com/v1/audio/speech"
MODEL, VOICE_ID = "simba-3.2", "beatrice_32"   # same as langsay on the Mac
DEAD = set()
BIN = os.path.join(PREFIX, "bin")
CURL = os.path.join(BIN, "curl")
STATE = {"paused": False, "last": None, "cur": None}

def device_name():
    try:
        f = os.path.join(HOME, ".voiced", "device")
        if os.path.exists(f):
            return open(f).read().strip()
        g = lambda k: subprocess.run(["getprop", k], capture_output=True, text=True, timeout=5).stdout.strip()
        man, model = g("ro.product.manufacturer"), g("ro.product.model")
        if "nothing" in man.lower():
            return "Nothing Phone"
        return model or socket.gethostname()
    except Exception:
        return socket.gethostname()

DEVICE = device_name()
START_SH = '#!/data/data/com.termux/files/usr/bin/bash\n# start voiced natively unless a native one already answers on :8840\nh=$(curl -s -m 2 http://127.0.0.1:8840/health)\nif [ -n "$h" ]; then\n  if echo "$h" | grep -q \'"proot": true\' && [ "$HOME" != /root ]; then\n    curl -s -m 2 -XPOST http://127.0.0.1:8840/quit >/dev/null; sleep 1.5   # replace a PRoot-hosted daemon\n  else exit 0; fi\nfi\n# inside PRoot ($HOME=/root) a daemon would die with the PRoot: only a native Termux shell or Termux:Boot starts it\n[ "$HOME" = /root ] && exit 0\ncommand -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock 2>/dev/null || true\nnohup /data/data/com.termux/files/usr/bin/python3 ~/.voiced/voiced.py >/dev/null 2>&1 &\n'
BOOT_SH = '#!/data/data/com.termux/files/usr/bin/bash\ntermux-wake-lock\n~/.voiced/start.sh\n'

VSAY = '#!/data/data/com.termux/files/usr/bin/python3\n# vsay: the ONLY way a session on this phone speaks. It goes into voiced\'s queue: one voice at a time.\n# usage: vsay [-l hr|en] [-f "from"] text...        (stdin if no text)\nimport json, os, subprocess, sys, urllib.request\na = sys.argv[1:]; lang = "en"; frm = None\nwhile a and a[0] in ("-l", "-f") and len(a) > 1:\n    if a[0] == "-l": lang = a[1]\n    else: frm = a[1]\n    a = a[2:]\ntext = " ".join(a) or sys.stdin.read()\nif not text.strip():\n    sys.exit("vsay: nothing to say")\nbase = "http://127.0.0.1:8840"\nif frm is None:\n    try: frm = json.load(urllib.request.urlopen(base + "/health", timeout=3))["device"] + " \\u00b7 Claude"\n    except Exception: frm = "phone \\u00b7 Claude"\nreq = urllib.request.Request(base + "/say", json.dumps({"text": text, "lang": lang, "from": frm}).encode(), {"Content-Type": "application/json"})\ntry:\n    print(urllib.request.urlopen(req, timeout=5).read().decode())\nexcept Exception as e:\n    sys.exit("vsay: voiced does not answer (%s). Start it: ~/.voiced/start.sh" % e)\n'
CLAUDE_BLOCK = '\n# >>> voiced (TERMUX_VOICE)\nSpeaking aloud on this phone: ONLY with `vsay "text"` (Croatian: `vsay -l hr "text"`). It puts the line into the voice daemon\'s queue, so there is one voice at a time and the top notification says who speaks. Never call termux-tts-speak, mpv, termux-media-player or `talk` to speak: two voices at once is exactly what Marko complained about (15.11.2026). The voice is Speechify Beatrice (English) or Edge Gabrijela (Croatian); the robotic Google phone voice is NEVER used, not even as a fallback (Marko, 24.11.2026).\n# <<< voiced\n'

def ensure_scripts():
    """start.sh and the Termux:Boot script are kept current by the daemon itself (so /update fixes them too)"""
    try:
        d = os.path.join(HOME, ".voiced")
        os.makedirs(d, exist_ok=True)
        os.makedirs(os.path.join(HOME, ".termux", "boot"), exist_ok=True)
        for path, body in ((os.path.join(d, "start.sh"), START_SH), (os.path.join(HOME, ".termux", "boot", "voiced"), BOOT_SH)):
            if not os.path.exists(path) or open(path).read() != body:
                open(path, "w").write(body)
            os.chmod(path, 0o755)
        for d2 in (BIN, os.path.join(HOME, ".local", "bin")):
            try:
                os.makedirs(d2, exist_ok=True)
                p = os.path.join(d2, "vsay")
                if not os.path.exists(p) or open(p).read() != VSAY:
                    open(p, "w").write(VSAY)
                os.chmod(p, 0o755)
            except Exception:
                pass
        cm = os.path.join(HOME, ".claude", "CLAUDE.md")
        if os.path.isdir(os.path.dirname(cm)):
            cur = open(cm).read() if os.path.exists(cm) else ""
            if "# >>> voiced (TERMUX_VOICE)" in cur:
                a, b = cur.index("# >>> voiced (TERMUX_VOICE)"), cur.index("# <<< voiced") + len("# <<< voiced\n")
                new = cur[:a].rstrip("\n") + "\n" + CLAUDE_BLOCK.lstrip("\n") + cur[b:]
            else:
                new = cur.rstrip("\n") + "\n" + CLAUDE_BLOCK
            if new != cur:
                open(cm, "w").write(new)
    except Exception as e:
        log("ensure_scripts: %s" % e)

def notify(nid, title, content, buttons=None, ongoing=True, priority="default", group=None, channel=None):
    exe = shutil.which("termux-notification")
    if not exe:
        return
    cmd = ["timeout", "-k", "3", "20", exe, "--id", nid, "--title", title, "--content", content, "--alert-once", "--priority", priority]
    if ongoing:
        cmd.append("--ongoing")
    cmd += ["--group", group or nid]
    if channel:
        cmd += ["--channel", channel]
    for i, (label, path) in enumerate((buttons or [])[:3], 1):
        cmd += ["--button%d" % i, label, "--button%d-action" % i, "%s -s -XPOST http://127.0.0.1:%d/%s" % (CURL, PORT, path)]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25)
    except Exception as e:
        log("notify failed: %s" % e)

def unnotify(nid):
    exe = shutil.which("termux-notification-remove")
    if exe:
        try:
            subprocess.run(["timeout", "-k", "3", "15", exe, nid], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        except Exception:
            pass

def load_keys():
    out = []
    for f in (KEYFILE, OLDKEY):
        try:
            for k in re.findall(r"\bsk_[A-Za-z0-9_-]{40,}", open(f).read()):
                if k not in out:
                    out.append(k)
        except OSError:
            pass
    return out

def render_speechify(text, out):
    keys = load_keys()
    for i, key in enumerate(keys):
        if key in DEAD:
            continue
        body = json.dumps({"input": text, "voice_id": VOICE_ID, "model": MODEL, "audio_format": "mp3"}).encode()
        req = urllib.request.Request(SPEECHIFY, body, {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=12) as r:
                data = json.loads(r.read())
            open(out, "wb").write(base64.b64decode(data["audio_data"]))
            log("speechify key %d of %d" % (i + 1, len(keys)))
            return True
        except urllib.error.HTTPError as e:
            if e.code in (401, 402, 403, 429):
                DEAD.add(key)
                log("speechify key %d of %d refused (%d)" % (i + 1, len(keys), e.code))
                continue
            raise
    return False

# 7.12.2026 evening (Marko: "Generating is too slow. You need to just send text and the local engine needs to play it."):
# 8 Croatian sentences took 58 s before the first sound. Causes measured: (1) a new python process per sentence (import
# edge_tts each time), (2) Edge answering "No audio was received" for about 1 request in 4 (on the Mac too, the same text;
# it is the service, worst with edge-tts 7.3.x), each failure costing 3 s before the retry, sometimes 12 s, (3) prebuffer
# "all" waiting for every sentence. Now: Edge runs inside this process on one event loop; each request has a hard limit;
# when the first request has no audio after HEDGE s a second one goes beside it and the first good answer wins (a "hedged"
# request); edge-tts is kept at 7.4.2 or newer; and "flow" plays sentence 1 as soon as it exists (see run_flow).
EDGE = {"loop": None, "ver": None, "fails": 0}
EDGE_MIN = (7, 4, 2)
HEDGE = 2.5          # s without audio before a second request goes out beside the first
EDGE_TRY = 8.0       # s a single request may take
EDGE_MAX = 4         # requests per sentence at most

def edge_loop():
    with LOCK:
        if EDGE["loop"] is None:
            import asyncio
            loop = asyncio.new_event_loop()
            threading.Thread(target=loop.run_forever, daemon=True).start()
            EDGE["loop"] = loop
    return EDGE["loop"]

def edge_once(text, lang, out):
    import asyncio, edge_tts
    async def go():
        await asyncio.wait_for(edge_tts.Communicate(text, VOICES.get(lang, VOICES["en"]), connect_timeout=4).save(out),
                               EDGE_TRY + len(text) * 0.02)
    return asyncio.run_coroutine_threadsafe(go(), edge_loop())

def render_edge(text, lang, out, deadline=15.0):
    import concurrent.futures as cf
    t0, futs, n, errs = time.time(), {}, 0, []
    def start():
        nonlocal n
        n += 1
        o = "%s.%d.mp3" % (out[:-4], n)
        futs[edge_once(text, lang, o)] = o
    start()
    try:
        while futs and time.time() - t0 < deadline:
            done, _ = cf.wait(list(futs), timeout=HEDGE + len(text) * 0.01, return_when=cf.FIRST_COMPLETED)
            for f in done:
                o = futs.pop(f)
                e = f.exception()
                if e is None and os.path.exists(o) and os.path.getsize(o) > 0:
                    os.replace(o, out)
                    if n > 1 or errs:
                        log("edge: %d requests for one sentence (%s), audio after %.1fs" % (n, ", ".join(errs) or "the first was slow", time.time() - t0))
                    return True
                errs.append(type(e).__name__ if e else "empty")
                EDGE["fails"] += 1
            if n < EDGE_MAX and len(futs) < 2:
                start()      # the one in flight is slow (hedge), or one failed (replace it)
    finally:
        for f, o in futs.items():
            f.cancel()
    raise RuntimeError("edge: no audio after %d requests in %.1fs (%s)" % (n, time.time() - t0, ", ".join(errs) or "too slow"))

def edge_wheel():
    """edge-tts is pure Python: its wheel (sha256 checked against PyPI) is unpacked over the installed package.
    Termux's pip was broken on the Nothing (7.12.2026: No module named 'pip._internal.operations.install.wheel')."""
    import hashlib, zipfile, io, site
    try:
        meta = json.load(urllib.request.urlopen("https://pypi.org/pypi/edge-tts/json", timeout=20))
        w = next(u for u in meta["urls"] if u["filename"].endswith("-py3-none-any.whl"))
        data = urllib.request.urlopen(w["url"], timeout=60).read()
        if hashlib.sha256(data).hexdigest() != w["digests"]["sha256"]:
            log("edge-tts wheel: sha256 does not match, not installed")
            return False
        try:
            import edge_tts
            dest = os.path.dirname(os.path.dirname(edge_tts.__file__))
        except Exception:
            dest = site.getsitepackages()[0]
        z = zipfile.ZipFile(io.BytesIO(data))
        names = [n for n in z.namelist() if n.startswith("edge_tts/")]
        shutil.rmtree(os.path.join(dest, "edge_tts.new"), ignore_errors=True)
        for n in names:
            t = os.path.join(dest, "edge_tts.new", n[len("edge_tts/"):])
            if n.endswith("/"):
                continue
            os.makedirs(os.path.dirname(t), exist_ok=True)
            with open(t, "wb") as f:
                f.write(z.read(n))
        old = os.path.join(dest, "edge_tts")
        if os.path.isdir(old):
            shutil.rmtree(old + ".old", ignore_errors=True)
            os.rename(old, old + ".old")
        os.rename(os.path.join(dest, "edge_tts.new"), old)
        shutil.rmtree(old + ".old", ignore_errors=True)
        log("edge-tts %s unpacked into %s" % (meta["info"]["version"], dest))
        return True
    except Exception as e:
        log("edge-tts wheel failed: %s" % e)
        return False

def ensure_edge():
    """edge-tts 7.4.2 or newer (7.3.1 failed 1 request in 4 on the same sentences that 7.4.2 made at once, 7.12.2026)"""
    try:
        import edge_tts
        v = edge_tts.__version__
    except Exception:
        v = "missing"
    EDGE["ver"] = v
    try:
        old = tuple(int(x) for x in re.findall(r"\d+", v)[:3]) < EDGE_MIN
    except Exception:
        old = True
    if not old:
        return
    log("edge-tts %s is old or missing: the newest wheel from PyPI goes in" % v)
    ok = edge_wheel()
    if not ok:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "edge-tts"], capture_output=True, text=True, timeout=600)
        log("pip install -U edge-tts rc=%s %s" % (r.returncode, (r.stderr or "").strip()[-120:]))
        ok = r.returncode == 0
    if ok:
        while STATE.get("msg") or not Q.empty():
            time.sleep(2)
        log("restarting for the new edge-tts")
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])

# 7.12.2026 (Marko: "Gabrijela should be the voice"): Croatian = Edge hr-HR-GabrijelaNeural through HER CURVE, the same as the
# Mac's Edge path (langsay eq(): the FIR built against Speechify, ffmpeg afir, 128k mp3 24 kHz mono). The curve file is sent by
# the Mac (POST /curve, trusted or signed); without it or without ffmpeg the raw Edge Gabrijela speaks and the log says so.
CURVE = os.path.join(HOME, ".voiced", "gabrijela.match.wav")

def gabrijela_curve(src, dst):
    """her curve, loudness and the level check in ONE ffmpeg run: returns (mean dB, max dB), or None when it failed"""
    ff = shutil.which("ffmpeg")
    if not (ff and os.path.exists(CURVE)):
        return None
    r = subprocess.run([ff, "-hide_banner", "-nostats", "-y", "-i", src, "-i", CURVE, "-lavfi",
                        # 7.12.2026: the curve takes about 11 dB away (mean -32 dB): loudnorm brings it back to -16 LUFS
                        "[0:a]aresample=24000,pan=mono|c0=c0[a];[a][1:a]afir=dry=1:wet=1:gtype=none,"
                        "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=24000,volumedetect",
                        "-ac", "1", "-ar", "24000", "-b:a", "128k", dst], capture_output=True, text=True, timeout=60)
    if not (r.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 0):
        return None
    try:
        g = lambda k: float(re.search(k + r": (-?[\d.]+|-inf) dB", r.stderr).group(1).replace("-inf", "-200"))
        return g("mean_volume"), g("max_volume")
    except Exception:
        return level(dst)

def level(path):
    """(mean dB, max dB) of a clip, or None without ffmpeg. 7.12.2026: a reading Marko could not hear: every clip is measured"""
    ff = shutil.which("ffmpeg")
    if not ff:
        return None
    try:
        e = subprocess.run([ff, "-hide_banner", "-nostats", "-i", path, "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=30).stderr
        mean = float(re.search(r"mean_volume: (-?[\d.]+|-inf) dB", e).group(1).replace("-inf", "-200"))
        mx = float(re.search(r"max_volume: (-?[\d.]+|-inf) dB", e).group(1).replace("-inf", "-200"))
        return mean, mx
    except Exception:
        return None

SILENT_MAX = -35.0      # a clip whose loudest moment is below this is "silent"
STATE["level"] = None

def media_volume():
    """(now, max) of the media volume, by termux-volume (Termux:API)"""
    try:
        out = subprocess.run([os.path.join(BIN, "termux-volume")], capture_output=True, text=True, timeout=8).stdout
        m = next(x for x in json.loads(out) if x.get("stream") == "music")
        return int(m["volume"]), int(m["max_volume"])
    except Exception:
        return None

def step_volume(d):
    v = media_volume()
    if not v:
        return None
    new = max(0, min(v[1], v[0] + d * 2))
    subprocess.run([os.path.join(BIN, "termux-volume"), "music", str(new)], capture_output=True, timeout=8)
    log("volume %d -> %d of %d" % (v[0], new, v[1]))
    KICK.set()
    return [new, v[1]]

def ensure_ffmpeg():
    if not shutil.which("ffmpeg"):
        log("ffmpeg missing (Gabrijela's curve): pkg install -y ffmpeg")
        r = subprocess.run(["pkg", "install", "-y", "ffmpeg"], capture_output=True, text=True)
        log("pkg install ffmpeg rc=%s, ffmpeg: %s" % (r.returncode, bool(shutil.which("ffmpeg"))))

def speak(text, lang):
    os.makedirs(TMP, exist_ok=True)
    out = os.path.join(TMP, "say_%d.mp3" % int(time.time() * 1000))
    engines = []
    if lang == "en":
        engines.append(("speechify", lambda: render_speechify(text, out)))
    engines.append(("edge-tts", lambda: render_edge(text, lang, out)))    # hedged, in this process (render_edge)
    for name, fn in engines:
        try:
            if fn() and os.path.exists(out) and os.path.getsize(out) > 0:
                lv = None
                if lang == "hr" and name == "edge-tts":
                    cur = out[:-4] + "_g.mp3"
                    lv = gabrijela_curve(out, cur)
                    if lv and lv[1] > SILENT_MAX:
                        os.replace(cur, out)
                        name = "edge-tts Gabrijela + her curve"
                    else:
                        if lv:
                            log("SILENT CLIP after Gabrijela's curve (max %.1f dB): the raw Gabrijela speaks instead" % lv[1])
                        name = "edge-tts Gabrijela WITHOUT her curve (%s)" % ("no curve file" if not os.path.exists(CURVE) else "curve failed or silent")
                        lv = None
                lv = lv or level(out)
                STATE["level"] = lv
                if lv and lv[1] <= SILENT_MAX:
                    log("SILENT CLIP from %s (max %.1f dB, mean %.1f dB), not played: %s" % (name, lv[1], lv[0], text[:60]))
                    continue
                log("rendered by %s (%d bytes, mean %s dB, max %s dB): %s" % (name, os.path.getsize(out),
                    "%.1f" % lv[0] if lv else "?", "%.1f" % lv[1] if lv else "?", text[:60]))
                return out
        except Exception as e:
            log("%s failed: %s" % (name, e))
    # NEVER the phone's Google voice (termux-tts-speak): Marko, 24.11.2026, "Never disturb Marko with the robotic voice
    # of the Google phone. Never." If Speechify and Edge both fail, stay silent and say so in the log.
    log("no neural engine could speak (silent, never the Google voice): " + text[:60])
    return None

SPEEDS = [0.75, 0.9, 1.0, 1.15, 1.3, 1.5, 1.75, 2.0]
SETTINGS = os.path.join(HOME, ".voiced", "settings.json")
SOCK = os.path.join(TMP, "voiced-mpv.sock")
STATE.update({"speed": 1.0, "action": None, "proc": None, "engine": None, "msg": None, "lastitem": None, "idle": True})
KICK = threading.Event()

# 7.12.2026: speak_channel "default" (the card is in the normal shade, on the lock screen; Android may ring once when a
# reading begins) or "quiet" (a silent channel); guard_other_apps: any other app on the microphone holds the voice too;
# subtitle: "shade" only (Marko's rule of 15.11.2026; "screen" = design option B, not built)
SET = {"speak_channel": "default", "guard_other_apps": True, "subtitle": "shade", "speak_card": "auto", "prebuffer": "flow",
       "local_fallback": False, "pause_media": True}
# pause_media: what plays on the phone (Tidal ...) is paused while the voice speaks and plays again after (25.12.2026)
# prebuffer: "flow" (default since 7.12.2026 evening) = sound as soon as sentence 1 exists, the rest made ahead and joined
# into the same mpv without a gap; "all" = everything made first (58 s of silence for 8 sentences: never again the default);
# "stream" = the oldest way, one mpv per sentence (a small gap at every sentence).
# local_fallback: a sentence no cloud voice could make is spoken by the phone's own TTS. OFF: the only engine installed is
# Google's, and Marko forbade that voice (24.11.2026); it is switched on only by his word.

def load_settings():
    try:
        j = json.load(open(SETTINGS))
        v = float(j.get("speed", 1.0))
        if 0.5 <= v <= 3.0:
            STATE["speed"] = v
        for k in SET:
            if k in j and type(j[k]) is type(SET[k]):
                SET[k] = j[k]
    except Exception:
        pass

def save_settings():
    try:
        os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
        d = dict(SET)
        d["speed"] = STATE["speed"]
        json.dump(d, open(SETTINGS, "w"))
    except Exception:
        pass

# ---- the subtitle card in TTT (7.12.2026) ----
# A Termux:API card either rings once per reading (normal channel) or sinks silent and folded to the bottom (low channel):
# Termux:API cannot make a channel with no sound. TTT (the keyboard, always on the phone) posts the card for us on its own
# silent, normal-importance channel, with the words on the lock screen. speak_card "auto" = TTT when it answers (result 1),
# else the Termux:API card; "termux" = always the Termux:API card.
TTT_RCV = "com.mantraproductions.tttlight/dev.patrickgold.florisboard.dictate.VoiceCardReceiver"
TTT_CARD = {"ok": None, "retry": 0.0, "shown": False, "sent": 0.0, "ack": 0.0, "ack_ok": False}

def ttt_card(title=None, sentence=None, state=None, paused=False, clear=False):
    """True when TTT shows (or clears) the card. Termux's `am` never waits for a broadcast result, so TTT answers with
    POST /cardack {"ok": bool}: waited for the first time (2.5 s), afterwards checked against the previous card."""
    now = time.time()
    if SET["speak_card"] != "auto" or (TTT_CARD["ok"] is False and now < TTT_CARD["retry"]):
        return False
    am = os.path.join(BIN, "am")
    if not os.path.exists(am):
        return False
    if TTT_CARD["ok"] and TTT_CARD["sent"] and TTT_CARD["ack"] < TTT_CARD["sent"] and now - TTT_CARD["sent"] > 3:
        TTT_CARD["ok"] = None                     # the last card was never answered: ask again and wait
    cmd = [am, "broadcast", "-n", TTT_RCV, "-a", "dev.ttt.voice.CLEAR" if clear else "dev.ttt.voice.CARD"]
    if not clear:
        cmd += ["--es", "t", title, "--es", "s", sentence, "--es", "st", state, "--ez", "p", "true" if paused else "false"]
    sent = time.time()
    try:
        subprocess.run(["timeout", "-k", "2", "10"] + cmd, capture_output=True, text=True, timeout=12)
    except Exception as e:
        log("am broadcast: %s" % e)
    if clear:
        return True
    TTT_CARD["sent"] = sent
    if TTT_CARD["ok"] is not True:
        while time.time() < sent + 2.5 and TTT_CARD["ack"] < sent:
            time.sleep(0.05)
        ok = TTT_CARD["ack"] >= sent and TTT_CARD["ack_ok"]
        if not ok:
            TTT_CARD.update({"ok": False, "retry": time.time() + 300})
            log("TTT card not shown (no answer, or TTT notifications off): the Termux:API card for 5 min")
            return False
        TTT_CARD["ok"] = True
        log("TTT card shown")
    return True

# ---- own notification channels (7.12.2026) ----
# Termux:API re-creates its ONE channel "termux-notification" on every post with that post's --priority, and Android lets an
# app lower, never raise, its channel: the old "--priority low" controls card had sunk the speaking card to LOW (silent,
# folded, hidden on the lock screen) on both phones. Each card now has its own channel, made once.
CHANNELS = {"speak": None, "ctl": None}

def speak_channel_id():
    return "voiced-speak" if SET["speak_channel"] == "default" else "voiced-speak-quiet"

def ensure_channels():
    exe = os.path.join(PREFIX, "libexec", "termux-api")
    if not os.path.exists(exe):
        return
    for key, cid, name, pr in (("speak", speak_channel_id(), "Voice speaking (subtitle)" if SET["speak_channel"] == "default" else "Voice speaking (subtitle, silent)",
                                "default" if SET["speak_channel"] == "default" else "low"),
                               ("ctl", "voiced-ctl", "Voice controls", "low")):
        try:
            r = subprocess.run(["timeout", "-k", "3", "20", exe, "NotificationChannel", "--es", "id", cid, "--es", "name", name,
                                "--es", "priority", pr], capture_output=True, text=True, timeout=25)
            CHANNELS[key] = cid if r.returncode == 0 else None
            log("channel %s (%s): %s" % (cid, pr, (r.stdout or r.stderr).strip()[:80]))
        except Exception as e:
            CHANNELS[key] = None
            log("channel %s failed: %s" % (cid, e))

def mpv_ipc(*cmd):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(1.0)
    try:
        s.connect(SOCK)
        s.sendall((json.dumps({"command": list(cmd)}) + "\n").encode())
        return json.loads(s.recv(4096).decode().splitlines()[0])
    finally:
        s.close()

def proc_alive():
    p = STATE["proc"]
    return p if p and p.poll() is None else None

def set_speed(v):
    v = max(0.5, min(3.0, float(v)))
    STATE["speed"] = round(v, 2)
    save_settings()
    p = proc_alive()
    if p and STATE["engine"] == "mpv":
        try:
            mpv_ipc("set_property", "speed", STATE["speed"])
        except Exception as e:
            log("mpv speed ipc failed: %s" % e)
    log("speed %.2f" % STATE["speed"])
    KICK.set()

def step_speed(direction):
    cur = STATE["speed"]
    if direction > 0:
        nxt = next((x for x in SPEEDS if x > cur + 0.001), SPEEDS[-1])
    else:
        nxt = next((x for x in reversed(SPEEDS) if x < cur - 0.001), SPEEDS[0])
    set_speed(nxt)

def eff_paused():
    """silent now: Marko paused it (the card's button), or the talk guard holds it while he dictates"""
    return STATE["paused"] or STATE["held"]

def apply_pause():
    import signal
    p = proc_alive()
    if p:
        try:
            if STATE["engine"] == "mpv":
                mpv_ipc("set_property", "pause", eff_paused())
            else:
                os.kill(p.pid, signal.SIGSTOP if eff_paused() else signal.SIGCONT)
        except Exception as e:
            log("pause failed: %s" % e)
    KICK.set()

def toggle_pause():
    if STATE["held"] and not STATE["paused"]:
        # ▶ pressed while the guard holds (Mac: "PLAY pressed by hand"): this reading plays although he is talking
        STATE["held"] = False
        GUARD["skip"] = True
        log("guard: play pressed by hand (%s), this reading plays" % guard_why())
    else:
        STATE["paused"] = not STATE["paused"]
        log("paused" if STATE["paused"] else "resumed")
        if STATE["paused"] and MEDIA.how in ("focus", "key"):
            apply_pause()
            MEDIA.end()                      # he paused the voice: his media plays meanwhile
            MEDIA.checked = False
        elif not STATE["paused"] and not MEDIA.checked and proc_alive():
            MEDIA.begin()
    apply_pause()

# ---- the talk guard (7.12.2026), the same behaviour as the Mac's MicGuard (MANTRA_VOICE voiced.py) ----
# Marko: "When I talk, the transcription is paused, what you are talking. When I stop transcription, the talking continues."
# TTT posts /guard {"on": true, "who": "TTT"} when a take starts, again every 2 s while it records, {"on": false} when it
# ends; {"who": "other"} = another app on the microphone (TTT watches it). 6 s without a beat = he is not talking (a crashed
# recorder never holds the voice). 0.8 s after he stops, the reading goes on where it waited. His own pause is never lifted.
GUARD = {"ttt": 0.0, "other": 0.0, "reader": 0.0, "remote": 0.0, "remote_from": "", "skip": False}   # reader: TTT's screen reader speaks (stage 3, one voice)
BEAT, QUIET_AFTER = 6.0, 0.8
STATE["held"] = False

def guard_talking():
    now = time.time()
    return (now - GUARD["ttt"] < BEAT or now - GUARD["reader"] < BEAT or now - GUARD["remote"] < BEAT
            or (SET["guard_other_apps"] and now - GUARD["other"] < BEAT))

# THE GUARD ACROSS DEVICES (7.12.2026, Marko dictates on the Nothing while the Mac speaks): "here" = Marko talks into THIS
# phone (a TTT take, or another app on its microphone). The Mac's voice engine asks GET /guardwait (a long poll, answered the
# moment "here" changes) and holds the Mac's voice and the other phone; the Mac posts /guard {"who": "remote", "from": "Mac"}
# while he dictates on the Mac. "remote" and "reader" never count as "here", so a hold is never sent back where it came from.
HERE = {"seq": 0, "on": False}
HERE_CV = threading.Condition()

def talking_here():
    now = time.time()
    return now - GUARD["ttt"] < BEAT or (SET["guard_other_apps"] and now - GUARD["other"] < BEAT)

def guard_why():
    now = time.time()
    if now - GUARD["ttt"] < BEAT:
        return "TTT is recording you"
    if now - GUARD["reader"] < BEAT:
        return "TTT is reading the screen aloud"
    if now - GUARD["remote"] < BEAT:
        return "Marko is dictating on the %s" % (GUARD["remote_from"] or "other device")
    if SET["guard_other_apps"] and now - GUARD["other"] < BEAT:
        return "an app is listening to you"
    return ""

def guard_loop():
    free_since = None
    while True:
        time.sleep(0.1)
        try:
            h = talking_here()
            if h != HERE["on"]:
                with HERE_CV:
                    HERE["on"] = h
                    HERE["seq"] += 1
                    HERE_CV.notify_all()
            if guard_talking():
                free_since = None
                if not STATE["held"] and not GUARD["skip"]:
                    STATE["held"] = True
                    log("guard: Marko talks (%s), the reading waits" % guard_why())
                    apply_pause()
            else:
                free_since = free_since or time.time()
                GUARD["skip"] = False
                if STATE["held"] and time.time() - free_since >= QUIET_AFTER:
                    STATE["held"] = False
                    log("guard: Marko stopped, the reading goes on")
                    if STATE["msg"] and not MEDIA.checked and proc_alive():
                        MEDIA.begin()
                    apply_pause()
        except Exception as e:
            log("guard: %s" % e)

# ---- the media pauses while the voice speaks (25.12.2026) ----
# Marko: "I am listening to Tidal and when you speak, you are together ... press pause, you talk, and then you press play."
# The same rule as the Mac (MANTRA_MANIFEST modules/voice-pauses-media.md): only what PLAYS is paused, several readings in
# a row pause once, what he paused himself is never started, calls and recordings are not touched. A small helper
# (mediahold/MediaHold.java, built by mediahold/build.sh into the text below) runs with Android's app_process inside Termux
# and holds the audio focus; a player that ignores it gets the media key. If voiced or the helper dies, the focus goes back.
MEDIAHOLD_DEX = """
ZGV4CjAzOQCBoCLhTnOPKVYjDecNDAQWG9Vi540wmU2IGQAAcAAAAHhWNBIAAAAAAAAAAMQYAACPAAAAcAAAADIAAACsAgAAKAAAAHQDAAAHAAAAVAUAAEUA
AACMBQAAAwAAALQHAAB0EQAAFAgAAFgOAABpDgAAcQ4AAHYOAACKDgAAjQ4AAJEOAACUDgAAlw4AAJsOAACfDgAApA4AAMsOAADcDgAA6Q4AABYPAAA7DwAA
Vg8AAHgPAAChDwAAwg8AAO0PAAAQEAAASRAAAGcQAACTEAAAqRAAAMUQAADaEAAA8BAAAAoRAAAuEQAAThEAAHERAACNEQAApxEAAL4RAADbEQAA8xEAAAoS
AAAcEgAALxIAAEYSAABaEgAAbxIAAIsSAACpEgAAvRIAANgSAADsEgAADRMAACkTAAA/EwAAURMAAHITAACCEwAAixMAAI4TAACSEwAAlhMAAJoTAACdEwAA
oRMAAKYTAACqEwAAvhMAANMTAADoEwAAAhQAAA8UAAATFAAALxQAADcUAAA+FAAARBQAAEsUAABXFAAAYRQAAGkUAABuFAAAdBQAAHsUAACEFAAAjRQAAK4U
AADQFAAA5xQAAP0UAAAQFQAAJBUAAC4VAAA+FQAASRUAAFQVAABdFQAAbxUAAIAVAACQFQAAohUAAKwVAAC1FQAAuRUAAMEVAADKFQAA1BUAANkVAADgFQAA
7RUAAPMVAAACFgAACRYAAA8WAAAcFgAAIhYAACgWAAAtFgAAMRYAAEUWAABKFgAAURYAAFcWAABgFgAAcxYAAHoWAACDFgAAjRYAAJQWAACZFgAArBYAAMAW
AADQFgAA7xYAAP8WAAAJFwAAFxcAAB4XAAAlFwAAMRcAADsXAABJFwAAUBcAAFkXAABiFwAABAAAAAYAAAALAAAADAAAAA0AAAAOAAAADwAAABAAAAARAAAA
EgAAABMAAAAUAAAAFQAAABYAAAAXAAAAGAAAABkAAAAaAAAAGwAAABwAAAAdAAAAHgAAAB8AAAAgAAAAIQAAACIAAAAjAAAAJAAAACUAAAAmAAAAJwAAACgA
AAApAAAAKgAAACsAAAAsAAAALQAAAC4AAAAvAAAAMAAAADEAAAAyAAAAMwAAADQAAAA1AAAAOAAAADwAAABAAAAAQQAAAEIAAAAEAAAAAAAAAAAAAAAFAAAA
AAAAAMgNAAAGAAAAAQAAAAAAAAAJAAAABQAAANANAAAHAAAABgAAAAAAAAAHAAAABwAAAAAAAAAIAAAACQAAANgNAAAHAAAACgAAAAAAAAAJAAAACwAAAOAN
AAAKAAAACwAAAOgNAAAHAAAADAAAAAAAAAAHAAAAEgAAAAAAAAAHAAAAHAAAAAAAAAAHAAAAHwAAAAAAAAAJAAAAHwAAANANAAAHAAAAIQAAAAAAAAAKAAAA
IQAAAPANAAAJAAAAIQAAAPgNAAAHAAAAIgAAAAAAAAAHAAAAJQAAAAAAAAAJAAAAJQAAAAAOAAAJAAAAJQAAAAgOAAAJAAAAJgAAANANAAAJAAAAKAAAABAO
AAAKAAAAKQAAABgOAAAHAAAAKgAAAAAAAAAHAAAAKwAAAAAAAAA4AAAALQAAAAAAAAA5AAAALQAAANgNAAA6AAAALQAAACAOAAA7AAAALQAAACgOAAA7AAAA
LQAAADAOAAA7AAAALQAAADgOAAA7AAAALQAAAEAOAAA7AAAALQAAANANAAA7AAAALQAAAEgOAAA8AAAALgAAAAAAAAA9AAAALgAAACAOAAA+AAAALgAAAFAO
AAA/AAAALgAAAAgOAAAEAA4ARQAAAAQALgBoAAAABAAMAH4AAAAnAB0ATgAAACcAGgBkAAAAJwAdAHUAAAAsACwANwAAAAIAGwABAAAAAgAcAHQAAAADAB4A
AQAAAAMABQBVAAAAAwAEAFYAAAADABMAVwAAAAMAEwBeAAAAAwATAGAAAAAEABsAAQAAAAQAHABqAAAABAAjAGsAAAAEABsAcgAAAAQAFABzAAAABAAkAHgA
AAAEACIAegAAAAQAJQCFAAAABQAcAAEAAAAFAAQASAAAAAUAAwCDAAAACAAeAAEAAAAJABsAAQAAAAkABwBIAAAACQAGAIEAAAAJAAYAhAAAAAoAAABiAAAA
CwAcAAEAAAALAAoASAAAAAsACACAAAAACwAJAIIAAAAOAAEAQwAAAA4AGgBTAAAADgAaAFQAAAAOAAAAXQAAAA4AAQB/AAAADwAHAFgAAAAQAB8AAQAAABEA
IgABAAAAEQALAFsAAAARABsAhwAAABIAGwB5AAAAEwAAAG0AAAAUAB0AhgAAABQAAgCKAAAAGQAhAAEAAAAZABMAfAAAABsAIAABAAAAHAAbAEoAAAAdACIA
ewAAAB8ADgBSAAAAHwAXAFoAAAAfABgAXAAAACEAGwABAAAAIQANAFkAAAAiAAwAXwAAACIAJgCNAAAAIwAjAAEAAAAjABIAhwAAACUAJwBNAAAAJQAVAIwA
AAAmACIAAQAAACYAFgBHAAAAJgATAIkAAAAnABwATwAAACgAEQBvAAAAKQAQAGUAAAAqACQAYwAAACoADwBwAAAAKwAkAGYAAAArABkAZwAAAAIAAAAREAAA
IQAAAMANAAADAAAAAAAAACUYAAAAAAAAAwAAAAAAAAAIAAAAAAAAADYAAACcGAAAMxgAAAAAAAAEAAAAAQAAACEAAAAAAAAANgAAAKwYAABRGAAAAAAAAAEA
AQABAAAATA0AAAQAAABwEDMAAAAOAAIAAgABAAAAUA0AAAQAAABxEAkAAQAOAAIAAQACAAAAVQ0AABQAAAAiAQUAcQAoAAAACgBwIBAAAQAaAEsAbiASAAEA
DAFuEBEAAQAMAREBAQABAAAAAAAAAAAAAQAAABEAAAABAAEAAAAAAAAAAAACAAAAEgARAAEAAQAAAAAAWQ0AAAMAAAAaAEsAEQAAAAEAAQAAAAAAXQ0AAAMA
AAAaAEsAEQAAAAIAAgACAAAAYQ0AAAQAAABwIBMAEAAOAAQAAAABAAAAZg0AACgAAABiAAAAbhAeAAAADAByEEQAAAAMAHIQQQAAAAoBOAEYAHIQQgAAAAwB
HwEPAG4QIgABAAwBbhAYAAEACgESEjIhBgATAw4AMzHn/w8CEgAPAAQAAgACAAAAbQ0AAB0AAABxACoAAAALALsgcQANAAAACgI4AhIAcQAqAAAACwIxAgIA
PQIEABICDwIWAjIAcSApADIAKOsSEg8CAAAIAAEAAwABAHUNAACeAAAAYgACABoBaAAaAlAAOQCRAGMAAQA4AAQAKQCLAGIAAABuECAAAAAKADkAgABiAAAA
bhAfAAAADAByEEMAAAAKADkAAwAocnEADQAAAAoAOQAFABoHcQARByIACwASI3AgGQAwACIDCQBwEBQAAwATBBAAbiAXAEMADAMSFG4gFgBDAAwDbhAVAAMA
DANuIBsAMAAMACIDAgBwEAAAAwBuMBwAMAcMB24QGgAHAAwHYgAAAG4gIQBwAAoAKBoNAGIDAwBxEDoAAAAMACIFJgAaBlEAcCA7AGUAbiA8AAUAbhA9AAUA
DABuIC8AAwASABYF6AMzQBAAcSAPAGUACgA4AAUAaQcCABECYgAAAG4gHQBwABoHdgBxEA4ABwBqBAEAcSAPAGUAEQEaB0kAEQdjBwEAOAcDACgCByERAVcA
AAAGAAEAAQEkXgEAAQABAAAAjw0AAAQAAABwEDMAAAAOAAEAAQAAAAAAAAAAAAEAAAAOAAAABQABAAMAAQCTDQAAnQAAABoEcgBxACcAAAAaAEYAcRAwAAAA
DAAaAYgAEgJuMDIAEAIMAG4wQAAgAgwAbhA0AAAADAEaA2EAbjAyADECDAFuMEAAAQIMAB8ABwAcAQ4AHAIHACQQLwACAAwCbiAxACEADAEiAgMAcCACAAIA
JBAwAAIADABuID8AAQAMAB8ADgBpAAAAIgARABoBUABwICQAEABuECYAAAAiARAAbhAlAAAADABwICMAAQAiABkAIgIbAGIDBABwIC0AMgBwICsAIABiAgUA
GgN9AG4gLwAyAG4QLAAAAAwCOAIjABoDcwBuIDkAMgAKAzgDDABiAgUAcRAMAAEADANuIC8AMgAo6W4gOQBCAAoCOALk/3EACwAAAGICBQBuIC8AQgAo2nEA
CwAAABIEcRA+AAQADgANBHEACwAAACcEAABpAAAAJgABAAEAmAECAAAAAgAAAK0NAAAZAAAAYgACADgABwBiAQAAbiAdAAEAYwABADgABwAaAHcAcRAOAAAA
EgBpAAIAEgBqAAEADgAAAAUAAQAEAAEAtA0AADsAAAAiACMAGgEAABoCbAAaA0wAJEAxACFDDARwIDcAQABuEDgAAAAMBG4QNQAEAAwAbhAuAAAAYgAGABYB
AgBuQDYAFAIoGQ0EYgADAHEQOgAEAAwEIgEmABoCaQBwIDsAIQBuIDwAQQBuED0AAQAMBG4gLwBAAA4AAAAAAAAAIQABAAEBICIAAA4AAAEADgAfAA4AGwAO
ABoADgAZAQAOACgADgEWDwAwAQAOWmnDAEIBAA7hARUPltJahZeIASQQlltaLQJySjoAFwAOAF0BAA5aAREP/wEdD3g8lsN5aQESD/JMVzwAVgAOlqU8ADsB
AA4BEw94lgAAAAEAAAANAAAAAQAAAAwAAAABAAAAJQAAAAEAAAAAAAAAAQAAAAoAAAACAAAADQAQAAIAAAAhADAAAQAAADAAAAABAAAAEAAAAAEAAAAhAAAA
AQAAAC8AAAACAAAAJQAvAAEAAAABAAAAAQAAAAcAAAABAAAAEgAAAAEAAAAaAAAAAQAAAB4AAAABAAAAMQAAAAIAAAABACwADy9zeXN0ZW0vYmluL2NtZAAG
PGluaXQ+AANDdHgAEkQ4JCRTeW50aGV0aWNDbGFzcwABSQACSUwAAUoAAUwAAkxJAAJMTAADTExMACVMTWVkaWFIb2xkJCRFeHRlcm5hbFN5bnRoZXRpY0xh
bWJkYTA7AA9MTWVkaWFIb2xkJEN0eDsAC0xNZWRpYUhvbGQ7ACtMYW5kcm9pZC9jb250ZW50L0F0dHJpYnV0aW9uU291cmNlJEJ1aWxkZXI7ACNMYW5kcm9p
ZC9jb250ZW50L0F0dHJpYnV0aW9uU291cmNlOwAZTGFuZHJvaWQvY29udGVudC9Db250ZXh0OwAgTGFuZHJvaWQvY29udGVudC9Db250ZXh0V3JhcHBlcjsA
J0xhbmRyb2lkL21lZGlhL0F1ZGlvQXR0cmlidXRlcyRCdWlsZGVyOwAfTGFuZHJvaWQvbWVkaWEvQXVkaW9BdHRyaWJ1dGVzOwApTGFuZHJvaWQvbWVkaWEv
QXVkaW9Gb2N1c1JlcXVlc3QkQnVpbGRlcjsAIUxhbmRyb2lkL21lZGlhL0F1ZGlvRm9jdXNSZXF1ZXN0OwA3TGFuZHJvaWQvbWVkaWEvQXVkaW9NYW5hZ2Vy
JE9uQXVkaW9Gb2N1c0NoYW5nZUxpc3RlbmVyOwAcTGFuZHJvaWQvbWVkaWEvQXVkaW9NYW5hZ2VyOwAqTGFuZHJvaWQvbWVkaWEvQXVkaW9QbGF5YmFja0Nv
bmZpZ3VyYXRpb247ABRMYW5kcm9pZC9vcy9IYW5kbGVyOwAaTGFuZHJvaWQvb3MvSGFuZGxlclRocmVhZDsAE0xhbmRyb2lkL29zL0xvb3BlcjsAFExhbmRy
b2lkL29zL1Byb2Nlc3M7ABhMYW5kcm9pZC9vcy9TeXN0ZW1DbG9jazsAIkxkYWx2aWsvYW5ub3RhdGlvbi9FbmNsb3NpbmdDbGFzczsAHkxkYWx2aWsvYW5u
b3RhdGlvbi9Jbm5lckNsYXNzOwAhTGRhbHZpay9hbm5vdGF0aW9uL01lbWJlckNsYXNzZXM7ABpMZGFsdmlrL2Fubm90YXRpb24vVGhyb3dzOwAYTGphdmEv
aW8vQnVmZmVyZWRSZWFkZXI7ABVMamF2YS9pby9JbnB1dFN0cmVhbTsAG0xqYXZhL2lvL0lucHV0U3RyZWFtUmVhZGVyOwAWTGphdmEvaW8vT3V0cHV0U3Ry
ZWFtOwAVTGphdmEvaW8vUHJpbnRTdHJlYW07ABBMamF2YS9pby9SZWFkZXI7ABFMamF2YS9sYW5nL0NsYXNzOwAVTGphdmEvbGFuZy9FeGNlcHRpb247ABJM
amF2YS9sYW5nL09iamVjdDsAE0xqYXZhL2xhbmcvUHJvY2VzczsAGkxqYXZhL2xhbmcvUHJvY2Vzc0J1aWxkZXI7ABxMamF2YS9sYW5nL1J1bnRpbWVFeGNl
cHRpb247ABJMamF2YS9sYW5nL1N0cmluZzsAGUxqYXZhL2xhbmcvU3RyaW5nQnVpbGRlcjsAEkxqYXZhL2xhbmcvU3lzdGVtOwAfTGphdmEvbGFuZy9yZWZs
ZWN0L0NvbnN0cnVjdG9yOwAaTGphdmEvbGFuZy9yZWZsZWN0L01ldGhvZDsAFExqYXZhL3V0aWwvSXRlcmF0b3I7ABBMamF2YS91dGlsL0xpc3Q7AB9MamF2
YS91dGlsL2NvbmN1cnJlbnQvVGltZVVuaXQ7AA5NZWRpYUhvbGQuamF2YQAHU0VDT05EUwABVgACVkkAAlZKAAJWTAABWgACWkoAA1pKTAACWkwAEltMamF2
YS9sYW5nL0NsYXNzOwATW0xqYXZhL2xhbmcvT2JqZWN0OwATW0xqYXZhL2xhbmcvU3RyaW5nOwAYYWJhbmRvbkF1ZGlvRm9jdXNSZXF1ZXN0AAthY2Nlc3NG
bGFncwACYW0AGmFuZHJvaWQuYXBwLkFjdGl2aXR5VGhyZWFkAAZhcHBlbmQABWJ1aWxkAARidXN5AAVjbG9zZQAKY29tLnRlcm11eAAIZGlzcGF0Y2gABmVx
dWFscwADZXJyAARleGl0AAVmb2N1cwAHZm9jdXM6IAAHZm9yTmFtZQAfZ2V0QWN0aXZlUGxheWJhY2tDb25maWd1cmF0aW9ucwAgZ2V0QWN0aXZlUmVjb3Jk
aW5nQ29uZmlndXJhdGlvbnMAFWdldEFwcGxpY2F0aW9uQ29udGV4dAAUZ2V0QXR0cmlidXRpb25Tb3VyY2UAEWdldEF0dHJpYnV0aW9uVGFnABJnZXRBdWRp
b0F0dHJpYnV0ZXMACGdldENsYXNzAA5nZXRDb25zdHJ1Y3RvcgAJZ2V0TG9vcGVyAAlnZXRNZXRob2QAB2dldE1vZGUAEGdldE9wUGFja2FnZU5hbWUAD2dl
dE91dHB1dFN0cmVhbQAOZ2V0UGFja2FnZU5hbWUAEGdldFN5c3RlbUNvbnRleHQACGdldFVzYWdlAAdoYXNOZXh0AAJpbgAGaW52b2tlAAdpc0VtcHR5AAhp
dGVyYXRvcgADa2V5AAVrZXk6IAALbGFtYmRhJG9uJDAABG1haW4ADW1lZGlhX3Nlc3Npb24ABW15VWlkAARuYW1lAAtuZXdJbnN0YW5jZQAEbmV4dAAEbm9u
ZQADb2ZmAAJvbgASb25BdWRpb0ZvY3VzQ2hhbmdlAANvdXQABXBhdXNlAARwbGF5AAdwbGF5aW5nABFwcmVwYXJlTWFpbkxvb3BlcgAFcHJlc3MAB3ByaW50
bG4ACHJlYWRMaW5lAAVyZWFkeQADcmVxABFyZXF1ZXN0QXVkaW9Gb2N1cwASc2V0QXVkaW9BdHRyaWJ1dGVzAA5zZXRDb250ZW50VHlwZQAdc2V0T25BdWRp
b0ZvY3VzQ2hhbmdlTGlzdGVuZXIADnNldFBhY2thZ2VOYW1lAAhzZXRVc2FnZQAMc2lsZW50V2l0aGluAAVzbGVlcAAFc3RhcnQACnN5c3RlbU1haW4ACHRv
U3RyaW5nAAx1cHRpbWVNaWxsaXMABXZhbHVlAAd2YWx1ZU9mAAd3YWl0Rm9yAJ4Bfn5EOHsiYmFja2VuZCI6ImRleCIsImNvbXBpbGF0aW9uLW1vZGUiOiJy
ZWxlYXNlIiwiaGFzLWNoZWNrc3VtcyI6ZmFsc2UsIm1pbi1hcGkiOjMxLCJzaGEtMSI6ImFiYWFiNDY5YjVlYmQ0ZGQyYmI5MWJhMGVkNmY0NTI3N2ZhYWU0
Y2EiLCJ2ZXJzaW9uIjoiOC42LjItZGV2In0AAhUBiwEYBAIWAkQECG4XAgIYAYsBHAEYIAIXAYsBHAEYAwAAAQEAgaAElBABEawQAAABBQKAgATUEQMB/BAB
AcQQAQGQEQEBpBEBAbwRAwAIAAAIAQgBCAiBgATwFQGIIIgWAQmcFgEI9BgBCJgTAQjsEQEIuBkBCMwSAAACAAAAAxgAAAoYAAABAAAAExgAAAEAAAAcGAAA
gBgAAAAAAAAAAAAAAAAAAJQYAAAAAAAAAQAAAAAAAAAKAAAAjBgAABAAAAAAAAAAAQAAAAAAAAABAAAAjwAAAHAAAAACAAAAMgAAAKwCAAADAAAAKAAAAHQD
AAAEAAAABwAAAFQFAAAFAAAARQAAAIwFAAAGAAAAAwAAALQHAAABIAAAEAAAABQIAAADIAAADQAAAEwNAAABEAAAEwAAAMANAAACIAAAjwAAAFgOAAAEIAAA
BAAAAAMYAAAAIAAAAwAAACUYAAADEAAAAwAAAIAYAAAGIAAAAgAAAJwYAAAAEAAAAQAAAMQYAAA=
"""
RELEASE_AFTER, NO_SOUND_MAX = 0.7, 90.0

class Media:
    def __init__(self):
        self.p, self.how, self.lock, self.checked = None, "", threading.RLock(), False
        self.lines = queue.Queue()
    def start(self):
        """the helper, started while the sentence is being made, so it is ready before the first sound"""
        with self.lock:
            if not SET["pause_media"] or HOME == "/root" or (self.p and self.p.poll() is None):
                return
            try:
                raw = base64.b64decode(MEDIAHOLD_DEX)
                dex = os.path.join(HOME, ".voiced", "mediahold-%s.dex" % hashlib.sha256(raw).hexdigest()[:12])
                if not os.path.exists(dex):
                    with open(dex + ".new", "wb") as f:
                        f.write(raw)
                    os.chmod(dex + ".new", stat.S_IRUSR)      # Android 14 refuses a dex file that can be written
                    os.replace(dex + ".new", dex)
                env = {k: v for k, v in os.environ.items() if k not in ("LD_PRELOAD", "LD_LIBRARY_PATH")}
                env["CLASSPATH"] = dex
                self.how, self.lines = "", queue.Queue()
                self.p = subprocess.Popen(["/system/bin/app_process", "/system/bin", "MediaHold"], env=env, text=True, bufsize=1,
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                threading.Thread(target=self.read, args=(self.p, self.lines), daemon=True).start()
            except Exception as e:
                self.p = None
                log("media helper does not start: %s" % e)
    @staticmethod
    def read(p, lines):
        for x in p.stdout:
            lines.put(x.strip())
        lines.put("")
    def ask(self, word, answers, limit):
        try:
            self.p.stdin.write(word + "\n")
            end = time.time() + limit
            while time.time() < end:
                x = self.lines.get(timeout=max(0.01, end - time.time()))
                if x in answers:
                    return x
                if not x:
                    break
        except Exception:
            pass
        return ""
    def begin(self):
        """just before a sound: pause what plays; returns when it is quiet (at most 4 s, a reading never waits longer)"""
        if not SET["pause_media"] or eff_paused():
            return
        with self.lock:
            self.checked = True
            if self.how in ("focus", "key") and self.p and self.p.poll() is None:
                return
            self.start()
            if self.p:
                self.how = self.ask("on", ("focus", "key", "none", "busy"), 4.0)
                log("media: %s" % (self.how or "the helper did not answer"))
                if not self.how:
                    self.end()
    def end(self):
        """the media plays again; the helper ends"""
        with self.lock:
            p, how, self.p, self.how = self.p, self.how, None, ""
            if not p:
                return
            try:
                p.stdin.close()              # the helper gives everything back and ends by itself
                p.wait(3)
            except Exception:
                p.kill()
            if how in ("focus", "key"):
                log("media: plays again (%s)" % how)
    def loop(self):
        free = mute = None
        while True:
            time.sleep(0.1)
            now = time.time()
            if not self.p:
                free = mute = None
                continue
            free = (free or now) if STATE["idle"] and Q.empty() else None
            mute = None if proc_alive() else (mute or now)
            if (free and now - free >= RELEASE_AFTER) or (mute and now - mute > NO_SOUND_MAX):
                self.end()

MEDIA = Media()

def split_sentences(text):
    return [x for x in re.split(r"(?<=[.!?])\s+", text.strip()) if x] or [text]

def play_sentence(path):
    """play one clip; returns None when finished, or the action that cut it short"""
    import signal
    mpv = shutil.which("mpv") if not STATE.get("mpv_bad") else None
    if mpv:
        try:
            os.remove(SOCK)
        except OSError:
            pass
        cmd = [mpv, "--no-video", "--really-quiet", "--no-terminal", "--speed=%s" % STATE["speed"],
               "--input-ipc-server=" + SOCK] + (["--pause"] if eff_paused() else []) + [path]
        STATE["engine"] = "mpv"
    else:
        cmd = player(path)
        STATE["engine"] = "play-audio"
        if not cmd:
            log("no player found")
            return None
    MEDIA.begin()
    t0 = time.time()
    errf = os.path.join(TMP, "voiced-player.err")
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=open(errf, "w"))
    STATE["proc"] = p
    if eff_paused() and STATE["engine"] != "mpv":
        os.kill(p.pid, signal.SIGSTOP)
    elif STATE["engine"] == "mpv" and eff_paused() != bool("--pause" in cmd):
        threading.Timer(0.3, apply_pause).start()     # the guard changed while mpv was starting
    while p.poll() is None:
        act = STATE["action"]
        if act:
            try:
                os.kill(p.pid, signal.SIGCONT)
            except Exception:
                pass
            p.terminate()
            p.wait()
            return act
        time.sleep(0.05)
    try:
        err = open(errf).read().strip()[-200:]
    except Exception:
        err = ""
    log("played %s rc=%s %.1fs %s" % (STATE["engine"], p.returncode, time.time() - t0, err))
    if STATE["engine"] == "mpv" and p.returncode not in (0, 4) and time.time() - t0 < 1.5:
        STATE["mpv_bad"] = True
        log("mpv is broken, using play-audio (speed from the next render is not applied)")
        return play_sentence(path)
    return None

# 7.12.2026 (Marko: "please generate the whole audio and then play it, not piece by piece"): prebuffer "all" (default) makes
# EVERY sentence first (2 at a time; the card says "preparing i of n"), then ONE mpv plays them as a gapless playlist, so the
# reading is one unbroken voice. The card still follows the sentence (mpv playlist-pos), pause/guard pause the one process at
# the exact place, speed is live. "stream" = the old way (each sentence made while the one before plays).
def play_all(files, on_index):
    """one mpv, every file in order, gapless; returns None when finished, or the action that cut it short"""
    import signal
    mpv = shutil.which("mpv")
    try:
        os.remove(SOCK)
    except OSError:
        pass
    cmd = [mpv, "--no-video", "--really-quiet", "--no-terminal", "--gapless-audio=yes", "--prefetch-playlist=yes",
           "--speed=%s" % STATE["speed"], "--input-ipc-server=" + SOCK] + (["--pause"] if eff_paused() else []) + files
    STATE["engine"] = "mpv"
    MEDIA.begin()
    t0 = time.time()
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    STATE["proc"] = p
    if eff_paused() != ("--pause" in cmd):
        threading.Timer(0.3, apply_pause).start()
    last = -1
    while p.poll() is None:
        act = STATE["action"]
        if act:
            try:
                os.kill(p.pid, signal.SIGCONT)
            except Exception:
                pass
            p.terminate()
            p.wait()
            return act
        try:
            pos = mpv_ipc("get_property", "playlist-pos").get("data")
            if isinstance(pos, int) and pos >= 0 and pos != last:
                last = pos
                on_index(pos)
        except Exception:
            pass
        time.sleep(0.1)
    wall = time.time() - t0
    extra = ""
    fp = shutil.which("ffprobe")
    if fp and not STATE["paused"] and not STATE["held"]:
        try:
            dur = sum(float(subprocess.run([fp, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f],
                                           capture_output=True, text=True, timeout=10).stdout.strip() or 0) for f in files)
            dur /= STATE["speed"] or 1.0
            extra = ", audio %.2fs, overhead %.0f ms in all (%.0f ms per sentence change)" % (
                dur, (wall - dur) * 1000, (wall - dur) * 1000 / max(1, len(files) - 1))
        except Exception:
            pass
    log("played %d sentences in one mpv (gapless) rc=%s %.2fs%s" % (len(files), p.returncode, wall, extra))
    return None

def run_all(item, frm):
    import concurrent.futures as cf
    sents = split_sentences(item["text"])
    files = [None] * len(sents)
    STATE["msg"] = {"from": frm, "sents": sents, "idx": 0, "preparing": 0}
    STATE["lastitem"] = item
    KICK.set()
    done = [0]
    t0 = time.time()
    def one(i):
        if STATE["action"] in ("stop", "skip"):
            return
        try:
            files[i] = speak(sents[i], item["lang"])
        except Exception as e:
            log("render error %s" % e)
        done[0] += 1
        STATE["msg"]["preparing"] = done[0]
        KICK.set()
    with cf.ThreadPoolExecutor(2) as ex:
        list(ex.map(one, range(len(sents))))
    STATE["msg"]["preparing"] = None
    keep = [(t, f) for t, f in zip(sents, files) if f]
    log("prepared %d of %d sentences in %.1fs, playing them as one" % (len(keep), len(sents), time.time() - t0))
    act = STATE["action"] if STATE["action"] in ("stop", "skip") else None
    while keep and not act:
        STATE["msg"]["sents"] = [t for t, _ in keep]
        def at(i):
            STATE["msg"]["idx"] = i
            KICK.set()
        at(0)
        act = play_all([f for _, f in keep], at)
        if act:
            STATE["action"] = None
        if act == "restart":
            act = None
            continue
        break
    STATE["action"] = None if act else STATE["action"]
    for f in files:
        if f:
            try:
                os.remove(f)
            except Exception:
                pass
    STATE["msg"] = None
    KICK.set()

def flow_play(sents, files, evs, t_in, counts):
    """one mpv in idle mode: each sentence is appended the moment it exists (loadfile append-play), so playback starts
    with sentence 1 and the joins are gapless; a wait for a sentence not made yet is measured and logged as a gap.
    Returns None when finished, or the action that cut it short."""
    import signal
    mpv = shutil.which("mpv")
    try:
        os.remove(SOCK)
    except OSError:
        pass
    p, order, i, last, gap0 = None, [], 0, -2, None
    n = len(sents)
    while True:
        act = STATE["action"]
        if act:
            if p and p.poll() is None:
                try:
                    os.kill(p.pid, signal.SIGCONT)
                except Exception:
                    pass
                p.terminate()
                p.wait()
            return act
        while i < n and evs[i].is_set():
            f = files[i]
            if f and p is None:
                MEDIA.begin()
                p = subprocess.Popen([mpv, "--no-video", "--really-quiet", "--no-terminal", "--idle=yes", "--gapless-audio=yes",
                                      "--prefetch-playlist=yes", "--speed=%s" % STATE["speed"], "--input-ipc-server=" + SOCK]
                                     + (["--pause"] if eff_paused() else []) + [f], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                STATE["proc"], STATE["engine"], counts["started"] = p, "mpv", time.time()
                threading.Timer(0.3, apply_pause).start()
            elif f:
                try:
                    mpv_ipc("loadfile", f, "append-play")
                except Exception:
                    break               # mpv's socket is not up yet: next tick
            elif SET.get("local_fallback") and shutil.which("termux-tts-speak"):
                while p and p.poll() is None and not mpv_idle():
                    time.sleep(0.05)
                log("local voice (phone TTS) for sentence %d: %s" % (i + 1, sents[i][:60]))
                subprocess.run(["termux-tts-speak", "-l", "hr" if counts["lang"] == "hr" else "en", sents[i]], timeout=60)
            else:
                log("sentence %d of %d could not be made, left out (no voice made it in time): %s" % (i + 1, n, sents[i][:60]))
                counts["lost"] += 1
            if f:
                order.append(i)
            i += 1
        if p is None:
            if i >= n:
                return None
            time.sleep(0.05)
            continue
        if p.poll() is not None:
            log("mpv ended by itself rc=%s" % p.returncode)
            if p.returncode not in (0, 4) and time.time() - counts["started"] < 1.5:
                STATE["mpv_bad"] = True
            return None
        try:
            idle = mpv_idle()
            pos = mpv_ipc("get_property", "playlist-pos").get("data")
            if isinstance(pos, int) and 0 <= pos < len(order) and pos != last:
                last = pos
                STATE["msg"]["idx"] = order[pos]
                KICK.set()
            if counts["first"] is None and not eff_paused():
                tp = mpv_ipc("get_property", "time-pos").get("data")
                if isinstance(tp, (int, float)) and tp > 0:
                    counts["first"] = time.time()
                    STATE["sounding"] = counts["id"]
                    STATE["msg"]["preparing"] = None
                    log("first sound %.1fs after the text arrived" % (counts["first"] - t_in))
                    KICK.set()
            if idle:
                if i >= n:
                    try:
                        mpv_ipc("quit")
                    except Exception:
                        pass
                    try:
                        p.wait(3)
                    except Exception:
                        p.terminate()
                    return None
                if gap0 is None and not eff_paused():
                    gap0 = time.time()
            elif gap0 is not None:
                counts["gaps"].append(time.time() - gap0)
                gap0 = None
        except Exception:
            pass
        time.sleep(0.05)

def mpv_idle():
    try:
        return bool(mpv_ipc("get_property", "idle-active").get("data"))
    except Exception:
        return False

def flow_pieces(text):
    """sentence 1 alone (the first sound comes fast), then pieces of 2, 3, 4 sentences (at most about 350 characters):
    fewer Edge requests for a long text (each request is a new connection Edge may answer slowly), and each piece is
    made while the one before plays, so the making keeps ahead of the voice (18 sentences, 7.12.2026: one request per
    sentence fell behind by 28 s in all when Edge was slow)"""
    ss, out, i, size = split_sentences(text), [], 0, 1
    while i < len(ss):
        part = [ss[i]]
        i += 1
        while i < len(ss) and len(part) < size and len(" ".join(part)) + len(ss[i]) < 350:
            part.append(ss[i])
            i += 1
        out.append(" ".join(part))
        size = min(4, size + 1)
    return out

def run_flow(item, frm):
    import concurrent.futures as cf
    sents = flow_pieces(item["text"])
    files = [None] * len(sents)
    evs = [threading.Event() for _ in sents]
    t_in = item.get("t") or time.time()
    counts = {"first": None, "gaps": [], "lost": 0, "started": 0.0, "lang": item["lang"], "id": item.get("id")}
    STATE["msg"] = {"from": frm, "sents": sents, "idx": 0, "preparing": 0, "id": item.get("id")}   # "⏳ preparing" until the first sound
    STATE["lastitem"] = item
    KICK.set()
    fails0 = EDGE["fails"]
    cancel = threading.Event()
    def one(i):
        if not cancel.is_set():
            try:
                files[i] = speak(sents[i], item["lang"])
            except Exception as e:
                log("render error %s" % e)
        evs[i].set()
        m = STATE.get("msg")
        if m is not None and counts["first"] is None and m.get("preparing") is not None:
            m["preparing"] = sum(e.is_set() for e in evs)
            KICK.set()
    ex = cf.ThreadPoolExecutor(2)          # sentence 1 first; two in flight at most (Edge refuses more at once)
    for i in range(len(sents)):
        ex.submit(one, i)
    ex.shutdown(wait=False)
    act = None
    while True:
        act = flow_play(sents, files, evs, t_in, counts)
        if act:
            STATE["action"] = None
        if act == "restart":
            counts["gaps"] = []
            continue
        break
    cancel.set()
    g = counts["gaps"]
    log("flow: %d sentences, first sound %s, Edge failures %d, %d waits for a sentence not made yet (%.1fs in all), %d left out%s" % (
        len(sents), ("%.1fs after arrival" % (counts["first"] - t_in)) if counts["first"] else "never",
        EDGE["fails"] - fails0, len(g), sum(g), counts["lost"], (", " + act) if act else ""))
    def clean():
        ex.shutdown(wait=True)
        for f in files:
            if f:
                try:
                    os.remove(f)
                except Exception:
                    pass
    threading.Thread(target=clean, daemon=True).start()
    STATE["msg"] = None
    STATE["sounding"] = None
    KICK.set()

def run_message(item):
    ok_mpv = shutil.which("mpv") and not STATE.get("mpv_bad")
    if item["kind"] == "say" and SET.get("prebuffer", "flow") == "flow" and ok_mpv:
        return run_flow(item, item.get("from", "unknown"))
    if item["kind"] == "say" and SET.get("prebuffer") == "all" and ok_mpv:
        return run_all(item, item.get("from", "unknown"))
    frm = item.get("from", "unknown")
    if item["kind"] == "play":
        sents, files = ["(audio)"], [item["path"]]
        evs = [threading.Event()]
        evs[0].set()
        cancel = threading.Event()
    else:
        sents = split_sentences(item["text"])
        files = [None] * len(sents)
        evs = [threading.Event() for _ in sents]
        cancel = threading.Event()
        def render():
            for i, t in enumerate(sents):
                if cancel.is_set():
                    break
                try:
                    files[i] = speak(t, item["lang"])
                except Exception as e:
                    log("render error %s" % e)
                evs[i].set()
        threading.Thread(target=render, daemon=True).start()
        STATE["lastitem"] = item
    STATE["msg"] = {"from": frm, "sents": sents, "idx": 0}
    idx = 0
    while idx < len(sents):
        evs[idx].wait()
        STATE["msg"]["idx"] = idx
        KICK.set()
        act = play_sentence(files[idx]) if files[idx] else None
        if act:
            STATE["action"] = None
        if act == "restart":
            idx = 0
            continue
        if act in ("skip", "stop"):
            break
        idx += 1
    cancel.set()
    for f in files:
        if f and item["kind"] != "repeat":
            try:
                os.remove(f)
            except Exception:
                pass
    STATE["msg"] = None
    KICK.set()

def worker():
    while True:
        item = Q.get()
        STATE["cur_item"] = item
        STATE["idle"] = False
        MEDIA.checked = False
        threading.Thread(target=MEDIA.start, daemon=True).start()
        try:
            run_message(item)
        except Exception as e:
            log("worker error %s" % e)
            STATE["msg"] = None
        STATE["idle"] = Q.empty()
        KICK.set()

def notifier():
    """one thread posts the NEWEST state only (no older sentence landing after a newer one); the speaking card carries the
    current sentence alone, in big text (a newline makes Termux:API use BigTextStyle), so it reads whole in the shade"""
    last_a = last_b = None
    shown = False
    while True:
        KICK.wait()
        KICK.clear()
        time.sleep(0.15)
        KICK.clear()
        m = STATE["msg"]
        if m:
            sents, i = m["sents"], m["idx"]
            if m.get("preparing") is not None:
                state = "\u23f3 preparing %d of %d" % (m["preparing"], len(sents))
            elif STATE["held"]:
                state = "\u23f8 waiting: %s" % guard_why()
            elif STATE["paused"]:
                state = "\u23f8 paused"
            else:
                state = "sentence %d of %d" % (i + 1, len(sents))
            a = ("\U0001f50a %s \u00b7 from %s" % (DEVICE, m["from"]), sents[i][:600] + "\n" + state, eff_paused())
            if a != last_a:
                last_a = a
                if ttt_card(a[0], sents[i][:600], state, eff_paused()):
                    TTT_CARD["shown"] = True
                else:
                    notify("voiced", a[0], a[1], [("\u25b6 play" if eff_paused() else "\u23f8 pause", "pause"), ("\u23f9 stop", "stop"),
                       ("\u21bb restart", "restart")], True, "default", None, CHANNELS["speak"])
            b = "Speed %.2f\u00d7 \u00b7 queue %d \u00b7 sentence %d of %d" % (STATE["speed"], Q.qsize(), i + 1, len(sents))
            if b != last_b:
                last_b = b
                notify("voiced-ctl", "Voice controls \u00b7 v%d" % VERSION, b, [("\u23f9 stop", "stop"), ("\u21bb restart", "restart"), ("\u23ed next", "next")],
                       True, "default", None, CHANNELS["ctl"])
            shown = True
        elif shown and Q.empty():
            shown = False
            last_a = last_b = None
            if TTT_CARD["shown"]:
                ttt_card(clear=True)
                TTT_CARD["shown"] = False
            unnotify("voiced")
            unnotify("voiced-ctl")

def mpv_works():
    exe = shutil.which("mpv")
    if not exe:
        return False
    r = subprocess.run([exe, "--version"], capture_output=True, text=True)
    return r.returncode == 0

def ensure_mpv():
    if HOME == "/root" or not shutil.which("pkg"):
        return
    if not shutil.which("mpv"):
        log("installing mpv")
        r = subprocess.run(["pkg", "install", "-y", "mpv"], capture_output=True, text=True)
        log("pkg install mpv rc=%s" % r.returncode)
    if not mpv_works():
        log("mpv does not start (libraries out of step): pkg upgrade -y")
        r = subprocess.run(["pkg", "upgrade", "-y", "-o", "Dpkg::Options::=--force-confnew"], capture_output=True, text=True)
        log("pkg upgrade rc=%s, mpv works: %s" % (r.returncode, mpv_works()))
    STATE["mpv_bad"] = not mpv_works()

TOKENF = os.path.join(HOME, ".voiced", "token")
FAILS = {}

def trusted(ip):
    """loopback (adb forward, this phone) and Tailscale: trusted without a token"""
    try:
        a = ipaddress.ip_address(ip)
        return a.is_loopback or a in TS
    except Exception:
        return False

# 7.12.2026 stage 1 accepted the plain header X-Voice-Token from Wi-Fi callers; stage 3 (same day) replaced it with the
# signature below, so the token itself never crosses the Wi-Fi.
SKEW, SEEN = 60, {}

def signed_ok(method, path, ts, nonce, sig, body):
    """stage 3 (7.12.2026): a Wi-Fi caller SIGNS instead of sending the token: X-Voice-Ts (unix seconds) and
    X-Voice-Nonce (random) and X-Voice-Sig = hex HMAC-SHA256(token, ts \n nonce \n METHOD \n path \n body). The token never travels; a signature is good for
    60 s and only once (a replay is refused), and it covers the body, so a captured request cannot be changed or repeated."""
    try:
        want = open(TOKENF).read().strip()
        t = int(ts)
    except (OSError, TypeError, ValueError):
        return False
    now = time.time()
    if len(want) < 32 or not sig or not nonce or len(nonce) > 64 or abs(now - t) > SKEW:
        return False
    mac = hmac.new(want.encode(), b"%d\n%s\n%s\n%s\n" % (t, nonce.encode(), method.encode(), path.encode()) + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, sig.strip().lower()):
        return False
    for k in [k for k, v in SEEN.items() if now - v > 2 * SKEW]:
        SEEN.pop(k, None)
    if sig in SEEN:
        return False
    SEEN[sig] = now
    return True

def lan_ip():
    """the phone's own address on the local network (no packet is sent: a UDP connect only picks the route)"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.255.255", 9))
        ip = s.getsockname()[0]
        s.close()
        a = ipaddress.ip_address(ip)
        return ip if a.is_private and a not in TS and not a.is_loopback else None
    except Exception:
        return None

SAYLOCK = threading.Lock()
SAYID = [int(time.time()) % 100000 * 10]

def install_code(code):
    compile(code, "voiced.py", "exec")
    me = os.path.abspath(__file__)
    with open(me + ".new", "wb") as f:
        f.write(code)
    os.replace(me + ".new", me)

def restart_me():
    os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])

def self_update():
    """a higher VERSION on GitHub is taken at start and every 6 hours, only while nothing is being read (25.12.2026)"""
    time.sleep(20)
    while True:
        try:
            code = urllib.request.urlopen(RAW + "?t=%d" % time.time(), timeout=20).read()
            m = re.search(rb"^VERSION = (\d+)", code, re.M)
            if m and int(m[1]) > VERSION:
                while not (STATE["idle"] and Q.empty() and not MEDIA.p):
                    time.sleep(2)
                install_code(code)
                log("updated by itself: v%d -> v%d, restarting" % (VERSION, int(m[1])))
                restart_me()
        except Exception as e:
            log("self update: %s" % str(e)[:80])
        time.sleep(6 * 3600)

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def guard(self):
        ip = self.client_address[0]
        ok = trusted(ip)
        if not ok and self.headers.get("X-Voice-Sig"):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            self.rfile = io.BytesIO(body)            # the handlers read the body as before
            ok = signed_ok(self.command, self.path, self.headers.get("X-Voice-Ts"), self.headers.get("X-Voice-Nonce"), self.headers.get("X-Voice-Sig"), body)
        if not ok:
            n = FAILS.get(ip, 0) + 1
            FAILS[ip] = n
            if n <= 5 or n % 100 == 0:
                log("403 %s (%d)" % (ip, n))
            time.sleep(min(2.0, 0.1 * n))     # a guesser is slowed down
            self.send(403, {"ok": False, "error": "forbidden"})
            return False
        return True
    def do_GET(self):
        if not self.guard():
            return
        if self.path.startswith("/health"):
            m = STATE["msg"]
            self.send(200, {"ok": True, "version": VERSION, "media": MEDIA.how, "device": DEVICE, "proot": HOME == "/root", "queued": Q.qsize(), "speaking": bool(m),
                            "paused": STATE["paused"], "speed": STATE["speed"], "engine": STATE["engine"], "mpv": bool(shutil.which("mpv")), "ffmpeg": bool(shutil.which("ffmpeg")), "hr_curve": os.path.exists(CURVE),
                            "sentence": (m["sents"][m["idx"]] if m else None), "index": (m["idx"] + 1 if m else 0), "of": (len(m["sents"]) if m else 0),
                            "from": (m["from"] if m else None),
                            "lan": lan_ip(), "lan_open": os.path.exists(TOKENF), "via": "trusted" if trusted(self.client_address[0]) else "signed", "auth": "hmac",
                            "held": STATE["held"], "why": guard_why(), "settings": SET,
                            "id": (m.get("id") if m else None), "sounding": STATE.get("sounding"), "edge": EDGE["ver"], "edge_fails": EDGE["fails"], "channels": CHANNELS, "ttt_card": TTT_CARD["ok"]})
        elif self.path.startswith("/guardwait"):
            # the long poll of the guard across devices: answers when "here" changes, or after t seconds (max 25)
            import urllib.parse
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                since, t = int(q.get("since", ["-1"])[0]), min(25.0, float(q.get("t", ["20"])[0]))
            except ValueError:
                since, t = -1, 20.0
            with HERE_CV:
                HERE_CV.wait_for(lambda: HERE["seq"] != since, timeout=t)
                ans = dict(HERE)
            self.send(200, {"ok": True, "seq": ans["seq"], "on": ans["on"], "why": guard_why() if ans["on"] else "", "device": DEVICE})
        elif self.path.startswith("/log"):
            try:
                lines = open(LOG).read().splitlines()[-30:]
            except Exception:
                lines = []
            self.send(200, {"ok": True, "log": lines})
        else:
            self.send(404, {"ok": False})
    def do_POST(self):
        if not self.guard():
            return
        if self.path.startswith("/play"):
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n) if n else b""
            if not data:
                return self.send(400, {"ok": False, "error": "empty"})
            ext = ".wav" if data[:4] == b"RIFF" else ".mp3"
            os.makedirs(TMP, exist_ok=True)
            path = os.path.join(TMP, "voiced_%d%s" % (int(time.time() * 1000), ext))
            with open(path, "wb") as f:
                f.write(data)
            Q.put({"kind": "play", "path": path, "from": self.headers.get("X-From", "unknown"), "text": "audio"})
            log("queued %s (%d bytes)" % (path, len(data)))
            self.send(200, {"ok": True, "queued": Q.qsize(), "bytes": len(data)})
        elif self.path.startswith("/say"):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            text, lang, frm = raw.decode("utf-8", "replace").strip(), "en", "unknown"
            if text.startswith("{"):
                try:
                    j = json.loads(text)
                    text, lang, frm = str(j.get("text", "")).strip(), j.get("lang", "en"), str(j.get("from") or "unknown")[:60]
                except Exception:
                    pass
            if not text:
                return self.send(400, {"ok": False, "error": "empty"})
            # 7.12.2026: the same text from the same sender while the first copy is still being made or read is not queued
            # again (Marko heard nothing, asked again, and 3 copies were waiting); /restart is the way to hear it again
            with SAYLOCK:
                cur = STATE.get("cur_item") if STATE.get("msg") else None
                same = lambda it: it and it.get("kind") == "say" and it.get("text") == text and it.get("from") == frm
                if same(cur):
                    log("duplicate from %s refused (it is being %s): %s" % (frm, "read" if STATE.get("sounding") == cur.get("id") else "made", text[:50]))
                    return self.send(200, {"ok": True, "duplicate": True, "id": cur.get("id"),
                                           "state": "speaking" if STATE.get("sounding") == cur.get("id") else "preparing"})
                with Q.mutex:
                    waiting = list(Q.queue)
                if any(same(it) for it in waiting):
                    log("duplicate from %s refused (already queued): %s" % (frm, text[:50]))
                    return self.send(200, {"ok": True, "duplicate": True, "state": "queued"})
                SAYID[0] += 1
                ahead = len(waiting) + (1 if STATE.get("msg") else 0)
                Q.put({"kind": "say", "text": text, "lang": "hr" if lang == "hr" else "en", "from": frm, "id": SAYID[0], "t": time.time()})
            log("say queued [%s] from %s: %s" % (lang, frm, text[:60]))
            self.send(200, {"ok": True, "queued": Q.qsize(), "id": SAYID[0], "ahead": ahead,
                            "state": "preparing" if not ahead else "queued"})
        elif self.path.startswith("/cardack"):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                j = json.loads(self.rfile.read(n).decode("utf-8", "replace")) if n else {}
            except Exception:
                j = {}
            TTT_CARD["ack_ok"] = bool(j.get("ok"))
            TTT_CARD["ack"] = time.time()
            if not TTT_CARD["ack_ok"]:
                TTT_CARD.update({"ok": False, "retry": time.time() + 300})
            self.send(200, {"ok": True})
        elif self.path.startswith("/guard"):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                j = json.loads(self.rfile.read(n).decode("utf-8", "replace")) if n else {}
            except Exception:
                j = {}
            key = {"other": "other", "reader": "reader", "remote": "remote"}.get(j.get("who"), "ttt")
            if key == "remote":
                GUARD["remote_from"] = str(j.get("from") or "")[:40]
            GUARD[key] = time.time() if j.get("on") else 0.0
            self.send(200, {"ok": True, "held": STATE["held"], "talking": guard_talking()})
        elif self.path.startswith("/settings"):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                j = json.loads(self.rfile.read(n).decode("utf-8", "replace")) if n else {}
            except Exception:
                j = {}
            bad = [k for k in j if k not in SET or type(j[k]) is not type(SET[k])]
            if j.get("speak_channel") not in (None, "default", "quiet") or j.get("subtitle") not in (None, "shade") \
                    or j.get("speak_card") not in (None, "auto", "termux") or j.get("prebuffer") not in (None, "flow", "all", "stream"):
                bad.append("value")
            if bad:
                return self.send(400, {"ok": False, "error": "settings: speak_channel default|quiet, guard_other_apps true|false, subtitle shade, speak_card auto|termux, prebuffer flow|all|stream, local_fallback true|false, pause_media true|false", "bad": bad})
            SET.update(j)
            save_settings()
            if "speak_channel" in j:
                threading.Thread(target=ensure_channels, daemon=True).start()
            self.send(200, {"ok": True, "settings": SET})
        elif self.path.startswith("/token"):
            # the LAN token: only over a trusted route (adb forward or Tailscale), never from the Wi-Fi itself
            if not trusted(self.client_address[0]):
                return self.send(403, {"ok": False, "error": "token only over adb or Tailscale"})
            n = int(self.headers.get("Content-Length") or 0)
            tok = (self.rfile.read(n).decode("utf-8", "replace") if n else "").strip()
            if tok == "-":
                try:
                    os.remove(TOKENF)
                except OSError:
                    pass
                log("LAN token removed: LAN closed")
                return self.send(200, {"ok": True, "lan_open": False})
            if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", tok):
                return self.send(400, {"ok": False, "error": "token: 32 to 128 of A-Z a-z 0-9 _ -"})
            os.makedirs(os.path.dirname(TOKENF), exist_ok=True)
            with open(TOKENF, "w") as f:
                f.write(tok + "\n")
            os.chmod(TOKENF, stat.S_IRUSR | stat.S_IWUSR)
            FAILS.clear()
            log("LAN token set: LAN open with the token")
            self.send(200, {"ok": True, "lan_open": True})
        elif self.path.startswith("/curve"):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if 0 < n < 200000 else b""
            if raw[:4] != b"RIFF":
                return self.send(400, {"ok": False, "error": "a wav file is expected"})
            os.makedirs(os.path.dirname(CURVE), exist_ok=True)
            open(CURVE, "wb").write(raw)
            log("Gabrijela's curve stored (%d bytes)" % len(raw))
            self.send(200, {"ok": True, "bytes": len(raw), "ffmpeg": bool(shutil.which("ffmpeg"))})
        elif self.path.startswith("/keys"):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
            ks = []
            for k in re.findall(r"\bsk_[A-Za-z0-9_-]{40,}", raw):
                if k not in ks:
                    ks.append(k)
            if not ks:
                return self.send(400, {"ok": False, "error": "no keys found"})
            os.makedirs(os.path.dirname(KEYFILE), exist_ok=True)
            with open(KEYFILE, "w") as f:
                f.write("\n".join(ks) + "\n")
            os.chmod(KEYFILE, stat.S_IRUSR | stat.S_IWUSR)
            DEAD.clear()
            log("keys stored: %d" % len(ks))
            self.send(200, {"ok": True, "keys": len(ks)})
        elif self.path.startswith("/update"):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    ref = json.loads(self.rfile.read(n).decode()).get("ref") if n else None
                except Exception:
                    ref = None
                url = RAW.replace("/main/", "/%s/" % ref) if ref and re.fullmatch(r"[0-9a-f]{7,40}", ref) else RAW + "?t=%d" % time.time()
                code = urllib.request.urlopen(url, timeout=20).read()
                install_code(code)
            except Exception as e:
                log("update failed: %s" % e)
                return self.send(500, {"ok": False, "error": str(e)[:100]})
            log("updated (%d bytes), restarting" % len(code))
            self.send(200, {"ok": True, "bytes": len(code), "restarting": True})
            threading.Timer(0.7, restart_me).start()
        elif self.path.startswith("/quit"):
            self.send(200, {"ok": True})
            log("quit requested")
            if proc_alive():
                STATE["proc"].terminate()
            threading.Timer(0.3, lambda: os._exit(0)).start()
        elif self.path.startswith("/now"):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                j = json.loads(self.rfile.read(n).decode("utf-8", "replace")) if n else {}
            except Exception:
                j = {}
            who, frm = str(j.get("device") or "another device")[:40], str(j.get("from") or "unknown")[:60]
            log("now: %s speaking (from %s)" % (who, frm))
            def small():
                notify("voiced-other", "%s speaking" % who, "from %s" % frm, None, False, "default", None, CHANNELS["ctl"])
                time.sleep(10)
                unnotify("voiced-other")
            threading.Thread(target=small, daemon=True).start()
            self.send(200, {"ok": True})
        elif self.path.startswith("/pause"):
            if STATE["msg"] or STATE["paused"]:
                toggle_pause()
            self.send(200, {"ok": True, "paused": STATE["paused"]})
        elif self.path.startswith("/restart") or self.path.startswith("/repeat"):
            if STATE["msg"]:
                STATE["paused"] = False
                STATE["action"] = "restart"
            elif STATE["lastitem"]:
                Q.put(dict(STATE["lastitem"]))
            else:
                return self.send(404, {"ok": False, "error": "nothing to restart"})
            KICK.set()
            self.send(200, {"ok": True})
        elif self.path.startswith("/next"):
            STATE["paused"] = False
            if STATE["msg"]:
                STATE["action"] = "skip"
            self.send(200, {"ok": True})
        elif self.path.startswith("/volup") or self.path.startswith("/voldown"):
            self.send(200, {"ok": True, "volume": step_volume(1 if self.path.startswith("/volup") else -1)})
        elif self.path.startswith("/speeddown") or self.path.startswith("/speedup"):
            step_speed(1 if self.path.startswith("/speedup") else -1)
            self.send(200, {"ok": True, "speed": STATE["speed"]})
        elif self.path.startswith("/speed"):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                j = json.loads(self.rfile.read(n).decode("utf-8", "replace")) if n else {}
            except Exception:
                j = {}
            if "value" in j:
                set_speed(j["value"])
            elif j.get("step") in ("+", "-"):
                step_speed(1 if j["step"] == "+" else -1)
            else:
                return self.send(400, {"ok": False, "error": "value or step"})
            self.send(200, {"ok": True, "speed": STATE["speed"]})
        elif self.path.startswith("/stop"):
            while not Q.empty():
                try:
                    it = Q.get_nowait()
                    if it.get("kind") == "play":
                        os.remove(it["path"])
                except Exception:
                    pass
            STATE["paused"] = False
            if STATE["msg"]:
                STATE["action"] = "stop"
            KICK.set()
            self.send(200, {"ok": True})
        else:
            self.send(404, {"ok": False})

class S(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

if __name__ == "__main__":
    ensure_scripts()
    load_settings()
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=ensure_channels, daemon=True).start()
    threading.Thread(target=notifier, daemon=True).start()
    threading.Thread(target=guard_loop, daemon=True).start()
    threading.Thread(target=MEDIA.loop, daemon=True).start()
    threading.Thread(target=self_update, daemon=True).start()
    threading.Thread(target=ensure_mpv, daemon=True).start()
    threading.Thread(target=ensure_ffmpeg, daemon=True).start()
    threading.Thread(target=ensure_edge, daemon=True).start()
    try:
        srv = S(("0.0.0.0", PORT), H)
    except OSError as e:
        log("cannot bind: %s" % e)
        sys.exit(1)
    log("voiced up on :%d" % PORT)
    srv.serve_forever()
