"""Hospital portal — database, business logic and charts (no user-interface code).

app.py builds the Streamlit interface on top of this module.
Edit the SETTINGS block below to change the hospital name, currency, time zone, etc.
"""
import os, re, html, random, hashlib, hmac, secrets, sqlite3, tempfile, datetime as dt
import pandas as pd
import plotly.graph_objects as go

# ╔══════════════════════════════════════════════════════════════════╗
# ║ SETTINGS                                                         ║
# ╚══════════════════════════════════════════════════════════════════╝
HOSPITAL_NAME    = "CityCare Multispeciality Hospital"
HOSPITAL_ADDRESS = "12 MG Road, Bengaluru 560001 · +91 80 4000 1234"
CURRENCY         = "₹"
TIMEZONE         = "Asia/Kolkata"   # used for "today" (cloud servers run on UTC)
LOAD_SAMPLE_DATA = True             # False → start with an empty hospital (only beds and staff accounts)

# Where the SQLite database lives. On Streamlit Community Cloud this folder is wiped
# whenever the app restarts, so the sample data is re-created each time.
DATA_DIR = os.environ.get("HOSPITAL_DATA_DIR",
                          os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "hospital.db")

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo(TIMEZONE)
except Exception:
    TZ = None


def now():
    return dt.datetime.now(TZ).replace(tzinfo=None) if TZ else dt.datetime.now()


def today():
    return now().date()


DEPARTMENTS   = ["Cardiology", "Orthopedics", "Pediatrics", "Neurology", "Gynecology",
                 "Dermatology", "General Medicine", "ENT", "Ophthalmology"]
WEEKDAYS      = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
TIME_SLOTS    = [f"{h:02d}:{m:02d}" for h in range(9, 18) for m in (0, 30)]
APPT_STATUSES = ["Scheduled", "Completed", "Cancelled", "No-show"]
GENDERS       = ["Male", "Female", "Other"]
BLOOD_GROUPS  = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown"]
PAYMENT_MODES = ["Cash", "UPI", "Card", "Insurance", "Bank transfer"]
ROLES         = ["Admin", "Doctor", "Receptionist", "Pharmacist"]

# ward → (bed-id prefix, number of beds, bed type, daily rate)
WARDS = {
    "General Ward":  ("GEN", 20, "General",      1500),
    "ICU":           ("ICU",  8, "ICU",          8000),
    "Pediatrics":    ("PED", 10, "General",      2000),
    "Maternity":     ("MAT",  8, "Semi-private", 3000),
    "Private Rooms": ("PVT", 10, "Private",      5000),
    "Emergency":     ("EMR",  6, "Emergency",    2500),
}

# What each role may CHANGE. Everyone who is signed in can VIEW every screen.
ROLE_PERMISSIONS = {
    "Admin":        {"patients", "appointments", "admissions", "billing", "pharmacy", "doctors", "staff", "exports"},
    "Doctor":       {"appointments", "admissions"},
    "Receptionist": {"patients", "appointments", "admissions", "billing"},
    "Pharmacist":   {"pharmacy"},
}

DEFAULT_USERS = [  # username, password, full name, role
    ("admin",     "admin123",     "Hospital Administrator", "Admin"),
    ("doctor",    "doctor123",    "Dr. Suresh Pillai",      "Doctor"),
    ("reception", "reception123", "Front Desk",             "Receptionist"),
    ("pharmacy",  "pharmacy123",  "Pharmacy Counter",       "Pharmacist"),
]

# Chart & UI colours (a colour-blind-checked palette; status colours always come with an icon + label)
C = dict(blue="#257de0", orange="#f47230", aqua="#00b894",
         good="#0aac23", warning="#fbb315", serious="#f18a59", critical="#dc3c3d",
         ink="#191919", ink2="#666666", grid="#e7e7e7", axis="#c2c2c2",
         surface="#ffffff", page="#f9f9f9")
FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'


# ╔══════════════════════════════════════════════════════════════════╗
# ║ 2. DATABASE — schema, helpers and sample data                    ║
# ╚══════════════════════════════════════════════════════════════════╝
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY, full_name TEXT, role TEXT NOT NULL,
    salt TEXT NOT NULL, pw_hash TEXT NOT NULL, created_on TEXT);
CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, department TEXT NOT NULL,
    qualification TEXT, phone TEXT, email TEXT, fee REAL DEFAULT 500,
    available_days TEXT DEFAULT 'Mon,Tue,Wed,Thu,Fri', status TEXT DEFAULT 'Active', joined_on TEXT);
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, age INTEGER, gender TEXT,
    phone TEXT, email TEXT, blood_group TEXT, address TEXT, emergency_contact TEXT,
    medical_history TEXT, registered_on TEXT);
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    doctor_id  INTEGER NOT NULL REFERENCES doctors(id),
    appt_date TEXT NOT NULL, appt_time TEXT NOT NULL, reason TEXT,
    status TEXT DEFAULT 'Scheduled', notes TEXT, created_on TEXT);
CREATE TABLE IF NOT EXISTS beds (
    id TEXT PRIMARY KEY, ward TEXT NOT NULL, bed_type TEXT, daily_rate REAL,
    status TEXT DEFAULT 'Available');
CREATE TABLE IF NOT EXISTS admissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    doctor_id  INTEGER REFERENCES doctors(id),
    bed_id     TEXT REFERENCES beds(id),
    admit_date TEXT, discharge_date TEXT, diagnosis TEXT, status TEXT DEFAULT 'Admitted');
CREATE TABLE IF NOT EXISTS medicines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, category TEXT, unit TEXT,
    stock INTEGER DEFAULT 0, unit_price REAL DEFAULT 0, reorder_level INTEGER DEFAULT 50,
    expiry_date TEXT, supplier TEXT);
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id),
    invoice_date TEXT, consultation REAL DEFAULT 0, lab REAL DEFAULT 0, pharmacy REAL DEFAULT 0,
    room REAL DEFAULT 0, other REAL DEFAULT 0, discount REAL DEFAULT 0, total REAL DEFAULT 0,
    status TEXT DEFAULT 'Pending', payment_mode TEXT, paid_on TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, username TEXT, action TEXT, details TEXT);
