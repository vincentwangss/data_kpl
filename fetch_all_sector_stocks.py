#!/usr/bin/env python3
"""
Fetch all concept sector constituent stocks via hqList binary injection.

Uses Frida rpc.exports for reliable multi-batch support.
Reads sector IDs from KPL_CACHE.db, injects binary hqList|2501 requests,
decodes protobuf responses, and saves results to JSON.
"""

import subprocess, time, re, frida, os, base64, json, sqlite3, sys, argparse

BASE = os.path.dirname(__file__)

def adb(args):
    r = subprocess.run(["adb"] + args, capture_output=True)
    return r.stdout.decode('utf-8', errors='replace')

# --- Args ---
parser = argparse.ArgumentParser()
parser.add_argument('--db', default=None, help='KPL_CACHE.db path')
parser.add_argument('--output', default='data/sector_stocks.json', help='Output JSON file')
parser.add_argument('--batch-size', type=int, default=150, help='Sectors per batch')
parser.add_argument('--max-sectors', type=int, default=0, help='Limit sectors (0=all)')
args = parser.parse_args()

# --- Load sector list ---
db_path = args.db or 'C:/tmp/kpl_cache.db'
if not os.path.exists(db_path):
    print(f"Database not found: {db_path}")
    print("Pull it: adb shell 'su -c cat /data/data/com.aiyu.kaipanla/databases/KPL_CACHE > /sdcard/kpl_cache.db' && adb pull //sdcard/kpl_cache.db /tmp/kpl_cache.db")
    sys.exit(1)

conn = sqlite3.connect(db_path)
cur = conn.cursor()
cur.execute("SELECT ID, NAME, LABEL_TYPE FROM STOCK WHERE TYPE=1 AND IGNORE=0 ORDER BY ID")
rows = cur.fetchall()
conn.close()

all_sectors = [{"id": str(r[0]), "name": r[1], "label_type": r[2]} for r in rows]
if args.max_sectors:
    all_sectors = all_sectors[:args.max_sectors]

total = len(all_sectors)
print(f"Loaded {total} concept sectors from database")

# --- Frida message handler ---
messages = []
hq_ssl_ready = False
sector_results = {}

def on_msg(msg, data):
    global hq_ssl_ready
    if msg.get("type") == "send":
        p = msg.get("payload", "")
        messages.append(p)

        if p.startswith("HQLIST_BIN:"):
            hq_ssl_ready = True
        elif p.startswith("HQLIST_RSP:"):
            parse_response(p)

def parse_response(p):
    parts = p.split(' ')
    rsp_sid = rsp_b64 = ''
    rsp_len = 0
    for part in parts:
        if part.startswith('sid='): rsp_sid = part[4:]
        elif part.startswith('len='): rsp_len = int(part[4:])
        elif part.startswith('b64='): rsp_b64 = part[4:]

    if not rsp_b64 or rsp_len < 100:
        return

    try:
        raw = base64.b64decode(rsp_b64)
        codes = []
        off = 0
        while off < len(raw) - 8:
            if raw[off] == 0xa2 and raw[off+1] == 0x01 and raw[off+2] == 0x06:
                c = raw[off+3:off+9].decode('ascii', errors='replace')
                if c.isdigit() and len(c) == 6:
                    codes.append(c)
                    off += 9
                    continue
            off += 1
        if codes:
            sector_results[rsp_sid] = codes
    except Exception:
        pass

# --- Launch app and attach Frida ---
def launch_app():
    adb(["shell", "am force-stop com.aiyu.kaipanla"])
    time.sleep(2)
    adb(["shell", "monkey -p com.aiyu.kaipanla 1"])
    time.sleep(5)

    pid = ''
    for attempt in range(15):
        pid = adb(["shell", "pidof com.aiyu.kaipanla"]).strip()
        if pid and pid.isdigit(): break
        time.sleep(2)
    if not pid or not pid.isdigit():
        print("Can't find PID"); return None
    print(f"PID={pid}")

    device = frida.get_usb_device(timeout=10)
    session = device.attach(int(pid))
    return session

def load_script(session):
    with open(os.path.join(BASE, "hqlist_inject.js"), "r", encoding="utf-8") as f:
        code = f.read()
    script = session.create_script(code)
    script.on("message", on_msg)
    script.load()
    return script

