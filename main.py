from fastapi import FastAPI, WebSocket
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import asyncio, random, time, httpx

app = FastAPI()

# CHANGE THIS to the exact topic name you subscribed to in the ntfy app on your phone:
NTFY_TOPIC = "mall-parking-guard-1188"

DEBOUNCE_SECONDS = 3.0
OFFLINE_TIMEOUT = 15.0
RESERVE_MINUTES = 30

LEVELS = {
    "B1": "Basement 1 - Main Atrium",
    "B2": "Basement 2 - Supermarket & Food Court",
    "B3": "Basement 3 - Cinema & West Wing",
}

EV_CONFIG = {
    "B1": [("B1-EV01", "120kW DC"), ("B1-EV02", "60kW DC"), ("B1-EV03", "22kW AC")],
    "B2": [("B2-EV01", "22kW AC"), ("B2-EV02", "22kW AC"), ("B2-EV03", "11kW AC")],
    "B3": [("B3-EV01", "11kW AC"), ("B3-EV02", "7kW AC")],
}

bays = {}
for lvl in LEVELS:
    for i in range(1, 10):
        bays[f"{lvl}-A{i:02d}"] = {
            "level": lvl, "is_ev": False, "power": None, "fee_rm": 5.00,
            "status": "AVAILABLE", "pending_status": None, "pending_since": None,
            "last_seen": time.time(), "reserved_until": None,
            "reserved_plate": None, "gate_verified": False, "payment_method": None,
        }
    for bid, power in EV_CONFIG[lvl]:
        bays[bid] = {
            "level": lvl, "is_ev": True, "power": power, "fee_rm": 8.00,
            "status": "AVAILABLE", "pending_status": None, "pending_since": None,
            "last_seen": time.time(), "reserved_until": None,
            "reserved_plate": None, "gate_verified": False, "payment_method": None,
        }

security_alerts: list[dict] = []
clients: list[WebSocket] = []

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

def clear_reservation_data(b: dict):
    b["reserved_until"] = None
    b["reserved_plate"] = None
    b["gate_verified"] = False
    b["payment_method"] = None