CREATE INDEX IF NOT EXISTS idx_appt_date   ON appointments(appt_date);
CREATE INDEX IF NOT EXISTS idx_appt_doctor ON appointments(doctor_id, appt_date);
CREATE INDEX IF NOT EXISTS idx_inv_date    ON invoices(invoice_date);
"""


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def execute(sql, params=()):
    conn = get_conn()
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def fetch_all(sql, params=()):
    conn = get_conn()
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def fetch_one(sql, params=()):
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def scalar(sql, params=(), default=0):
    row = fetch_one(sql, params)
    return default if row is None or row[0] is None else row[0]


def query_df(sql, params=()):
    conn = get_conn()
    try:
        return pd.read_sql_query(sql, conn, params=params)
    finally:
        conn.close()


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000).hex()
    return salt, digest


def log_activity(user, action, details=""):
    who = user["username"] if user else "system"
    execute("INSERT INTO activity_log(ts, username, action, details) VALUES (?,?,?,?)",
            (now().strftime("%Y-%m-%d %H:%M:%S"), who, action, details))


# ---------- sample data ----------
SAMPLE_DOCTORS = [  # name, department, qualification, fee, consulting days
    ("Dr. Ramesh Iyer",       "Cardiology",       "MD, DM (Cardiology)", 1200, "Mon,Tue,Wed,Thu,Fri"),
    ("Dr. Kavita Menon",      "Cardiology",       "MD, DM (Cardiology)", 1000, "Mon,Wed,Fri,Sat"),
    ("Dr. Arjun Malhotra",    "Orthopedics",      "MS (Ortho)",           900, "Mon,Tue,Thu,Fri,Sat"),
    ("Dr. Sneha Kulkarni",    "Orthopedics",      "MS (Ortho), DNB",      800, "Tue,Wed,Thu,Sat"),
    ("Dr. Meera Nair",        "Pediatrics",       "MD (Pediatrics)",      700, "Mon,Tue,Wed,Thu,Fri,Sat"),
    ("Dr. Farhan Khan",       "Pediatrics",       "DCH, DNB",             600, "Mon,Wed,Fri"),
    ("Dr. Vikram Rao",        "Neurology",        "MD, DM (Neurology)",  1500, "Tue,Thu,Sat"),
    ("Dr. Anjali Deshpande",  "Gynecology",       "MS (OBG)",             900, "Mon,Tue,Wed,Thu,Fri"),
    ("Dr. Pooja Agarwal",     "Gynecology",       "DGO, DNB",             800, "Wed,Thu,Fri,Sat"),
    ("Dr. Rohan Kapoor",      "Dermatology",      "MD (Dermatology)",     700, "Mon,Wed,Sat"),
    ("Dr. Suresh Pillai",     "General Medicine", "MD (Medicine)",        500, "Mon,Tue,Wed,Thu,Fri,Sat"),
    ("Dr. Lakshmi Reddy",     "General Medicine", "MBBS, MD",             500, "Mon,Tue,Wed,Thu,Fri"),
    ("Dr. Thomas Fernandes",  "ENT",              "MS (ENT)",             700, "Tue,Thu,Fri,Sat"),
    ("Dr. Neha Joshi",        "Ophthalmology",    "MS (Ophthalmology)",   700, "Mon,Tue,Thu,Sat"),
]
MALE_NAMES = ["Aarav", "Vivaan", "Aditya", "Arjun", "Rohan", "Karan", "Rahul", "Vikram", "Siddharth", "Ishaan",
              "Manish", "Suresh", "Rajesh", "Anil", "Mohammed", "Imran", "Joseph", "Thomas", "Harpreet", "Nikhil",
              "Pranav", "Abhishek", "Deepak", "Sanjay", "Kiran"]
FEMALE_NAMES = ["Ananya", "Diya", "Priya", "Sneha", "Kavya", "Isha", "Pooja", "Neha", "Meera", "Lakshmi",
                "Fatima", "Ayesha", "Mary", "Anjali", "Divya", "Riya", "Sunita", "Geeta", "Shreya", "Nandini",
                "Simran", "Aditi", "Tanvi", "Kritika", "Rekha"]
LAST_NAMES = ["Sharma", "Verma", "Iyer", "Nair", "Reddy", "Patel", "Shah", "Gupta", "Singh", "Khan", "Das",
              "Mukherjee", "Rao", "Menon", "Joshi", "Kulkarni", "Fernandes", "Chatterjee", "Agarwal", "Pillai",
              "Bose", "Mehta", "Malhotra", "Kapoor", "Thomas"]
AREAS = ["Indiranagar, Bengaluru", "Koramangala, Bengaluru", "Jayanagar, Bengaluru", "Whitefield, Bengaluru",
         "Andheri West, Mumbai", "T. Nagar, Chennai", "Banjara Hills, Hyderabad", "Kothrud, Pune",
         "Saket, New Delhi", "Kakkanad, Kochi"]
REASONS = {
    "Cardiology":       ["Chest pain", "Blood pressure review", "ECG follow-up", "Palpitations", "Post-angioplasty check"],
    "Orthopedics":      ["Knee pain", "Back pain", "Fracture follow-up", "Shoulder stiffness", "Sports injury"],
    "Pediatrics":       ["Fever", "Vaccination", "Cough and cold", "Growth check-up", "Stomach ache"],
    "Neurology":        ["Migraine", "Dizziness", "Numbness in hands", "Seizure follow-up", "Sleep problems"],
    "Gynecology":       ["Antenatal check-up", "Irregular periods", "PCOS follow-up", "Post-natal visit", "Routine check-up"],
    "Dermatology":      ["Skin rash", "Acne", "Hair fall", "Eczema", "Allergic reaction"],
    "General Medicine": ["Fever", "Diabetes review", "Annual health check", "Fatigue", "Viral infection"],
    "ENT":              ["Ear pain", "Sinusitis", "Sore throat", "Hearing check", "Nose bleed"],
    "Ophthalmology":    ["Blurred vision", "Eye check-up", "Red eye", "Cataract evaluation", "Spectacle prescription"],
}
VISIT_NOTES = ["Advised rest and fluids", "Prescribed medication for 5 days", "Follow-up in 2 weeks",
               "Lab tests ordered", "Vitals stable", "Referred for imaging", ""]
DIAGNOSES = {
    "General Ward":  ["Dengue fever", "Typhoid", "Pneumonia", "Gastroenteritis", "Uncontrolled diabetes", "Urinary tract infection"],
    "ICU":           ["Acute myocardial infarction", "Stroke", "Sepsis", "Respiratory failure", "Post-operative monitoring"],
    "Pediatrics":    ["Bronchiolitis", "Viral fever", "Dehydration", "Pneumonia", "Febrile seizure"],
    "Maternity":     ["Normal delivery", "C-section recovery", "Antenatal observation", "Pre-eclampsia monitoring"],
    "Private Rooms": ["Knee replacement", "Appendectomy recovery", "Cardiac observation", "Gallbladder surgery", "Spine surgery"],
    "Emergency":     ["Road traffic injury", "Fracture", "Severe asthma attack", "Chest pain observation", "Food poisoning"],
}
WARD_DEPARTMENTS = {
    "General Ward": ["General Medicine", "Orthopedics", "Neurology"], "ICU": ["Cardiology", "Neurology", "General Medicine"],
    "Pediatrics": ["Pediatrics"], "Maternity": ["Gynecology"],
    "Private Rooms": ["Orthopedics", "Cardiology", "General Medicine"], "Emergency": ["General Medicine", "Orthopedics"],
}
SAMPLE_MEDICINES = [  # name, category, unit, unit price
    ("Paracetamol 500mg", "Analgesic", "Tablet", 2.0), ("Ibuprofen 400mg", "Analgesic", "Tablet", 3.5),
    ("Amoxicillin 500mg", "Antibiotic", "Capsule", 8.0), ("Azithromycin 500mg", "Antibiotic", "Tablet", 22.0),
    ("Ceftriaxone 1g", "Antibiotic", "Injection", 65.0), ("Metformin 500mg", "Diabetes", "Tablet", 3.0),
    ("Insulin Glargine 100IU/ml", "Diabetes", "Pen", 650.0), ("Atorvastatin 20mg", "Cardiac", "Tablet", 9.0),
    ("Amlodipine 5mg", "Cardiac", "Tablet", 4.0), ("Aspirin 75mg", "Cardiac", "Tablet", 1.5),
    ("Clopidogrel 75mg", "Cardiac", "Tablet", 7.0), ("Pantoprazole 40mg", "Gastro", "Tablet", 6.0),
    ("Ondansetron 4mg", "Gastro", "Tablet", 5.0), ("ORS Sachet", "Gastro", "Sachet", 20.0),
    ("Salbutamol Inhaler", "Respiratory", "Inhaler", 145.0), ("Montelukast 10mg", "Respiratory", "Tablet", 12.0),
    ("Cetirizine 10mg", "Antihistamine", "Tablet", 2.0), ("Vitamin D3 60K", "Vitamins", "Capsule", 30.0),
    ("B-Complex", "Vitamins", "Tablet", 3.0), ("Normal Saline 500ml", "IV Fluids", "Bottle", 35.0),
    ("Ringer Lactate 500ml", "IV Fluids", "Bottle", 40.0), ("Dextrose 5% 500ml", "IV Fluids", "Bottle", 38.0),
    ("Povidone Iodine 100ml", "Antiseptic", "Bottle", 90.0), ("Surgical Gloves", "Consumables", "Pair", 15.0),
    ("Syringe 5ml", "Consumables", "Piece", 6.0), ("Diclofenac Gel 30g", "Analgesic", "Tube", 85.0),
    ("Levothyroxine 50mcg", "Endocrine", "Tablet", 2.5), ("Omeprazole 20mg", "Gastro", "Capsule", 4.0),
]
SUPPLIERS = ["MedPlus Distributors", "Apollo Pharma Supply", "Sun Pharma", "Cipla Ltd", "HealthKart Wholesale"]


def seed_sample_data(conn, seed=7):
    """Fill an empty database with ~6 months of realistic, made-up hospital activity."""
    rng = random.Random(seed)
    t, n = today(), now()

    def iso(d):
        return d.isoformat()

    def add_invoice(patient_id, day, consult, lab, pharm, room, other, discount, note, paid_prob):
        total = consult + lab + pharm + room + other - discount
        paid = rng.random() < paid_prob
        conn.execute(
            "INSERT INTO invoices(patient_id, invoice_date, consultation, lab, pharmacy, room, other, discount, total,"
            " status, payment_mode, paid_on, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (patient_id, iso(day), consult, lab, pharm, room, other, discount, total,
             "Paid" if paid else "Pending",
             rng.choices(PAYMENT_MODES, weights=[25, 40, 20, 12, 3])[0] if paid else None,
             iso(day) if paid else None, note))

    # doctors
    for name, dept, qual, fee, days in SAMPLE_DOCTORS:
        first = name.split()[1].lower()
        conn.execute(
            "INSERT INTO doctors(name, department, qualification, phone, email, fee, available_days, status, joined_on)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (name, dept, qual, f"+91 98{rng.randint(10000000, 99999999)}", f"{first}@citycare.example",
             fee, days, "Active", iso(t - dt.timedelta(days=rng.randint(200, 3000)))))
    doctors = conn.execute("SELECT id, department, fee, available_days FROM doctors").fetchall()

    # patients: (id, age, gender, registered_on)
    patients = []
    for _ in range(300):
        gender = rng.choices(GENDERS, weights=[48, 50, 2])[0]
        pool = MALE_NAMES if gender == "Male" else FEMALE_NAMES if gender == "Female" else MALE_NAMES + FEMALE_NAMES
        first, last = rng.choice(pool), rng.choice(LAST_NAMES)
        age = rng.choices([rng.randint(0, 12), rng.randint(13, 17), rng.randint(18, 29),
                           rng.randint(30, 44), rng.randint(45, 59), rng.randint(60, 90)],
                          weights=[14, 6, 20, 24, 20, 16])[0]
        days_ago = rng.randint(0, 89) if rng.random() < 0.25 else rng.randint(90, 900)
        registered = t - dt.timedelta(days=days_ago)
        history = rng.choices(["", "Hypertension", "Type 2 diabetes", "Asthma", "Allergic to penicillin",
                               "Hypothyroidism", "Previous knee surgery", "Migraine"],
                              weights=[45, 10, 10, 8, 6, 7, 6, 8])[0]
        cur = conn.execute(
            "INSERT INTO patients(name, age, gender, phone, email, blood_group, address, emergency_contact,"
            " medical_history, registered_on) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (f"{first} {last}", age, gender, f"+91 {rng.choice('6789')}{rng.randint(100000000, 999999999)}",
             f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}@example.com",
             rng.choices(BLOOD_GROUPS[:-1], weights=[22, 2, 32, 2, 7, 1, 32, 2])[0],
             f"{rng.randint(1, 250)}, {rng.choice(AREAS)}",
             f"{rng.choice(MALE_NAMES + FEMALE_NAMES)} {last} · +91 9{rng.randint(100000000, 999999999)}",
             history, iso(registered)))
        patients.append((cur.lastrowid, age, gender, registered))

    # appointments (180 days back, 14 days ahead) + OPD invoices
    booked = set()
    for offset in range(-180, 15):
        day = t + dt.timedelta(days=offset)
        weekday = WEEKDAYS[day.weekday()]
        on_duty = [d for d in doctors if weekday in d["available_days"].split(",")]
        if not on_duty:
            continue
        eligible = [p for p in patients if p[3] <= day] or patients
        for _ in range(rng.randint(4, 8) if weekday == "Sat" else rng.randint(8, 16)):
            doc, slot = rng.choice(on_duty), rng.choice(TIME_SLOTS)
            if (doc["id"], day, slot) in booked:
                continue
            booked.add((doc["id"], day, slot))
            kids = [p for p in eligible if p[1] < 13]
            p = rng.choice(kids) if doc["department"] == "Pediatrics" and kids else rng.choice(eligible)
            if day < t or (day == t and slot < n.strftime("%H:%M")):
                status = rng.choices(["Completed", "Cancelled", "No-show"], weights=[80, 9, 11])[0]
            else:
                status = rng.choices(["Scheduled", "Cancelled"], weights=[95, 5])[0]
            cur = conn.execute(
                "INSERT INTO appointments(patient_id, doctor_id, appt_date, appt_time, reason, status, notes, created_on)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (p[0], doc["id"], iso(day), slot, rng.choice(REASONS[doc["department"]]), status,
                 rng.choice(VISIT_NOTES) if status == "Completed" else "", iso(day - dt.timedelta(days=rng.randint(0, 10)))))
            if status == "Completed" and rng.random() < 0.75:
                add_invoice(p[0], day, doc["fee"], rng.choice([0, 0, 0, 300, 450, 800, 1200, 2500]),
                            rng.choice([0, 0, 150, 350, 600, 1200]), 0, 0, 0,
                            f"OPD visit A{cur.lastrowid:05d}", 0.96 if (t - day).days > 20 else 0.7)

    # admissions
    beds = conn.execute("SELECT id, ward, daily_rate FROM beds").fetchall()

    def pick_patient(ward, pool):
        if ward == "Pediatrics":
            options = [p for p in pool if p[1] < 13]
        elif ward == "Maternity":
            options = [p for p in pool if p[2] == "Female" and 18 <= p[1] <= 45]
        else:
            options = [p for p in pool if p[1] >= 13]
        return rng.choice(options or pool)

    def pick_doctor(ward):
        return rng.choice([d for d in doctors if d["department"] in WARD_DEPARTMENTS[ward]] or doctors)

    for _ in range(90):  # past stays, already discharged
        bed = rng.choice(beds)
        admit = t - dt.timedelta(days=rng.randint(12, 175))
        stay = rng.randint(1, 9)
        discharge = admit + dt.timedelta(days=stay)
        p, d = pick_patient(bed["ward"], patients), pick_doctor(bed["ward"])
        cur = conn.execute(
            "INSERT INTO admissions(patient_id, doctor_id, bed_id, admit_date, discharge_date, diagnosis, status)"
            " VALUES (?,?,?,?,?,?,'Discharged')",
            (p[0], d["id"], bed["id"], iso(admit), iso(discharge), rng.choice(DIAGNOSES[bed["ward"]])))
        add_invoice(p[0], discharge, d["fee"] * stay, rng.choice([800, 1500, 2500, 4000, 6500]),
                    rng.choice([600, 1200, 2500, 4500]), stay * bed["daily_rate"],
                    rng.choice([0, 1000, 2500, 15000]), rng.choice([0, 0, 0, 500, 1000]),
                    f"In-patient stay ADM{cur.lastrowid:04d}", 0.9)

    occupancy = {"General Ward": .70, "ICU": .75, "Pediatrics": .50, "Maternity": .60, "Private Rooms": .60, "Emergency": .50}
    in_hospital = set()
    for bed in beds:  # current in-patients
        if bed["id"] in ("GEN-19", "PVT-10"):
            conn.execute("UPDATE beds SET status='Maintenance' WHERE id=?", (bed["id"],))
            continue
        if rng.random() < occupancy[bed["ward"]]:
            p = pick_patient(bed["ward"], [x for x in patients if x[0] not in in_hospital])
            in_hospital.add(p[0])
            conn.execute(
                "INSERT INTO admissions(patient_id, doctor_id, bed_id, admit_date, diagnosis, status)"
                " VALUES (?,?,?,?,?,'Admitted')",
                (p[0], pick_doctor(bed["ward"])["id"], bed["id"], iso(t - dt.timedelta(days=rng.randint(0, 8))),
                 rng.choice(DIAGNOSES[bed["ward"]])))
            conn.execute("UPDATE beds SET status='Occupied' WHERE id=?", (bed["id"],))

    # pharmacy (a few items deliberately low on stock / near expiry so the alerts have something to show)
    for i, (name, cat, unit, price) in enumerate(SAMPLE_MEDICINES):
        reorder = rng.choice([50, 100, 150, 200])
        stock = rng.randint(5, reorder - 5) if i in (2, 7, 14, 19, 24) else rng.randint(reorder + 50, 1500)
        if i in (4, 11, 21):
            expiry = t + dt.timedelta(days=rng.randint(10, 45))
        elif i == 16:
            expiry = t - dt.timedelta(days=12)
        else:
            expiry = t + dt.timedelta(days=rng.randint(120, 720))
        conn.execute(
            "INSERT INTO medicines(name, category, unit, stock, unit_price, reorder_level, expiry_date, supplier)"
            " VALUES (?,?,?,?,?,?,?,?)", (name, cat, unit, stock, price, reorder, iso(expiry), rng.choice(SUPPLIERS)))

    conn.execute("INSERT INTO activity_log(ts, username, action, details) VALUES (?,?,?,?)",
                 (n.strftime("%Y-%m-%d %H:%M:%S"), "system", "Loaded sample data",
                  f"{len(patients)} patients, {len(doctors)} doctors, {len(beds)} beds"))


def init_database():
    conn = get_conn()
    try:
        conn.executescript(SCHEMA)
        for username, password, full_name, role in DEFAULT_USERS:
            if not conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                salt, digest = hash_password(password)
                conn.execute("INSERT INTO users VALUES (?,?,?,?,?,?)",
                             (username, full_name, role, salt, digest, today().isoformat()))
        if not conn.execute("SELECT 1 FROM beds").fetchone():
            for ward, (prefix, count, bed_type, rate) in WARDS.items():
                for i in range(1, count + 1):
                    conn.execute("INSERT INTO beds VALUES (?,?,?,?,?)", (f"{prefix}-{i:02d}", ward, bed_type, rate, "Available"))
        conn.commit()
        is_empty = conn.execute("SELECT (SELECT COUNT(*) FROM patients) + (SELECT COUNT(*) FROM doctors)").fetchone()[0] == 0
        if LOAD_SAMPLE_DATA and is_empty:
            seed_sample_data(conn)
            conn.commit()
    finally:
        conn.close()

# ╔══════════════════════════════════════════════════════════════════╗
# ║ 3. PORTAL LOGIC — patients, doctors, appointments, beds,         ║
# ║    pharmacy, billing, staff accounts, exports                    ║
# ╚══════════════════════════════════════════════════════════════════╝
def can(user, area):
    return bool(user) and area in ROLE_PERMISSIONS.get(user.get("role"), set())


def denied(user, area):
    if not user:
        return "⛔ Please sign in first."
    return f"⛔ The **{user['role']}** role can't change {area}. Ask an administrator."


def ok(msg):
    return f"✅ {msg}"


def bad(msg):
    return f"⚠️ {msg}"


def money(x):
    return f"{CURRENCY}{float(x or 0):,.0f}"


def esc(x):
    return html.escape("" if x is None else str(x))


def parse_id(label):
    """'P0012 · Ravi Sharma (34M)' → 12"""
    if not label:
        return None
    digits = re.sub(r"\D", "", str(label).split("·")[0])
    return int(digits) if digits else None


def parse_code(label):
    """'GEN-04 · General Ward · …' → 'GEN-04'"""
    return str(label).split("·")[0].strip() if label else None


def parse_date(text):
    try:
        return dt.datetime.strptime(str(text).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def num(x, default=0.0):
    try:
        return default if x is None or x == "" else float(x)
    except (TypeError, ValueError):
        return default


# ---------- patients ----------
def add_patient(user, name, age, gender, phone, email, blood, address, emergency, history):
    if not can(user, "patients"):
        return denied(user, "patient records")
    name, phone = (name or "").strip(), (phone or "").strip()
    age = num(age, -1)
    if len(name) < 2:
        return bad("Enter the patient's full name.")
    if not 0 <= age <= 120:
        return bad("Enter a valid age (0–120).")
    if len(re.sub(r"\D", "", phone)) < 10:
        return bad("Enter a valid phone number (at least 10 digits).")
    if gender not in GENDERS:
        return bad("Choose a gender.")
    if scalar("SELECT COUNT(*) FROM patients WHERE lower(name)=lower(?) AND phone=?", (name, phone)):
        return bad(f"**{esc(name)}** with this phone number is already registered.")
    new_id = execute(
        "INSERT INTO patients(name, age, gender, phone, email, blood_group, address, emergency_contact,"
        " medical_history, registered_on) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (name, int(age), gender, phone, (email or "").strip(), blood or "Unknown", (address or "").strip(),
         (emergency or "").strip(), (history or "").strip(), today().isoformat()))
    log_activity(user, "Registered patient", f"P{new_id:04d} {name}")
    return ok(f"Registered **{esc(name)}** as patient **P{new_id:04d}**.")


def list_patients(search=""):
    s = (search or "").strip()
    like = f"%{s}%"
    return query_df("""
        SELECT printf('P%04d', p.id) AS "Patient ID", p.name AS "Name", p.age AS "Age", p.gender AS "Gender",
               p.phone AS "Phone", p.blood_group AS "Blood group", p.registered_on AS "Registered",
               (SELECT MAX(a.appt_date) FROM appointments a
                 WHERE a.patient_id = p.id AND a.status = 'Completed') AS "Last visit",
               CASE WHEN EXISTS (SELECT 1 FROM admissions ad WHERE ad.patient_id = p.id AND ad.status = 'Admitted')
                    THEN 'In-patient' ELSE 'Out-patient' END AS "Status"
        FROM patients p
        WHERE ? = '' OR p.name LIKE ? OR p.phone LIKE ? OR printf('P%04d', p.id) LIKE ?
        ORDER BY p.id DESC LIMIT 500""", (s, like, like, like))


def patient_choices():
    rows = fetch_all("SELECT id, name, age, gender FROM patients ORDER BY name")
    return [f"P{r['id']:04d} · {r['name']} ({r['age']}{(r['gender'] or '?')[0]})" for r in rows]


def patient_profile(label):
    pid = parse_id(label)
    p = fetch_one("SELECT * FROM patients WHERE id=?", (pid,)) if pid else None
    if not p:
        empty = pd.DataFrame()
        return "<div class='muted'>Choose a patient to see their full record.</div>", empty, empty, empty
    appts = query_df("""
        SELECT printf('A%05d', a.id) AS "Appt ID", a.appt_date AS "Date", a.appt_time AS "Time", d.name AS "Doctor",
               d.department AS "Department", a.reason AS "Reason", a.status AS "Status", a.notes AS "Notes"
        FROM appointments a JOIN doctors d ON d.id = a.doctor_id
        WHERE a.patient_id = ? ORDER BY a.appt_date DESC, a.appt_time DESC""", (pid,))
    stays = query_df("""
        SELECT printf('ADM%04d', ad.id) AS "Admission", ad.bed_id AS "Bed", b.ward AS "Ward",
               ad.admit_date AS "Admitted", COALESCE(ad.discharge_date, '—') AS "Discharged",
               ad.diagnosis AS "Diagnosis", ad.status AS "Status"
        FROM admissions ad LEFT JOIN beds b ON b.id = ad.bed_id
        WHERE ad.patient_id = ? ORDER BY ad.admit_date DESC""", (pid,))
    bills = query_df("""
        SELECT printf('INV%05d', id) AS "Invoice", invoice_date AS "Date", total AS "Total", status AS "Status",
               COALESCE(payment_mode, '—') AS "Paid by", notes AS "Notes"
        FROM invoices WHERE patient_id = ? ORDER BY invoice_date DESC, id DESC""", (pid,))
    billed = bills["Total"].sum() if not bills.empty else 0
    due = bills.loc[bills["Status"] == "Pending", "Total"].sum() if not bills.empty else 0
    if not bills.empty:
        bills["Total"] = bills["Total"].map(money)
    visits = int((appts["Status"] == "Completed").sum()) if not appts.empty else 0
    current = stays[stays["Status"] == "Admitted"] if not stays.empty else stays
    where = f"🛏️ In-patient · bed {esc(current.iloc[0]['Bed'])}" if not current.empty else "🏠 Out-patient"
    fields = [("Patient ID", f"P{p['id']:04d}"), ("Age / gender", f"{p['age']} · {p['gender']}"),
              ("Blood group", p["blood_group"]), ("Phone", p["phone"]), ("Email", p["email"] or "—"),
              ("Address", p["address"] or "—"), ("Emergency contact", p["emergency_contact"] or "—"),
              ("Registered", p["registered_on"]), ("Medical history / allergies", p["medical_history"] or "None recorded"),
              ("Visits completed", visits), ("Total billed", money(billed)), ("Outstanding", money(due))]
    grid = "".join(f"<div><span>{esc(k)}</span>{esc(v)}</div>" for k, v in fields)
    card = (f"<div class='profile'><div style='display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap'>"
            f"<div style='font-size:20px;font-weight:650'>{esc(p['name'])}</div>"
            f"<div class='muted'>{where}</div></div><div class='profile-grid'>{grid}</div></div>")
    return card, appts, stays, bills


# ---------- doctors ----------
def add_doctor(user, name, department, qualification, phone, email, fee, days):
    if not can(user, "doctors"):
        return denied(user, "the doctor list")
    name = (name or "").strip()
    if len(name) < 3:
        return bad("Enter the doctor's name.")
    if not name.lower().startswith("dr"):
        name = f"Dr. {name}"
    if department not in DEPARTMENTS:
        return bad("Choose a department.")
    days = [d for d in WEEKDAYS if d in (days or [])]
    if not days:
        return bad("Pick at least one consulting day.")
    fee = num(fee, -1)
    if fee < 0:
        return bad("Enter a valid consultation fee.")
    new_id = execute(
        "INSERT INTO doctors(name, department, qualification, phone, email, fee, available_days, status, joined_on)"
        " VALUES (?,?,?,?,?,?,?,'Active',?)",
        (name, department, (qualification or "").strip(), (phone or "").strip(), (email or "").strip(), fee,
         ",".join(days), today().isoformat()))
    log_activity(user, "Added doctor", f"D{new_id:03d} {name} ({department})")
    return ok(f"Added **{esc(name)}** ({department}) as **D{new_id:03d}**.")


def list_doctors():
    t = today().isoformat()
    d = query_df("""
        SELECT printf('D%03d', d.id) AS "Doctor ID", d.name AS "Name", d.department AS "Department",
               d.qualification AS "Qualification", d.available_days AS "Consulting days", d.fee AS "Fee",
               (SELECT COUNT(*) FROM appointments a WHERE a.doctor_id = d.id AND a.appt_date = ? AND a.status != 'Cancelled') AS "Today",
               (SELECT COUNT(*) FROM appointments a WHERE a.doctor_id = d.id AND a.appt_date > ? AND a.status = 'Scheduled') AS "Upcoming",
               (SELECT COUNT(*) FROM appointments a WHERE a.doctor_id = d.id AND a.status = 'Completed') AS "Patients seen",
               (SELECT COUNT(*) FROM admissions ad WHERE ad.doctor_id = d.id AND ad.status = 'Admitted') AS "In-patients",
               d.phone AS "Phone", d.status AS "Status"
        FROM doctors d ORDER BY d.department, d.name""", (t, t))
    if not d.empty:
        d["Fee"] = d["Fee"].map(money)
    return d


def doctor_choices():
    rows = fetch_all("SELECT id, name, department FROM doctors WHERE status='Active' ORDER BY department, name")
    return [f"D{r['id']:03d} · {r['name']} — {r['department']}" for r in rows]


# ---------- appointments ----------
def book_appointment(user, patient_label, doctor_label, date_text, time_slot, reason):
    if not can(user, "appointments"):
        return denied(user, "appointments")
    pid, did = parse_id(patient_label), parse_id(doctor_label)
    if not pid:
        return bad("Choose a patient.")
    if not did:
        return bad("Choose a doctor.")
    day = parse_date(date_text)
    if not day:
        return bad("Enter the date as YYYY-MM-DD, e.g. " + today().isoformat())
    if time_slot not in TIME_SLOTS:
        return bad("Choose a time slot.")
    if day < today() or (day == today() and time_slot <= now().strftime("%H:%M")):
        return bad("That date and time has already passed.")
    if day > today() + dt.timedelta(days=180):
        return bad("Appointments can be booked up to 6 months ahead.")
    doc = fetch_one("SELECT name, available_days, status FROM doctors WHERE id=?", (did,))
    if not doc or doc["status"] != "Active":
        return bad("That doctor isn't taking appointments.")
    if WEEKDAYS[day.weekday()] not in doc["available_days"].split(","):
        return bad(f"{doc['name']} doesn't consult on {day:%A}s (consulting days: {doc['available_days']}).")
    if scalar("SELECT COUNT(*) FROM appointments WHERE doctor_id=? AND appt_date=? AND appt_time=?"
              " AND status IN ('Scheduled','Completed')", (did, day.isoformat(), time_slot)):
        return bad(f"{doc['name']} is already booked at {time_slot} on {day:%d %b}. Pick another slot.")
    if scalar("SELECT COUNT(*) FROM appointments WHERE patient_id=? AND appt_date=? AND appt_time=? AND status='Scheduled'",
              (pid, day.isoformat(), time_slot)):
        return bad("This patient already has another appointment at that time.")
    new_id = execute(
        "INSERT INTO appointments(patient_id, doctor_id, appt_date, appt_time, reason, status, notes, created_on)"
        " VALUES (?,?,?,?,?,'Scheduled','',?)",
        (pid, did, day.isoformat(), time_slot, (reason or "").strip(), now().strftime("%Y-%m-%d %H:%M")))
    log_activity(user, "Booked appointment", f"A{new_id:05d} · P{pid:04d} with {doc['name']} on {day} {time_slot}")
    return ok(f"Booked **A{new_id:05d}** with {esc(doc['name'])} on {day:%a %d %b %Y} at {time_slot}.")


def free_slots(doctor_label, date_text):
    did, day = parse_id(doctor_label), parse_date(date_text)
    if not did or not day:
        return ""
    doc = fetch_one("SELECT name, available_days FROM doctors WHERE id=?", (did,))
    if not doc:
        return ""
    if WEEKDAYS[day.weekday()] not in doc["available_days"].split(","):
        return f"🚫 {esc(doc['name'])} doesn't consult on {day:%A}s. Consulting days: **{doc['available_days']}**"
    taken = {r[0] for r in fetch_all(
        "SELECT appt_time FROM appointments WHERE doctor_id=? AND appt_date=? AND status IN ('Scheduled','Completed')",
        (did, day.isoformat()))}
    cutoff = now().strftime("%H:%M") if day == today() else "00:00"
    free = [s for s in TIME_SLOTS if s not in taken and s > cutoff] if day >= today() else []
    if not free:
        return f"🚫 No free slots for {esc(doc['name'])} on {day:%a %d %b}."
    return f"🕒 **{len(free)} free slots** on {day:%a %d %b}: " + ", ".join(free)


def update_appointment(user, appt_label, status, notes):
    if not can(user, "appointments"):
        return denied(user, "appointments")
    aid = parse_id(appt_label)
    if not aid:
        return bad("Choose an appointment.")
    if status not in APPT_STATUSES:
        return bad("Choose the new status.")
    row = fetch_one("SELECT notes FROM appointments WHERE id=?", (aid,))
    if not row:
        return bad("Appointment not found.")
    execute("UPDATE appointments SET status=?, notes=? WHERE id=?", (status, (notes or "").strip() or row["notes"], aid))
    log_activity(user, "Updated appointment", f"A{aid:05d} → {status}")
    return ok(f"Appointment **A{aid:05d}** marked **{status}**.")


def list_appointments(date_text="", doctor_label="All", status="All"):
    where, params = [], []
    day = parse_date(date_text)
    if day:
        where.append("a.appt_date = ?")
        params.append(day.isoformat())
    did = parse_id(doctor_label) if doctor_label and doctor_label != "All" else None
    if did:
        where.append("a.doctor_id = ?")
        params.append(did)
    if status and status != "All":
        where.append("a.status = ?")
        params.append(status)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    return query_df(f"""
        SELECT printf('A%05d', a.id) AS "Appt ID", a.appt_date AS "Date", a.appt_time AS "Time",
               printf('P%04d', p.id) AS "Patient ID", p.name AS "Patient", d.name AS "Doctor",
               d.department AS "Department", a.reason AS "Reason", a.status AS "Status", a.notes AS "Notes"
        FROM appointments a JOIN patients p ON p.id = a.patient_id JOIN doctors d ON d.id = a.doctor_id
        {where_sql}
        ORDER BY a.appt_date DESC, a.appt_time LIMIT 1000""", tuple(params))


def appointment_choices():
    since = (today() - dt.timedelta(days=14)).isoformat()
    rows = fetch_all("""
        SELECT a.id, a.appt_date, a.appt_time, p.name AS patient, d.name AS doctor
        FROM appointments a JOIN patients p ON p.id = a.patient_id JOIN doctors d ON d.id = a.doctor_id
        WHERE a.status = 'Scheduled' AND a.appt_date >= ? ORDER BY a.appt_date, a.appt_time LIMIT 400""", (since,))
    return [f"A{r['id']:05d} · {r['appt_date']} {r['appt_time']} · {r['patient']} → {r['doctor']}" for r in rows]


# ---------- beds & admissions ----------
def bed_choices():
    rows = fetch_all("SELECT * FROM beds WHERE status='Available' ORDER BY ward, id")
    return [f"{r['id']} · {r['ward']} · {r['bed_type']} · {money(r['daily_rate'])}/day" for r in rows]


def admission_choices():
    rows = fetch_all("""SELECT ad.id, p.name, ad.bed_id, ad.admit_date FROM admissions ad
                        JOIN patients p ON p.id = ad.patient_id WHERE ad.status = 'Admitted' ORDER BY ad.admit_date""")
    return [f"ADM{r['id']:04d} · {r['name']} · bed {r['bed_id']} · since {r['admit_date']}" for r in rows]


def admit_patient(user, patient_label, doctor_label, bed_label, diagnosis):
    if not can(user, "admissions"):
        return denied(user, "admissions")
    pid, did, bed = parse_id(patient_label), parse_id(doctor_label), parse_code(bed_label)
    if not pid:
        return bad("Choose a patient.")
    if not did:
        return bad("Choose the treating doctor.")
    if not bed:
        return bad("Choose a free bed.")
    if scalar("SELECT COUNT(*) FROM admissions WHERE patient_id=? AND status='Admitted'", (pid,)):
        return bad("This patient is already admitted.")
    b = fetch_one("SELECT ward, status FROM beds WHERE id=?", (bed,))
    if not b or b["status"] != "Available":
        return bad(f"Bed {esc(bed)} is no longer free — pick another.")
    conn = get_conn()
    try:
        cur = conn.execute("INSERT INTO admissions(patient_id, doctor_id, bed_id, admit_date, diagnosis, status)"
                           " VALUES (?,?,?,?,?,'Admitted')", (pid, did, bed, today().isoformat(), (diagnosis or "").strip()))
        conn.execute("UPDATE beds SET status='Occupied' WHERE id=?", (bed,))
        conn.commit()
        new_id = cur.lastrowid
    finally:
        conn.close()
    log_activity(user, "Admitted patient", f"ADM{new_id:04d} · P{pid:04d} → {bed}")
    return ok(f"Admitted to bed **{esc(bed)}** ({b['ward']}). Admission number **ADM{new_id:04d}**.")


def discharge_patient(user, admission_label):
    if not can(user, "admissions"):
        return denied(user, "admissions")
    adm_id = parse_id(admission_label)
    if not adm_id:
        return bad("Choose the admission to discharge.")
    a = fetch_one("""SELECT ad.*, b.daily_rate, b.ward, p.name AS patient, d.fee FROM admissions ad
                     JOIN beds b ON b.id = ad.bed_id JOIN patients p ON p.id = ad.patient_id
                     LEFT JOIN doctors d ON d.id = ad.doctor_id WHERE ad.id = ?""", (adm_id,))
    if not a or a["status"] != "Admitted":
        return bad("That admission is already closed.")
    days = max(1, (today() - parse_date(a["admit_date"])).days)
    room, visits = days * a["daily_rate"], days * (a["fee"] or 0)
    conn = get_conn()
    try:
        conn.execute("UPDATE admissions SET status='Discharged', discharge_date=? WHERE id=?", (today().isoformat(), adm_id))
        conn.execute("UPDATE beds SET status='Available' WHERE id=?", (a["bed_id"],))
        cur = conn.execute(
            "INSERT INTO invoices(patient_id, invoice_date, consultation, room, total, status, notes)"
            " VALUES (?,?,?,?,?,'Pending',?)",
            (a["patient_id"], today().isoformat(), visits, room, visits + room,
             f"Auto-generated on discharge (ADM{adm_id:04d}, {days} day(s) in {a['ward']})"))
        conn.commit()
        inv_id = cur.lastrowid
    finally:
        conn.close()
    log_activity(user, "Discharged patient", f"ADM{adm_id:04d} · bed {a['bed_id']} · INV{inv_id:05d}")
    return ok(f"Discharged **{esc(a['patient'])}** after {days} day(s); bed **{a['bed_id']}** is free again. "
              f"Invoice **INV{inv_id:05d}** for {money(visits + room)} (room + doctor visits) is waiting in Billing.")


def list_admissions():
    d = query_df("""
        SELECT printf('ADM%04d', ad.id) AS "Admission", printf('P%04d', p.id) AS "Patient ID", p.name AS "Patient",
               p.age AS "Age", ad.bed_id AS "Bed", b.ward AS "Ward", doc.name AS "Doctor",
               ad.diagnosis AS "Diagnosis", ad.admit_date AS "Admitted", b.daily_rate AS rate
        FROM admissions ad JOIN patients p ON p.id = ad.patient_id JOIN beds b ON b.id = ad.bed_id
        LEFT JOIN doctors doc ON doc.id = ad.doctor_id
        WHERE ad.status = 'Admitted' ORDER BY ad.admit_date""")
    if not d.empty:
        d["Days"] = d["Admitted"].map(lambda s: max(1, (today() - parse_date(s)).days))
        d["Room charges so far"] = (d["Days"] * d["rate"]).map(money)
    return d.drop(columns=["rate"])


def beds_grid_html():
    rows = fetch_all("""
        SELECT b.id, b.ward, b.bed_type, b.daily_rate, b.status, p.name AS patient, ad.admit_date
        FROM beds b LEFT JOIN admissions ad ON ad.bed_id = b.id AND ad.status = 'Admitted'
        LEFT JOIN patients p ON p.id = ad.patient_id ORDER BY b.id""")
    legend = ("<div class='legend-row'><span><i style='background:#0aac23'></i>✅ Available</span>"
              "<span><i style='background:#257de0'></i>🛏️ Occupied</span>"
              "<span><i style='background:#fbb315'></i>🔧 Maintenance</span></div>")
    parts = [legend]
    for ward, (_, _, bed_type, rate) in WARDS.items():
        beds = [r for r in rows if r["ward"] == ward]
        if not beds:
            continue
        occupied = sum(r["status"] == "Occupied" for r in beds)
        usable = sum(r["status"] != "Maintenance" for r in beds)
        tiles = []
        for r in beds:
            if r["status"] == "Occupied":
                days = max(1, (today() - parse_date(r["admit_date"])).days) if r["admit_date"] else 0
                body = f"🛏️ {esc((r['patient'] or 'Occupied')[:18])}<br>day {days}"
            elif r["status"] == "Maintenance":
                body = "🔧 Maintenance"
            else:
                body = "✅ Available"
            tiles.append(f"<div class='bed {r['status'].lower()}'><b>{esc(r['id'])}</b><br>{body}</div>")
        parts.append(f"<div class='ward'><div class='ward-head'>{esc(ward)}"
                     f"<span>{occupied}/{usable} occupied · {bed_type} · {money(rate)}/day</span></div>"
                     f"<div class='bed-grid'>{''.join(tiles)}</div></div>")
    return "".join(parts)


# ---------- pharmacy ----------
def medicine_status(stock, reorder_level, expiry):
    exp = parse_date(expiry)
    if exp and exp < today():
        return "⛔ Expired"
    if (stock or 0) <= (reorder_level or 0):
        return "🔴 Low stock"
    if exp and exp <= today() + dt.timedelta(days=60):
        return "⚠️ Expiring soon"
    return "✅ OK"


def list_medicines(search=""):
    s = (search or "").strip()
    like = f"%{s}%"
    d = query_df("""SELECT id, name, category, unit, stock, unit_price, reorder_level, expiry_date, supplier
                    FROM medicines WHERE ? = '' OR name LIKE ? OR category LIKE ? OR supplier LIKE ?
                    ORDER BY name""", (s, like, like, like))
    if d.empty:
        return d
    d.insert(0, "Status", [medicine_status(r.stock, r.reorder_level, r.expiry_date) for r in d.itertuples()])
    d["Stock value"] = (d["stock"] * d["unit_price"]).map(money)
    d["unit_price"] = d["unit_price"].map(lambda x: f"{CURRENCY}{x:,.2f}")
    d.insert(0, "Code", d.pop("id").map(lambda i: f"M{i:03d}"))
    return d.rename(columns={"name": "Medicine", "category": "Category", "unit": "Unit", "stock": "In stock",
                             "unit_price": "Unit price", "reorder_level": "Reorder at", "expiry_date": "Expiry",
                             "supplier": "Supplier"})


def medicine_choices():
    return [f"M{r['id']:03d} · {r['name']}" for r in fetch_all("SELECT id, name FROM medicines ORDER BY name")]


def add_medicine(user, name, category, unit, stock, price, reorder_level, expiry, supplier):
    if not can(user, "pharmacy"):
        return denied(user, "pharmacy stock")
    name = (name or "").strip()
    stock, price, reorder_level = num(stock, -1), num(price, -1), num(reorder_level, -1)
    exp = parse_date(expiry)
    if len(name) < 2:
        return bad("Enter the medicine name.")
    if stock < 0 or price < 0 or reorder_level < 0:
        return bad("Stock, price and reorder level must be zero or more.")
    if not exp:
        return bad("Enter the expiry date as YYYY-MM-DD.")
    if scalar("SELECT COUNT(*) FROM medicines WHERE lower(name)=lower(?)", (name,)):
        return bad(f"**{esc(name)}** is already in the list — use *Update stock* instead.")
    new_id = execute("INSERT INTO medicines(name, category, unit, stock, unit_price, reorder_level, expiry_date, supplier)"
                     " VALUES (?,?,?,?,?,?,?,?)",
                     (name, (category or "").strip(), (unit or "").strip(), int(stock), price, int(reorder_level),
                      exp.isoformat(), (supplier or "").strip()))
    log_activity(user, "Added medicine", f"M{new_id:03d} {name}")
    return ok(f"Added **{esc(name)}** as **M{new_id:03d}**.")


def adjust_stock(user, medicine_label, direction, quantity):
    if not can(user, "pharmacy"):
        return denied(user, "pharmacy stock")
    mid = parse_id(medicine_label)
    qty = int(num(quantity, 0))
    if not mid:
        return bad("Choose a medicine.")
    if qty <= 0:
        return bad("Enter a quantity above zero.")
    m = fetch_one("SELECT name, stock, unit FROM medicines WHERE id=?", (mid,))
    if not m:
        return bad("Medicine not found.")
    change = qty if str(direction).startswith("Add") else -qty
    if m["stock"] + change < 0:
        return bad(f"Only {m['stock']} {esc(m['unit'] or 'units')} of {esc(m['name'])} in stock.")
    execute("UPDATE medicines SET stock = stock + ? WHERE id=?", (change, mid))
    log_activity(user, "Stock " + ("added" if change > 0 else "removed"), f"M{mid:03d} {m['name']} {change:+d}")
    return ok(f"{esc(m['name'])}: stock {m['stock']} → **{m['stock'] + change}**.")


# ---------- billing ----------
def create_invoice(user, patient_label, consultation, lab, pharmacy, room, other, discount, status, mode, notes):
    if not can(user, "billing"):
        return denied(user, "billing"), ""
    pid = parse_id(patient_label)
    if not pid:
        return bad("Choose a patient."), ""
    charges = [num(x) for x in (consultation, lab, pharmacy, room, other)]
    disc = num(discount)
    if any(v < 0 for v in charges + [disc]):
        return bad("Amounts can't be negative."), ""
    subtotal = sum(charges)
    if subtotal <= 0:
        return bad("Add at least one charge."), ""
    if disc > subtotal:
        return bad("The discount can't be larger than the charges."), ""
    paid = status == "Paid"
    if paid and mode not in PAYMENT_MODES:
        return bad("Choose how the patient paid."), ""
    total = subtotal - disc
    new_id = execute(
        "INSERT INTO invoices(patient_id, invoice_date, consultation, lab, pharmacy, room, other, discount, total,"
        " status, payment_mode, paid_on, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (pid, today().isoformat(), *charges, disc, total, "Paid" if paid else "Pending",
         mode if paid else None, today().isoformat() if paid else None, (notes or "").strip()))
    log_activity(user, "Created invoice", f"INV{new_id:05d} · P{pid:04d} · {money(total)}")
    return (ok(f"Invoice **INV{new_id:05d}** created for {money(total)} ({'Paid' if paid else 'Pending'})."),
            invoice_receipt_html(f"INV{new_id:05d}"))


def record_payment(user, invoice_label, mode):
    if not can(user, "billing"):
        return denied(user, "billing")
    inv_id = parse_id(invoice_label)
    if not inv_id:
        return bad("Choose a pending invoice.")
    if mode not in PAYMENT_MODES:
        return bad("Choose the payment mode.")
    r = fetch_one("SELECT status, total FROM invoices WHERE id=?", (inv_id,))
    if not r:
        return bad("Invoice not found.")
    if r["status"] == "Paid":
        return bad(f"INV{inv_id:05d} is already paid.")
    execute("UPDATE invoices SET status='Paid', payment_mode=?, paid_on=? WHERE id=?", (mode, today().isoformat(), inv_id))
    log_activity(user, "Recorded payment", f"INV{inv_id:05d} · {money(r['total'])} · {mode}")
    return ok(f"Payment of **{money(r['total'])}** recorded for **INV{inv_id:05d}** ({mode}).")


def list_invoices(status="All"):
    where = "WHERE i.status = ?" if status in ("Paid", "Pending") else ""
    params = (status,) if where else ()
    d = query_df(f"""
        SELECT printf('INV%05d', i.id) AS "Invoice", i.invoice_date AS "Date", printf('P%04d', p.id) AS "Patient ID",
               p.name AS "Patient", i.consultation AS "Consultation", i.lab AS "Lab", i.pharmacy AS "Pharmacy",
               i.room AS "Room", i.other AS "Other", i.discount AS "Discount", i.total AS "Total",
               i.status AS "Status", COALESCE(i.payment_mode, '—') AS "Paid by", i.notes AS "Notes"
        FROM invoices i JOIN patients p ON p.id = i.patient_id {where}
        ORDER BY i.id DESC LIMIT 1000""", params)
    for col in ["Consultation", "Lab", "Pharmacy", "Room", "Other", "Discount", "Total"]:
        d[col] = d[col].map(money)
    return d


def pending_invoice_choices():
    rows = fetch_all("""SELECT i.id, i.invoice_date, i.total, p.name FROM invoices i JOIN patients p ON p.id = i.patient_id
                        WHERE i.status = 'Pending' ORDER BY i.invoice_date, i.id""")
    return [f"INV{r['id']:05d} · {r['name']} · {money(r['total'])} · {r['invoice_date']}" for r in rows]


def recent_invoice_choices():
    rows = fetch_all("""SELECT i.id, i.invoice_date, p.name FROM invoices i JOIN patients p ON p.id = i.patient_id
                        ORDER BY i.id DESC LIMIT 300""")
    return [f"INV{r['id']:05d} · {r['name']} · {r['invoice_date']}" for r in rows]


def invoice_receipt_html(invoice_label):
    inv_id = parse_id(invoice_label)
    r = fetch_one("""SELECT i.*, p.name, p.phone, p.address FROM invoices i JOIN patients p ON p.id = i.patient_id
                     WHERE i.id = ?""", (inv_id,)) if inv_id else None
    if not r:
        return "<div class='muted'>Choose an invoice to see a printable receipt.</div>"
    lines = [("Consultation / doctor visits", r["consultation"]), ("Laboratory & diagnostics", r["lab"]),
             ("Pharmacy", r["pharmacy"]), ("Room charges", r["room"]), ("Other services", r["other"])]
    rows = "".join(f"<tr><td>{label}</td><td class='amt'>{money(v)}</td></tr>" for label, v in lines if v)
    if r["discount"]:
        rows += f"<tr><td>Discount</td><td class='amt'>− {money(r['discount'])}</td></tr>"
    paid = r["status"] == "Paid"
    badge = (f"<span class='badge paid'>✅ PAID · {esc(r['payment_mode'])} · {esc(r['paid_on'])}</span>" if paid
             else "<span class='badge pending'>⏳ PAYMENT PENDING</span>")
    return f"""
    <div class='receipt'>
      <div style='display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap'>
        <div><div style='font-size:18px;font-weight:700'>🏥 {esc(HOSPITAL_NAME)}</div>
             <div class='muted'>{esc(HOSPITAL_ADDRESS)}</div></div>
        <div style='text-align:right'><div style='font-weight:700'>INVOICE INV{r['id']:05d}</div>
             <div class='muted'>Date: {esc(r['invoice_date'])}</div></div>
      </div>
      <hr style='border:none;border-top:1px solid #e7e7e7;margin:12px 0'>
      <div><b>Billed to:</b> {esc(r['name'])} (P{r['patient_id']:04d}) · {esc(r['phone'])}<br>
           <span class='muted'>{esc(r['address'])}</span></div>
      <table>{rows}<tr class='total'><td>Total</td><td class='amt'>{money(r['total'])}</td></tr></table>
      <div style='margin-top:10px'>{badge}</div>
      {f"<div class='muted' style='margin-top:8px'>Note: {esc(r['notes'])}</div>" if r['notes'] else ""}
    </div>"""


# ---------- staff accounts, activity log, exports ----------
def save_user(user, username, full_name, role, password):
    if not can(user, "staff"):
        return denied(user, "staff accounts")
    username = (username or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,30}", username):
        return bad("Username: 3–30 characters (letters, numbers, dot, dash, underscore).")
    if role not in ROLES:
        return bad("Choose a role.")
    if len(password or "") < 6:
        return bad("The password must be at least 6 characters.")
    salt, digest = hash_password(password)
    full_name = (full_name or "").strip() or username
    if fetch_one("SELECT 1 FROM users WHERE username=?", (username,)):
        if username == user["username"] and role != "Admin":
            return bad("You can't remove your own Admin role.")
        execute("UPDATE users SET full_name=?, role=?, salt=?, pw_hash=? WHERE username=?",
                (full_name, role, salt, digest, username))
        log_activity(user, "Updated staff account", f"{username} ({role})")
        return ok(f"Updated **{esc(username)}** ({role}) and set the new password.")
    execute("INSERT INTO users VALUES (?,?,?,?,?,?)", (username, full_name, role, salt, digest, today().isoformat()))
    log_activity(user, "Created staff account", f"{username} ({role})")
    return ok(f"Created **{esc(username)}** with the **{role}** role.")


def list_users():
    return query_df('SELECT username AS "Username", full_name AS "Name", role AS "Role", created_on AS "Created" '
                    "FROM users ORDER BY role, username")


def list_activity(limit=300):
    return query_df('SELECT ts AS "Time", username AS "User", action AS "Action", details AS "Details" '
                    "FROM activity_log ORDER BY id DESC LIMIT ?", (limit,))


EXPORT_QUERIES = {
    "Patients": "SELECT * FROM patients",
    "Doctors": "SELECT * FROM doctors",
    "Appointments": """SELECT a.*, p.name AS patient_name, d.name AS doctor_name, d.department
                       FROM appointments a JOIN patients p ON p.id = a.patient_id JOIN doctors d ON d.id = a.doctor_id""",
    "Admissions": """SELECT ad.*, p.name AS patient_name, b.ward FROM admissions ad
                     JOIN patients p ON p.id = ad.patient_id LEFT JOIN beds b ON b.id = ad.bed_id""",
    "Beds": "SELECT * FROM beds",
    "Medicines": "SELECT * FROM medicines",
    "Invoices": "SELECT i.*, p.name AS patient_name FROM invoices i JOIN patients p ON p.id = i.patient_id",
    "Activity log": "SELECT * FROM activity_log",
}
EXPORT_CHOICES = list(EXPORT_QUERIES) + ["Full database (.db)"]

# ╔══════════════════════════════════════════════════════════════════╗
# ║ 4. DASHBOARD — KPI cards, alerts and charts                      ║
# ╚══════════════════════════════════════════════════════════════════╝
STATUS_COLORS = {"Completed": C["good"], "Scheduled": C["blue"], "No-show": C["serious"], "Cancelled": C["critical"]}
AGE_GROUPS = ["0–12", "13–17", "18–29", "30–44", "45–59", "60+"]


def _fig(title, height=340):
    fig = go.Figure()
    fig.update_layout(
        title=dict(text=f"<b>{title}</b>", x=0.02, xanchor="left", font=dict(size=15, color=C["ink"])),
        height=height, margin=dict(l=16, r=16, t=72, b=16),
        paper_bgcolor=C["surface"], plot_bgcolor=C["surface"],
        font=dict(family=FONT, size=12, color=C["ink2"]),
        legend=dict(orientation="h", x=0, xanchor="left", y=1.02, yanchor="bottom", font=dict(color=C["ink2"])),
        hoverlabel=dict(bgcolor=C["surface"], bordercolor=C["axis"], font=dict(family=FONT, color=C["ink"])),
        bargap=0.35,
    )
    fig.update_xaxes(showgrid=False, showline=True, linecolor=C["axis"], zeroline=False, ticks="")
    fig.update_yaxes(showgrid=True, gridcolor=C["grid"], showline=False, zeroline=False, ticks="")
    try:
        fig.update_layout(barcornerradius=4)  # rounded bar ends (Plotly ≥ 5.19)
    except Exception:
        pass
    return fig


def _no_data(fig, text="No data yet"):
    fig.add_annotation(text=text, x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False,
                       font=dict(size=14, color=C["ink2"]))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return fig


def fig_appointment_trend():
    end = today()
    start = end - dt.timedelta(days=29)
    d = query_df("""SELECT appt_date AS day, COUNT(*) AS n FROM appointments
                    WHERE appt_date BETWEEN ? AND ? AND status != 'Cancelled' GROUP BY appt_date""",
                 (start.isoformat(), end.isoformat()))
    fig = _fig("Appointments per day · last 30 days")
    if d.empty:
        return _no_data(fig)
    counts = dict(zip(d["day"], d["n"]))
    days = [start + dt.timedelta(days=i) for i in range(30)]
    fig.add_trace(go.Scatter(
        x=days, y=[int(counts.get(x.isoformat(), 0)) for x in days], mode="lines", name="Appointments",
        line=dict(color=C["blue"], width=2), fill="tozeroy", fillcolor="rgba(37,125,224,0.10)",
        hovertemplate="%{x|%a %d %b}: <b>%{y}</b> appointments<extra></extra>"))
    fig.update_layout(showlegend=False, hovermode="x")
    fig.update_xaxes(tickformat="%d %b", showspikes=True, spikecolor=C["axis"], spikethickness=1, spikedash="dot")
    fig.update_yaxes(rangemode="tozero")
    return fig


def fig_appointment_status():
    start = (today() - dt.timedelta(days=29)).isoformat()
    d = query_df("""SELECT status, COUNT(*) AS n FROM appointments
                    WHERE appt_date BETWEEN ? AND ? GROUP BY status""", (start, today().isoformat()))
    fig = _fig("Appointment outcomes · last 30 days")
    if d.empty:
        return _no_data(fig)
    order = [s for s in STATUS_COLORS if s in set(d["status"])]
    values = d.set_index("status").reindex(order)["n"].tolist()
    fig.add_trace(go.Pie(
        labels=order, values=values, hole=0.62, sort=False, direction="clockwise",
        marker=dict(colors=[STATUS_COLORS[s] for s in order], line=dict(color=C["surface"], width=2)),
        textinfo="label+percent", textposition="outside", outsidetextfont=dict(color=C["ink"], size=12),
        hovertemplate="%{label}: <b>%{value}</b> (%{percent})<extra></extra>"))
    fig.add_annotation(text=f"<b>{sum(values):,}</b><br>appointments", x=0.5, y=0.5, xref="paper", yref="paper",
                       showarrow=False, font=dict(size=16, color=C["ink"]))
    fig.update_layout(showlegend=False, margin=dict(l=40, r=40, t=72, b=24))
    return fig


def fig_department_load():
    start = (today() - dt.timedelta(days=89)).isoformat()
    d = query_df("""SELECT doc.department AS dept, COUNT(*) AS n FROM appointments a
                    JOIN doctors doc ON doc.id = a.doctor_id
                    WHERE a.appt_date BETWEEN ? AND ? AND a.status != 'Cancelled'
                    GROUP BY doc.department ORDER BY n""", (start, today().isoformat()))
    fig = _fig("Appointments by department · last 90 days")
    if d.empty:
        return _no_data(fig)
    fig.add_trace(go.Bar(x=d["n"], y=d["dept"], orientation="h", name="Appointments", marker=dict(color=C["blue"]),
                         hovertemplate="%{y}: <b>%{x}</b> appointments<extra></extra>"))
    fig.update_layout(showlegend=False, bargap=0.3)
    fig.update_xaxes(showgrid=True, gridcolor=C["grid"], showline=False)
    fig.update_yaxes(showgrid=False, showline=True, linecolor=C["axis"])
    return fig


def fig_revenue():
    current = pd.Period(today().strftime("%Y-%m"), freq="M")
    months = pd.period_range(end=current, periods=6, freq="M")
    keys, labels = [str(m) for m in months], [m.strftime("%b %Y") for m in months]
    d = query_df("""SELECT substr(invoice_date, 1, 7) AS month, status, SUM(total) AS amount FROM invoices
                    WHERE invoice_date >= ? GROUP BY month, status""", (keys[0] + "-01",))
    fig = _fig("Billing by month · collected vs pending")
    if d.empty:
        return _no_data(fig)
    for status, color, name in [("Paid", C["blue"], "Collected"), ("Pending", C["orange"], "Pending")]:
        amounts = [float(d[(d["month"] == k) & (d["status"] == status)]["amount"].sum()) for k in keys]
        fig.add_trace(go.Bar(
            x=labels, y=amounts, name=name, marker=dict(color=color, line=dict(color=C["surface"], width=2)),
            hovertemplate=f"%{{x}} · {name}: <b>{CURRENCY}%{{y:,.0f}}</b><extra></extra>"))
    fig.update_layout(barmode="stack")
    fig.update_yaxes(tickprefix=CURRENCY, tickformat="~s")
    return fig


def fig_bed_occupancy():
    d = query_df("SELECT ward, status, COUNT(*) AS n FROM beds GROUP BY ward, status")
    fig = _fig("Bed occupancy by ward")
    if d.empty:
        return _no_data(fig)
    wards = list(reversed([w for w in WARDS if w in set(d["ward"])]))
    for status, color in [("Occupied", C["blue"]), ("Available", C["good"]), ("Maintenance", C["warning"])]:
        counts = [int(d[(d["ward"] == w) & (d["status"] == status)]["n"].sum()) for w in wards]
        if sum(counts) == 0:
            continue
        fig.add_trace(go.Bar(
            x=counts, y=wards, orientation="h", name=status,
            marker=dict(color=color, line=dict(color=C["surface"], width=2)),
            hovertemplate=f"%{{y}} · {status}: <b>%{{x}}</b> beds<extra></extra>"))
    fig.update_layout(barmode="stack", bargap=0.3)
    fig.update_xaxes(showgrid=True, gridcolor=C["grid"], showline=False, title_text="beds")
    fig.update_yaxes(showgrid=False, showline=True, linecolor=C["axis"])
    return fig


def fig_patient_demographics():
    p = query_df("SELECT age, gender FROM patients WHERE age IS NOT NULL")
    fig = _fig("Registered patients by age group")
    if p.empty:
        return _no_data(fig)
    p["group"] = pd.cut(p["age"], bins=[0, 13, 18, 30, 45, 60, 200], right=False, labels=AGE_GROUPS)
    for gender, color in zip(GENDERS, [C["blue"], C["orange"], C["aqua"]]):
        counts = p.loc[p["gender"] == gender, "group"].value_counts().reindex(AGE_GROUPS, fill_value=0)
        if counts.sum() == 0:
            continue
        fig.add_trace(go.Bar(x=AGE_GROUPS, y=counts.tolist(), name=gender, marker=dict(color=color),
                             hovertemplate=f"%{{x}} · {gender}: <b>%{{y}}</b> patients<extra></extra>"))
    fig.update_layout(barmode="group", bargroupgap=0.12)
    fig.update_xaxes(title_text="age")
    return fig


def kpi_cards_html():
    t = today().isoformat()
    month_start = today().replace(day=1).isoformat()
    total_patients = scalar("SELECT COUNT(*) FROM patients")
    new_patients = scalar("SELECT COUNT(*) FROM patients WHERE registered_on >= ?", (month_start,))
    appts_today = scalar("SELECT COUNT(*) FROM appointments WHERE appt_date=? AND status != 'Cancelled'", (t,))
    done_today = scalar("SELECT COUNT(*) FROM appointments WHERE appt_date=? AND status='Completed'", (t,))
    waiting_today = scalar("SELECT COUNT(*) FROM appointments WHERE appt_date=? AND status='Scheduled'", (t,))
    occupied = scalar("SELECT COUNT(*) FROM beds WHERE status='Occupied'")
    usable = scalar("SELECT COUNT(*) FROM beds WHERE status != 'Maintenance'")
    revenue = scalar("SELECT SUM(total) FROM invoices WHERE status='Paid' AND paid_on >= ?", (month_start,))
    n_paid = scalar("SELECT COUNT(*) FROM invoices WHERE status='Paid' AND paid_on >= ?", (month_start,))
    dues = scalar("SELECT SUM(total) FROM invoices WHERE status='Pending'")
    n_dues = scalar("SELECT COUNT(*) FROM invoices WHERE status='Pending'")
    doctors = scalar("SELECT COUNT(*) FROM doctors WHERE status='Active'")
    departments = scalar("SELECT COUNT(DISTINCT department) FROM doctors WHERE status='Active'")
    statuses = [medicine_status(m["stock"], m["reorder_level"], m["expiry_date"])
                for m in fetch_all("SELECT stock, reorder_level, expiry_date FROM medicines")]
    low = sum(s.startswith("🔴") for s in statuses)
    expiring = sum(s.startswith(("⚠️", "⛔")) for s in statuses)
    occupancy = f"{100 * occupied / usable:.0f}%" if usable else "—"
    cards = [
        ("🧑‍🤝‍🧑 Total patients", f"{total_patients:,}", f"+{new_patients} registered this month"),
        ("📅 Today's appointments", f"{appts_today}", f"{done_today} seen · {waiting_today} waiting"),
        ("🛏️ In-patients", f"{occupied}", f"{usable - occupied} beds free"),
        ("📈 Bed occupancy", occupancy, f"{occupied} of {usable} usable beds"),
        ("💰 Collected this month", money(revenue), f"{n_paid} payments"),
        ("⏳ Outstanding dues", money(dues), f"{n_dues} pending invoices"),
        ("🩺 Active doctors", f"{doctors}", f"across {departments} departments"),
        ("💊 Pharmacy alerts", f"{low + expiring}", f"{low} low stock · {expiring} expiring/expired"),
    ]
    tiles = "".join(f"<div class='kpi'><div class='label'>{a}</div><div class='value'>{b}</div>"
                    f"<div class='sub'>{c}</div></div>" for a, b, c in cards)
    return f"<div class='kpi-grid'>{tiles}</div>"


def todays_schedule():
    return query_df("""
        SELECT a.appt_time AS "Time", p.name AS "Patient", d.name AS "Doctor", d.department AS "Department",
               a.reason AS "Reason", a.status AS "Status"
        FROM appointments a JOIN patients p ON p.id = a.patient_id JOIN doctors d ON d.id = a.doctor_id
        WHERE a.appt_date = ? ORDER BY a.appt_time""", (today().isoformat(),))


def alerts_html():
    items = []
    for m in fetch_all("SELECT name, stock, reorder_level, expiry_date FROM medicines ORDER BY name"):
        s = medicine_status(m["stock"], m["reorder_level"], m["expiry_date"])
        if s.startswith("⛔"):
            items.append((0, f"⛔ <b>Expired stock:</b> {esc(m['name'])} (expired {m['expiry_date']})"))
        elif s.startswith("🔴"):
            items.append((1, f"🔴 <b>Low stock:</b> {esc(m['name'])} — {m['stock']} left (reorder at {m['reorder_level']})"))
        elif s.startswith("⚠️"):
            items.append((2, f"⚠️ <b>Expiring soon:</b> {esc(m['name'])} on {m['expiry_date']}"))
    for w in fetch_all("""SELECT ward, SUM(status='Occupied') AS occ, SUM(status != 'Maintenance') AS usable
                          FROM beds GROUP BY ward"""):
        if w["usable"] and w["occ"] / w["usable"] >= 0.85:
            items.append((1, f"🛏️ <b>{esc(w['ward'])} nearly full:</b> {w['occ']} of {w['usable']} beds occupied"))
    cutoff = (today() - dt.timedelta(days=30)).isoformat()
    overdue = fetch_one("SELECT COUNT(*), SUM(total) FROM invoices WHERE status='Pending' AND invoice_date < ?", (cutoff,))
    if overdue and overdue[0]:
        items.append((2, f"💳 <b>Overdue bills:</b> {overdue[0]} invoices pending 30+ days ({money(overdue[1])})"))
    down = [r[0] for r in fetch_all("SELECT id FROM beds WHERE status='Maintenance'")]
    if down:
        items.append((3, f"🔧 <b>Out of service:</b> beds {', '.join(down)}"))
    body = "".join(f"<li>{text}</li>" for _, text in sorted(items, key=lambda x: x[0])) \
        or "<li>✅ All clear — nothing needs attention right now.</li>"
    return f"<div class='panel'><h4>Alerts</h4><ul class='alert-list'>{body}</ul></div>"


def dashboard_outputs():
    return (kpi_cards_html(), fig_appointment_trend(), fig_appointment_status(), fig_department_load(),
            fig_revenue(), fig_bed_occupancy(), fig_patient_demographics(), todays_schedule(), alerts_html())


# ---------- sign-in and exports ----------
def authenticate(username, password):
    """Return the user dict for a correct username/password, else None."""
    username = (username or "").strip().lower()
    row = fetch_one("SELECT * FROM users WHERE username=?", (username,))
    if row and hmac.compare_digest(hash_password(password or "", row["salt"])[1], row["pw_hash"]):
        user = {"username": row["username"], "full_name": row["full_name"], "role": row["role"]}
        log_activity(user, "Signed in")
        return user
    return None


def set_password(username, password):
    salt, digest = hash_password(password)
    execute("UPDATE users SET salt=?, pw_hash=? WHERE username=?", (salt, digest, username))


def export_bytes(which):
    """Return (file name, file bytes, MIME type) for a CSV export or a copy of the whole database."""
    stamp = now().strftime("%Y%m%d_%H%M")
    if which == "Full database (.db)":
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "hospital.db")
            src, dst = get_conn(), sqlite3.connect(path)
            try:
                src.backup(dst)
            finally:
                src.close()
                dst.close()
            with open(path, "rb") as f:
                data = f.read()
        return f"hospital_{stamp}.db", data, "application/octet-stream"
    data = query_df(EXPORT_QUERIES[which]).to_csv(index=False).encode("utf-8")
    return f"{which.lower().replace(' ', '_')}_{stamp}.csv", data, "text/csv"