def navigate_to_sector(retry=False):
    """Navigate to sector list and tap a featured sector to establish SSL."""
    if retry:
        adb(["shell", "input keyevent 4"])  # BACK from detail page
        time.sleep(2)
    adb(["shell", "input tap 211 1828"])  # Markets tab
    time.sleep(5)
    adb(["shell", "input tap 100 485"])   # Sector tab
    time.sleep(3)

    xml = adb(["shell", "uiautomator dump //sdcard/ui.xml 2>/dev/null && cat //sdcard/ui.xml"])
    for m in re.finditer(r'text="801657"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
        yc = (int(m.group(2)) + int(m.group(4))) // 2
        xc = (int(m.group(1)) + int(m.group(3))) // 2
        adb(["shell", f"input tap {xc} {yc}"])
        print(f"Tapped 801657 at ({xc},{yc})")
        return True
    return False

def wait_for_ssl(timeout=12):
    global hq_ssl_ready
    hq_ssl_ready = False
    for _ in range(timeout):
        if hq_ssl_ready:
            return True
        time.sleep(1)
    return False

def send_batch(script, sids):
    """Send a batch of sector IDs via rpc.exports. Returns result dict."""
    try:
        result = script.exports_sync.sendhqlist(sids)
        parts = result.split(' ')
        return {"ok": result.startswith('OK'), "queued": int(parts[1].split('=')[1]) if len(parts) > 1 else 0, "error": result}
    except Exception as e:
        return {"ok": False, "queued": 0, "error": str(e)}

# --- Main execution ---
session = launch_app()
if not session:
    sys.exit(1)

script = load_script(session)
time.sleep(2)

if not navigate_to_sector():
    print("ERROR: Cannot find sector 801657")
    session.detach()
    sys.exit(1)

print("Waiting for SSL connection...")
if not wait_for_ssl():
    print("WARNING: SSL not confirmed")

# --- Batch injection ---
remaining_ids = [s["id"] for s in all_sectors]
pass_num = 0

while remaining_ids and pass_num < 10:
    pass_num += 1
    batch = remaining_ids[:args.batch_size]
    print(f"\n--- Pass {pass_num}: {len(batch)} sectors (remaining: {len(remaining_ids)}) ---")

    result = send_batch(script, batch)
    print(f"  Result: {result['error']}")

    if not result['ok']:
        if 'paused' in result.get('error', '') or 'no SSL' in result.get('error', ''):
            print("  SSL issue, re-navigating...")
            if navigate_to_sector():
                wait_for_ssl()
            continue
        break

    # Wait for responses
    waited = 0
    max_wait = 15
    batch_before = {s for s in batch}
    while waited < max_wait:
        batch_done = sum(1 for s in batch if s in sector_results)

        if waited > 0 and waited % 5 == 0:
            print(f"  [{waited}s] {len(sector_results)}/{total} total, {batch_done}/{len(batch)} in batch")

        if batch_done >= len(batch):
            print(f"  Batch done ({batch_done}/{len(batch)})")
            break

        # Check if paused (SSL error)
        status = script.exports_sync.status()
        try:
            st = json.loads(status)
            if st.get('paused'):
                print(f"  Paused at {waited}s, re-navigating...")
                script.exports_sync.reset()
                if navigate_to_sector(True):
                    wait_for_ssl()
                break
        except: pass

        time.sleep(1)
        waited += 1

    if waited >= max_wait:
        done = sum(1 for s in batch if s in sector_results)
        print(f"  Timeout: {done}/{len(batch)} in batch")

    remaining_ids = [s for s in remaining_ids if s not in sector_results]

# --- Save results ---
print(f"\n=== FINAL RESULTS ===")
print(f"Total sectors: {total}")
print(f"With stocks: {len(sector_results)}")
print(f"Missing: {len(remaining_ids)}")

output = {}
for s in all_sectors:
    sid = s["id"]
    stocks = sector_results.get(sid, [])
    output[sid] = {
        "name": s["name"],
        "label_type": s["label_type"],
        "count": len(stocks),
        "stocks": stocks
    }

out_path = args.output
os.makedirs(os.path.dirname(out_path) or '.', exist_ok=True)
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

success = sum(1 for s in output.values() if s["count"] > 0)
total_stocks = sum(s["count"] for s in output.values())
print(f"\nSaved to {out_path}")
print(f"Sectors with stocks: {success}/{total}")
print(f"Total stock entries: {total_stocks}")

if remaining_ids:
    print(f"\nMissing {len(remaining_ids)} sector IDs:")
    for sid in sorted(remaining_ids):
        name = next((s["name"] for s in all_sectors if s["id"] == sid), "?")
        print(f"  {sid} {name}")

session.detach()
print("\nDone")
