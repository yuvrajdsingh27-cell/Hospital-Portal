"""🏥 Hospital Management Portal — Streamlit app.

Run on your computer:   pip install -r requirements.txt   then   streamlit run app.py
Deploy for free:        push this folder to GitHub and deploy it on share.streamlit.io (see README.md)
"""
import datetime as dt

import streamlit as st

import hospital as H

st.set_page_config(page_title=f"{H.HOSPITAL_NAME} · Portal", page_icon="🏥", layout="wide")

st.markdown("""<style>
.login-banner {text-align: center; padding: 24px 8px 8px;}
.login-banner .logo {font-size: 48px; line-height: 1;}
.login-banner h1 {font-size: 24px; margin: 10px 0 4px; padding: 0;}
.login-banner p {opacity: .75; margin: 0; font-size: 14px;}
.kpi-grid {display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 8px;}
@media (max-width: 900px) {.kpi-grid {grid-template-columns: repeat(2, minmax(0, 1fr));}}
.kpi {background: #fff; border: 1px solid rgba(11,11,11,.10); border-radius: 12px; padding: 14px 16px;}
.kpi .label {font-size: 13px; color: #666;}
.kpi .value {font-size: 26px; font-weight: 650; color: #191919; margin-top: 6px; line-height: 1.15;}
.kpi .sub {font-size: 12px; color: #666; margin-top: 4px;}
.panel {background: #fff; color: #191919; border: 1px solid rgba(11,11,11,.10); border-radius: 12px; padding: 14px 16px;}
.panel h4 {margin: 0 0 6px; padding: 0; font-size: 15px; color: #191919;}
.alert-list {list-style: none; padding: 0; margin: 0;}
.alert-list li {padding: 7px 0; margin: 0; border-bottom: 1px solid #e7e7e7; font-size: 13px; color: #191919;}
.alert-list li:last-child {border-bottom: none;}
.ward {margin-bottom: 16px;}
.ward-head {font-weight: 600; margin-bottom: 6px; font-size: 14px;}
.ward-head span {font-weight: 400; opacity: .7; margin-left: 8px; font-size: 13px;}
.bed-grid {display: flex; flex-wrap: wrap; gap: 8px;}
.bed {width: 132px; min-height: 60px; border-radius: 10px; padding: 8px 10px; font-size: 12px; line-height: 1.4; color: #fff;}
.bed b {font-size: 13px;}
.bed.available {background: #0aac23;}
.bed.occupied {background: #257de0;}
.bed.maintenance {background: #fbb315; color: #0b0b0b;}
.legend-row {display: flex; gap: 18px; font-size: 13px; margin-bottom: 12px; flex-wrap: wrap;}
.legend-row i {display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 6px; vertical-align: -1px;}
.receipt, .profile {background: #fff; color: #191919; border: 1px solid rgba(11,11,11,.10); border-radius: 12px; padding: 18px 20px; margin-bottom: 12px;}
.receipt table {width: 100%; border-collapse: collapse; margin-top: 12px; display: table;}
.receipt td {padding: 7px 0; border: none; border-bottom: 1px solid #e7e7e7; color: #191919; background: #fff;}
.receipt td.amt {text-align: right; font-variant-numeric: tabular-nums;}
.receipt .total td {font-weight: 700; border-bottom: none; font-size: 15px;}
.badge {display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600;}
.badge.paid {background: #e3f6e6; color: #006c10;}
.badge.pending {background: #fff4dc; color: #7a5200;}
.muted {color: #666; font-size: 13px;}
.profile-grid {display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px 18px; margin-top: 12px; font-size: 14px;}
.profile-grid span {color: #666; display: block; font-size: 12px;}
</style>""", unsafe_allow_html=True)


# ───────────────────────── helpers ─────────────────────────
def secret(name):
    """Read a value from Streamlit secrets (returns None when there is no secrets file)."""
    try:
        return st.secrets.get(name)
    except Exception:
        return None


@st.cache_resource
def start_database():
    """Runs once per server start: create tables + sample data, apply the admin password secret."""
    H.init_database()
    admin_password = secret("ADMIN_PASSWORD")
    if admin_password:
        H.set_password("admin", str(admin_password))
    return True


def html(block):
    st.markdown(block, unsafe_allow_html=True)


