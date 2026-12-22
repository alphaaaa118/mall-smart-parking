from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import asyncio, os, random, time, httpx, sqlite3

app = FastAPI()

if os.path.isdir("images"):
    app.mount("/images", StaticFiles(directory="images"), name="images")

# CHANGE THIS to your exact ntfy topic name:
NTFY_TOPIC = "mall-parking-guard-1188"

DEBOUNCE_SECONDS = 3.0
OFFLINE_TIMEOUT = 15.0
RESERVE_MINUTES = 30
DB_PATH = "parking_multimall.db"

# Ordered from central KL outwards via "kl_rank".
# Put local photos in ./images/ (e.g., images/klcc.jpg) for offline card backgrounds.
MALLS = {
    "KLCC": {
        "name": "Suria KLCC",
        "aliases": "klcc suria petronas twin towers",
        "city": "KLCC, Kuala Lumpur",
        "coords": "3.1579,101.7123",
        "kl_rank": 1,
        "image": "/images/klcc.jpg",
        "tag": "Iconic Twin Towers • Luxury & Park Access",
        "levels": {
            "P1": "Zone P1 - Ampang Mall & Isetan",
            "P2": "Zone P2 - Ramlee Mall & Kinokuniya",
            "B1": "Basement 1 - Aquaria & Tunnel",
        },
        "level_coords": {"P1": "", "P2": "", "B1": ""},
        "reg_count": 8,
        "reg_fee": 7.00,
        "ev_fee": 12.00,
        "ev": {
            "P1": [("KLCC-P1-EV01", "120kW DC"), ("KLCC-P1-EV02", "60kW DC")],
            "P2": [("KLCC-P2-EV01", "22kW AC"), ("KLCC-P2-EV02", "22kW AC")],
            "B1": [("KLCC-B1-EV01", "60kW DC")],
        },
    },
    "PAV": {
        "name": "Pavilion KL",
        "aliases": "pav pavi pavilion bukit bintang kl",
        "city": "Bukit Bintang, Kuala Lumpur",
        "coords": "3.1492,101.7135",
        "kl_rank": 2,
        "image": "/images/pavilion.jpg",
        "tag": "Premier Luxury • Valet & DC Fast Charge",
        "levels": {
            "B1": "Basement 1 - Couture & Main Entrance",
            "B2": "Basement 2 - Connection & Food Republic",
            "B3": "Basement 3 - Parkson & Elite Wing",
        },
        "level_coords": {"B1": "", "B2": "", "B3": ""},
        "reg_count": 8,
        "reg_fee": 7.00,
        "ev_fee": 12.00,
        "ev": {
            "B1": [("PAV-B1-EV01", "120kW DC"), ("PAV-B1-EV02", "60kW DC")],
            "B2": [("PAV-B2-EV01", "60kW DC"), ("PAV-B2-EV02", "22kW AC")],
            "B3": [("PAV-B3-EV01", "22kW AC")],
        },
    },
    "TRX": {
        "name": "The Exchange TRX",
        "aliases": "trx exchange tun razak apple store",
        "city": "Tun Razak Exchange, Kuala Lumpur",
        "coords": "3.1422,101.7186",
        "kl_rank": 3,
        "image": "/images/trx.jpg",
        "tag": "New Flagship • Rooftop Park & MRT Hub",
        "levels": {
            "B1": "Basement 1 - Luxury & Dining Terrace",
            "B2": "Basement 2 - Seibu & Market Lane",
            "B3": "Basement 3 - Express & EV Zone",
        },
        "level_coords": {"B1": "", "B2": "", "B3": ""},
        "reg_count": 8,
        "reg_fee": 7.00,
        "ev_fee": 12.00,
        "ev": {
            "B1": [("TRX-B1-EV01", "120kW DC"), ("TRX-B1-EV02", "60kW DC")],
            "B2": [("TRX-B2-EV01", "60kW DC"), ("TRX-B2-EV02", "22kW AC")],
            "B3": [("TRX-B3-EV01", "22kW AC")],
        },
    },
    "BTS": {
        "name": "Berjaya Times Square",
        "aliases": "bts times square imbi bukit bintang theme park",
        "city": "Bukit Bintang, Kuala Lumpur",
        "coords": "3.1421,101.7105",
        "kl_rank": 4,
        "image": "/images/bts.jpg",
        "tag": "Mega Complex • Indoor Theme Park",
        "levels": {
            "B1": "Basement 1 - East Wing & Monorail",
            "B2": "Basement 2 - West Wing & HeroMarket",
            "B3": "Basement 3 - Central Atrium",
        },
        "level_coords": {"B1": "", "B2": "", "B3": ""},
        "reg_count": 8,
        "reg_fee": 5.00,
        "ev_fee": 9.00,
        "ev": {
            "B1": [("BTS-B1-EV01", "60kW DC"), ("BTS-B1-EV02", "22kW AC")],
            "B2": [("BTS-B2-EV01", "22kW AC")],
            "B3": [("BTS-B3-EV01", "11kW AC")],
        },
    },
    "SVM": {
        "name": "Sunway Velocity Mall",
        "aliases": "svm velocity cheras peel maluri",
        "city": "Cheras, Kuala Lumpur",
        "coords": "3.1282,101.7248",
        "kl_rank": 5,
        "image": "/images/velocity.jpg",
        "tag": "Cheras Lifestyle • Dining & MRT/LRT Link",
        "levels": {
            "B1": "Basement 1 - Main Atrium & AEON MaxValu",
            "B2": "Basement 2 - Vanity Atrium & Nanjing Street",
            "P3": "Podium 3 - TGV Cinema & Parkson",
        },
        "level_coords": {"B1": "", "B2": "", "P3": ""},
        "reg_count": 8,
        "reg_fee": 5.00,
        "ev_fee": 9.00,
        "ev": {
            "B1": [("SVM-B1-EV01", "60kW DC"), ("SVM-B1-EV02", "22kW AC")],
            "B2": [("SVM-B2-EV01", "22kW AC")],
            "P3": [("SVM-P3-EV01", "11kW AC")],
        },
    },
    "MVM": {
        "name": "Mid Valley Megamall",
        "aliases": "mv mvm megamall",
        "city": "Mid Valley City, Kuala Lumpur",
        "coords": "3.1175,101.6727",
        "kl_rank": 6,
        "image": "/images/midvalley.jpg",
        "tag": "City Center • High-Demand Zones",
        "levels": {
            "B1": "Basement 1 - North Court & SOGO",
            "B2": "Basement 2 - Centre Court & Aeon",
            "P2": "Podium 2 - South Court & Gardens Link",
        },
        "level_coords": {"B1": "", "B2": "", "P2": ""},
        "reg_count": 9,
        "reg_fee": 6.00,
        "ev_fee": 9.00,
        "ev": {
            "B1": [("MVM-B1-EV01", "60kW DC"), ("MVM-B1-EV02", "22kW AC")],
            "B2": [("MVM-B2-EV01", "22kW AC"), ("MVM-B2-EV02", "22kW AC"), ("MVM-B2-EV03", "11kW AC")],
            "P2": [("MVM-P2-EV01", "60kW DC")],
        },
    },
    "TGM": {
        "name": "The Gardens Mall",
        "aliases": "gardens tgm mid valley luxury isetan",
        "city": "Mid Valley City, Kuala Lumpur",
        "coords": "3.1189,101.6759",
        "kl_rank": 7,
        "image": "/images/gardens.jpg",
        "tag": "Upscale Sister Mall • Quiet Premium Bays",
        "levels": {
            "B1": "Basement 1 - North Zone & Isetan",
            "B2": "Basement 2 - South Zone & Valet",
            "P1": "Podium 1 - Premier Parking",
        },
        "level_coords": {"B1": "", "B2": "", "P1": ""},
        "reg_count": 7,
        "reg_fee": 7.00,
        "ev_fee": 11.00,
        "ev": {
            "B1": [("TGM-B1-EV01", "60kW DC"), ("TGM-B1-EV02", "22kW AC")],
            "B2": [("TGM-B2-EV01", "22kW AC")],
            "P1": [("TGM-P1-EV01", "60kW DC")],
        },
    },
    "PBJ": {
        "name": "Pavilion Bukit Jalil",
        "aliases": "pbj pavilion bukit jalil southern kl",
        "city": "Bukit Jalil, Kuala Lumpur",
        "coords": "3.0504,101.6709",
        "kl_rank": 8,
        "image": "/images/pbj.jpg",
        "tag": "Southern KL Flagship • Wide Family Zones",
        "levels": {
            "B1": "Basement 1 - Pink Zone & Tsutaya",
            "B2": "Basement 2 - Orange Zone & Food Court",
            "B3": "Basement 3 - Blue Zone & Parkson",
        },
        "level_coords": {"B1": "", "B2": "", "B3": ""},
        "reg_count": 9,
        "reg_fee": 5.00,
        "ev_fee": 10.00,
        "ev": {
            "B1": [("PBJ-B1-EV01", "120kW DC"), ("PBJ-B1-EV02", "60kW DC")],
            "B2": [("PBJ-B2-EV01", "22kW AC"), ("PBJ-B2-EV02", "22kW AC")],
            "B3": [("PBJ-B3-EV01", "11kW AC")],
        },
    },
    "1UT": {
        "name": "1 Utama Shopping Centre",
        "aliases": "ou 1u one utama bandar utama pj",
        "city": "Bandar Utama, Petaling Jaya",
        "coords": "3.151201,101.614540",
        "kl_rank": 9,
        "image": "/images/1utama.jpg",
        "tag": "New & Old Wing • Multi-Zone EV Hub",
        "levels": {
            "B1": "Basement 1 - New Wing & Highstreet",
            "B2": "Basement 2 - Old Wing & Jaya Grocer",
            "P2": "Podium 2 - Oval & Rooftop Park",
        },
        "level_coords": {"B1": "", "B2": "", "P2": ""},
        "reg_count": 10,
        "reg_fee": 5.00,
        "ev_fee": 9.00,
        "ev": {
            "B1": [("1UT-B1-EV01", "120kW DC"), ("1UT-B1-EV02", "60kW DC"), ("1UT-B1-EV03", "22kW AC")],
            "B2": [("1UT-B2-EV01", "22kW AC"), ("1UT-B2-EV02", "11kW AC")],
            "P2": [("1UT-P2-EV01", "22kW AC")],
        },
    },
    "PDG": {
        "name": "Paradigm Mall",
        "aliases": "pdg paradigm kelana jaya pj",
        "city": "Petaling Jaya",
        "coords": "3.104963,101.595367",
        "kl_rank": 10,
        "image": "/images/paradigm.jpg",
        "tag": "LDP Highway • Fast AC/DC Hub",
        "levels": {
            "B1": "Basement 1 - Lotus's & Food Court",
            "B2": "Basement 2 - GSC Cinema & Escape",
        },
        "level_coords": {"B1": "", "B2": ""},
        "reg_count": 6,
        "reg_fee": 4.00,
        "ev_fee": 8.00,
        "ev": {
            "B1": [("PDG-B1-EV01", "60kW DC"), ("PDG-B1-EV02", "22kW AC")],
            "B2": [("PDG-B2-EV01", "11kW AC"), ("PDG-B2-EV02", "7kW AC")],
        },
    },
    "SWP": {
        "name": "Sunway Pyramid",
        "aliases": "swp sunway pyramid subang lagoon",
        "city": "Bandar Sunway, Subang Jaya",
        "coords": "3.0725,101.6072",
        "kl_rank": 11,
        "image": "/images/sunway.jpg",
        "tag": "Theme Park & Hotel Link • 120kW DC",
        "levels": {
            "B1": "Basement 1 - Blue Atrium & Ice Rink",
            "B2": "Basement 2 - Orange Atrium & Lagoon",
            "CP3": "Covered P3 - Marrakesh & Sunway Resort",
        },
        "level_coords": {"B1": "", "B2": "", "CP3": ""},
        "reg_count": 9,
        "reg_fee": 5.00,
        "ev_fee": 10.00,
        "ev": {
            "B1": [("SWP-B1-EV01", "120kW DC"), ("SWP-B1-EV02", "60kW DC")],
            "B2": [("SWP-B2-EV01", "22kW AC"), ("SWP-B2-EV02", "22kW AC")],
            "CP3": [("SWP-CP3-EV01", "11kW AC")],
        },
    },
    "IOI": {
        "name": "IOI City Mall",
        "aliases": "ioi putrajaya serdang",
        "city": "Putrajaya",
        "coords": "2.970534,101.713893",
        "kl_rank": 12,
        "image": "/images/ioi.jpg",
        "tag": "Largest Mall • 120kW Superchargers",
        "levels": {
            "P1": "Zone P1 - East Wing & Ice Rink",
            "P2": "Zone P2 - West Wing & Symphony Walk",
            "P3": "Zone P3 - District 21 & Atrium",
        },
        "level_coords": {"P1": "", "P2": "", "P3": ""},
        "reg_count": 8,
        "reg_fee": 5.00,
        "ev_fee": 10.00,
        "ev": {
            "P1": [("IOI-P1-EV01", "120kW DC"), ("IOI-P1-EV02", "120kW DC"), ("IOI-P1-EV03", "60kW DC")],
            "P2": [("IOI-P2-EV01", "60kW DC"), ("IOI-P2-EV02", "22kW AC")],
            "P3": [("IOI-P3-EV01", "22kW AC"), ("IOI-P3-EV02", "11kW AC")],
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
background_tasks: set[asyncio.Task] = set()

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
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                content=message.encode("utf-8"),
                headers={
                    "Title": title,
                    "Priority": "urgent",
                    "Tags": "rotating_light,car",
                },
            )
            resp.raise_for_status()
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
    task = asyncio.create_task(send_phone_alert(f"Intruder @ {mall_name} ({bay_id})", msg))
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)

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
            "aliases": cfg.get("aliases", ""),
            "city": cfg["city"],
            "coords": cfg.get("coords", ""),
            "kl_rank": cfg.get("kl_rank", 99),
            "image": cfg.get("image", "") if os.path.isfile(cfg.get("image", "").lstrip("/")) else "",
            "tag": cfg["tag"],
            "levels": cfg["levels"],
            "level_coords": cfg.get("level_coords", {}),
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

@app.get("/state")
async def get_state():
    return get_full_state()

@app.post("/sensor")
async def sensor_update(reading: SensorReading):
    status = await process_reading(reading.bay_id, reading.distance_cm)
    return {"ok": True, "bay_id": reading.bay_id, "status": status}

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
        for chosen in random.sample(bay_ids, 4):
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
    task = asyncio.create_task(built_in_simulator())
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)

