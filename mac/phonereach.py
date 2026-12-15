#!/usr/bin/env python3
"""phonereach: find the voice daemon (voiced :8840) on each phone, by the route Marko ranked (7.12.2026).

Marko, 7.12.2026: "The most important connection is local network, Wi-Fi. If that can be done through Wi-Fi, do it.
Second is Tailscale. If not available, then debugging. It's a priority list."

    phonereach status [--json]        every phone: the route it answers on (lan / tailscale / adb), its address, state
    phonereach url nothing|pixel      prints the base URL of the daemon (exit 1 when no route answers)
    phonereach call nothing|pixel PATH [JSON|-]   GET (or POST the JSON, - = from stdin) on the daemon, the token added when needed
    phonereach token [nothing|pixel|both]   give the phone(s) the LAN token over a trusted route (adb or Tailscale)
    phonereach close nothing|pixel    take the LAN token away (the phone answers only adb and Tailscale again)

Routes, in this order, each with a short timeout:
  1. lan        http://<phone's Wi-Fi address>:8840, every request signed (HMAC, see sign()). The address is learnt from the
                daemon's /health ("lan") and from `adb shell ip -4 addr show wlan0`, never hard-coded.
  2. tailscale  http://<Tailscale address>:8840 (only while this Mac's Tailscale is Running)
  3. adb        `adb forward tcp:1884x tcp:8840` on the phone's adb serial (USB or adb over Wi-Fi), http://127.0.0.1:1884x
The last working route is remembered (~/.cache/phonereach/state.json); when it is not LAN, the better routes are tried
again at most once a minute, so a phone climbs back to Wi-Fi by itself. Every answer is checked to come from the right
phone (the "device" name in /health), so a stale forward or a reused LAN address never speaks on the wrong phone.

Security: the daemon trusts only loopback (adb forward) and Tailscale; a LAN caller must sign with the token (HMAC of
time, method, path and body; 60 s, once), so the token itself never crosses the Wi-Fi. The token lives in
~/.config/voiced/token (chmod 600) on the Mac and ~/.voiced/token on each phone; it is sent only over adb or Tailscale,
never printed, never in a repository.
"""
import hashlib, hmac, json, os, secrets, subprocess, sys, time, urllib.request
import os as _os; _os.environ["TAILSCALE_BE_CLI"] = "1"  # 15.12.2026: else the Tailscale binary may open a second menu-bar program

HOME = os.path.expanduser("~")
ADB = HOME + "/Library/Android/sdk/platform-tools/adb"
TAILSCALE = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
TOKENF = HOME + "/.config/voiced/token"
STATEF = HOME + "/.cache/phonereach/state.json"
PORT = 8840
PHONES = {
    "nothing": {"name": "Nothing Phone", "model": "A142", "ts": "100.67.149.40", "fwd": 18840},
    "pixel": {"name": "Pixel 7", "model": "Pixel_7", "ts": "100.70.23.53", "fwd": 18841},
}
ORDER = ("lan", "tailscale", "adb")
RECHECK = 60


