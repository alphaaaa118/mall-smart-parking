from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import asyncio, random, time, httpx, sqlite3

app = FastAPI()

# CHANGE THIS to your exact ntfy topic name:
NTFY_TOPIC = "mall-parking-guard-1188"

DEBOUNCE_SECONDS = 3.0
OFFLINE_TIMEOUT = 15.0
RESERVE_MINUTES = 30
DB_PATH = "parking_multimall.db"

MALLS = {
    "IOI": {
        "name": "IOI City Mall",
        "city": "Putrajaya",
        "tag": "Largest Mall • 120kW Superchargers",
        "levels": {
            "P1": "Zone P1 - East Wing & Ice Rink",
            "P2": "Zone P2 - West Wing & Symphony Walk",
            "P3": "Zone P3 - District 21 & Atrium",
        },
        "reg_count": 8,
        "reg_fee": 5.00,
        "ev_fee": 10.00,
        "ev": {
            "P1": [("IOI-P1-EV01", "120kW DC"), ("IOI-P1-EV02", "120kW DC"), ("IOI-P1-EV03", "60kW DC")],
            "P2": [("IOI-P2-EV01", "60kW DC"), ("IOI-P2-EV02", "22kW AC")],
            "P3": [("IOI-P3-EV01", "22kW AC"), ("IOI-P3-EV02", "11kW AC")],
        },
    },
    "MVM": {
        "name": "Mid Valley Megamall",
        "city": "Kuala Lumpur",
        "tag": "City Center • High-Demand Zones",
        "levels": {
            "B1": "Basement 1 - North Court & SOGO",
            "B2": "Basement 2 - Centre Court & Aeon",
            "P2": "Podium 2 - South Court & Gardens Link",
        },
        "reg_count": 9,
        "reg_fee": 6.00,
        "ev_fee": 9.00,
        "ev": {
            "B1": [("MVM-B1-EV01", "60kW DC"), ("MVM-B1-EV02", "22kW AC")],
            "B2": [("MVM-B2-EV01", "22kW AC"), ("MVM-B2-EV02", "22kW AC"), ("MVM-B2-EV03", "11kW AC")],
            "P2": [("MVM-P2-EV01", "60kW DC")],
        },
    },
    "PDG": {
        "name": "Paradigm Mall",
        "city": "Petaling Jaya",
        "tag": "LDP Highway • Fast AC/DC Hub",
        "levels": {
            "B1": "Basement 1 - Tesco / Lotus's & Food",
            "B2": "Basement 2 - GSC Cinema & Escape",
        },
        "reg_count": 6,
        "reg_fee": 4.00,
        "ev_fee": 8.00,
        "ev": {
            "B1": [("PDG-B1-EV01", "60kW DC"), ("PDG-B1-EV02", "22kW AC")],
            "B2": [("PDG-B2-EV01", "11kW AC"), ("PDG-B2-EV02", "7kW AC")],
        },
    },
}

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS reservations ("
        "bay_id TEXT PRIMARY KEY, status TEXT, reserved_until REAL, "
        "reserved_plate TEXT, gate_verified INTEGER, payment_method TEXT)"
    )
    conn.commit()
    conn.close()

def save_bay_db(bid: str, b: dict):
    conn = sqlite3.connect(DB_PATH)
    if b["reserved_plate"] or b["status"] in ("RESERVED", "ALERT"):
        conn.execute(
            "REPLACE INTO reservations VALUES (?, ?, ?, ?, ?, ?)",
            (bid, b["status"], b["reserved_until"], b["reserved_plate"], int(b["gate_verified"]), b["payment_method"])
        )
    else:
        conn.execute("DELETE FROM reservations WHERE bay_id = ?", (bid,))
    conn.commit()
    conn.close()

bays = {}
for m_id, m_cfg in MALLS.items():
    for lvl in m_cfg["levels"]:
        for i in range(1, m_cfg["reg_count"] + 1):
            bid = f"{m_id}-{lvl}-A{i:02d}"
            bays[bid] = {
                "mall": m_id, "level": lvl, "is_ev": False, "power": None, "fee_rm": m_cfg["reg_fee"],
                "status": "AVAILABLE", "pending_status": None, "pending_since": None,
                "last_seen": time.time(), "reserved_until": None,
                "reserved_plate": None, "gate_verified": False, "payment_method": None,
            }
        for bid, power in m_cfg["ev"].get(lvl, []):
            bays[bid] = {
                "mall": m_id, "level": lvl, "is_ev": True, "power": power, "fee_rm": m_cfg["ev_fee"],
                "status": "AVAILABLE", "pending_status": None, "pending_since": None,
                "last_seen": time.time(), "reserved_until": None,
                "reserved_plate": None, "gate_verified": False, "payment_method": None,
            }