async def send_phone_alert(title: str, message: str):
    try:
        async with httpx.AsyncClient() as client:
            await client.post(
                f"https://ntfy.sh/{NTFY_TOPIC}",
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
    msg = f"Unauthorized car in {bay_id}! Reserved for {expected_plate} (has NOT passed entry gate)."
    security_alerts.insert(0, {
        "id": f"{bay_id}-{int(time.time())}",
        "bay_id": bay_id,
        "expected_plate": expected_plate,
        "time": time.strftime("%I:%M:%S %p"),
        "msg": msg
    })
    asyncio.create_task(
        send_phone_alert(f"Intruder in Bay {bay_id}", msg)
    )

def get_snapshot():
    now = time.time()
    out = {}
    for bid, b in bays.items():
        if b["status"] == "RESERVED" and b["reserved_until"] and now >= b["reserved_until"]:
            clear_reservation_data(b)
            b["status"] = "AVAILABLE"

        if (now - b["last_seen"]) > OFFLINE_TIMEOUT:
            st = "OFFLINE"
        else:
            st = b["status"]

        out[bid] = {
            "level": b["level"], "is_ev": b["is_ev"], "power": b["power"],
            "fee_rm": b["fee_rm"], "status": st,
            "reserved_plate": b["reserved_plate"],
            "gate_verified": b["gate_verified"],
            "payment_method": b["payment_method"],
            "secs_left": max(0, int(b["reserved_until"] - now)) if (b["reserved_until"] and st == "RESERVED") else 0,
        }
    return out

async def broadcast():
    payload = {"levels": LEVELS, "bays": get_snapshot(), "alerts": security_alerts}
    for ws in list(clients):
        try:
            await ws.send_json(payload)
        except Exception:
            if ws in clients:
                clients.remove(ws)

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
                else:
                    if bay["status"] != "ALERT":
                        bay["status"] = "ALERT"
                        trigger_security_alert(bay_id, bay["reserved_plate"] or "UNKNOWN")
                await broadcast()
            else:
                if bay["status"] == "ALERT":
                    bay["status"] = "RESERVED"
                    await broadcast()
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
                clear_reservation_data(bay)
            await broadcast()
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
    await broadcast()
    return {"ok": True}

@app.post("/cancel/{bay_id}")
async def cancel_bay(bay_id: str):
    bay = bays.get(bay_id)
    if bay:
        clear_reservation_data(bay)
        bay["status"] = "AVAILABLE"
        bay["pending_status"] = None
        security_alerts[:] = [a for a in security_alerts if a["bay_id"] != bay_id]
        await broadcast()
    return {"ok": True}

@app.post("/gate/entry")
async def anpr_gate_entry(scan: GateScan):
    plate = normalize_plate(scan.plate)
    matched_bays = []
    for bid, b in bays.items():
        if b["reserved_plate"] == plate and b["status"] in ("RESERVED", "ALERT"):
            b["gate_verified"] = True
            matched_bays.append(bid)
    if matched_bays:
        await broadcast()
        return {"ok": True, "matched_bays": matched_bays, "message": f"Gate opened for {plate}"}
    return {"ok": True, "matched_bays": [], "message": f"Walk-in entry logged for {plate}"}

@app.post("/alerts/dismiss/{alert_id}")
async def dismiss_alert(alert_id: str):
    security_alerts[:] = [a for a in security_alerts if a["id"] != alert_id]
    await broadcast()
    return {"ok": True}

sim_override: dict[str, float] = {}

@app.post("/sim/park/{bay_id}")
async def sim_park(bay_id: str):
    if bay_id in bays:
        sim_override[bay_id] = 55.0
    return {"ok": True}

@app.post("/sim/leave/{bay_id}")
async def sim_leave(bay_id: str):
    if bay_id in bays:
        sim_override[bay_id] = 220.0
    return {"ok": True}

async def built_in_simulator():
    bay_ids = list(bays.keys())
    target = {bid: (60.0 if random.random() < 0.30 else 220.0) for bid in bay_ids}
    while True:
        await asyncio.sleep(1.0)
        for chosen in random.sample(bay_ids, 2):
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
        if clients:
            await broadcast()

@app.on_event("startup")
async def start_sim():
    asyncio.create_task(built_in_simulator())

HTML_PAGE = """<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mall Smart Parking + ANPR Security</title>
<style>
* { box-sizing: border-box; }
body { font-family: -apple-system, sans-serif; background: #111827; color: #fff; margin: 0; padding: 18px 18px 90px; }
.wrap { max-width: 780px; margin: 0 auto; }
h1 { text-align: center; margin: 0 0 4px; font-size: 25px; }
.sub { text-align: center; color: #9ca3af; margin: 0 0 18px; font-size: 14px; }

.sec-alert { background: #7f1d1d; border: 2px solid #f87171; border-radius: 14px; padding: 14px 16px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; gap: 12px; animation: pulse 1.5s infinite; }
@keyframes pulse { 0%, 100% { border-color: #f87171; } 50% { border-color: #facc15; } }
.sec-title { font-weight: 800; color: #fecaca; font-size: 13px; text-transform: uppercase; letter-spacing: 0.5px; margin: 0 0 4px; }
.sec-msg { font-size: 14px; margin: 0; color: #fff; }
.sec-btn { background: #ef4444; color: #fff; border: 1px solid #fca5a5; border-radius: 10px; padding: 8px 12px; font-weight: bold; cursor: pointer; white-space: nowrap; }
.pin { background: #4c1d95; border: 2px solid #a78bfa; border-radius: 14px; padding: 12px 16px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.pin-tag { background: #111827; color: #facc15; padding: 3px 8px; border-radius: 6px; font-family: monospace; font-weight: bold; font-size: 13px; }
.pay-badge { background: rgba(255,255,255,0.12); color: #e9d5ff; padding: 2px 8px; border-radius: 999px; font-size: 11px; margin-left: 6px; }
.gate-ok { color: #34d399; font-weight: bold; font-size: 12px; }
.gate-wait { color: #fbbf24; font-weight: bold; font-size: 12px; }
.pin-btn { background: #ef4444; color: #fff; border: none; border-radius: 10px; padding: 8px 12px; font-weight: bold; cursor: pointer; }
.list { display: flex; flex-direction: column; gap: 14px; }
.card { background: #1f2937; border: 2px solid #374151; border-radius: 16px; padding: 18px; display: flex; justify-content: space-between; align-items: center; cursor: pointer; gap: 12px; }
.lname { font-size: 21px; font-weight: bold; margin: 0; }
.ldesc { color: #9ca3af; font-size: 13px; margin: 4px 0 0; }
.badges { display: flex; gap: 14px; }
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
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }
.bay { padding: 15px 10px; border-radius: 14px; font-weight: bold; text-align: center; transition: 0.25s; }
.bid { font-size: 17px; margin: 0 0 4px; }
.bpwr { display: inline-block; background: rgba(0,0,0,0.35); color: #fde047; padding: 2px 8px; border-radius: 999px; font-size: 11px; margin: 2px 0 6px; }
.bplate { display: inline-block; background: #111827; color: #fff; border: 1px solid rgba(255,255,255,0.25); padding: 2px 8px; border-radius: 6px; font-family: monospace; font-size: 12px; margin: 4px 0; }
.bstat { font-size: 11px; letter-spacing: 1px; margin: 2px 0 0; }
.bhint { font-size: 11px; color: #e5e7eb; margin: 6px 0 0; font-weight: normal; }
.AVAILABLE { background: #059669; border: 2px solid #34d399; cursor: pointer; }
.AVAILABLE.ev-bay { background: #065f46; border: 2px solid #facc15; }
.OCCUPIED { background: #dc2626; border: 2px solid #f87171; opacity: 0.9; }
.RESERVED { background: #6d28d9; border: 2px solid #c4b5fd; }
.ALERT { background: #b91c1c; border: 3px solid #facc15; box-shadow: 0 0 15px rgba(250, 204, 21, 0.5); }
.OFFLINE { background: #374151; border: 2px solid #6b7280; color: #9ca3af; }
.modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,0.8); display: flex; align-items: center; justify-content: center; padding: 16px; z-index: 50; }
.modal { background: #1f2937; border: 2px solid #4b5563; border-radius: 18px; padding: 22px; max-width: 420px; width: 100%; text-align: center; max-height: 92vh; overflow-y: auto; }
.m-price { font-size: 26px; font-weight: bold; color: #facc15; margin: 6px 0 12px; }
.plate-input { width: 100%; padding: 11px; border-radius: 10px; border: 2px solid #6d28d9; background: #111827; color: #fff; font-size: 17px; font-weight: bold; text-align: center; text-transform: uppercase; letter-spacing: 2px; margin-bottom: 14px; }
.pay-label { text-align: left; font-size: 12px; text-transform: uppercase; letter-spacing: 0.5px; color: #9ca3af; font-weight: 700; margin: 0 0 8px; }
.pay-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 12px; }
.pay-opt { background: #111827; border: 2px solid #374151; border-radius: 12px; padding: 10px 8px; cursor: pointer; text-align: left; display: flex; align-items: center; gap: 8px; transition: 0.15s; }
.pay-opt.selected { border-color: #a78bfa; background: #2e1065; }
.pay-dot { width: 28px; height: 28px; border-radius: 8px; display: flex; align-items: center; justify-content: center; font-weight: 900; font-size: 11px; flex-shrink: 0; }
.dot-tng { background: #005eb8; color: #fff; }
.dot-mae { background: #ffc600; color: #111; }
.dot-rhb { background: #0067b1; color: #7dd3fc; }
.dot-card { background: #334155; color: #f8fafc; }
.pay-name { font-size: 12px; font-weight: 700; color: #fff; line-height: 1.2; }
.pay-sub { font-size: 10px; color: #9ca3af; }
.card-fields { background: #111827; border: 1px solid #374151; border-radius: 10px; padding: 10px; margin-bottom: 12px; display: flex; flex-direction: column; gap: 8px; }
.card-fields input { background: #1f2937; border: 1px solid #4b5563; color: #fff; padding: 8px 10px; border-radius: 8px; font-size: 13px; width: 100%; }
.card-row { display: flex; gap: 8px; }
.m-btns { display: flex; gap: 10px; margin-top: 14px; }
.m-btns button { flex: 1; padding: 12px; border: none; border-radius: 12px; font-size: 15px; font-weight: bold; cursor: pointer; }
.btn-no { background: #374151; color: #fff; }
.btn-yes { background: #7c3aed; color: #fff; }
.btn-yes:disabled { opacity: 0.6; cursor: wait; }
.sim-bar { position: fixed; bottom: 0; left: 0; right: 0; background: #0f172a; border-top: 1px solid #334155; padding: 10px 16px; display: flex; justify-content: center; align-items: center; gap: 8px; flex-wrap: wrap; z-index: 40; font-size: 12px; }
.sim-bar input { background: #1e293b; border: 1px solid #475569; color: #fff; padding: 6px 10px; border-radius: 8px; width: 110px; text-transform: uppercase; font-weight: bold; }
.sim-bar button { background: #2563eb; color: #fff; border: none; padding: 7px 11px; border-radius: 8px; font-weight: bold; cursor: pointer; font-size: 12px; }
.sim-bar button.warn { background: #d97706; }
.sim-bar button.good { background: #059669; }
</style>
</head>
<body>
<main class="wrap">
<h1>Mall Smart Parking</h1>
<p class="sub">ANPR Plate-Linked Reservations &amp; Security Monitoring</p>
<section id="alert-box"></section>
<section id="pin-box"></section>
<section id="home-view">
<section class="list" id="level-list"></section>
</section>
<section id="detail-view" class="hidden">
<button class="back" onclick="goHome()">&larr; Back to All Levels</button>
<header class="dhead">
<p class="dtitle" id="detail-title">Level B1</p>
<p class="dstats">Standard: <span class="rnum" id="detail-reg-free">-</span> &nbsp;|&nbsp; &#9889; EV: <span class="enum" id="detail-ev-free">-</span></p>
</header>
<p class="stitle ev">&#9889; EV Charging Bays (RM 8.00 Hold)</p>
<section class="grid" id="ev-grid"></section>
<p class="stitle">Standard Parking Bays (RM 5.00 Hold)</p>
<section class="grid" id="reg-grid"></section>
</section>
</main>

<section id="modal" class="modal-bg hidden">
<article class="modal">
<h2 id="m-title" style="margin:0 0 8px">Reserve Bay</h2>
<p id="m-desc" style="color:#9ca3af;margin:0;font-size:14px"></p>
<p class="m-price" id="m-price">RM 5.00</p>
<input id="plate-input" class="plate-input" placeholder="ABC 1234" />
<p class="pay-label">Select Payment Method</p>
<section class="pay-grid">
<div class="pay-opt selected" data-method="Touch 'n Go eWallet" onclick="selectPay(this)">
<div class="pay-dot dot-tng">TnG</div>
<div><div class="pay-name">Touch 'n Go</div><div class="pay-sub">eWallet Instant</div></div>
</div>
<div class="pay-opt" data-method="MAE App" onclick="selectPay(this)">
<div class="pay-dot dot-mae">MAE</div>
<div><div class="pay-name">MAE App</div><div class="pay-sub">Maybank2u QR</div></div>
</div>
<div class="pay-opt" data-method="RHB Bank" onclick="selectPay(this)">
<div class="pay-dot dot-rhb">RHB</div>
<div><div class="pay-name">RHB Bank</div><div class="pay-sub">DuitNow / Online</div></div>
</div>
<div class="pay-opt" data-method="Visa / Mastercard" onclick="selectPay(this)">
<div class="pay-dot dot-card">&#128179;</div>
<div><div class="pay-name">Debit / Credit</div><div class="pay-sub">Visa / Mastercard</div></div>
</div>
</section>
<section id="card-fields" class="card-fields hidden">
<input id="card-num" placeholder="Card Number (e.g. 4242 •••• •••• 4242)" />
<div class="card-row">
<input id="card-exp" placeholder="MM/YY" />
<input id="card-cvv" placeholder="CVV" />
</div>
</section>
<p style="color:#d1d5db;font-size:13px;margin:0">30-minute hold &bull; ANPR entry gate verification included</p>
<section class="m-btns">
<button class="btn-no" onclick="closeModal()">Cancel</button>
<button id="pay-btn" class="btn-yes" onclick="confirmBook()">Pay &amp; Reserve</button>
</section>
</article>
</section>

<section class="sim-bar">
<span>Hardware Test:</span>
<input id="sim-plate" placeholder="PLATE" />
<button onclick="simGate()">1. ANPR Gate Scan</button>
<input id="sim-bay" placeholder="B1-A01" />
<button class="warn" onclick="simPark()">2. Car Parks in Bay</button>
<button class="good" onclick="simLeave()">Car Leaves</button>
</section>

<script>
let latestData = { levels: {}, bays: {}, alerts: [] };
let selectedLevel = null;
let pendingBay = null;
let selectedPayment = "Touch 'n Go eWallet";
function selectPay(el) {
    document.querySelectorAll(".pay-opt").forEach(opt => opt.classList.remove("selected"));
    el.classList.add("selected");
    selectedPayment = el.getAttribute("data-method");
    const cardBox = document.getElementById("card-fields");
    if (selectedPayment === "Visa / Mastercard") {
        cardBox.classList.remove("hidden");
    } else {
        cardBox.classList.add("hidden");
    }
}
function openLevel(lvl) {
    selectedLevel = lvl;
    document.getElementById("home-view").classList.add("hidden");
    document.getElementById("detail-view").classList.remove("hidden");
    render();
}
function goHome() {
    selectedLevel = null;
    document.getElementById("detail-view").classList.add("hidden");
    document.getElementById("home-view").classList.remove("hidden");
    render();
}
function openBookModal(id, info) {
    pendingBay = id;
    document.getElementById("m-title").textContent = "Reserve " + id;
    document.getElementById("m-desc").textContent = info.is_ev ? ("EV Charger (" + info.power + ") - Level " + info.level) : ("Standard Bay - Level " + info.level);
    document.getElementById("m-price").textContent = "RM " + info.fee_rm.toFixed(2);
    document.getElementById("plate-input").value = "";
    const btn = document.getElementById("pay-btn");
    btn.disabled = false;
    btn.textContent = "Pay & Reserve";
    document.getElementById("modal").classList.remove("hidden");
    setTimeout(() => document.getElementById("plate-input").focus(), 50);
}
function closeModal() {
    pendingBay = null;
    document.getElementById("modal").classList.add("hidden");
}
async function confirmBook() {
    const plate = document.getElementById("plate-input").value.trim();
    if (!pendingBay || !plate) {
        alert("Please enter your vehicle license plate number.");
        return;
    }
    if (selectedPayment === "Visa / Mastercard") {
        const cnum = document.getElementById("card-num").value.trim();
        if (cnum.length < 4) {
            alert("Please enter your Debit/Credit card details.");
            return;
        }
    }
    const btn = document.getElementById("pay-btn");
    btn.disabled = true;
    btn.textContent = "Authorizing " + selectedPayment + "...";
    await new Promise(r => setTimeout(r, 1100));
    const bookedId = pendingBay;
    await fetch("/reserve/" + bookedId, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plate, payment_method: selectedPayment })
    });
    document.getElementById("sim-plate").value = plate.toUpperCase();
    document.getElementById("sim-bay").value = bookedId;
    closeModal();
}
async function cancelBook(id) {
    await fetch("/cancel/" + id, { method: "POST" });
}
async function dismissAlert(id) {
    await fetch("/alerts/dismiss/" + id, { method: "POST" });
}
async function simGate() {
    const plate = document.getElementById("sim-plate").value.trim();
    if (!plate) return alert("Enter a plate number to scan at the gate.");
    await fetch("/gate/entry", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plate })
    });
}
async function simPark() {
    const bay = document.getElementById("sim-bay").value.trim().toUpperCase();
    if (!bay) return alert("Enter a Bay ID (e.g. B1-A01).");
    await fetch("/sim/park/" + bay, { method: "POST" });
}
async function simLeave() {
    const bay = document.getElementById("sim-bay").value.trim().toUpperCase();
    if (!bay) return alert("Enter a Bay ID (e.g. B1-A01).");
    await fetch("/sim/leave/" + bay, { method: "POST" });
}
function fmtTime(s) {
    const m = Math.floor(s / 60);
    const sec = s % 60;
    return m + "m " + (sec < 10 ? "0" : "") + sec + "s";
}
function makeNode(tag, cls, txt) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (txt !== undefined) el.textContent = txt;
    return el;
}
function makeBay(id, info) {
    const el = makeNode("article", "bay " + info.status + (info.is_ev ? " ev-bay" : ""));
    el.appendChild(makeNode("p", "bid", id));
    if (info.is_ev) el.appendChild(makeNode("p", "bpwr", "EV " + info.power));
    if (info.reserved_plate) {
        el.appendChild(makeNode("div", "bplate", info.reserved_plate));
    }
    el.appendChild(makeNode("p", "bstat", info.status === "ALERT" ? "UNAUTHORIZED" : info.status));
    if (info.status === "AVAILABLE") {
        el.onclick = () => openBookModal(id, info);
        el.appendChild(makeNode("p", "bhint", "Tap to book (RM " + info.fee_rm.toFixed(2) + ")"));
    } else if (info.status === "RESERVED") {
        const gateTxt = info.gate_verified ? "Gate Cleared" : "Awaiting Gate Entry";
        el.appendChild(makeNode("p", "bhint", gateTxt + " • " + fmtTime(info.secs_left)));
    } else if (info.status === "OCCUPIED" && info.reserved_plate) {
        el.appendChild(makeNode("p", "bhint", "Verified Parked"));
    } else if (info.status === "ALERT") {
        el.appendChild(makeNode("p", "bhint", "Security Flagged!"));
    }
    return el;
}
function render() {
    const { levels, bays, alerts } = latestData;
    if (!levels || !bays) return;
    const alertBox = document.getElementById("alert-box");
    alertBox.innerHTML = "";
    for (const a of (alerts || [])) {
        const card = makeNode("div", "sec-alert");
        const left = makeNode("div");
        left.appendChild(makeNode("p", "sec-title", "SECURITY ALERT • " + a.time));
        left.appendChild(makeNode("p", "sec-msg", a.msg));
        const btn = makeNode("button", "sec-btn", "Acknowledge");
        btn.onclick = () => dismissAlert(a.id);
        card.appendChild(left);
        card.appendChild(btn);
        alertBox.appendChild(card);
    }
    const pinBox = document.getElementById("pin-box");
    pinBox.innerHTML = "";
    const activeBays = Object.entries(bays).filter(([, b]) => b.reserved_plate);
    for (const [rid, rinfo] of activeBays) {
        const pin = makeNode("div", "pin");
        const infoDiv = makeNode("div");
        infoDiv.appendChild(makeNode("span", "pin-tag", rinfo.reserved_plate));
        infoDiv.appendChild(makeNode("span", "", "  Bay " + rid));
        if (rinfo.payment_method) {
            infoDiv.appendChild(makeNode("span", "pay-badge", "Paid: " + rinfo.payment_method));
        }
        infoDiv.appendChild(document.createElement("br"));
        if (rinfo.status === "OCCUPIED") {
            infoDiv.appendChild(makeNode("span", "gate-ok", "PARKED & VERIFIED"));
        } else if (rinfo.status === "ALERT") {
            infoDiv.appendChild(makeNode("span", "gate-wait", "BAY INTRUSION DETECTED"));
        } else if (rinfo.gate_verified) {
            infoDiv.appendChild(makeNode("span", "gate-ok", "Passed Entry Gate (" + fmtTime(rinfo.secs_left) + ")"));
        } else {
            infoDiv.appendChild(makeNode("span", "gate-wait", "Not at Gate Yet (" + fmtTime(rinfo.secs_left) + ")"));
        }
        const btn = makeNode("button", "pin-btn", "End / Release");
        btn.onclick = () => cancelBook(rid);
        pin.appendChild(infoDiv);
        pin.appendChild(btn);
        pinBox.appendChild(pin);
    }
    if (!selectedLevel) {
        const list = document.getElementById("level-list");
        list.innerHTML = "";
        for (const [lvl, desc] of Object.entries(levels)) {
            const all = Object.entries(bays).filter(([, b]) => b.level === lvl);
            const reg = all.filter(([, b]) => !b.is_ev);
            const ev = all.filter(([, b]) => b.is_ev);
            const rFree = reg.filter(([, b]) => b.status === "AVAILABLE").length;
            const eFree = ev.filter(([, b]) => b.status === "AVAILABLE").length;
            const card = makeNode("article", "card");
            card.onclick = () => openLevel(lvl);
            const left = makeNode("section");
            left.appendChild(makeNode("p", "lname", "Level " + lvl));
            left.appendChild(makeNode("p", "ldesc", desc));
            const right = makeNode("section", "badges");
            const b1 = makeNode("p", "badge");
            b1.appendChild(makeNode("span", "bnum ev" + (eFree === 0 ? " full" : ""), "EV " + eFree + "/" + ev.length));
            b1.appendChild(document.createElement("br"));
            b1.appendChild(makeNode("span", "blabel", "EV Ports"));
            const b2 = makeNode("p", "badge");
            b2.appendChild(makeNode("span", "bnum" + (rFree === 0 ? " full" : ""), rFree + "/" + reg.length));
            b2.appendChild(document.createElement("br"));
            b2.appendChild(makeNode("span", "blabel", "Standard >"));
            right.appendChild(b1);
            right.appendChild(b2);
            card.appendChild(left);
            card.appendChild(right);
            list.appendChild(card);
        }
    } else {
        document.getElementById("detail-title").textContent = "Level " + selectedLevel + " - " + levels[selectedLevel];
        const all = Object.entries(bays).filter(([, b]) => b.level === selectedLevel);
        const reg = all.filter(([, b]) => !b.is_ev);
        const ev = all.filter(([, b]) => b.is_ev);
        const rFree = reg.filter(([, b]) => b.status === "AVAILABLE").length;
        const eFree = ev.filter(([, b]) => b.status === "AVAILABLE").length;
        document.getElementById("detail-reg-free").textContent = rFree + " / " + reg.length;
        document.getElementById("detail-ev-free").textContent = eFree + " / " + ev.length;
        const evGrid = document.getElementById("ev-grid");
        const regGrid = document.getElementById("reg-grid");
        evGrid.innerHTML = "";
        regGrid.innerHTML = "";
        for (const [id, info] of ev) evGrid.appendChild(makeBay(id, info));
        for (const [id, info] of reg) regGrid.appendChild(makeBay(id, info));
    }
}
async function loadInitial() {
    try {
        const res = await fetch("/state");
        if (res.ok) {
            latestData = await res.json();
            render();
        }
    } catch (e) {}
}
loadInitial();
const proto = location.protocol === "https:" ? "wss" : "ws";
const ws = new WebSocket(proto + "://" + location.host + "/ws");
ws.onmessage = (e) => {
    latestData = JSON.parse(e.data);
    render();
};
</script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
async def dashboard():
    return HTML_PAGE

@app.get("/state")
async def get_state():
    return {"levels": LEVELS, "bays": get_snapshot(), "alerts": security_alerts}

@app.get("/spots")
async def get_spots():
    return get_snapshot()

@app.post("/sensor")
async def ingest(reading: SensorReading):
    confirmed = await process_reading(reading.bay_id, reading.distance_cm)
    if confirmed == "unknown":
        return {"error": "unknown bay"}
    return {"bay_id": reading.bay_id, "confirmed": confirmed}

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    clients.append(ws)
    await broadcast()
    try:
        while True:
            await ws.receive_text()
    except Exception:
        if ws in clients:
            clients.remove(ws)