JS_APP = """
const CSS = `
:root {
  --bg: #111827;
  --bg-elev: #0f172a;
  --surface: #1f2937;
  --surface-2: #111827;
  --border: #374151;
  --text: #ffffff;
  --muted: #9ca3af;
  --chip-bg: #1f2937;
  --chip-text: #e5e7eb;
  --scrim-start: rgba(17,24,39,0.92);
  --scrim-mid: rgba(17,24,39,0.72);
  --scrim-end: rgba(17,24,39,0.84);
  --badge-bg: rgba(17,24,39,0.78);
}
body.light {
  --bg: #f3f4f6;
  --bg-elev: #ffffff;
  --surface: #ffffff;
  --surface-2: #f9fafb;
  --border: #d1d5db;
  --text: #111827;
  --muted: #4b5563;
  --chip-bg: #ffffff;
  --chip-text: #1f2937;
  --scrim-start: rgba(255,255,255,0.94);
  --scrim-mid: rgba(255,255,255,0.80);
  --scrim-end: rgba(255,255,255,0.90);
  --badge-bg: rgba(255,255,255,0.88);
}
* { box-sizing: border-box; }
body { font-family: -apple-system, sans-serif; background: var(--bg); color: var(--text); margin: 0; padding: 18px 18px 95px; transition: background 0.2s, color 0.2s; }
.wrap { max-width: 780px; margin: 0 auto; }
.header-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 4px; position: relative; }
h1 { text-align: center; margin: 0 auto; font-size: 25px; flex: 1; }
.menu-wrap { position: relative; flex-shrink: 0; }
.menu-btn { background: var(--surface); color: var(--text); border: 1.5px solid var(--border); border-radius: 12px; width: 42px; height: 42px; font-size: 20px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; }
.menu-btn:hover { border-color: #8b5cf6; }
.menu-dropdown { position: absolute; right: 0; top: 50px; min-width: 190px; background: var(--surface); border: 1.5px solid var(--border); border-radius: 14px; padding: 6px; box-shadow: 0 12px 28px rgba(0,0,0,0.35); z-index: 45; display: flex; flex-direction: column; gap: 4px; }
.menu-item { width: 100%; background: transparent; color: var(--text); border: none; border-radius: 10px; padding: 11px 12px; font-size: 14px; font-weight: 600; text-align: left; cursor: pointer; display: flex; justify-content: space-between; align-items: center; }
.menu-item:hover { background: var(--surface-2); }
.sub { text-align: center; color: var(--muted); margin: 0 0 14px; font-size: 14px; }
.toolbar-row { display: flex; gap: 10px; align-items: stretch; margin-bottom: 12px; }
.search-wrap { position: relative; flex: 1; }
.search-box { width: 100%; padding: 13px 40px 13px 16px; border-radius: 14px; border: 2px solid var(--border); background: var(--surface); color: var(--text); font-size: 15px; outline: none; transition: 0.15s; }
.search-box:focus { border-color: #8b5cf6; background: var(--surface-2); }
.clear-btn { position: absolute; right: 12px; top: 50%; transform: translateY(-50%); background: var(--border); color: var(--text); border: none; border-radius: 999px; width: 24px; height: 24px; font-weight: bold; cursor: pointer; font-size: 13px; }
.sort-wrap { position: relative; flex-shrink: 0; }
.sort-trigger { height: 100%; background: var(--surface); color: var(--text); border: 2px solid var(--border); border-radius: 14px; padding: 0 15px; font-size: 13px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 8px; white-space: nowrap; }
.sort-trigger:hover, .sort-trigger.open { border-color: #8b5cf6; }
.sort-menu { position: absolute; right: 0; top: calc(100% + 6px); min-width: 210px; background: var(--surface); border: 1.5px solid var(--border); border-radius: 14px; padding: 6px; box-shadow: 0 12px 28px rgba(0,0,0,0.35); z-index: 45; display: flex; flex-direction: column; gap: 4px; }
.sort-option { width: 100%; background: transparent; color: var(--chip-text); border: none; border-radius: 10px; padding: 10px 12px; font-size: 13px; font-weight: 600; text-align: left; cursor: pointer; display: flex; justify-content: space-between; align-items: center; }
.sort-option:hover { background: var(--surface-2); }
.sort-option.active { background: #6d28d9; color: #fff; }
.sort-status { color: #d97706; font-size: 12px; margin: 0 0 10px; }
.sec-alert { background: #7f1d1d; border: 2px solid #f87171; border-radius: 14px; padding: 14px 16px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.sec-title { font-weight: 800; color: #fecaca; font-size: 13px; text-transform: uppercase; margin: 0 0 4px; }
.sec-msg { font-size: 14px; margin: 0; color: #fff; }
.sec-btn { background: #ef4444; color: #fff; border: 1px solid #fca5a5; border-radius: 10px; padding: 8px 12px; font-weight: bold; cursor: pointer; }
.pin { background: #4c1d95; border: 2px solid #a78bfa; border-radius: 14px; padding: 12px 16px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; color: #fff; }
.pin-tag { background: #111827; color: #facc15; padding: 3px 8px; border-radius: 6px; font-family: monospace; font-weight: bold; font-size: 13px; }
.pay-badge { background: rgba(255,255,255,0.12); color: #e9d5ff; padding: 2px 8px; border-radius: 999px; font-size: 11px; margin-left: 6px; }
.gate-ok { color: #34d399; font-weight: bold; font-size: 12px; margin-top: 2px; }
.gate-wait { color: #fbbf24; font-weight: bold; font-size: 12px; margin-top: 2px; }
.pin-actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.pin-btn { background: #ef4444; color: #fff; border: none; border-radius: 10px; padding: 8px 12px; font-weight: bold; cursor: pointer; font-size: 12px; }
.nav-btn { background: #1d4ed8; color: #fff; border: 1px solid #60a5fa; border-radius: 9px; padding: 7px 12px; font-size: 12px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 5px; margin-top: 8px; transition: 0.15s; }
.nav-btn:hover { background: #2563eb; }
.pin-actions .nav-btn, .top-bar .nav-btn { margin-top: 0; padding: 8px 12px; border-radius: 10px; }
.list { display: flex; flex-direction: column; gap: 14px; }
.card { position: relative; overflow: hidden; background: var(--surface); border: 2px solid var(--border); border-radius: 16px; padding: 18px; display: flex; justify-content: space-between; align-items: center; cursor: pointer; gap: 12px; transition: 0.15s; }
.card:hover { border-color: #8b5cf6; }
.card.mall-card.has-photo { min-height: 132px; background-size: cover; background-position: center; }
.card.mall-card.has-photo::before { content: ""; position: absolute; inset: 0; background: linear-gradient(90deg, var(--scrim-start) 0%, var(--scrim-mid) 60%, var(--scrim-end) 100%); z-index: 0; }
.card.mall-card.has-photo > * { position: relative; z-index: 1; }
.card.mall-card.has-photo .badge { background: var(--badge-bg); border: 1px solid var(--border); padding: 8px 10px; border-radius: 12px; }
.lname { font-size: 20px; font-weight: bold; margin: 0; }
.ldesc { color: var(--muted); font-size: 13px; margin: 4px 0 0; }
.mtag { display: inline-block; background: var(--surface-2); color: #2563eb; border: 1px solid var(--border); font-size: 11px; padding: 3px 8px; border-radius: 999px; margin-top: 6px; font-weight: 600; }
body:not(.light) .mtag { color: #93c5fd; }
.dist-tag { display: inline-block; background: #064e3b; color: #6ee7b7; font-size: 11px; padding: 3px 8px; border-radius: 999px; margin-top: 6px; margin-left: 6px; font-weight: 700; }
.badges { display: flex; gap: 10px; flex-shrink: 0; }
.badge { text-align: right; min-width: 72px; margin: 0; }
.bnum { font-size: 21px; font-weight: bold; color: #10b981; }
body.light .bnum { color: #059669; }
.bnum.ev { color: #eab308; }
body:not(.light) .bnum.ev { color: #facc15; }
.bnum.full { color: #ef4444; }
.blabel { font-size: 11px; color: var(--muted); text-transform: uppercase; }
.empty-msg { text-align: center; color: var(--muted); padding: 28px; background: var(--surface); border-radius: 16px; }
.hidden { display: none !important; }
.back { background: var(--surface); color: var(--text); border: 1.5px solid var(--border); border-radius: 12px; padding: 11px 16px; font-size: 15px; font-weight: 600; cursor: pointer; }
.top-bar { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.panel-card { background: var(--surface); border: 2px solid var(--border); border-radius: 16px; padding: 20px; display: flex; flex-direction: column; gap: 14px; }
.setting-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 12px 0; border-bottom: 1px solid var(--border); }
.setting-row:last-child { border-bottom: none; }
.toggle-btn { background: #6d28d9; color: #fff; border: none; border-radius: 10px; padding: 10px 14px; font-size: 13px; font-weight: 700; cursor: pointer; }
.contact-form { display: flex; flex-direction: column; gap: 10px; }
.contact-form input, .contact-form textarea { width: 100%; padding: 12px; border-radius: 10px; border: 1.5px solid var(--border); background: var(--surface-2); color: var(--text); font-size: 14px; font-family: inherit; }
.contact-form textarea { min-height: 110px; resize: vertical; }
.mall-banner { position: relative; overflow: hidden; border-radius: 16px; padding: 18px 16px; margin-bottom: 14px; border: 2px solid var(--border); background: var(--surface); background-size: cover; background-position: center; }
.mall-banner.has-photo::before { content: ""; position: absolute; inset: 0; background: linear-gradient(180deg, var(--scrim-mid) 0%, var(--scrim-start) 100%); z-index: 0; }
.mall-banner.has-photo > * { position: relative; z-index: 1; }
.mall-banner .sub { margin-bottom: 0; }
.dhead { text-align: center; margin-bottom: 16px; }
.dtitle { font-size: 22px; font-weight: bold; margin: 0; }
.dstats { color: var(--muted); font-size: 15px; margin: 6px 0 0; }
.rnum { color: #10b981; font-weight: bold; }
.enum { color: #eab308; font-weight: bold; }
.stitle { font-size: 13px; text-transform: uppercase; letter-spacing: 1px; color: var(--muted); margin: 18px 0 10px; font-weight: 700; }
.stitle.ev { color: #eab308; }
body:not(.light) .stitle.ev { color: #facc15; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 12px; }
.bay { padding: 15px 10px; border-radius: 14px; font-weight: bold; text-align: center; transition: 0.2s; color: #fff; }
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
.OFFLINE { background: #4b5563; border: 2px solid #6b7280; color: #e5e7eb; }
.modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,0.75); display: flex; align-items: center; justify-content: center; padding: 16px; z-index: 50; }
.modal { background: var(--surface); color: var(--text); border: 2px solid var(--border); border-radius: 18px; padding: 22px; max-width: 420px; width: 100%; text-align: center; max-height: 92vh; overflow-y: auto; }
.map-choices { display: flex; flex-direction: column; gap: 10px; margin: 14px 0; }
.map-choice-btn { background: var(--surface-2); border: 2px solid var(--border); color: var(--text); border-radius: 12px; padding: 13px 14px; font-size: 14px; font-weight: 700; cursor: pointer; display: flex; justify-content: space-between; align-items: center; }
.map-choice-btn:hover { border-color: #60a5fa; background: #1d4ed8; color: #fff; }
.m-price { font-size: 26px; font-weight: bold; color: #eab308; margin: 6px 0 12px; }
.plate-input { width: 100%; padding: 11px; border-radius: 10px; border: 2px solid #6d28d9; background: var(--surface-2); color: var(--text); font-size: 17px; font-weight: bold; text-align: center; text-transform: uppercase; letter-spacing: 2px; margin-bottom: 14px; }
.pay-label { text-align: left; font-size: 12px; text-transform: uppercase; color: var(--muted); font-weight: 700; margin: 0 0 8px; }
.pay-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 12px; }
.pay-opt { background: var(--surface-2); border: 2px solid var(--border); border-radius: 12px; padding: 10px 8px; cursor: pointer; text-align: left; display: flex; align-items: center; gap: 8px; }
.pay-opt.selected { border-color: #a78bfa; background: #4c1d95; color: #fff; }
.pay-dot { width: 28px; height: 28px; border-radius: 8px; display: flex; align-items: center; justify-content: center; font-weight: 900; font-size: 11px; flex-shrink: 0; }
.dot-tng { background: #005eb8; color: #fff; }
.dot-mae { background: #ffc600; color: #111; }
.dot-rhb { background: #0067b1; color: #7dd3fc; }
.dot-card { background: #334155; color: #f8fafc; }
.pay-name { font-size: 12px; font-weight: 700; }
.pay-sub { font-size: 10px; color: var(--muted); }
.pay-opt.selected .pay-sub { color: #e9d5ff; }
.card-fields { background: var(--surface-2); border: 1px solid var(--border); border-radius: 10px; padding: 10px; margin-bottom: 12px; display: flex; flex-direction: column; gap: 8px; }
.card-fields input { background: var(--surface); border: 1px solid var(--border); color: var(--text); padding: 8px 10px; border-radius: 8px; font-size: 13px; width: 100%; }
.card-row { display: flex; gap: 8px; }
.m-btns { display: flex; gap: 10px; margin-top: 14px; }
.m-btns button { flex: 1; padding: 12px; border: none; border-radius: 12px; font-size: 15px; font-weight: bold; cursor: pointer; }
.btn-no { background: var(--border); color: var(--text); }
.btn-yes { background: #7c3aed; color: #fff; }
.sim-bar { position: fixed; bottom: 0; left: 0; right: 0; background: var(--bg-elev); border-top: 1px solid var(--border); padding: 10px 16px; display: flex; justify-content: center; align-items: center; gap: 8px; flex-wrap: wrap; z-index: 40; font-size: 12px; }
.sim-bar input { background: var(--surface); border: 1px solid var(--border); color: var(--text); padding: 6px 10px; border-radius: 8px; width: 125px; text-transform: uppercase; font-weight: bold; }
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

// Theme state
let themeMode = localStorage.getItem("theme_mode") || "dark"; // "dark" | "light"
const themeStatusText = el("span", { style: "color:var(--muted);font-size:13px", text: "" });
const themeToggleBtn = el("button", { class: "toggle-btn", text: "Switch", onclick: () => toggleTheme() });
function applyTheme() {
    document.body.classList.toggle("light", themeMode === "light");
    const isLight = themeMode === "light";
    themeStatusText.textContent = isLight ? "Currently: Light Mode" : "Currently: Dark Mode";
    themeToggleBtn.textContent = isLight ? "🌙 Dark Mode" : "☀️ Light Mode";
}
function toggleTheme() {
    themeMode = themeMode === "light" ? "dark" : "light";
    localStorage.setItem("theme_mode", themeMode);
    applyTheme();
}
applyTheme();

// Top-right menu (☰)
let menuOpen = false;
const menuBtn = el("button", {
    class: "menu-btn",
    "aria-label": "Open menu",
    text: "☰",
    onclick: (e) => {
        e.stopPropagation();
        menuOpen = !menuOpen;
        sortMenuOpen = false;
        syncDropdowns();
    }
});
const menuDropdown = el("div", { class: "menu-dropdown hidden" }, [
    el("button", {
        class: "menu-item",
        onclick: () => { menuOpen = false; syncDropdowns(); openPage("settings"); }
    }, [el("span", { text: "⚙️ Settings" }), el("span", { style: "color:var(--muted)", text: "›" })]),
    el("button", {
        class: "menu-item",
        onclick: () => { menuOpen = false; syncDropdowns(); openPage("contact"); }
    }, [el("span", { text: "✉️ Contact Us" }), el("span", { style: "color:var(--muted)", text: "›" })])
]);
const menuWrap = el("div", { class: "menu-wrap" }, [menuBtn, menuDropdown]);

// Map picker helpers
function parseCoords(str) {
    if (!str) return null;
    const parts = str.split(",").map(Number);
    if (parts.length !== 2 || Number.isNaN(parts[0]) || Number.isNaN(parts[1])) return null;
    return { lat: parts[0], lng: parts[1] };
}
function mapAppLabel(appId) {
    if (appId === "waze") return "Waze";
    if (appId === "apple") return "Apple Maps";
    return "Google Maps";
}
function buildMapUrl(appId, coords, fallbackQuery) {
    const cleanCoords = (coords || "").trim();
    const parsed = parseCoords(cleanCoords);
    const queryDest = encodeURIComponent(fallbackQuery || cleanCoords);
    if (appId === "waze") {
        if (parsed) return "https://waze.com/ul?ll=" + parsed.lat + "," + parsed.lng + "&navigate=yes";
        return "https://waze.com/ul?q=" + queryDest + "&navigate=yes";
    }
    if (appId === "apple") {
        const dest = cleanCoords ? encodeURIComponent(cleanCoords) : queryDest;
        return "https://maps.apple.com/?daddr=" + dest + "&dirflg=d";
    }
    const dest = cleanCoords ? encodeURIComponent(cleanCoords) : queryDest;
    return "https://www.google.com/maps/dir/?api=1&destination=" + dest + "&travelmode=driving";
}
function openMaps(appId, coords, fallbackQuery) {
    window.open(buildMapUrl(appId, coords, fallbackQuery), "_blank");
}
let pendingMapTarget = null;
const mapModalTitle = el("h2", { text: "Choose Navigation App", style: "margin:0 0 4px" });
const mapModalDesc = el("p", { text: "Pick which app to open for directions.", style: "color:var(--muted);margin:0;font-size:13px" });
function makeMapChoice(appId, subtitle) {
    return el("button", {
        class: "map-choice-btn",
        onclick: () => {
            if (pendingMapTarget) openMaps(appId, pendingMapTarget.coords, pendingMapTarget.fallbackQuery);
            closeMapModal();
        }
    }, [
        el("span", { text: mapAppLabel(appId) }),
        el("span", { style: "color:#93c5fd;font-size:12px", text: subtitle })
    ]);
}
const mapModalBg = el("div", { id: "map-modal", class: "modal-bg hidden" }, [
    el("div", { class: "modal" }, [
        mapModalTitle,
        mapModalDesc,
        el("div", { class: "map-choices" }, [
            makeMapChoice("google", "Directions & Traffic"),
            makeMapChoice("waze", "Live Crowdsourced Alerts"),
            makeMapChoice("apple", "iOS / macOS Native")
        ]),
        el("div", { class: "m-btns" }, [
            el("button", { class: "btn-no", text: "Close", onclick: () => closeMapModal() })
        ])
    ])
]);
function openMapPicker(coords, fallbackQuery, label, event) {
    if (event) event.stopPropagation();
    pendingMapTarget = { coords, fallbackQuery };
    mapModalTitle.textContent = "Navigate to " + (label || "Destination");
    mapModalBg.classList.remove("hidden");
}
function closeMapModal() {
    pendingMapTarget = null;
    mapModalBg.classList.add("hidden");
}
function makeNavBtn(text, coords, fallbackQuery, pickerLabel) {
    return el("button", {
        class: "nav-btn",
        text: text,
        onclick: (e) => openMapPicker(coords, fallbackQuery, pickerLabel, e)
    });
}
function haversineKm(lat1, lon1, lat2, lon2) {
    const R = 6371;
    const dLat = (lat2 - lat1) * Math.PI / 180;
    const dLon = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
              Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) *
              Math.sin(dLon / 2) * Math.sin(dLon / 2);
    return R * (2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)));
}

const alertBox = el("div", { id: "alert-box" });
const pinBox = el("div", { id: "pin-box" });

// Search + collapsible Sort dropdown
let searchQuery = "";
let sortMode = "kl"; // "kl" | "nearest" | "alpha"
let sortMenuOpen = false;
let userCoords = null;
const sortStatus = el("p", { class: "sort-status hidden", text: "" });
const sortTriggerLabel = el("span", { text: "Sort by: KL Outwards" });
const sortTrigger = el("button", {
    class: "sort-trigger",
    onclick: (e) => {
        e.stopPropagation();
        sortMenuOpen = !sortMenuOpen;
        menuOpen = false;
        syncDropdowns();
    }
}, [sortTriggerLabel, el("span", { text: "▾" })]);

function makeSortOption(mode, label) {
    return el("button", {
        class: "sort-option",
        dataset_mode: mode,
        text: label,
        onclick: () => {
            sortMenuOpen = false;
            syncDropdowns();
            setSortMode(mode);
        }
    });
}
const sortOptKl = makeSortOption("kl", "KL Outwards");
const sortOptNear = makeSortOption("nearest", "Nearest to Me");
const sortOptAlpha = makeSortOption("alpha", "Alphabetical (A–Z)");
const sortMenu = el("div", { class: "sort-menu hidden" }, [sortOptKl, sortOptNear, sortOptAlpha]);
const sortWrap = el("div", { class: "sort-wrap" }, [sortTrigger, sortMenu]);

function syncDropdowns() {
    menuDropdown.classList.toggle("hidden", !menuOpen);
    sortMenu.classList.toggle("hidden", !sortMenuOpen);
    sortTrigger.classList.toggle("open", sortMenuOpen);
}
function updateSortUI() {
    const labelMap = { kl: "KL Outwards", nearest: "Nearest to Me", alpha: "A–Z" };
    sortTriggerLabel.textContent = "Sort by: " + (labelMap[sortMode] || "KL Outwards");
    sortOptKl.classList.toggle("active", sortMode === "kl");
    sortOptNear.classList.toggle("active", sortMode === "nearest");
    sortOptAlpha.classList.toggle("active", sortMode === "alpha");
}
function setSortMode(mode) {
    sortMode = mode;
    sortStatus.classList.add("hidden");
    updateSortUI();
    if (mode === "nearest") {
        if (!navigator.geolocation) {
            sortStatus.textContent = "Location not supported by this browser. Showing KL Outwards order.";
            sortStatus.classList.remove("hidden");
            sortMode = "kl";
            updateSortUI();
            render();
            return;
        }
        sortStatus.textContent = "Finding your location...";
        sortStatus.classList.remove("hidden");
        navigator.geolocation.getCurrentPosition(
            (pos) => {
                userCoords = { lat: pos.coords.latitude, lng: pos.coords.longitude };
                sortStatus.classList.add("hidden");
                render();
            },
            () => {
                sortStatus.textContent = "Location permission denied. Showing KL Outwards order.";
                sortStatus.classList.remove("hidden");
                sortMode = "kl";
                updateSortUI();
                render();
            },
            { enableHighAccuracy: true, timeout: 8000 }
        );
        return;
    }
    render();
}
updateSortUI();

const searchInput = el("input", {
    id: "mall-search",
    class: "search-box",
    placeholder: "Search mall (e.g. KLCC, TRX, OU, Sunway, Pavilion)...",
    oninput: (e) => {
        searchQuery = e.target.value;
        clearSearchBtn.classList.toggle("hidden", !searchQuery);
        render();
    },
    onkeydown: (e) => {
        if (e.key === "Enter") {
            const matches = getFilteredMalls();
            if (matches.length > 0) openMall(matches[0][0]);
        }
    }
});
const clearSearchBtn = el("button", {
    class: "clear-btn hidden",
    text: "×",
    onclick: () => {
        searchQuery = "";
        searchInput.value = "";
        clearSearchBtn.classList.add("hidden");
        render();
        searchInput.focus();
    }
});
const mallList = el("div", { id: "mall-list", class: "list" });
const mallView = el("div", { id: "mall-view" }, [
    el("div", { class: "header-row" }, [
        el("h1", { text: "Save Your Parking Spot Now!" }),
        menuWrap
    ]),
    el("p", { class: "sub", text: "Search or tap a mall to view live bays & EV chargers" }),
    el("div", { class: "toolbar-row" }, [
        el("div", { class: "search-wrap" }, [searchInput, clearSearchBtn]),
        sortWrap
    ]),
    sortStatus,
    mallList
]);

// Settings page
const settingsView = el("div", { id: "settings-view", class: "hidden" }, [
    el("div", { class: "top-bar" }, [
        el("button", { class: "back", text: "← Back to Parking", onclick: () => goMalls() }),
        el("button", { class: "back", text: "Contact Us →", onclick: () => openPage("contact") })
    ]),
    el("div", { class: "panel-card" }, [
        el("h2", { style: "margin:0", text: "Settings" }),
        el("div", { class: "setting-row" }, [
            el("div", {}, [
                el("div", { style: "font-weight:700", text: "Appearance" }),
                themeStatusText
            ]),
            themeToggleBtn
        ]),
        el("div", { class: "setting-row" }, [
            el("div", {}, [
                el("div", { style: "font-weight:700", text: "Reservation Hold Window" }),
                el("div", { style: "color:var(--muted);font-size:13px", text: "30 minutes with ANPR gate verification" })
            ]),
            el("span", { style: "color:var(--muted);font-size:13px", text: "Fixed" })
        ])
    ])
]);

// Contact Us page
const contactName = el("input", { placeholder: "Your Name" });
const contactEmail = el("input", { placeholder: "Your Email", type: "email" });
const contactMsg = el("textarea", { placeholder: "How can we help with your parking reservation or bay?" });
const contactStatus = el("p", { style: "color:#10b981;font-size:13px;margin:0", text: "" });
const contactView = el("div", { id: "contact-view", class: "hidden" }, [
    el("div", { class: "top-bar" }, [
        el("button", { class: "back", text: "← Back to Parking", onclick: () => goMalls() }),
        el("button", { class: "back", text: "⚙️ Settings", onclick: () => openPage("settings") })
    ]),
    el("div", { class: "panel-card" }, [
        el("h2", { style: "margin:0", text: "Contact Us" }),
        el("p", { style: "color:var(--muted);margin:0;font-size:14px", text: "Support desk: support@parkguard.my • Klang Valley, Malaysia" }),
        el("div", { class: "contact-form" }, [
            contactName,
            contactEmail,
            contactMsg,
            el("button", {
                class: "btn-yes",
                style: "padding:12px;border:none;border-radius:10px;font-weight:700;cursor:pointer",
                text: "Send Message",
                onclick: () => {
                    if (!contactMsg.value.trim()) {
                        contactStatus.style.color = "#f87171";
                        contactStatus.textContent = "Please enter a message first.";
                        return;
                    }
                    contactStatus.style.color = "#10b981";
                    contactStatus.textContent = "Message noted for support. We'll follow up shortly.";
                    contactMsg.value = "";
                }
            }),
            contactStatus
        ])
    ])
]);

const mallHeaderTitle = el("h1", { text: "Mall Name" });
const mallHeaderSub = el("p", { class: "sub", text: "Select a parking zone or level" });
const mallBanner = el("div", { class: "mall-banner" }, [mallHeaderTitle, mallHeaderSub]);
const mallNavSlot = el("div");
const levelList = el("div", { id: "level-list", class: "list" });
const levelView = el("div", { id: "level-view", class: "hidden" }, [
    el("div", { class: "top-bar" }, [
        el("button", { class: "back", text: "← Back to All Malls", onclick: () => goMalls() }),
        mallNavSlot
    ]),
    mallBanner,
    levelList
]);
const detailTitle = el("p", { id: "detail-title", class: "dtitle", text: "Level" });
const levelNavSlot = el("div");
const regFreeSpan = el("span", { id: "detail-reg-free", class: "rnum", text: "-" });
const evFreeSpan = el("span", { id: "detail-ev-free", class: "enum", text: "-" });
const evTitle = el("p", { class: "stitle ev", text: "EV Charging Bays" });
const regTitle = el("p", { class: "stitle", text: "Standard Parking Bays" });
const evGrid = el("div", { id: "ev-grid", class: "grid" });
const regGrid = el("div", { id: "reg-grid", class: "grid" });
const detailView = el("div", { id: "detail-view", class: "hidden" }, [
    el("div", { class: "top-bar" }, [
        el("button", { class: "back", text: "← Back to Mall Levels", onclick: () => goLevels() }),
        levelNavSlot
    ]),
    el("div", { class: "dhead" }, [
        detailTitle,
        el("p", { class: "dstats" }, ["Standard: ", regFreeSpan, "  |  EV: ", evFreeSpan])
    ]),
    evTitle,
    evGrid,
    regTitle,
    regGrid
]);

const mTitle = el("h2", { id: "m-title", text: "Reserve Bay", style: "margin:0 0 4px" });
const mDesc = el("p", { id: "m-desc", style: "color:var(--muted);margin:0;font-size:13px" });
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
        el("p", { style: "color:var(--muted);font-size:11px;margin:0", text: "30-minute hold • ANPR entry gate verification included" }),
        el("div", { class: "m-btns" }, [
            el("button", { class: "btn-no", text: "Cancel", onclick: () => closeModal() }),
            payBtn
        ])
    ])
]);
const simPlate = el("input", { id: "sim-plate", placeholder: "Plate (VAB1234)" });
const simBay = el("input", { id: "sim-bay", placeholder: "Bay (1UT-B1-A01)" });
const simBar = el("div", { class: "sim-bar" }, [
    el("span", { style: "color:var(--muted);font-weight:bold", text: "Hardware Test:" }),
    simPlate,
    el("button", { class: "good", text: "1. ANPR Gate Scan", onclick: () => simGate() }),
    simBay,
    el("button", { class: "warn", text: "2. Car Parks in Bay", onclick: () => simPark() }),
    el("button", { text: "Car Leaves", onclick: () => simLeave() })
]);
document.body.appendChild(el("div", { class: "wrap" }, [alertBox, pinBox, mallView, levelView, detailView, settingsView, contactView]));
document.body.appendChild(modalBg);
document.body.appendChild(mapModalBg);
document.body.appendChild(simBar);
document.addEventListener("click", () => {
    if (menuOpen || sortMenuOpen) {
        menuOpen = false;
        sortMenuOpen = false;
        syncDropdowns();
    }
});

let latestData = { malls: {}, bays: {}, alerts: [] };
let selectedMall = null;
let selectedLevel = null;
let pendingBay = null;

function hideAllViews() {
    mallView.classList.add("hidden");
    levelView.classList.add("hidden");
    detailView.classList.add("hidden");
    settingsView.classList.add("hidden");
    contactView.classList.add("hidden");
}
function openPage(page) {
    selectedMall = null;
    selectedLevel = null;
    hideAllViews();
    if (page === "settings") settingsView.classList.remove("hidden");
    else if (page === "contact") contactView.classList.remove("hidden");
    else mallView.classList.remove("hidden");
}
function getMallDistanceKm(mcfg) {
    if (!userCoords) return null;
    const c = parseCoords(mcfg.coords);
    if (!c) return null;
    return haversineKm(userCoords.lat, userCoords.lng, c.lat, c.lng);
}
function getFilteredMalls() {
    const q = searchQuery.trim().toLowerCase();
    let entries = Object.entries(latestData.malls || {});
    if (q) {
        entries = entries.filter(([mid, mcfg]) =>
            mid.toLowerCase().includes(q) ||
            mcfg.name.toLowerCase().includes(q) ||
            (mcfg.aliases || "").toLowerCase().includes(q) ||
            mcfg.city.toLowerCase().includes(q) ||
            mcfg.tag.toLowerCase().includes(q)
        );
    }
    if (sortMode === "alpha") {
        entries.sort((a, b) => a[1].name.localeCompare(b[1].name));
    } else if (sortMode === "nearest" && userCoords) {
        entries.sort((a, b) => {
            const da = getMallDistanceKm(a[1]);
            const db = getMallDistanceKm(b[1]);
            return (da === null ? 99999 : da) - (db === null ? 99999 : db);
        });
    } else {
        entries.sort((a, b) => (a[1].kl_rank || 99) - (b[1].kl_rank || 99));
    }
    return entries;
}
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
    hideAllViews();
    levelView.classList.remove("hidden");
    render();
}
function goMalls() {
    openPage("malls");
    render();
}
function openLevel(lvl) {
    selectedLevel = lvl;
    hideAllViews();
    detailView.classList.remove("hidden");
    render();
}
function goLevels() {
    selectedLevel = null;
    hideAllViews();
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
async function cancelReservation(id) {
    await postAndRefresh("/cancel/" + id);
}
async function dismissAlert(id) {
    await postAndRefresh("/alerts/dismiss/" + id);
}
async function simGate() {
    const plate = simPlate.value.trim();
    if (plate) await postAndRefresh("/gate/entry", { plate });
}
async function simPark() {
    const bid = simBay.value.trim().toUpperCase();
    if (bid) await postAndRefresh("/sim/park/" + bid);
}
async function simLeave() {
    const bid = simBay.value.trim().toUpperCase();
    if (bid) await postAndRefresh("/sim/leave/" + bid);
}
function fmtTime(secs) {
    const m = Math.floor(secs / 60);
    const s = secs % 60;
    return m + ":" + String(s).padStart(2, "0");
}
function fmtAvail(avail, total) {
    return avail === 0 ? "FULL" : (avail + "/" + total);
}
function render() {
    alertBox.innerHTML = "";
    for (const a of (latestData.alerts || [])) {
        alertBox.appendChild(el("div", { class: "sec-alert" }, [
            el("div", {}, [
                el("p", { class: "sec-title", text: "Security Intrusion Alert" }),
                el("p", { class: "sec-msg", text: a.msg + " (" + a.time + ")" })
            ]),
            el("button", { class: "sec-btn", text: "Dismiss", onclick: () => dismissAlert(a.id) })
        ]));
    }
    pinBox.innerHTML = "";
    for (const [bid, b] of Object.entries(latestData.bays || {})) {
        if (b.status === "RESERVED" || b.status === "ALERT") {
            const mallObj = latestData.malls[b.mall] || {};
            const mallName = mallObj.name || b.mall;
            const entranceCoords = (mallObj.level_coords || {})[b.level] || mallObj.coords;
            const entranceDesc = (mallObj.levels || {})[b.level] || b.level;
            pinBox.appendChild(el("div", { class: "pin" }, [
                el("div", {}, [
                    el("span", { class: "pin-tag", text: bid }),
                    el("span", { class: "pay-badge", text: b.payment_method || "Paid" }),
                    el("div", { style: "margin-top:6px;font-size:13px" }, [
                        mallName + " • Plate: ",
                        el("strong", { text: b.reserved_plate || "-" }),
                        b.status === "RESERVED" ? (" • " + fmtTime(b.secs_left) + " left") : " • UNAUTHORIZED CAR"
                    ]),
                    el("div", {
                        class: b.gate_verified ? "gate-ok" : "gate-wait",
                        text: b.gate_verified ? "✓ ANPR Gate Verified" : "⏳ Waiting for ANPR Gate Scan"
                    })
                ]),
                el("div", { class: "pin-actions" }, [
                    makeNavBtn(
                        "🧭 Drive to " + b.level + " Entrance",
                        entranceCoords,
                        mallName + " " + entranceDesc + " parking entrance",
                        mallName + " " + b.level + " Entrance"
                    ),
                    el("button", { class: "pin-btn", text: "Cancel", onclick: () => cancelReservation(bid) })
                ])
            ]));
        }
    }
    mallList.innerHTML = "";
    const filtered = getFilteredMalls();
    if (filtered.length === 0) {
        mallList.appendChild(el("div", { class: "empty-msg", text: "No malls match your search." }));
    } else {
        for (const [mid, mcfg] of filtered) {
            const mBays = Object.values(latestData.bays).filter(b => b.mall === mid);
            const regAvail = mBays.filter(b => !b.is_ev && b.status === "AVAILABLE").length;
            const regTotal = mBays.filter(b => !b.is_ev).length;
            const evAvail = mBays.filter(b => b.is_ev && b.status === "AVAILABLE").length;
            const evTotal = mBays.filter(b => b.is_ev).length;
            const distKm = getMallDistanceKm(mcfg);
            const hasPhoto = Boolean(mcfg.image);
            const cardAttrs = {
                class: "card mall-card" + (hasPhoto ? " has-photo" : ""),
                onclick: () => openMall(mid)
            };
            if (hasPhoto) {
                cardAttrs.style = "background-image: url('" + mcfg.image.replace(/'/g, "%27") + "')";
            }
            mallList.appendChild(el("div", cardAttrs, [
                el("div", {}, [
                    el("p", { class: "lname", text: mcfg.name }),
                    el("p", { class: "ldesc", text: mcfg.city }),
                    el("div", {}, [
                        el("span", { class: "mtag", text: mcfg.tag }),
                        distKm !== null ? el("span", { class: "dist-tag", text: distKm.toFixed(1) + " km away" }) : null
                    ]),
                    makeNavBtn("📍 Navigate", mcfg.coords, mcfg.name + " " + mcfg.city, mcfg.name)
                ]),
                el("div", { class: "badges" }, [
                    el("div", { class: "badge" }, [
                        el("div", { class: "bnum" + (regAvail === 0 ? " full" : ""), text: fmtAvail(regAvail, regTotal) }),
                        el("div", { class: "blabel", text: "Standard Free" })
                    ]),
                    el("div", { class: "badge" }, [
                        el("div", { class: "bnum ev" + (evAvail === 0 ? " full" : ""), text: fmtAvail(evAvail, evTotal) }),
                        el("div", { class: "blabel", text: "EV Free" })
                    ])
                ])
            ]));
        }
    }
    if (selectedMall && latestData.malls[selectedMall]) {
        const mcfg = latestData.malls[selectedMall];
        mallHeaderTitle.textContent = mcfg.name;
        mallHeaderSub.textContent = mcfg.city + " • Standard RM" + mcfg.reg_fee.toFixed(2) + " | EV RM" + mcfg.ev_fee.toFixed(2);
        if (mcfg.image) {
            mallBanner.classList.add("has-photo");
            mallBanner.style.backgroundImage = "url('" + mcfg.image.replace(/'/g, "%27") + "')";
        } else {
            mallBanner.classList.remove("has-photo");
            mallBanner.style.backgroundImage = "";
        }
        mallNavSlot.innerHTML = "";
        mallNavSlot.appendChild(makeNavBtn("📍 Navigate", mcfg.coords, mcfg.name + " " + mcfg.city, mcfg.name));
        levelList.innerHTML = "";
        for (const [lvl, desc] of Object.entries(mcfg.levels)) {
            const lBays = Object.values(latestData.bays).filter(b => b.mall === selectedMall && b.level === lvl);
            const regAvail = lBays.filter(b => !b.is_ev && b.status === "AVAILABLE").length;
            const regTotal = lBays.filter(b => !b.is_ev).length;
            const evAvail = lBays.filter(b => b.is_ev && b.status === "AVAILABLE").length;
            const evTotal = lBays.filter(b => b.is_ev).length;
            const lvlCoords = (mcfg.level_coords || {})[lvl] || mcfg.coords;
            levelList.appendChild(el("div", { class: "card", onclick: () => openLevel(lvl) }, [
                el("div", {}, [
                    el("p", { class: "lname", text: lvl }),
                    el("p", { class: "ldesc", text: desc }),
                    makeNavBtn("🧭 Navigate", lvlCoords, mcfg.name + " " + desc + " parking entrance", mcfg.name + " " + lvl)
                ]),
                el("div", { class: "badges" }, [
                    el("div", { class: "badge" }, [
                        el("div", { class: "bnum" + (regAvail === 0 ? " full" : ""), text: fmtAvail(regAvail, regTotal) }),
                        el("div", { class: "blabel", text: "Standard Free" })
                    ]),
                    el("div", { class: "badge" }, [
                        el("div", { class: "bnum ev" + (evAvail === 0 ? " full" : ""), text: fmtAvail(evAvail, evTotal) }),
                        el("div", { class: "blabel", text: "EV Free" })
                    ])
                ])
            ]));
        }
    }
    if (selectedMall && selectedLevel) {
        const mcfg = latestData.malls[selectedMall];
        detailTitle.textContent = mcfg.name + " (" + selectedLevel + ")";
        const lvlCoords = (mcfg.level_coords || {})[selectedLevel] || mcfg.coords;
        const desc = (mcfg.levels || {})[selectedLevel] || selectedLevel;
        levelNavSlot.innerHTML = "";
        levelNavSlot.appendChild(makeNavBtn("🧭 Navigate", lvlCoords, mcfg.name + " " + desc + " parking entrance", mcfg.name + " " + selectedLevel));
        const entries = Object.entries(latestData.bays).filter(([, b]) => b.mall === selectedMall && b.level === selectedLevel);
        const evBays = entries.filter(([, b]) => b.is_ev);
        const regBays = entries.filter(([, b]) => !b.is_ev);
        const regAvail = regBays.filter(([, b]) => b.status === "AVAILABLE").length;
        const evAvail = evBays.filter(([, b]) => b.status === "AVAILABLE").length;
        regFreeSpan.textContent = fmtAvail(regAvail, regBays.length);
        evFreeSpan.textContent = fmtAvail(evAvail, evBays.length);
        evTitle.classList.toggle("hidden", evBays.length === 0);
        evGrid.innerHTML = "";
        regGrid.innerHTML = "";
        const makeBayCard = ([bid, b]) => {
            const cls = "bay " + b.status + (b.is_ev ? " ev-bay" : "");
            return el("div", {
                class: cls,
                onclick: b.status === "AVAILABLE" ? () => openBookModal(bid, b) : null
            }, [
                el("p", { class: "bid", text: bid }),
                b.power ? el("span", { class: "bpwr", text: b.power }) : null,
                b.reserved_plate ? el("div", {}, [el("span", { class: "bplate", text: b.reserved_plate })]) : null,
                el("p", { class: "bstat", text: b.status }),
                el("p", {
                    class: "bhint",
                    text: b.status === "AVAILABLE" ? ("Tap to book • RM" + b.fee_rm.toFixed(2)) :
                        b.status === "RESERVED" ? ("Hold: " + fmtTime(b.secs_left)) :
                        b.status === "ALERT" ? "INTRUDER DETECTED" : ""
                })
            ]);
        };
        evBays.forEach(item => evGrid.appendChild(makeBayCard(item)));
        regBays.forEach(item => regGrid.appendChild(makeBayCard(item)));
    }
}
refreshNow();
setInterval(refreshNow, 1500);
"""

@app.get("/", response_class=HTMLResponse)
async def index():
    return (
        "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Save Your Parking Spot Now!</title></head><body><script>" + JS_APP + "</script></body></html>"
    )