def load_db_into_bays():
    init_db()
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("SELECT bay_id, status, reserved_until, reserved_plate, gate_verified, payment_method FROM reservations").fetchall()
    conn.close()
    now = time.time()
    for bid, st, r_until, plate, g_ver, pay_m in rows:
        if bid in bays:
            if st == "RESERVED" and r_until and now >= r_until:
                save_bay_db(bid, {"reserved_plate": None, "status": "AVAILABLE"})
                continue
            bays[bid]["status"] = st
            bays[bid]["reserved_until"] = r_until
            bays[bid]["reserved_plate"] = plate
            bays[bid]["gate_verified"] = bool(g_ver)
            bays[bid]["payment_method"] = pay_m

load_db_into_bays()
security_alerts: list[dict] = []
sim_override: dict[str, float] = {}

class SensorReading(BaseModel):
    bay_id: str
    distance_cm: float

class GateScan(BaseModel):
    plate: str

class ReserveRequest(BaseModel):
    plate: str
    payment_method: str = "Touch 'n Go eWallet"

def normalize_plate(plate: str) -> str:
    return "".join(plate.upper().split())

def clear_reservation_data(bid: str, b: dict):
    b["reserved_until"] = None
    b["reserved_plate"] = None
    b["gate_verified"] = False
    b["payment_method"] = None
    save_bay_db(bid, b)

async def send_phone_alert(title: str, message: str):
    try:
        url = f"https://ntfy.sh/{NTFY_TOPIC}"
        async with httpx.AsyncClient() as client:
            await client.post(
                url,
                content=message.encode("utf-8"),
                headers={
                    "Title": title,
                    "Priority": "urgent",
                    "Tags": "rotating_light,car",
                },
            )
    except Exception as e:
        print("Push notification failed:", e)

def trigger_security_alert(bay_id: str, expected_plate: str):
    for a in security_alerts:
        if a["bay_id"] == bay_id:
            return
    mall_code = bays[bay_id]["mall"] if bay_id in bays else ""
    mall_name = MALLS[mall_code]["name"] if mall_code in MALLS else "Mall"
    msg = f"[{mall_name}] Unauthorized car in {bay_id}! Reserved for {expected_plate} (has NOT passed entry gate)."
    security_alerts.insert(0, {
        "id": f"{bay_id}-{int(time.time())}",
        "bay_id": bay_id,
        "expected_plate": expected_plate,
        "time": time.strftime("%I:%M:%S %p"),
        "msg": msg
    })
    asyncio.create_task(send_phone_alert(f"Intruder @ {mall_name} ({bay_id})", msg))

def get_snapshot():
    now = time.time()
    out = {}
    for bid, b in bays.items():
        if b["status"] == "RESERVED" and b["reserved_until"] and now >= b["reserved_until"]:
            b["status"] = "AVAILABLE"
            clear_reservation_data(bid, b)

        st = "OFFLINE" if (now - b["last_seen"]) > OFFLINE_TIMEOUT else b["status"]
        out[bid] = {
            "mall": b["mall"], "level": b["level"], "is_ev": b["is_ev"], "power": b["power"],
            "fee_rm": b["fee_rm"], "status": st,
            "reserved_plate": b["reserved_plate"],
            "gate_verified": b["gate_verified"],
            "payment_method": b["payment_method"],
            "secs_left": max(0, int(b["reserved_until"] - now)) if (b["reserved_until"] and st == "RESERVED") else 0,
        }
    return out

def get_full_state():
    malls_meta = {
        mid: {
            "name": cfg["name"],
            "city": cfg["city"],
            "tag": cfg["tag"],
            "levels": cfg["levels"],
            "reg_fee": cfg["reg_fee"],
            "ev_fee": cfg["ev_fee"],
        }
        for mid, cfg in MALLS.items()
    }
    return {"malls": malls_meta, "bays": get_snapshot(), "alerts": security_alerts}

async def process_reading(bay_id: str, distance_cm: float):
    bay = bays.get(bay_id)
    if not bay:
        return "unknown"
    now = time.time()
    bay["last_seen"] = now
    car_present = distance_cm < 120

    if bay["status"] in ("RESERVED", "ALERT"):
        target = "PRESENT" if car_present else "EMPTY"
        if bay["pending_status"] != target:
            bay["pending_status"] = target
            bay["pending_since"] = now
        elif (now - bay["pending_since"]) >= DEBOUNCE_SECONDS:
            bay["pending_status"] = None
            bay["pending_since"] = None
            if car_present:
                if bay["gate_verified"]:
                    bay["status"] = "OCCUPIED"
                    bay["reserved_until"] = None
                    save_bay_db(bay_id, bay)
                else:
                    if bay["status"] != "ALERT":
                        bay["status"] = "ALERT"
                        save_bay_db(bay_id, bay)
                        trigger_security_alert(bay_id, bay["reserved_plate"] or "UNKNOWN")
            else:
                if bay["status"] == "ALERT":
                    bay["status"] = "RESERVED"
                    save_bay_db(bay_id, bay)
        return bay["status"]

    detected = "OCCUPIED" if car_present else "AVAILABLE"
    if detected == bay["status"]:
        bay["pending_status"] = None
        bay["pending_since"] = None
    else:
        if bay["pending_status"] != detected:
            bay["pending_status"] = detected
            bay["pending_since"] = now
        elif (now - bay["pending_since"]) >= DEBOUNCE_SECONDS:
            bay["status"] = detected
            bay["pending_status"] = None
            bay["pending_since"] = None
            if detected == "AVAILABLE":
                clear_reservation_data(bay_id, bay)
    return bay["status"]

