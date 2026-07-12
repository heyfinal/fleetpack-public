#!/usr/bin/env python3
"""whereis_device.py — resolve any known fleet device to its CURRENT IP in <=5s.

Fast/authoritative first, NEVER a full /24 sweep as the primary method:
  1. mDNS/Bonjour  (dns-sd -G) — how the phone app finds the printer instantly
  2. BGW DHCP lease table (192.0.2.254 /cgi-bin/devices.ha) — authoritative name<->MAC<->IP
  3. targeted ARP cache lookup by MAC
  4. registry last-known IP (+ quick reachability verify)  -- last resort, no sweep

Usage:
  whereis_device.py <name|alias|mac|ip>     resolve one device -> prints IP  MAC  method  elapsed
  whereis_device.py --list                  list registry
  whereis_device.py --all                   resolve every registry device
  whereis_device.py --refresh               force-refresh the BGW lease cache
  whereis_device.py --raw <name>            print only the IP (scripting)

home-netops (ANGEL). Registry: ~/.claude/scripts/fleet_registry.json
"""
import sys, os, re, json, time, socket, subprocess, threading

HERE = os.path.dirname(os.path.abspath(__file__))
REG_PATH = os.path.join(HERE, "fleet_registry.json")
BGW_URL = "http://192.0.2.254/cgi-bin/devices.ha"
BGW_CACHE = "/tmp/whereis_bgw_cache.html"
BGW_TTL = 60            # seconds
BUDGET = 5.0           # hard wall-clock budget
IPRE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
MACRE = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$")


def load_reg():
    with open(REG_PATH) as f:
        return json.load(f)


def save_reg(reg):
    try:
        with open(REG_PATH, "w") as f:
            json.dump(reg, f, indent=2)
    except Exception:
        pass


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def match_device(reg, q):
    """Return (key, dev) for a name/alias/mac/ip query, else (None,None)."""
    devs = reg["devices"]
    ql = q.lower().strip()
    qn = norm(q)
    if MACRE.match(ql):
        for k, d in devs.items():
            if (d.get("mac") or "").lower() == ql:
                return k, d
        return "?mac", {"mac": ql, "mdns": None, "last_ip": None, "aliases": []}
    if IPRE.match(ql):
        for k, d in devs.items():
            if d.get("last_ip") == ql:
                return k, d
        return "?ip", {"mac": None, "mdns": None, "last_ip": ql, "aliases": []}
    # exact key
    if ql in devs:
        return ql, devs[ql]
    # alias / fuzzy contains on normalized key+aliases
    for k, d in devs.items():
        cands = [k] + d.get("aliases", [])
        if qn in [norm(c) for c in cands]:
            return k, d
    for k, d in devs.items():
        cands = [k] + d.get("aliases", [])
        if any(qn and (qn in norm(c) or norm(c) in qn) for c in cands):
            return k, d
    return None, None


def _lan(ip):
    return bool(ip) and IPRE.match(ip) and not ip.startswith("127.") and ip != "0.0.0.0"


def mdns_ip(host):
    """Resolve host.local -> LAN IPv4 via libc getaddrinfo (mDNSResponder, in-process,
    no subprocess buffering). Filters loopback so the local box doesn't self-resolve to 127."""
    if not host:
        return None
    try:
        ai = socket.getaddrinfo(host, None, socket.AF_INET)
        for cand in [sa[0] for *_, sa in ai]:
            if _lan(cand):
                return cand
    except Exception:
        pass
    # fallback: dscacheutil (mDNSResponder cache)
    try:
        p = subprocess.run(["dscacheutil", "-q", "host", "-a", "name", host],
                           capture_output=True, text=True, timeout=1.2)
        for m in re.findall(r"ip_address:\s*((?:\d{1,3}\.){3}\d{1,3})", p.stdout):
            if _lan(m):
                return m
    except Exception:
        pass
    return None


def bgw_html(force=False):
    if not force and os.path.exists(BGW_CACHE) and (time.time() - os.path.getmtime(BGW_CACHE) < BGW_TTL):
        try:
            return open(BGW_CACHE, encoding="utf-8", errors="replace").read()
        except Exception:
            pass
    try:
        # curl (not urllib): Python sockets to the BGW time out under the VPN
        # default route on this host, but curl routes to 192.0.2.254 fine.
        # The BGW throttles rapid repeated hits (returns http=000) -> 1 retry.
        html = ""
        for attempt in range(2):
            p = subprocess.run(["curl", "-s", "--max-time", "3.5", BGW_URL],
                               capture_output=True, text=True, timeout=4.5)
            html = p.stdout
            if html and "MAC Address" in html:
                with open(BGW_CACHE, "w") as f:
                    f.write(html)
                return html
            time.sleep(0.4)
        raise RuntimeError("empty/invalid BGW response")
    except Exception:
        if os.path.exists(BGW_CACHE):
            try:
                return open(BGW_CACHE, encoding="utf-8", errors="replace").read()
            except Exception:
                pass
        return ""