def token(create=False):
    try:
        t = open(TOKENF).read().strip()
        if t:
            return t
    except OSError:
        pass
    if not create:
        return None
    os.makedirs(os.path.dirname(TOKENF), exist_ok=True)
    t = secrets.token_urlsafe(32)
    fd = os.open(TOKENF, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(fd, (t + "\n").encode())
    os.close(fd)
    return t


def load():
    try:
        return json.load(open(STATEF))
    except Exception:
        return {}


def save(s):
    os.makedirs(os.path.dirname(STATEF), exist_ok=True)
    json.dump(s, open(STATEF, "w"), indent=1)


def sign(tok, method, path, body):
    """stage 3 (7.12.2026): the token never travels. X-Voice-Ts + X-Voice-Sig = HMAC-SHA256(token, ts\nnonce\nMETHOD\npath\nbody),
    good for 60 s and only once on the phone (voiced signed_ok)."""
    ts, nonce = int(time.time()), secrets.token_hex(8)
    sig = hmac.new(tok.encode(), b"%d\n%s\n%s\n%s\n" % (ts, nonce.encode(), method.encode(), path.encode()) + (body or b""), hashlib.sha256).hexdigest()
    return {"X-Voice-Ts": str(ts), "X-Voice-Nonce": nonce, "X-Voice-Sig": sig}


def http(base, path, data=None, timeout=1.5, tok=None):
    h = {"Content-Type": "application/json"} if data is not None else {}
    method = "POST" if data is not None else "GET"
    if tok:
        h.update(sign(tok, method, path, data))
    req = urllib.request.Request(base + path, data, h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def adb(*a, timeout=6):
    try:
        return subprocess.run([ADB, *a], capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def adb_serial(pid):
    """the adb serial of this phone (USB or adb over Wi-Fi), by its model; never the emulator"""
    for line in adb("devices", "-l").splitlines()[1:]:
        if " device " in line and "model:" + PHONES[pid]["model"] in line and not line.startswith("emulator"):
            return line.split()[0]
    return None


def ts_running():
    try:
        out = subprocess.run([TAILSCALE, "status", "--json"], capture_output=True, text=True, timeout=3).stdout
        return json.loads(out).get("BackendState") == "Running"
    except Exception:
        return False


SCAN_EVERY = 300
CURVE = HOME + "/.voice/edge/gabrijela.match.wav"


def my_lan():
    """this Mac's own address on the home network (a UDP connect only picks the route, nothing is sent)"""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.255.255", 9))
        ip = s.getsockname()[0]
        s.close()
        return ip if ip.startswith(("192.168.", "10.", "172.")) else None
    except Exception:
        return None


def scan_lan(pid, st):
    """7.12.2026: a phone whose Wi-Fi address changed (DHCP gave it another one) is found again: every address of this
    Mac's /24 is tried on :8840 (0.4 s, 128 at once), and an open one must answer a SIGNED /health with this phone's name.
    At most once every 5 minutes per phone. Android phones do not announce themselves on mDNS, so the scan is the way."""
    import socket, concurrent.futures as cf
    me, tok = my_lan(), token()
    rec = st.setdefault(pid, {})
    if not me or not tok or time.time() - rec.get("scanned", 0) < SCAN_EVERY:
        return None
    rec["scanned"] = time.time()
    net = me.rsplit(".", 1)[0]
    def open_(ip):
        c = socket.socket(); c.settimeout(0.4)
        try:
            c.connect((ip, PORT)); return ip
        except Exception:
            return None
        finally:
            c.close()
    with cf.ThreadPoolExecutor(128) as ex:
        found = [x for x in ex.map(open_, ["%s.%d" % (net, i) for i in range(1, 255)]) if x and x != me]
    for ip in found:
        try:
            if http("http://%s:%d" % (ip, PORT), "/health", timeout=1.5, tok=tok).get("device") == PHONES[pid]["name"]:
                rec["lan"] = ip
                return ip
        except Exception:
            pass
    return None


def ensure_curve(base, use_tok, h):
    """Gabrijela's curve on the phone (Croatian = Edge Gabrijela through her curve, as on the Mac): sent once when missing"""
    if h.get("hr_curve") or not os.path.exists(CURVE):
        return False
    try:
        http(base, "/curve", open(CURVE, "rb").read(), timeout=5, tok=token() if use_tok else None)
        return True
    except Exception:
        return False


def probe(pid, route, st):
    """(base url, needs token, health) or None"""
    p, tok = PHONES[pid], token()
    try:
        if route == "lan":
            ip = st.get(pid, {}).get("lan")
            if not tok:
                return None
            try:
                if not ip:
                    raise OSError("no address yet")
                base = "http://%s:%d" % (ip, PORT)
                h = http(base, "/health", timeout=1.2, tok=tok)
                if h.get("device") != p["name"]:
                    raise OSError("another device on that address")
            except Exception:
                ip = scan_lan(pid, st)          # the address changed: look for it on this Mac's network
                if not ip:
                    return None
                base = "http://%s:%d" % (ip, PORT)
                h = http(base, "/health", timeout=1.2, tok=tok)
            use_tok = True
        elif route == "tailscale":
            if not ts_running():
                return None
            base = "http://%s:%d" % (p["ts"], PORT)
            h = http(base, "/health", timeout=1.2)
            use_tok = False
        else:
            serial = adb_serial(pid)
            if not serial:
                return None
            adb("-s", serial, "forward", "tcp:%d" % p["fwd"], "tcp:%d" % PORT)
            base = "http://127.0.0.1:%d" % p["fwd"]
            h = http(base, "/health", timeout=2.0)
            use_tok = False
            if not h.get("lan"):        # the daemon could not tell its Wi-Fi address: ask Android
                out = adb("-s", serial, "shell", "ip", "-4", "addr", "show", "wlan0")
                for w in out.split():
                    if w.count(".") == 3 and "/" in w:
                        h["lan"] = w.split("/")[0]
                        break
    except Exception:
        return None
    if h.get("device") != p["name"]:   # a stale forward or a reused address: not this phone
        return None
    return base, use_tok, h


def reach(pid, quiet_save=False):
    """try the routes in Marko's order; the remembered one first, but a better one is re-checked once a minute"""
    st = load()
    me = st.setdefault(pid, {})
    order = list(ORDER)
    last = me.get("route")
    if last in order and (last == "lan" or time.time() - me.get("checked", 0) < RECHECK):
        order.remove(last)
        order.insert(0, last)          # the remembered route first
    else:
        me["checked"] = time.time()    # a full pass in Marko's order: lan, tailscale, adb
    for route in order:
        r = probe(pid, route, st)
        if r:
            base, use_tok, h = r
            if h.get("lan"):
                new = h["lan"] != me.get("lan")
                me["lan"] = h["lan"]
                if route != "lan" and new and h.get("lan_open"):   # a Wi-Fi address just learnt: Wi-Fi wins
                    r2 = probe(pid, "lan", st)
                    if r2:
                        route, (base, use_tok, h) = "lan", r2
            me.update({"route": route, "base": base, "tok": use_tok, "lan_open": h.get("lan_open"), "seen": time.time()})
            save(st)
            # the first time a phone is reached over a trusted route without a LAN token, give it one
            if route != "lan" and not h.get("lan_open") and token():
                try:
                    http(base, "/token", token().encode(), timeout=3)
                except Exception:
                    pass
            return route, base, use_tok, h
    me["route"] = None
    save(st)
    return None


def call(pid, path, data=None, timeout=5):
    r = reach(pid)
    if not r:
        raise ConnectionError("%s: no route (lan, tailscale, adb)" % pid)
    route, base, use_tok, _ = r
    return http(base, path, data, timeout=timeout, tok=token() if use_tok else None)


def give_token(pid):
    t = token(create=True)
    st = load()
    for route in ("tailscale", "adb"):          # never over the Wi-Fi itself
        r = probe(pid, route, st)
        if r:
            ans = http(r[0], "/token", t.encode(), timeout=3)
            return "%s: %s over %s" % (pid, "LAN open with the token" if ans.get("lan_open") else ans, route)
    return "%s: not reached over adb or Tailscale; the token was not sent" % pid


def main():
    a = sys.argv[1:]
    cmd = a[0] if a else "status"
    targets = lambda w: list(PHONES) if w in (None, "both", "all") else [w]
    if cmd == "status":
        rows = []
        for pid in PHONES:
            r = reach(pid)
            if r:
                route, base, _, h = r
                rows.append({"phone": pid, "route": route, "base": base, "lan": h.get("lan"), "lan_open": h.get("lan_open"),
                             "speaking": h.get("speaking"), "paused": h.get("paused"), "queued": h.get("queued"),
                             "sentence": h.get("sentence"), "index": h.get("index"), "of": h.get("of")})
            else:
                rows.append({"phone": pid, "route": None})
        if "--json" in a:
            print(json.dumps(rows))
            return
        for x in rows:
            if not x["route"]:
                print("%-8s NOT REACHED (lan, tailscale, adb all tried)" % x["phone"])
                continue
            what = "speaking %d of %d" % (x["index"], x["of"]) if x["speaking"] else "idle"
            print("%-8s %-9s %-26s %s%s  wifi %s%s" % (x["phone"], x["route"].upper(), x["base"], what,
                  " (paused)" if x["paused"] else "", x["lan"] or "?", "" if x["lan_open"] else " (LAN closed: no token yet)"))
    elif cmd == "url" and len(a) > 1:
        r = reach(a[1])
        if not r:
            sys.exit(1)
        print(r[1])
    elif cmd == "call" and len(a) > 2:
        try:
            body = (sys.stdin.read() if a[3] == "-" else a[3]).encode() if len(a) > 3 else None   # "-": the body from stdin (keys never in argv)
            print(json.dumps(call(a[1], a[2], body)))
        except Exception as e:
            sys.exit("phonereach: %s" % e)
    elif cmd == "token":
        for pid in targets(a[1] if len(a) > 1 else None):
            print(give_token(pid))
    elif cmd == "close" and len(a) > 1:
        st = load()
        for route in ("tailscale", "adb"):
            r = probe(a[1], route, st)
            if r:
                print(http(r[0], "/token", b"-", timeout=3))
                break
        else:
            print("%s: not reached over adb or Tailscale" % a[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