@app.post("/reserve/{bay_id}")
async def reserve_bay(bay_id: str, req: ReserveRequest):
    bay = bays.get(bay_id)
    plate = normalize_plate(req.plate)
    if not bay or bay["status"] != "AVAILABLE" or not plate:
        return {"ok": False, "error": "Bay unavailable or invalid plate"}
    bay["reserved_until"] = time.time() + (RESERVE_MINUTES * 60)
    bay["reserved_plate"] = plate
    bay["gate_verified"] = False
    bay["payment_method"] = req.payment_method
    bay["status"] = "RESERVED"
    bay["pending_status"] = None
    save_bay_db(bay_id, bay)
    return get_full_state()

@app.post("/cancel/{bay_id}")
async def cancel_bay(bay_id: str):
    bay = bays.get(bay_id)
    if bay:
        bay["status"] = "AVAILABLE"
        bay["pending_status"] = None
        sim_override.pop(bay_id, None)
        clear_reservation_data(bay_id, bay)
        security_alerts[:] = [a for a in security_alerts if a["bay_id"] != bay_id]
    return get_full_state()

@app.post("/gate/entry")
async def anpr_gate_entry(scan: GateScan):
    plate = normalize_plate(scan.plate)
    for bid, b in bays.items():
        if b["reserved_plate"] == plate and b["status"] in ("RESERVED", "ALERT"):
            b["gate_verified"] = True
            save_bay_db(bid, b)
    return get_full_state()

@app.post("/alerts/dismiss/{alert_id}")
async def dismiss_alert(alert_id: str):
    security_alerts[:] = [a for a in security_alerts if a["id"] != alert_id]
    return get_full_state()

@app.post("/sim/park/{bay_id}")
async def sim_park(bay_id: str):
    if bay_id in bays:
        sim_override[bay_id] = 55.0
        await process_reading(bay_id, 55.0)
    return get_full_state()

@app.post("/sim/leave/{bay_id}")
async def sim_leave(bay_id: str):
    if bay_id in bays:
        sim_override[bay_id] = 220.0
        await process_reading(bay_id, 220.0)
    return get_full_state()

async def built_in_simulator():
    bay_ids = list(bays.keys())
    target = {bid: (60.0 if random.random() < 0.30 else 220.0) for bid in bay_ids}
    while True:
        await asyncio.sleep(1.0)
        for chosen in random.sample(bay_ids, 3):
            if chosen not in sim_override and bays[chosen]["status"] in ("AVAILABLE", "OCCUPIED"):
                if random.random() < 0.35:
                    target[chosen] = 60.0 if target[chosen] > 120 else 220.0
        for bid in bay_ids:
            if bid in sim_override:
                dist = sim_override[bid]
            elif bays[bid]["status"] in ("RESERVED", "ALERT"):
                dist = 220.0
            else:
                dist = target[bid]
            await process_reading(bid, dist)

@app.on_event("startup")
async def start_sim():
    asyncio.create_task(built_in_simulator())