def bgw_leases(force=False):
    """Parse BGW device table -> list of (ip, mac, name)."""
    html = bgw_html(force)
    if not html:
        return []
    pat = re.compile(
        r'(MAC Address</th><td class="col2">\s*([0-9a-f:]{17}))'
        r'|(IPv4 Address / Name</th><td class="col2">\s*([\d.]*)\s*/\s*([^\n<]*))')
    rows, pend = [], None
    for m in pat.finditer(html):
        if m.group(2):
            pend = m.group(2).lower()
        elif m.group(4) is not None and pend:
            rows.append((m.group(4).strip(), pend, m.group(5).strip()))
            pend = None
    return rows


def bgw_ip_for(mac, leases):
    if not mac:
        return None
    for ip, m, _ in leases:
        if m == mac.lower() and ip:
            return ip
    return None


def arp_ip_for(mac):
    if not mac:
        return None
    try:
        p = subprocess.run(["arp", "-a", "-n"], capture_output=True, text=True, timeout=1.5)
    except Exception:
        return None
    tail = mac.lower().split(":")
    for line in p.stdout.splitlines():
        low = line.lower()
        # arp prints MAC without leading zeros; match on normalized colon-join
        m = re.search(r"\(((?:\d{1,3}\.){3}\d{1,3})\).*?at ([0-9a-f:]{1,17})", low)
        if not m:
            continue
        amac = ":".join(x.zfill(2) for x in m.group(2).split(":"))
        if amac == mac.lower():
            return m.group(1)
    return None


def alive(ip, timeout=1.0):
    if not ip:
        return False
    try:
        p = subprocess.run(["ping", "-c", "1", "-t", str(int(timeout)), ip],
                           capture_output=True, text=True, timeout=timeout + 1.0)
        return p.returncode == 0
    except Exception:
        return False


def resolve(key, dev, reg, deadline):
    """Return (ip, method). mDNS + BGW run concurrently; pick fastest/authoritative."""
    results = {}

    def do_mdns():
        results["mdns"] = mdns_ip(dev.get("mdns"))

    def do_bgw():
        results["bgw"] = bgw_ip_for(dev.get("mac"), bgw_leases())

    # mDNS is instant when a host advertises, but getaddrinfo BLOCKS ~5s on a
    # non-advertising .local (ESP32 etc). Cap the mDNS wait so those fall through
    # to the authoritative BGW lease quickly instead of eating the whole budget.
    MDNS_WAIT = 1.3
    tm = tb = None
    if dev.get("mdns"):
        tm = threading.Thread(target=do_mdns, daemon=True); tm.start()
    if dev.get("mac"):
        tb = threading.Thread(target=do_bgw, daemon=True); tb.start()
    if tm:
        tm.join(min(MDNS_WAIT, max(0.1, deadline - time.time())))
        if results.get("mdns"):
            return results["mdns"], "mDNS"
    if tb:
        tb.join(max(0.1, deadline - time.time()))
    if results.get("mdns"):
        return results["mdns"], "mDNS"

    # priority: mDNS (live+instant) then BGW (authoritative DHCP)
    if results.get("mdns"):
        return results["mdns"], "mDNS"
    if results.get("bgw"):
        return results["bgw"], "BGW-DHCP"
    # targeted ARP
    aip = arp_ip_for(dev.get("mac"))
    if aip:
        return aip, "ARP"
    # last resort: registry last_ip, verify reachable (no sweep)
    lip = dev.get("last_ip")
    if lip and time.time() < deadline and alive(lip, 1.0):
        return lip, "cache+ping"
    if lip:
        return lip, "cache(UNVERIFIED)"
    return None, "not-found"


def one(reg, q):
    t0 = time.time()
    deadline = t0 + BUDGET
    key, dev = match_device(reg, q)
    if not dev:
        print(f"{q}: UNKNOWN device (not in registry). Try --list.")
        return 2
    ip, method = resolve(key, dev, reg, deadline)
    el = time.time() - t0
    mac = dev.get("mac") or "-"
    if ip:
        # self-heal registry
        if key in reg["devices"] and reg["devices"][key].get("last_ip") != ip and not method.startswith("cache"):
            reg["devices"][key]["last_ip"] = ip
            save_reg(reg)
        print(f"{key:16} {ip:15} {mac}  via {method}  {el:.2f}s")
        return 0
    print(f"{key:16} UNRESOLVED  {mac}  ({method})  {el:.2f}s")
    return 1


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    reg = load_reg()
    if args[0] == "--list":
        for k, d in reg["devices"].items():
            al = ",".join(d.get("aliases", []))
            print(f"{k:16} {d.get('mac') or '-':17} {d.get('last_ip') or '-':15} {al}")
        return 0
    if args[0] == "--refresh":
        bgw_html(force=True)
        print("BGW lease cache refreshed:", len(bgw_leases()), "leases")
        return 0
    if args[0] == "--all":
        bgw_leases(force=False)  # warm cache once
        rc = 0
        for k in list(reg["devices"].keys()):
            rc |= one(reg, k)
        return rc
    if args[0] == "--raw":
        key, dev = match_device(reg, args[1])
        if not dev:
            return 2
        ip, _ = resolve(key, dev, reg, time.time() + BUDGET)
        if ip:
            print(ip)
            return 0
        return 1
    return one(reg, args[0])


if __name__ == "__main__":
    sys.exit(main())
