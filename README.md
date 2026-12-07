# 🏥 Hospital Management Portal (Streamlit)

A hospital portal web app built with **Streamlit**, **SQLite** and **Plotly**. It has a dashboard,
patients, appointments, doctors, beds and admissions, pharmacy, billing, and reports and admin pages.
Staff sign in with a username and password, and each role can change only its own areas.

| Username | Password | Role | Can change |
|---|---|---|---|
| `admin` | `admin123` | Admin | everything, including doctors, staff accounts and exports |
| `doctor` | `doctor123` | Doctor | appointments, admissions |
| `reception` | `reception123` | Receptionist | patients, appointments, admissions, billing |
| `pharmacy` | `pharmacy123` | Pharmacist | pharmacy stock |

## Files

| File | What it does |
|---|---|
| `app.py` | The Streamlit user interface (this is the file Streamlit runs) |
| `hospital.py` | Database, business rules, sample data and charts. Edit its **SETTINGS** block for hospital name, currency and time zone |
| `requirements.txt` | Python packages Streamlit Community Cloud installs |
| `.gitignore` | Keeps the local database and secrets out of GitHub |

## Run it on your computer

```bash
pip install -r requirements.txt
streamlit run app.py
```

The app opens at http://localhost:8501. The database is created in a `data/` folder next to the code.

## Deploy it free on Streamlit Community Cloud

1. Put these files in a GitHub repository, with `app.py` at the top level.
2. Go to https://share.streamlit.io and sign in with GitHub.
3. Click **Create app**, then **Yup, I have an app**. Pick your repository and the `main` branch, and enter `app.py` as the main file path.
4. Optional: open **Advanced settings** and add a secret to replace the demo admin password:
   ```toml
   ADMIN_PASSWORD = "choose-a-strong-password"
   ```
5. Click **Deploy** (or **Save**). After a few minutes, your app is live at `https://<your-name>.streamlit.app`.

Every time you commit a change to GitHub, the app updates automatically.

## Important limits of the free hosting

- **Data is not permanent.** Streamlit Community Cloud doesn't keep files the app writes, so the
  SQLite database goes back to the sample data whenever the app restarts, sleeps or redeploys.
  For real use, move the data to a hosted database, such as PostgreSQL on Supabase or Neon, and connect with `st.connection`.
- **Apps sleep** after about 12 hours with no visitors. The next visitor clicks a button to wake it.
- **Use made-up data only** unless you have proper security and consent in place for patient records.
