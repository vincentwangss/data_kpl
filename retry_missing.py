#!/usr/bin/env python3
"""Retry fetching stocks for empty sectors."""
import subprocess, time, re, frida, os, base64, json, sys

BASE = os.path.dirname(__file__) or '.'

def adb(args):
    r = subprocess.run(["adb"] + args, capture_output=True)
    return r.stdout.decode('utf-8', errors='replace')

# Load results, find empty sectors
with open("data/sector_stocks.json", encoding="utf-8") as f:
    results = json.load(f)

target_sids = [sid for sid, info in results.items() if info["count"] == 0]
print(f"Retrying {len(target_sids)} empty sectors...")
if not target_sids:
    print("All sectors have data!")
    sys.exit(0)

# Launch app fresh
adb(["shell", "am force-stop com.aiyu.kaipanla"])
time.sleep(2)
adb(["shell", "monkey -p com.aiyu.kaipanla 1"])
time.sleep(5)

pid = ''
for attempt in range(15):
    pid = adb(["shell", "pidof com.aiyu.kaipanla"]).strip()
    if pid and pid.isdigit(): break
    time.sleep(2)
print(f"PID={pid}")

device = frida.get_usb_device(timeout=10)
session = device.attach(int(pid))

with open(os.path.join(BASE, "hqlist_inject.js"), "r", encoding="utf-8") as f:
    code = f.read()

sector_results = {}
hq_ssl_ready = False

def on_msg(msg, data):
    global hq_ssl_ready
    if msg.get("type") == "send":
        p = msg.get("payload", "")
        if p.startswith("HQLIST_BIN:"):
            hq_ssl_ready = True
        elif p.startswith("HQLIST_RSP:"):
            parts = p.split(" ")
            sid = b64 = ""
            for part in parts:
                if part.startswith("sid="): sid = part[4:]
                elif part.startswith("b64="): b64 = part[4:]
            if b64 and sid:
                try:
                    raw = base64.b64decode(b64)
                    codes = []
                    off = 0
                    while off < len(raw) - 8:
                        if raw[off] == 0xa2 and raw[off+1] == 0x01 and raw[off+2] == 0x06:
                            c = raw[off+3:off+9].decode("ascii", errors="replace")
                            if c.isdigit() and len(c) == 6:
                                codes.append(c)
                                off += 9
                                continue
                        off += 1
                    if codes:
                        sector_results[sid] = codes
                        print(f"  <- {sid}: {len(codes)} stocks", flush=True)
                except Exception as e:
                    pass

script = session.create_script(code)
script.on("message", on_msg)
script.load()
time.sleep(2)

# Navigate
adb(["shell", "input tap 211 1828"])
time.sleep(5)
adb(["shell", "input tap 100 485"])
time.sleep(3)
xml = adb(["shell", "uiautomator dump //sdcard/ui.xml 2>/dev/null && cat //sdcard/ui.xml"])
for m in re.finditer(r'text="801657"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
    yc = (int(m.group(2)) + int(m.group(4))) // 2
    xc = (int(m.group(1)) + int(m.group(3))) // 2
    adb(["shell", f"input tap {xc} {yc}"])
    break
time.sleep(3)
for _ in range(10):
    if hq_ssl_ready: break
    time.sleep(1)

# Send in small batches
batch_size = 30
for i in range(0, len(target_sids), batch_size):
    batch = target_sids[i:i+batch_size]
    print(f"\nBatch {i//batch_size+1}: {len(batch)} sids ({batch[0]})...", flush=True)

    try:
        r = script.exports_sync.sendhqlist(batch)
        print(f"  {r}", flush=True)
    except Exception as e:
        print(f"  Error: {e}")
        break

    time.sleep(2)
    for w in range(8):
        done = sum(1 for s in batch if s in sector_results)
        if done >= len(batch):
            print(f"  Complete ({done}/{len(batch)})", flush=True)
            break
        time.sleep(1)

# Merge results
new = 0
for sid, codes in sector_results.items():
    if sid in results:
        results[sid]["count"] = len(codes)
        results[sid]["stocks"] = codes
        new += 1

with open("data/sector_stocks.json", "w", encoding="utf-8") as f:
    json.dump(results, f, ensure_ascii=False, indent=2)

filled = sum(1 for s in results.values() if s["count"] > 0)
total_stocks = sum(s["count"] for s in results.values())
print(f"\n=== Updated ===")
print(f"Sectors with stocks: {filled}/926")
print(f"Total entries: {total_stocks}")
print(f"New this run: {new}")

remaining = [sid for sid, s in results.items() if s["count"] == 0]
if remaining:
    print(f"Still empty: {len(remaining)}")
    for sid in remaining[:10]:
        print(f"  {sid} {results[sid]['name']}")

session.detach()