JS_APP = """
const CSS = `
* { box-sizing: border-box; }
body { font-family: -apple-system, sans-serif; background: #111827; color: #fff; margin: 0; padding: 18px 18px 95px; }
.wrap { max-width: 780px; margin: 0 auto; }
h1 { text-align: center; margin: 0 0 4px; font-size: 25px; }
.sub { text-align: center; color: #9ca3af; margin: 0 0 18px; font-size: 14px; }
.sec-alert { background: #7f1d1d; border: 2px solid #f87171; border-radius: 14px; padding: 14px 16px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.sec-title { font-weight: 800; color: #fecaca; font-size: 13px; text-transform: uppercase; margin: 0 0 4px; }
.sec-msg { font-size: 14px; margin: 0; color: #fff; }
.sec-btn { background: #ef4444; color: #fff; border: 1px solid #fca5a5; border-radius: 10px; padding: 8px 12px; font-weight: bold; cursor: pointer; }
.pin { background: #4c1d95; border: 2px solid #a78bfa; border-radius: 14px; padding: 12px 16px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.pin-tag { background: #111827; color: #facc15; padding: 3px 8px; border-radius: 6px; font-family: monospace; font-weight: bold; font-size: 13px; }
.pay-badge { background: rgba(255,255,255,0.12); color: #e9d5ff; padding: 2px 8px; border-radius: 999px; font-size: 11px; margin-left: 6px; }
.gate-ok { color: #34d399; font-weight: bold; font-size: 12px; }
.gate-wait { color: #fbbf24; font-weight: bold; font-size: 12px; }
.pin-btn { background: #ef4444; color: #fff; border: none; border-radius: 10px; padding: 8px 12px; font-weight: bold; cursor: pointer; }
.list { display: flex; flex-direction: column; gap: 14px; }
.card { background: #1f2937; border: 2px solid #374151; border-radius: 16px; padding: 18px; display: flex; justify-content: space-between; align-items: center; cursor: pointer; gap: 12px; transition: 0.15s; }
.card:hover { border-color: #6366f1; }
.lname { font-size: 20px; font-weight: bold; margin: 0; }
.ldesc { color: #9ca3af; font-size: 13px; margin: 4px 0 0; }
.mtag { display: inline-block; background: #111827; color: #93c5fd; font-size: 11px; padding: 3px 8px; border-radius: 999px; margin-top: 6px; font-weight: 600; }
.badges { display: flex; gap: 14px; flex-shrink: 0; }
.badge { text-align: right; min-width: 72px; margin: 0; }
.bnum { font-size: 21px; font-weight: bold; color: #10b981; }
.bnum.ev { color: #facc15; }
.bnum.full { color: #ef4444; }
.blabel { font-size: 11px; color: #9ca3af; text-transform: uppercase; }
.hidden { display: none !important; }
.back { background: #374151; color: #fff; border: none; border-radius: 12px; padding: 11px 16px; font-size: 15px; font-weight: 600; cursor: pointer; margin-bottom: 14px; }
.dhead { text-align: center; margin-bottom: 16px; }
.dtitle { font-size: 22px; font-weight: bold; margin: 0; }
.dstats { color: #9ca3af; font-size: 15px; margin: 6px 0 0; }
.rnum { color: #10b981; font-weight: bold; }
.enum { color: #facc15; font-weight: bold; }
.stitle { font-size: 13px; text-transform: uppercase; letter-spacing: 1px; color: #9ca3af; margin: 18px 0 10px; font-weight: 700; }
.stitle.ev { color: #facc15; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 12px; }
.bay { padding: 15px 10px; border-radius: 14px; font-weight: bold; text-align: center; transition: 0.2s; }
.bid { font-size: 15px; margin: 0 0 4px; }
.bpwr { display: inline-block; background: rgba(0,0,0,0.35); color: #fde047; padding: 2px 8px; border-radius: 999px; font-size: 11px; margin: 2px 0 6px; }
.bplate { display: inline-block; background: #111827; color: #fff; border: 1px solid rgba(255,255,255,0.25); padding: 2px 8px; border-radius: 6px; font-family: monospace; font-size: 12px; margin: 4px 0; }
.bstat { font-size: 11px; letter-spacing: 1px; margin: 2px 0 0; }
.bhint { font-size: 11px; color: #e5e7eb; margin: 6px 0 0; font-weight: normal; }
.AVAILABLE { background: #059669; border: 2px solid #34d399; cursor: pointer; }
.AVAILABLE.ev-bay { background: #065f46; border: 2px solid #facc15; }
.OCCUPIED { background: #dc2626; border: 2px solid #f87171; opacity: 0.9; }
.RESERVED { background: #6d28d9; border: 2px solid #c4b5fd; }
.ALERT { background: #b91c1c; border: 3px solid #facc15; }
.OFFLINE { background: #374151; border: 2px solid #6b7280; color: #9ca3af; }
.modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,0.8); display: flex; align-items: center; justify-content: center; padding: 16px; z-index: 50; }
.modal { background: #1f2937; border: 2px solid #4b5563; border-radius: 18px; padding: 22px; max-width: 420px; width: 100%; text-align: center; max-height: 92vh; overflow-y: auto; }
.m-price { font-size: 26px; font-weight: bold; color: #facc15; margin: 6px 0 12px; }
.plate-input { width: 100%; padding: 11px; border-radius: 10px; border: 2px solid #6d28d9; background: #111827; color: #fff; font-size: 17px; font-weight: bold; text-align: center; text-transform: uppercase; letter-spacing: 2px; margin-bottom: 14px; }
.pay-label { text-align: left; font-size: 12px; text-transform: uppercase; color: #9ca3af; font-weight: 700; margin: 0 0 8px; }
.pay-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 12px; }
.pay-opt { background: #111827; border: 2px solid #374151; border-radius: 12px; padding: 10px 8px; cursor: pointer; text-align: left; display: flex; align-items: center; gap: 8px; }
.pay-opt.selected { border-color: #a78bfa; background: #2e1065; }
.pay-dot { width: 28px; height: 28px; border-radius: 8px; display: flex; align-items: center; justify-content: center; font-weight: 900; font-size: 11px; flex-shrink: 0; }
.dot-tng { background: #005eb8; color: #fff; }
.dot-mae { background: #ffc600; color: #111; }
.dot-rhb { background: #0067b1; color: #7dd3fc; }
.dot-card { background: #334155; color: #f8fafc; }
.pay-name { font-size: 12px; font-weight: 700; color: #fff; }
.pay-sub { font-size: 10px; color: #9ca3af; }
.card-fields { background: #111827; border: 1px solid #374151; border-radius: 10px; padding: 10px; margin-bottom: 12px; display: flex; flex-direction: column; gap: 8px; }
.card-fields input { background: #1f2937; border: 1px solid #4b5563; color: #fff; padding: 8px 10px; border-radius: 8px; font-size: 13px; width: 100%; }
.card-row { display: flex; gap: 8px; }
.m-btns { display: flex; gap: 10px; margin-top: 14px; }
.m-btns button { flex: 1; padding: 12px; border: none; border-radius: 12px; font-size: 15px; font-weight: bold; cursor: pointer; }
.btn-no { background: #374151; color: #fff; }
.btn-yes { background: #7c3aed; color: #fff; }
.sim-bar { position: fixed; bottom: 0; left: 0; right: 0; background: #0f172a; border-top: 1px solid #334155; padding: 10px 16px; display: flex; justify-content: center; align-items: center; gap: 8px; flex-wrap: wrap; z-index: 40; font-size: 12px; }
.sim-bar input { background: #1e293b; border: 1px solid #475569; color: #fff; padding: 6px 10px; border-radius: 8px; width: 125px; text-transform: uppercase; font-weight: bold; }
.sim-bar button { background: #2563eb; color: #fff; border: none; padding: 7px 11px; border-radius: 8px; font-weight: bold; cursor: pointer; font-size: 12px; }
.sim-bar button.warn { background: #d97706; }
.sim-bar button.good { background: #059669; }
`;
const styleEl = document.createElement("style");
styleEl.textContent = CSS;
document.head.appendChild(styleEl);
function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
        for (const [k, v] of Object.entries(attrs)) {
            if (k === "class") node.className = v;
            else if (k === "text") node.textContent = v;
            else if (k.startsWith("on")) node[k] = v;
            else node.setAttribute(k, v);
        }
    }
    if (children) {
        for (const c of children) {
            if (c) node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
        }
    }
    return node;
}
const alertBox = el("div", { id: "alert-box" });
const pinBox = el("div", { id: "pin-box" });
// View 1: Mall Selection
const mallList = el("div", { id: "mall-list", class: "list" });
const mallView = el("div", { id: "mall-view" }, [
    el("h1", { text: "Mall Smart Parking" }),
    el("p", { class: "sub", text: "Select a Shopping Mall to View Live Bays & EV Chargers" }),
    mallList
]);
// View 2: Levels inside selected Mall
const mallHeaderTitle = el("h1", { text: "Mall Name" });
const mallHeaderSub = el("p", { class: "sub", text: "Select a parking zone or level" });
const levelList = el("div", { id: "level-list", class: "list" });
const levelView = el("div", { id: "level-view", class: "hidden" }, [
    el("button", { class: "back", text: "← Back to All Malls", onclick: () => goMalls() }),
    mallHeaderTitle,
    mallHeaderSub,
    levelList
]);
// View 3: Bays inside selected Level
const detailTitle = el("p", { id: "detail-title", class: "dtitle", text: "Level" });
const regFreeSpan = el("span", { id: "detail-reg-free", class: "rnum", text: "-" });
const evFreeSpan = el("span", { id: "detail-ev-free", class: "enum", text: "-" });
const evTitle = el("p", { class: "stitle ev", text: "EV Charging Bays" });
const regTitle = el("p", { class: "stitle", text: "Standard Parking Bays" });
const evGrid = el("div", { id: "ev-grid", class: "grid" });
const regGrid = el("div", { id: "reg-grid", class: "grid" });
const detailView = el("div", { id: "detail-view", class: "hidden" }, [
    el("button", { class: "back", text: "← Back to Mall Levels", onclick: () => goLevels() }),
    el("div", { class: "dhead" }, [
        detailTitle,
        el("p", { class: "dstats" }, ["Standard: ", regFreeSpan, "  |  EV: ", evFreeSpan])
    ]),
    evTitle,
    evGrid,
    regTitle,
    regGrid
]);
// Checkout Modal
const mTitle = el("h2", { id: "m-title", text: "Reserve Bay", style: "margin:0 0 4px" });
const mDesc = el("p", { id: "m-desc", style: "color:#9ca3af;margin:0;font-size:13px" });
const mPrice = el("p", { id: "m-price", class: "m-price", text: "RM 5.00" });
const plateInput = el("input", { id: "plate-input", class: "plate-input", placeholder: "ENTER PLATE (E.G. VAB1234)" });
const cardNumInput = el("input", { id: "card-num", placeholder: "Card Number (e.g. 4532 •••• 8891)", maxlength: "19" });
const cardExpInput = el("input", { id: "card-exp", placeholder: "MM/YY", maxlength: "5" });
const cardCvvInput = el("input", { id: "card-cvv", placeholder: "CVV", maxlength: "3", type: "password" });
const cardFields = el("div", { id: "card-fields", class: "card-fields hidden" }, [
    cardNumInput,
    el("div", { class: "card-row" }, [cardExpInput, cardCvvInput])
]);
const payOptionsData = [
    { method: "Touch 'n Go eWallet", dot: "TnG", cls: "dot-tng", name: "Touch 'n Go", sub: "eWallet Instant" },
    { method: "MAE by Maybank2u", dot: "MAE", cls: "dot-mae", name: "MAE App", sub: "Maybank2u QR" },
    { method: "RHB Mobile Banking", dot: "RHB", cls: "dot-rhb", name: "RHB Bank", sub: "DuitNow / Online" },
    { method: "Visa / Mastercard", dot: "CARD", cls: "dot-card", name: "Debit / Credit", sub: "Visa / Mastercard" }
];
let selectedPayment = "Touch 'n Go eWallet";
const payOptNodes = payOptionsData.map((p, idx) => {
    const node = el("div", { class: "pay-opt" + (idx === 0 ? " selected" : "") }, [
        el("div", { class: "pay-dot " + p.cls, text: p.dot }),
        el("div", {}, [
            el("div", { class: "pay-name", text: p.name }),
            el("div", { class: "pay-sub", text: p.sub })
        ])
    ]);
    node.onclick = () => {
        payOptNodes.forEach(n => n.classList.remove("selected"));
        node.classList.add("selected");
        selectedPayment = p.method;
        if (selectedPayment === "Visa / Mastercard") cardFields.classList.remove("hidden");
        else cardFields.classList.add("hidden");
    };
    return node;
});
const payBtn = el("button", { id: "pay-btn", class: "btn-yes", text: "Pay & Reserve", onclick: () => confirmBook() });
const modalBg = el("div", { id: "modal", class: "modal-bg hidden" }, [
    el("div", { class: "modal" }, [
        mTitle, mDesc, mPrice, plateInput,
        el("p", { class: "pay-label", text: "Select Payment Method" }),
        el("div", { class: "pay-grid" }, payOptNodes),
        cardFields,
        el("p", { style: "color:#9ca3af;font-size:11px;margin:0", text: "30-minute hold • ANPR entry gate verification included" }),
        el("div", { class: "m-btns" }, [
            el("button", { class: "btn-no", text: "Cancel", onclick: () => closeModal() }),
            payBtn
        ])
    ])
]);
// Hardware Simulator Dock
const simPlate = el("input", { id: "sim-plate", placeholder: "Plate (VAB1234)" });
const simBay = el("input", { id: "sim-bay", placeholder: "Bay (IOI-P1-A01)" });
const simBar = el("div", { class: "sim-bar" }, [
    el("span", { style: "color:#94a3b8;font-weight:bold", text: "Hardware Test:" }),
    simPlate,
    el("button", { class: "good", text: "1. ANPR Gate Scan", onclick: () => simGate() }),
    simBay,
    el("button", { class: "warn", text: "2. Car Parks in Bay", onclick: () => simPark() }),
    el("button", { text: "Car Leaves", onclick: () => simLeave() })
]);
document.body.appendChild(el("div", { class: "wrap" }, [alertBox, pinBox, mallView, levelView, detailView]));
document.body.appendChild(modalBg);
document.body.appendChild(simBar);
let latestData = { malls: {}, bays: {}, alerts: [] };
let selectedMall = null;
let selectedLevel = null;
let pendingBay = null;
function applyState(data) {
    if (data && data.malls && data.bays) {
        latestData = data;
        render();
    }
}
async function postAndRefresh(url, bodyObj) {
    try {
        const opts = { method: "POST" };
        if (bodyObj) {
            opts.headers = { "Content-Type": "application/json" };
            opts.body = JSON.stringify(bodyObj);
        }
        const res = await fetch(url, opts);
        if (res.ok) applyState(await res.json());
    } catch (e) {}
}
async function refreshNow() {
    try {
        const res = await fetch("/state");
        if (res.ok) applyState(await res.json());
    } catch (e) {}
}
function openMall(mid) {
    selectedMall = mid;
    selectedLevel = null;
    mallView.classList.add("hidden");
    detailView.classList.add("hidden");
    levelView.classList.remove("hidden");
    render();
}
function goMalls() {
    selectedMall = null;
    selectedLevel = null;
    levelView.classList.add("hidden");
    detailView.classList.add("hidden");
    mallView.classList.remove("hidden");
    render();
}
function openLevel(lvl) {
    selectedLevel = lvl;
    levelView.classList.add("hidden");
    detailView.classList.remove("hidden");
    render();
}
function goLevels() {
    selectedLevel = null;
    detailView.classList.add("hidden");
    levelView.classList.remove("hidden");
    render();
}
function openBookModal(id, info) {
    pendingBay = id;
    const mallName = (latestData.malls[info.mall] || {}).name || info.mall;
    mTitle.textContent = "Reserve " + id;
    mDesc.textContent = mallName + " • " + (info.is_ev ? ("EV Charger (" + info.power + ")") : "Standard Bay");
    mPrice.textContent = "RM " + info.fee_rm.toFixed(2);
    plateInput.value = "";
    payBtn.disabled = false;
    payBtn.textContent = "Pay & Reserve";
    modalBg.classList.remove("hidden");
    setTimeout(() => plateInput.focus(), 50);
}
function closeModal() {
    pendingBay = null;
    modalBg.classList.add("hidden");
}
async function confirmBook() {
    const plate = plateInput.value.trim();
    if (!pendingBay || !plate) {
        alert("Please enter your vehicle license plate number.");
        return;
    }
    if (selectedPayment === "Visa / Mastercard" && cardNumInput.value.trim().length < 4) {
        alert("Please enter your Debit/Credit card details.");
        return;
    }
    payBtn.disabled = true;
    payBtn.textContent = "Authorizing " + selectedPayment + "...";
    const bookedId = pendingBay;
    await postAndRefresh("/reserve/" + bookedId, { plate, payment_method: selectedPayment });
    simPlate.value = plate.toUpperCase();
    simBay.value = bookedId;
    closeModal();
}
async function cancelBook(id) {
    await postAndRefresh("/cancel/" + id);
}
async function dismissAlert(id) {
    await postAndRefresh("/alerts/dismiss/" + id);
}
async function simGate() {
    const plate = simPlate.value.trim();
    if (!plate) return alert("Enter a plate number to scan at the gate.");
    await postAndRefresh("/gate/entry", { plate });
}
async function simPark() {
    const bay = simBay.value.trim().toUpperCase();
    if (!bay) return alert("Enter a Bay ID (e.g. IOI-P1-A01).");
    await postAndRefresh("/sim/park/" + bay);
    setTimeout(refreshNow, 3200);
}
async function simLeave() {
    const bay = simBay.value.trim().toUpperCase();
    if (!bay) return alert("Enter a Bay ID (e.g. IOI-P1-A01).");
    await postAndRefresh("/sim/leave/" + bay);
    setTimeout(refreshNow, 3200);
}
function fmtTime(s) {
    const m = Math.floor(s / 60);
    const sec = s % 60;
    return m + "m " + (sec < 10 ? "0" : "") + sec + "s";
}
function makeBay(id, info) {
    const shortId = id.replace(info.mall + "-", "");
    const kids = [el("p", { class: "bid", text: shortId })];
    if (info.is_ev) kids.push(el("p", { class: "bpwr", text: "EV " + info.power }));
    if (info.reserved_plate) kids.push(el("div", { class: "bplate", text: info.reserved_plate }));
    kids.push(el("p", { class: "bstat", text: info.status === "ALERT" ? "UNAUTHORIZED" : info.status }));
    let clickHandler = null;
    if (info.status === "AVAILABLE") {
        clickHandler = () => openBookModal(id, info);
        kids.push(el("p", { class: "bhint", text: "Tap to book (RM " + info.fee_rm.toFixed(2) + ")" }));
    } else if (info.status === "RESERVED") {
        const gateTxt = info.gate_verified ? "Gate Cleared" : "Awaiting Gate";
        kids.push(el("p", { class: "bhint", text: gateTxt + " • " + fmtTime(info.secs_left) }));
    } else if (info.status === "OCCUPIED" && info.reserved_plate) {
        kids.push(el("p", { class: "bhint", text: "Verified Parked" }));
    } else if (info.status === "ALERT") {
        kids.push(el("p", { class: "bhint", text: "Security Flagged!" }));
    }
    return el("div", { class: "bay " + info.status + (info.is_ev ? " ev-bay" : ""), onclick: clickHandler }, kids);
}
function render() {
    const { malls, bays, alerts } = latestData;
    if (!malls || !bays) return;
    alertBox.innerHTML = "";
    for (const a of (alerts || [])) {
        alertBox.appendChild(el("div", { class: "sec-alert" }, [
            el("div", {}, [
                el("p", { class: "sec-title", text: "SECURITY ALERT • " + a.time }),
                el("p", { class: "sec-msg", text: a.msg })
            ]),
            el("button", { class: "sec-btn", text: "Acknowledge", onclick: () => dismissAlert(a.id) })
        ]));
    }
    pinBox.innerHTML = "";
    const activeBays = Object.entries(bays).filter(([, b]) => b.reserved_plate);
    for (const [rid, rinfo] of activeBays) {
        const mName = (malls[rinfo.mall] || {}).name || rinfo.mall;
        const leftKids = [
            el("span", { class: "pin-tag", text: rinfo.reserved_plate }),
            "  " + mName + " (" + rid + ")"
        ];
        if (rinfo.payment_method) {
            leftKids.push(el("span", { class: "pay-badge", text: "Paid: " + rinfo.payment_method }));
        }
        leftKids.push(el("br"));
        if (rinfo.status === "OCCUPIED") {
            leftKids.push(el("span", { class: "gate-ok", text: "PARKED & VERIFIED" }));
        } else if (rinfo.status === "ALERT") {
            leftKids.push(el("span", { class: "gate-wait", text: "BAY INTRUSION DETECTED" }));
        } else if (rinfo.gate_verified) {
            leftKids.push(el("span", { class: "gate-ok", text: "Passed Entry Gate (" + fmtTime(rinfo.secs_left) + ")" }));
        } else {
            leftKids.push(el("span", { class: "gate-wait", text: "Not at Gate Yet (" + fmtTime(rinfo.secs_left) + ")" }));
        }
        pinBox.appendChild(el("div", { class: "pin" }, [
            el("div", {}, leftKids),
            el("button", { class: "pin-btn", text: "End / Release", onclick: () => cancelBook(rid) })
        ]));
    }
    if (!selectedMall) {
        mallList.innerHTML = "";
        for (const [mid, mcfg] of Object.entries(malls)) {
            const all = Object.entries(bays).filter(([, b]) => b.mall === mid);
            const reg = all.filter(([, b]) => !b.is_ev);
            const ev = all.filter(([, b]) => b.is_ev);
            const rFree = reg.filter(([, b]) => b.status === "AVAILABLE").length;
            const eFree = ev.filter(([, b]) => b.status === "AVAILABLE").length;
            mallList.appendChild(el("div", { class: "card", onclick: () => openMall(mid) }, [
                el("div", {}, [
                    el("p", { class: "lname", text: mcfg.name }),
                    el("p", { class: "ldesc", text: mcfg.city + " • " + Object.keys(mcfg.levels).length + " Parking Zones" }),
                    el("span", { class: "mtag", text: mcfg.tag })
                ]),
                el("div", { class: "badges" }, [
                    el("p", { class: "badge" }, [
                        el("span", { class: "bnum ev" + (eFree === 0 ? " full" : ""), text: "EV " + eFree + "/" + ev.length }),
                        el("br"),
                        el("span", { class: "blabel", text: "EV Ports" })
                    ]),
                    el("p", { class: "badge" }, [
                        el("span", { class: "bnum" + (rFree === 0 ? " full" : ""), text: rFree + "/" + reg.length }),
                        el("br"),
                        el("span", { class: "blabel", text: "Standard >" })
                    ])
                ])
            ]));
        }
    } else if (!selectedLevel) {
        const mcfg = malls[selectedMall];
        mallHeaderTitle.textContent = mcfg.name;
        mallHeaderSub.textContent = mcfg.city + " • Tap a zone to view bays";
        levelList.innerHTML = "";
        for (const [lvl, desc] of Object.entries(mcfg.levels)) {
            const all = Object.entries(bays).filter(([, b]) => b.mall === selectedMall && b.level === lvl);
            const reg = all.filter(([, b]) => !b.is_ev);
            const ev = all.filter(([, b]) => b.is_ev);
            const rFree = reg.filter(([, b]) => b.status === "AVAILABLE").length;
            const eFree = ev.filter(([, b]) => b.status === "AVAILABLE").length;
            levelList.appendChild(el("div", { class: "card", onclick: () => openLevel(lvl) }, [
                el("div", {}, [
                    el("p", { class: "lname", text: "Zone " + lvl }),
                    el("p", { class: "ldesc", text: desc })
                ]),
                el("div", { class: "badges" }, [
                    el("p", { class: "badge" }, [
                        el("span", { class: "bnum ev" + (eFree === 0 ? " full" : ""), text: "EV " + eFree + "/" + ev.length }),
                        el("br"),
                        el("span", { class: "blabel", text: "EV Ports" })
                    ]),
                    el("p", { class: "badge" }, [
                        el("span", { class: "bnum" + (rFree === 0 ? " full" : ""), text: rFree + "/" + reg.length }),
                        el("br"),
                        el("span", { class: "blabel", text: "Standard >" })
                    ])
                ])
            ]));
        }
    } else {
        const mcfg = malls[selectedMall];
        detailTitle.textContent = mcfg.name + " • " + mcfg.levels[selectedLevel];
        evTitle.textContent = "EV Charging Bays (RM " + mcfg.ev_fee.toFixed(2) + " Hold)";
        regTitle.textContent = "Standard Parking Bays (RM " + mcfg.reg_fee.toFixed(2) + " Hold)";
        const all = Object.entries(bays).filter(([, b]) => b.mall === selectedMall && b.level === selectedLevel);
        const reg = all.filter(([, b]) => !b.is_ev);
        const ev = all.filter(([, b]) => b.is_ev);
        const rFree = reg.filter(([, b]) => b.status === "AVAILABLE").length;
        const eFree = ev.filter(([, b]) => b.status === "AVAILABLE").length;
        regFreeSpan.textContent = rFree + " / " + reg.length;
        evFreeSpan.textContent = eFree + " / " + ev.length;
        evGrid.innerHTML = "";
        regGrid.innerHTML = "";
        for (const [id, info] of ev) evGrid.appendChild(makeBay(id, info));
        for (const [id, info] of reg) regGrid.appendChild(makeBay(id, info));
    }
}
setInterval(() => {
    let changed = false;
    for (const b of Object.values(latestData.bays || {})) {
        if (b.status === "RESERVED" && b.secs_left > 0) {
            b.secs_left -= 1;
            changed = true;
        }
    }
    if (changed) render();
}, 1000);
setInterval(refreshNow, 1500);
refreshNow();
"""

@app.get("/", response_class=HTMLResponse)
async def dashboard():
    return (
        "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Mall Smart Parking</title></head><body><script>" + JS_APP + "</script></body></html>"
    )

@app.get("/state")
async def get_state():
    return get_full_state()

@app.get("/spots")
async def get_spots():
    return get_snapshot()

@app.post("/sensor")
async def ingest(reading: SensorReading):
    confirmed = await process_reading(reading.bay_id, reading.distance_cm)
    if confirmed == "unknown":
        return {"error": "unknown bay"}
    return {"bay_id": reading.bay_id, "confirmed": confirmed}