def table(df, height=None):
    if df is None or df.empty:
        st.info("Nothing to show yet.")
    elif height:
        st.dataframe(df, hide_index=True, height=height)
    else:
        st.dataframe(df, hide_index=True)


def chart(fig):
    st.plotly_chart(fig, theme=None)  # theme=None keeps the app's own chart colours


def outcome(msg, clear=(), keep=None):
    """Show the result of an action. On success: reset the form, rerun so every table/list updates."""
    if msg.startswith("✅"):
        st.session_state["flash"] = msg
        if keep:
            st.session_state.update(keep)
        for key in clear:
            st.session_state.pop(key, None)
        st.rerun()
    elif msg.startswith("⛔"):
        st.error(msg)
    else:
        st.warning(msg)


def read_only_note(user, area, label):
    if not H.can(user, area):
        st.info(f"🔒 Your role ({user['role']}) can view this page but not {label}.")


# ───────────────────────── sign-in ─────────────────────────
def login_page():
    _, middle, _ = st.columns([1, 1.3, 1])
    with middle:
        html(f"<div class='login-banner'><div class='logo'>🏥</div><h1>{H.esc(H.HOSPITAL_NAME)}</h1>"
             f"<p>Hospital Management Portal · staff sign-in</p></div>")
        with st.form("login"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Sign in", type="primary"):
                user = H.authenticate(username, password)
                if user:
                    st.session_state["user"] = user
                    st.rerun()
                st.error("Wrong username or password.")
        demo = ["doctor / doctor123", "reception / reception123", "pharmacy / pharmacy123"]
        if not secret("ADMIN_PASSWORD"):
            demo.insert(0, "admin / admin123")
        st.caption("Demo accounts — " + " · ".join(demo))


# ───────────────────────── pages ─────────────────────────
def page_dashboard(user):
    st.title("📊 Dashboard")
    html(H.kpi_cards_html())
    for left_fig, right_fig in [(H.fig_appointment_trend, H.fig_appointment_status),
                                (H.fig_department_load, H.fig_revenue),
                                (H.fig_bed_occupancy, H.fig_patient_demographics)]:
        left, right = st.columns(2)
        with left:
            chart(left_fig())
        with right:
            chart(right_fig())
    left, right = st.columns([3, 2])
    with left:
        st.subheader("📅 Today's schedule")
        table(H.todays_schedule())
    with right:
        html(H.alerts_html())


PATIENT_KEYS = ["pt_name", "pt_age", "pt_gender", "pt_blood", "pt_phone", "pt_email", "pt_address",
                "pt_emergency", "pt_history"]


def page_patients(user):
    st.title("🧑‍🤝‍🧑 Patients")
    directory, register, record = st.tabs(["Directory", "Register a patient", "Patient record"])
    with directory:
        query = st.text_input("Search", placeholder="Name, phone or patient ID (e.g. P0012)")
        table(H.list_patients(query), height=540)
    with register:
        read_only_note(user, "patients", "register patients")
        with st.form("new_patient"):
            c1, c2, c3, c4 = st.columns([3, 1, 1, 1])
            name = c1.text_input("Full name *", key="pt_name")
            age = c2.number_input("Age *", min_value=0, max_value=120, value=None, step=1, key="pt_age")
            gender = c3.selectbox("Gender *", H.GENDERS, key="pt_gender")
            blood = c4.selectbox("Blood group", H.BLOOD_GROUPS, index=len(H.BLOOD_GROUPS) - 1, key="pt_blood")
            c1, c2 = st.columns(2)
            phone = c1.text_input("Phone *", placeholder="+91 98765 43210", key="pt_phone")
            email = c2.text_input("Email", key="pt_email")
            address = st.text_area("Address", key="pt_address")
            c1, c2 = st.columns(2)
            emergency = c1.text_input("Emergency contact (name & phone)", key="pt_emergency")
            history = c2.text_input("Medical history / allergies", key="pt_history")
            if st.form_submit_button("Register patient", type="primary"):
                outcome(H.add_patient(user, name, age, gender, phone, email, blood, address, emergency, history),
                        clear=PATIENT_KEYS)
    with record:
        label = st.selectbox("Choose a patient", H.patient_choices(), index=None, placeholder="Type a name or ID…")
        if label:
            card, appts, stays, bills = H.patient_profile(label)
            html(card)
            st.markdown("##### Appointments")
            table(appts)
            left, right = st.columns(2)
            with left:
                st.markdown("##### Admissions")
                table(stays)
            with right:
                st.markdown("##### Invoices")
                table(bills)


def page_appointments(user):
    st.title("📅 Appointments")
    book, update, register = st.tabs(["Book an appointment", "Update status", "Appointment register"])
    with book:
        read_only_note(user, "appointments", "book appointments")
        c1, c2 = st.columns(2)
        patient = c1.selectbox("Patient *", H.patient_choices(), index=None, placeholder="Type to search…", key="ap_patient")
        doctor = c2.selectbox("Doctor *", H.doctor_choices(), index=None, placeholder="Choose a doctor", key="ap_doctor")
        c1, c2 = st.columns(2)
        day = c1.date_input("Date *", value=H.today(), min_value=H.today(),
                            max_value=H.today() + dt.timedelta(days=180), key="ap_date")
        slot = c2.selectbox("Time *", H.TIME_SLOTS, index=2, key="ap_time")
        if doctor and day:
            st.markdown(H.free_slots(doctor, day.isoformat()))
        reason = st.text_input("Reason for visit", key="ap_reason")
        if st.button("Book appointment", type="primary"):
            outcome(H.book_appointment(user, patient, doctor, day.isoformat() if day else "", slot, reason),
                    clear=["ap_reason"])
    with update:
        read_only_note(user, "appointments", "update appointments")
        appt = st.selectbox("Scheduled appointment", H.appointment_choices(), index=None,
                            placeholder="Choose an appointment…", key="au_appt")
        status = st.radio("New status", H.APPT_STATUSES, index=1, horizontal=True, key="au_status")
        notes = st.text_area("Doctor's notes / remarks", key="au_notes")
        if st.button("Save status", type="primary"):
            outcome(H.update_appointment(user, appt, status, notes), clear=["au_appt", "au_notes"])
    with register:
        c1, c2, c3, c4 = st.columns([1.3, 0.8, 2, 1])
        all_dates = c2.toggle("All dates", key="af_all")
        day = c1.date_input("Date", value=H.today(), key="af_date", disabled=all_dates)
        doctor = c3.selectbox("Doctor", ["All"] + H.doctor_choices(), key="af_doctor")
        status = c4.selectbox("Status", ["All"] + H.APPT_STATUSES, key="af_status")
        date_text = "" if all_dates or not day else day.isoformat()
        table(H.list_appointments(date_text, doctor, status), height=540)


def page_doctors(user):
    st.title("🩺 Doctors")
    table(H.list_doctors())
    with st.expander("➕ Add a doctor (Admin only)"):
        with st.form("new_doctor"):
            c1, c2 = st.columns(2)
            name = c1.text_input("Name *", placeholder="Dr. Firstname Lastname", key="dr_name")
            dept = c2.selectbox("Department *", H.DEPARTMENTS, index=None, key="dr_dept")
            c1, c2, c3 = st.columns(3)
            qualification = c1.text_input("Qualification", placeholder="MBBS, MD", key="dr_qual")
            phone = c2.text_input("Phone", key="dr_phone")
            fee = c3.number_input(f"Consultation fee ({H.CURRENCY}) *", min_value=0, value=500, step=50, key="dr_fee")
            email = st.text_input("Email", key="dr_email")
            days = st.multiselect("Consulting days *", H.WEEKDAYS, default=H.WEEKDAYS[:5], key="dr_days")
            if st.form_submit_button("Add doctor", type="primary"):
                outcome(H.add_doctor(user, name, dept, qualification, phone, email, fee, days),
                        clear=["dr_name", "dr_dept", "dr_qual", "dr_phone", "dr_fee", "dr_email", "dr_days"])


def page_beds(user):
    st.title("🛏️ Beds & Admissions")
    html(H.beds_grid_html())
    read_only_note(user, "admissions", "admit or discharge patients")
    left, right = st.columns(2)
    with left:
        st.subheader("Admit a patient")
        with st.form("admit"):
            patient = st.selectbox("Patient *", H.patient_choices(), index=None, placeholder="Type to search…", key="ad_patient")
            doctor = st.selectbox("Treating doctor *", H.doctor_choices(), index=None, key="ad_doctor")
            bed = st.selectbox("Free bed *", H.bed_choices(), index=None, key="ad_bed")
            diagnosis = st.text_input("Diagnosis / reason for admission", key="ad_diag")
            if st.form_submit_button("Admit patient", type="primary"):
                outcome(H.admit_patient(user, patient, doctor, bed, diagnosis),
                        clear=["ad_patient", "ad_doctor", "ad_bed", "ad_diag"])
    with right:
        st.subheader("Discharge a patient")
        with st.form("discharge"):
            admission = st.selectbox("Current admission *", H.admission_choices(), index=None, key="dc_adm")
            st.caption("Discharging frees the bed and creates a pending invoice for room charges and daily doctor visits.")
            if st.form_submit_button("Discharge", type="primary"):
                outcome(H.discharge_patient(user, admission), clear=["dc_adm"])
    st.subheader("Current in-patients")
    table(H.list_admissions())


def page_pharmacy(user):
    st.title("💊 Pharmacy")
    read_only_note(user, "pharmacy", "change stock")
    left, right = st.columns([3, 1])
    with left:
        query = st.text_input("Search medicines", placeholder="Name, category or supplier")
        table(H.list_medicines(query), height=560)
    with right:
        with st.form("stock"):
            st.markdown("**Update stock**")
            medicine = st.selectbox("Medicine *", H.medicine_choices(), index=None, key="ph_med")
            action = st.radio("Action", ["Add stock (restock)", "Remove stock (dispensed / damaged)"], key="ph_dir")
            quantity = st.number_input("Quantity *", min_value=0, value=0, step=1, key="ph_qty")
            if st.form_submit_button("Update stock", type="primary"):
                outcome(H.adjust_stock(user, medicine, action, quantity), clear=["ph_qty"])
    with st.expander("➕ Add a new medicine"):
        with st.form("new_medicine"):
            c1, c2, c3 = st.columns(3)
            name = c1.text_input("Name *", key="pm_name")
            category = c2.text_input("Category", placeholder="Antibiotic, Analgesic…", key="pm_cat")
            unit = c3.text_input("Unit", placeholder="Tablet, Bottle…", key="pm_unit")
            c1, c2, c3, c4 = st.columns(4)
            stock = c1.number_input("Opening stock *", min_value=0, value=0, step=1, key="pm_stock")
            price = c2.number_input(f"Unit price ({H.CURRENCY}) *", min_value=0.0, value=0.0, step=1.0, key="pm_price")
            reorder = c3.number_input("Reorder level *", min_value=0, value=50, step=10, key="pm_reorder")
            expiry = c4.date_input("Expiry date *", value=H.today() + dt.timedelta(days=365), key="pm_expiry")
            supplier = st.text_input("Supplier", key="pm_supplier")
            if st.form_submit_button("Add medicine", type="primary"):
                outcome(H.add_medicine(user, name, category, unit, stock, price, reorder,
                                       expiry.isoformat() if expiry else "", supplier),
                        clear=["pm_name", "pm_cat", "pm_unit", "pm_stock", "pm_price", "pm_reorder", "pm_supplier"])


INVOICE_KEYS = ["bl_patient", "bl_consult", "bl_lab", "bl_pharm", "bl_room", "bl_other", "bl_discount", "bl_notes"]


def page_billing(user):
    st.title("💳 Billing")
    read_only_note(user, "billing", "create invoices or record payments")
    create, pay, invoices = st.tabs(["Create invoice", "Record payment", "Invoices & receipts"])
    with create:
        receipt = st.session_state.pop("receipt", None)
        with st.form("invoice"):
            patient = st.selectbox("Patient *", H.patient_choices(), index=None, placeholder="Type to search…", key="bl_patient")
            amounts = {}
            for row in [[("bl_consult", "Consultation"), ("bl_lab", "Lab & diagnostics"), ("bl_pharm", "Pharmacy")],
                        [("bl_room", "Room"), ("bl_other", "Other"), ("bl_discount", "Discount")]]:
                for col, (key, label) in zip(st.columns(3), row):
                    amounts[key] = col.number_input(f"{label} ({H.CURRENCY})", min_value=0, value=0, step=100, key=key)
            c1, c2 = st.columns(2)
            status = c1.radio("Payment status", ["Paid", "Pending"], horizontal=True, key="bl_status")
            mode = c2.selectbox("Paid by", H.PAYMENT_MODES, key="bl_mode")
            notes = st.text_input("Notes", key="bl_notes")
            if st.form_submit_button("Create invoice", type="primary"):
                msg, receipt_html = H.create_invoice(
                    user, patient, amounts["bl_consult"], amounts["bl_lab"], amounts["bl_pharm"], amounts["bl_room"],
                    amounts["bl_other"], amounts["bl_discount"], status, mode, notes)
                outcome(msg, clear=INVOICE_KEYS, keep={"receipt": receipt_html})
        if receipt:
            html(receipt)
    with pay:
        with st.form("payment"):
            invoice = st.selectbox("Pending invoice *", H.pending_invoice_choices(), index=None, key="pay_inv")
            mode = st.selectbox("Paid by", H.PAYMENT_MODES, index=1, key="pay_mode")
            if st.form_submit_button("Mark as paid", type="primary"):
                outcome(H.record_payment(user, invoice, mode), clear=["pay_inv"])
    with invoices:
        show = st.radio("Show", ["All", "Pending", "Paid"], horizontal=True, key="inv_filter")
        table(H.list_invoices(show), height=420)
        invoice = st.selectbox("View / print an invoice", H.recent_invoice_choices(), index=None,
                               placeholder="Choose an invoice…", key="rc_inv")
        if invoice:
            html(H.invoice_receipt_html(invoice))


def page_admin(user):
    st.title("📁 Reports & Admin")
    st.subheader("Export data")
    if H.can(user, "exports"):
        c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
        which = c1.selectbox("What to export", H.EXPORT_CHOICES)
        file_name, data, mime = H.export_bytes(which)
        c2.download_button(f"⬇️ Download {file_name}", data=data, file_name=file_name, mime=mime,
                           on_click=H.log_activity, args=(user, "Exported data", which))
    else:
        st.info("🔒 Only an Admin can export data.")

    st.subheader("Staff accounts")
    if H.can(user, "staff"):
        with st.form("staff"):
            st.caption("Enter an existing username to change its role or reset its password.")
            c1, c2, c3, c4 = st.columns(4)
            username = c1.text_input("Username *", key="us_name")
            full_name = c2.text_input("Full name", key="us_full")
            role = c3.selectbox("Role *", H.ROLES, index=2, key="us_role")
            password = c4.text_input("Password * (min 6)", type="password", key="us_pass")
            if st.form_submit_button("Save account", type="primary"):
                outcome(H.save_user(user, username, full_name, role, password), clear=["us_name", "us_full", "us_pass"])
    else:
        st.info("🔒 Only an Admin can manage staff accounts.")
    table(H.list_users())

    st.subheader("Activity log")
    table(H.list_activity(), height=420)


PAGES = {
    "📊 Dashboard": page_dashboard,
    "🧑‍🤝‍🧑 Patients": page_patients,
    "📅 Appointments": page_appointments,
    "🩺 Doctors": page_doctors,
    "🛏️ Beds & Admissions": page_beds,
    "💊 Pharmacy": page_pharmacy,
    "💳 Billing": page_billing,
    "📁 Reports & Admin": page_admin,
}

# ───────────────────────── main ─────────────────────────
start_database()
current_user = st.session_state.get("user")
if not current_user:
    login_page()
    st.stop()

with st.sidebar:
    st.markdown(f"### 🏥 {H.HOSPITAL_NAME}")
    st.markdown(f"**{current_user['full_name']}**  \n{current_user['role']}")
    st.caption("Can change: " + (", ".join(sorted(H.ROLE_PERMISSIONS.get(current_user["role"], []))) or "view only"))
    page = st.radio("Menu", list(PAGES), label_visibility="collapsed", key="page")
    st.divider()
    if st.button("Sign out"):
        H.log_activity(current_user, "Signed out")
        st.session_state.clear()
        st.rerun()
    st.caption(f"{H.today():%A, %d %B %Y}")

flash = st.session_state.pop("flash", None)
if flash:
    st.success(flash)
PAGES[page](current_user)
