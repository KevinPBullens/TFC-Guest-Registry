"""
guest_kiosk.py - the PC side of the iPad guest registration and waiver kiosk.

Runs a small web server on this PC. iPads on the staff Wi-Fi open it in Safari:
    http://<this PC's address>:8090/?kiosk=front-desk

The form matches the club's paper Guest Agreement / Registration Form / Prospect sheet:
one adult (the responsible party) fills it in, optionally lists extra participants
(e.g. children), and signs the agreement (front and back of the paper form) for all of them.
Prospects can also pick areas of interest and say how they heard about the club.

For each submission it:
  1. Checks the form.
  2. Saves the signed agreement as a PDF named "<First> <Last> Liability.pdf" in
     data/Liability Forms/<year>/<month>/ (e.g. data/Liability Forms/2026/Oct/), and the
     same details as a JSON record in data/records/ (kept out of the Liability Forms folder).
  3. Copies the PDF and record to the backup folder, if one is set.
  4. Queues it for Club Automation (data/club_automation_queue/).

Forms filled out on the club website arrive one of two ways, and the kiosk collects them every minute
and handles them exactly like iPad forms:
  - Webflow site: [webflow] enabled = yes. Forms wait in Webflow's form submissions (WebflowImporter).
  - Old Squarespace site: [website] enabled = yes. Forms wait in a Google Sheet (WebsiteImporter).
When
     send_to_club_automation = yes, ca_sender.py sends the queue every minute: guest profile
     with Liability Waiver = yes, and extra participants linked as dependents.

Open http://localhost:8090/status on this PC (only this PC) to see recent agreements.

Requires Python 3.8+ and the fpdf2 package (Install requirements.bat installs it).
"""

import base64
import configparser
import csv
import hashlib
import json
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import ca_sender

try:
    from fpdf import FPDF
except ImportError:
    sys.exit("The fpdf2 package is missing. Double-click 'Install requirements.bat', then try again.")

PROGRAM_DIR = Path(__file__).resolve().parent     # the Programs folder
APP_DIR = PROGRAM_DIR.parent                      # the kiosk folder: settings.ini, data and logs
SETTINGS_FILE = APP_DIR / "settings.ini"
FORM_FILE = PROGRAM_DIR / "kiosk_form.html"
LOG_DIR = APP_DIR / "logs"
MAX_BODY = 3 * 1024 * 1024          # 3 MB is far more than one form plus a signature
MAX_SIGNATURE = 2 * 1024 * 1024
MAX_PARTICIPANTS = 8
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ZIP_RE = re.compile(r"^\d{5}(-\d{4})?$")

VISIT_TYPES = {"guest": "Guest / Touring", "registration": "Registering interest"}
CLASSES = ["Kids Tennis", "Adult Tennis", "Pickleball", "None"]
GENDERS = ("M", "F", "U")
GENDER_NAMES = {"M": "Male", "F": "Female", "U": "Unspecified"}


def clean_gender(value):
    """M, F or U. Older forms sent O for the third choice, which is now Unspecified."""
    g = clean(value, 20).strip().upper()[:1]
    g = "U" if g == "O" else g
    return g if g in GENDERS else ""


def gender_name(code):
    return GENDER_NAMES.get(code or "", "-")
GRADES = ["Pre-K", "K", "1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th", "10th",
          "11th", "12th", "College", "Not in school"]
AREAS = ["Tennis", "Pickleball", "Racquetball/Handball", "Fitness Classes", "Personal Training",
         "Indoor Cycling", "TRX", "Yoga", "Pilates", "Cardio", "Weights"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
write_lock = threading.Lock()


# ------------------------------------------------------------------ settings
def load_settings():
    cfg = configparser.ConfigParser()
    if not SETTINGS_FILE.exists():
        sys.exit(f"{SETTINGS_FILE.name} is missing. It should be in the kiosk folder, next to Start guest kiosk.bat.")
    cfg.read(SETTINGS_FILE, encoding="utf-8")
    g = lambda key, default="": cfg.get("kiosk", key, fallback=default).strip()
    data_folder = Path(g("data_folder", "data"))
    if not data_folder.is_absolute():
        data_folder = APP_DIR / data_folder
    backup = g("backup_folder")
    drive = Path(g("google_drive_folder")) if g("google_drive_folder") else None
    follow_up = g("follow_up_drive_folder")
    follow_up = Path(follow_up) if follow_up else (drive.parent / FOLLOW_UP_FOLDER if drive else None)
    form_html, waiver_text = load_form()
    try:
        port = int(g("port", "8090"))
        reset_seconds = int(g("idle_reset_seconds", "120"))
        adult_age = int(g("adult_age", "18"))
        webflow_keep_days = int(cfg.get("webflow", "keep_days", fallback="30").strip() or "30")
    except ValueError as e:
        sys.exit(f"A number in {SETTINGS_FILE.name} isn't valid: {e}")
    return {
        "port": port,
        "club_name": g("club_name", "The Tennis and Fitness Centre"),
        "waiver_title": g("waiver_title", "Liability Release and Assumption of Risk"),
        "waiver_subtitle": g("waiver_subtitle", "applicable to this and all future visits"),
        "fees_notice": g("fees_notice", "Fees for each class are to be paid before the class begins."),
        "waiver_version": g("waiver_version", "2026-10-21"),
        "waiver_text": waiver_text,
        "form_html": form_html,
        "waiver_sha256": hashlib.sha256(waiver_text.encode("utf-8")).hexdigest(),
        "data_folder": data_folder,
        "backup_folder": Path(backup) if backup else None,
        "drive_folder": drive,
        "follow_up_drive_folder": follow_up,
        "reset_seconds": reset_seconds,
        "adult_age": adult_age,
        "send_to_club_automation": g("send_to_club_automation", "no").lower() in ("yes", "true", "1"),
        "website_enabled": cfg.get("website", "enabled", fallback="no").strip().lower() in ("yes", "true", "1"),
        "website_url": cfg.get("website", "apps_script_url", fallback="").strip(),
        "website_key": cfg.get("website", "shared_key", fallback="").strip(),
        "webflow_enabled": cfg.get("webflow", "enabled", fallback="no").strip().lower() in ("yes", "true", "1"),
        "webflow_token": cfg.get("webflow", "api_token", fallback="").strip(),
        "webflow_site_id": cfg.get("webflow", "site_id", fallback="").strip(),
        "webflow_form_name": cfg.get("webflow", "form_name", fallback="TFC Guest Form").strip(),
        "webflow_keep_days": webflow_keep_days,
    }


SETTINGS = None
SENDER = None
IMPORTER = None
WAIVER_RE = re.compile(r'^<script type="text/plain" id="waiver-text">(.*?)^</script>', re.S | re.M)


def load_form():
    """Read kiosk_form.html once at start-up. The waiver wording lives inside it, so the text
    guests read and the text printed on (and fingerprinted in) each PDF are always the same."""
    if not FORM_FILE.exists():
        sys.exit(f"{FORM_FILE.name} is missing. It should be next to this script.")
    html = FORM_FILE.read_text(encoding="utf-8")
    m = WAIVER_RE.search(html)
    if not m:
        sys.exit(f"Couldn't find the waiver text in {FORM_FILE.name}. It belongs between "
                 f'<script type="text/plain" id="waiver-text"> and </script>.')
    text = m.group(1).replace("\r\n", "\n").strip()
    if not text:
        sys.exit(f"The waiver text in {FORM_FILE.name} is empty.")
    return html, text



def log(message):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {message}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with (LOG_DIR / f"kiosk_{date.today():%Y-%m}.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


US_STATES = {"alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY"}
US_STATE_CODES = set(US_STATES.values())


def state_code(text):
    """'IL', 'il', 'Illinois', 'Ill.' -> 'IL'. Anything else -> ''."""
    t = re.sub(r"[^A-Za-z ]", "", str(text or "")).strip()
    if t.upper() in US_STATE_CODES:
        return t.upper()
    name = t.lower()
    if name in US_STATES:
        return US_STATES[name]
    matches = {code for full, code in US_STATES.items() if len(name) >= 3 and full.startswith(name)}
    return matches.pop() if len(matches) == 1 else ""


# ---------------------------------------------------------------- validation
class BadInput(Exception):
    pass


def clean(value, limit=100):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def age_on(dob, today):
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def check_birthday(value, who):
    try:
        dob = date.fromisoformat(value)
    except ValueError:
        raise BadInput(f"Please enter a valid birthday for {who}.")
    today = date.today()
    age = age_on(dob, today)
    if dob > today or age > 120:
        raise BadInput(f"Please check the birthday for {who}.")
    return age


def check_phone(value, label):
    if value and len(re.sub(r"\D", "", value)) < 10:
        raise BadInput(f"Please enter the {label} with area code.")


def validate(raw):
    """Check a submission and return a clean record, or raise BadInput with a message for the guest."""
    if not isinstance(raw, dict):
        raise BadInput("The form didn't come through. Please try again.")
    adult = SETTINGS["adult_age"]
    r = {k: clean(raw.get(k), 120) for k in (
        "rp_first_name", "rp_last_name", "rp_dob", "street", "city", "state", "zip",
        "cell_phone", "home_phone", "work_phone", "email",
        "emergency_name", "emergency_relationship", "emergency_phone", "kiosk")}

    # Forms from before the Guest / Registering choice (an iPad page not yet reloaded, or the old
    # website form) don't send visit_type at all: those are guest forms.
    r["form_type"] = clean(raw.get("visit_type"), 20) if "visit_type" in raw else "guest"
    if r["form_type"] not in VISIT_TYPES:
        raise BadInput("Please choose Guest or Registering interest at the top.")
    registering = r["form_type"] == "registration"

    missing = [label for key, label in (
        ("rp_first_name", "your first name"), ("rp_last_name", "your last name"), ("rp_dob", "your birthday"),
        ("street", "address"), ("city", "city"), ("state", "state"), ("zip", "ZIP"),
        ("cell_phone", "cell phone"), ("email", "email"),
        ("emergency_name", "emergency contact"), ("emergency_relationship", "emergency contact relationship"),
        ("emergency_phone", "emergency contact phone")) if not r[key]]
    if missing:
        raise BadInput("Please fill in: " + ", ".join(missing) + ".")

    r["rp_age"] = check_birthday(r["rp_dob"], "the responsible party")
    if r["rp_age"] < adult:
        raise BadInput(f"The responsible party must be {adult} or older. A parent or guardian needs "
                       f"to fill in the Adult / Parent / Guardian section.")
    r["email"] = r["email"].lower()
    if not EMAIL_RE.match(r["email"]):
        raise BadInput("Please check the email address.")
    code = state_code(r["state"])
    if not code:
        raise BadInput("Please choose your state.")
    r["state"] = code
    if not ZIP_RE.match(r["zip"]):
        raise BadInput("Please enter a 5-digit ZIP code.")
    check_phone(r["cell_phone"], "cell phone")
    check_phone(r["home_phone"], "home phone")
    check_phone(r["work_phone"], "work phone")
    check_phone(r["emergency_phone"], "emergency contact phone")

    plist = raw.get("participants") or []
    if not isinstance(plist, list):
        raise BadInput("The participant list didn't come through. Please try again.")
    if len(plist) > MAX_PARTICIPANTS:
        raise BadInput(f"Please list at most {MAX_PARTICIPANTS} extra participants on one form.")
    participants = []
    for i, p in enumerate(plist, 1):
        if not isinstance(p, dict):
            raise BadInput("The participant list didn't come through. Please try again.")
        name, dob = clean(p.get("name"), 80), clean(p.get("dob"), 10)
        gender, grade = clean_gender(p.get("gender")), clean(p.get("grade"), 20)
        klass = clean(p.get("class_interest"), 30)
        klass = klass if klass in CLASSES else ""
        if registering:
            grade = ""
        if not (name or dob or gender or grade or klass):
            continue                                    # an empty row: nothing to record
        if not name:
            raise BadInput(f"Please enter a name for extra participant {i}.")
        if not dob:
            raise BadInput(f"Please enter a birthday for {name}.")
        age = check_birthday(dob, name)
        if registering and not klass:
            raise BadInput(f"Please choose a class interest for {name}, or None.")
        participants.append({
            "name": name, "dob": dob, "age": age, "minor": age < adult,
            "gender": gender,
            "grade": grade if grade in GRADES else "",
            "class_interest": klass if registering else "",
        })
    r["extra_participants"] = participants
    r["includes_minors"] = any(p["minor"] for p in participants)
    r["signer_name"] = f"{r['rp_first_name']} {r['rp_last_name']}"
    r["signer_role"] = "Adult / Parent / Guardian (Responsible Party)"

    # Registering interest: the signer's own row in the Program interests table
    r["rp_gender"] = clean_gender(raw.get("rp_gender"))
    rp_class = clean(raw.get("rp_class_interest"), 30)
    r["rp_class_interest"] = rp_class if registering and rp_class in CLASSES else ""
    if registering and not r["rp_class_interest"] and "rp_class_interest" in raw:
        raise BadInput("Please choose your class interest, or None.")

    # Interests (Guest forms only)
    areas = [] if registering else (raw.get("areas_of_interest") or [])
    r["areas_of_interest"] = [a for a in AREAS if isinstance(areas, list) and a in areas]
    r["area_other"] = "" if registering else clean(raw.get("area_other"), 80)
    r["heard_about"] = "" if registering else clean(raw.get("heard_about"), 150)
    r["referred_by"] = "" if registering else clean(raw.get("referred_by"), 80)

    if raw.get("agree_waiver") is not True:
        raise BadInput("Please scroll to the end of the agreement and tick that you read and accept it.")
    if raw.get("agree_esign") is not True:
        raise BadInput("Please tick that you agree to sign electronically, at the end of the agreement.")
    r["agree_waiver"] = True
    r["agree_esign"] = True

    sig = str(raw.get("signature") or "")
    prefix = "data:image/png;base64,"
    if not sig.startswith(prefix):
        raise BadInput("Please sign in the signature box.")
    try:
        png = base64.b64decode(sig[len(prefix):], validate=True)
    except ValueError:
        raise BadInput("The signature didn't come through. Please clear it and sign again.")
    if not png.startswith(b"\x89PNG") or len(png) > MAX_SIGNATURE:
        raise BadInput("The signature didn't come through. Please clear it and sign again.")
    try:
        strokes = int(raw.get("signature_strokes") or 0)
    except (TypeError, ValueError):
        strokes = 0
    if strokes < 1:
        raise BadInput("Please sign in the signature box.")
    r["_signature_png"] = png
    r["kiosk"] = r["kiosk"] or "ipad"
    return r


# ---------------------------------------------------------------------- PDF
FONT_CANDIDATES = [
    (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
    (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]


class WaiverPDF(FPDF):
    def setup_fonts(self):
        for regular, bold in FONT_CANDIDATES:
            if Path(regular).exists() and Path(bold).exists():
                self.add_font("Body", "", regular)
                self.add_font("Body", "B", bold)
                self.unicode = True
                return
        self.unicode = False             # fall back to built-in fonts (Latin characters only)

    def font(self, style="", size=10):
        self.set_font("Body" if self.unicode else "Helvetica", style, size)

    def txt(self, text):
        text = str(text)
        return text if self.unicode else text.encode("latin-1", "replace").decode("latin-1")

    def footer(self):
        self.set_y(-12)
        self.font("", 8)
        self.set_text_color(110)
        self.cell(0, 6, self.txt(f"{self.record_id}  |  Page {self.page_no()} of {{nb}}"), align="C")
        self.set_text_color(0)


HEADING_RE = re.compile(r"^([A-Z][A-Za-z/\- ]{2,30}):\s+(.*)$")


def split_heading(para):
    """'Payment: The Responsible...' -> ('Payment', 'The Responsible...'); 'Make-up Policy' -> (it, '')."""
    text = para.strip()
    m = HEADING_RE.match(text)
    if m:
        return m.group(1), m.group(2)
    if text and len(text) <= 40 and not text.endswith((".", ",", ";")) and text[0].isupper():
        return text, ""
    return "", text


def build_pdf(r):
    s = SETTINGS
    pdf = WaiverPDF(format="Letter")
    pdf.record_id = r["record_id"]
    pdf.setup_fonts()
    pdf.set_auto_page_break(True, margin=18)
    pdf.set_margins(18, 16, 18)
    pdf.alias_nb_pages()
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    pdf.font("B", 15)
    pdf.cell(0, 8, pdf.txt(s["club_name"]), new_x="LMARGIN", new_y="NEXT")
    pdf.font("B", 11)
    pdf.cell(0, 6, pdf.txt("Guest Agreement and Liability Release"
                           + (f"  -  {VISIT_TYPES[r['form_type']]}" if r.get("form_type") in VISIT_TYPES else "")),
             new_x="LMARGIN", new_y="NEXT")

    def section(title):
        pdf.ln(2)
        pdf.font("B", 11)
        pdf.cell(0, 7, pdf.txt(title), new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(180)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
        pdf.ln(1.5)

    def row(label, value):
        pdf.font("B", 9.5)
        pdf.cell(50, 5.5, pdf.txt(label))
        pdf.font("", 9.5)
        pdf.multi_cell(0, 5.5, pdf.txt(value or "-"), new_x="LMARGIN", new_y="NEXT")

    section("Adult / Parent / Guardian (Responsible Party)")
    row("Name", r["signer_name"])
    row("Birthday", f"{r['rp_dob']}  (age {r['rp_age']})")
    row("Gender", gender_name(r.get("rp_gender")))
    row("Address & Apt #", r["street"])
    row("City / State / ZIP", f"{r['city']}, {r['state']} {r['zip']}")
    row("Cell phone", r["cell_phone"])
    row("Home phone", r["home_phone"])
    row("Work phone", r["work_phone"])
    row("Email (for billing)", r["email"])

    section("Emergency contact")
    row("Name", r["emergency_name"])
    row("Relationship", r["emergency_relationship"])
    row("Phone", r["emergency_phone"])

    def table(cols, rows):
        pdf.font("B", 9.5)
        pdf.set_fill_color(238, 241, 245)
        for label, w in cols:
            pdf.cell(w, 6.5, pdf.txt(label), border=1, fill=True)
        pdf.ln()
        pdf.font("", 9.5)
        for values in rows:
            for (label, w), value in zip(cols, values):
                pdf.cell(w, 6.5, pdf.txt(value), border=1)
            pdf.ln()

    if r.get("form_type") == "registration":
        section("Program interests")
        rows = [[f"{r['signer_name']} (signer)", gender_name(r.get("rp_gender")),
                 f"{r['rp_dob']}  (age {r['rp_age']})", r.get("rp_class_interest") or "-"]]
        rows += [[p["name"], gender_name(p["gender"]), f"{p['dob']}  (age {p['age']})", p.get("class_interest") or "-"]
                 for p in r["extra_participants"]]
        table([("Participant name", width * 0.40), ("Gender", width * 0.12),
               ("Birthday", width * 0.26), ("Class interest", width * 0.22)], rows)
    else:
        section("Extra participants")
        if r["extra_participants"]:
            table([("Participant name", width * 0.52), ("Gender", width * 0.18), ("Birthday", width * 0.30)],
                  [[p["name"], gender_name(p["gender"]), f"{p['dob']}  (age {p['age']})"]
                   for p in r["extra_participants"]])
        else:
            pdf.font("", 9.5)
            pdf.cell(0, 5.5, pdf.txt("None listed."), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    if s["fees_notice"]:
        pdf.font("B", 9.5)
        pdf.cell(0, 5.5, pdf.txt(s["fees_notice"]), new_x="LMARGIN", new_y="NEXT")

    if r["areas_of_interest"] or r["area_other"] or r["heard_about"] or r["referred_by"]:
        section("Interests")
        areas = list(r["areas_of_interest"]) + ([f"Other: {r['area_other']}"] if r["area_other"] else [])
        row("Areas of interest", ", ".join(areas))
        row("Heard about TFC", r["heard_about"])
        row("Referred by member", r["referred_by"])

    section(f"{s['waiver_title']}  ({s['waiver_subtitle']})" if s["waiver_subtitle"] else s["waiver_title"])
    pdf.font("", 9)
    pdf.set_text_color(90)
    pdf.cell(0, 4.5, pdf.txt(f"Waiver version: {r['waiver_version']}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0)
    pdf.ln(1)
    pdf.font("", 9.5)
    for para in (r.get("_waiver_text") or s["waiver_text"]).split("\n"):
        head, rest = split_heading(para)
        if head and not rest:                       # a heading on its own line, e.g. "Make-up Policy"
            pdf.font("B", 9.5)
            pdf.multi_cell(0, 4.8, pdf.txt(head), new_x="LMARGIN", new_y="NEXT")
            pdf.font("", 9.5)
        elif head:                                  # "Payment: The Responsible Party..."
            pdf.font("B", 9.5)
            pdf.write(4.8, pdf.txt(head + ": "))
            pdf.font("", 9.5)
            pdf.write(4.8, pdf.txt(rest))
            pdf.ln(4.8)
        else:
            pdf.multi_cell(0, 4.8, pdf.txt(para) if para.strip() else "", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    if pdf.get_y() > pdf.h - 120:          # keep the agreement, signature and record together
        pdf.add_page()
    section("Agreement and signature")
    pdf.font("", 9.5)
    pdf.multi_cell(0, 5, pdf.txt("[X] I have read and accept all of the terms of this agreement, for myself "
                                 "and on behalf of all participants listed above."),
                   new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(0, 5, pdf.txt("[X] I agree to sign electronically. My electronic signature has the same "
                                 "effect as a handwritten one."), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    row("Signed by", r["signer_name"])
    row("Signing as", r["signer_role"])
    row("Date", r["signed_at_display"])
    pdf.font("B", 9.5)
    pdf.cell(0, 6, pdf.txt("Signature"), new_x="LMARGIN", new_y="NEXT")
    top = pdf.get_y()
    info = pdf.image(BytesIO(r["_signature_png"]), x=pdf.l_margin, y=top, w=90)
    height = getattr(info, "rendered_height", None) or 35
    pdf.set_y(top + min(height, 45) + 1)
    pdf.set_draw_color(120)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + 90, pdf.get_y())
    pdf.ln(3)

    section("Record")
    row("Record ID", r["record_id"])
    row("Signed on", "Website form" if r["kiosk"] == "website" else f"{r['kiosk']} iPad  ({r['client_ip']})")
    row("Device", r["user_agent"][:160])
    row("Waiver text SHA-256", r["waiver_sha256"])
    return bytes(pdf.output())


# ------------------------------------------------------------- follow-up report
def us_date(iso):
    """2016-05-05 -> 05/05/2016"""
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%m/%d/%Y")
    except (TypeError, ValueError):
        return iso or "-"


def us_phone(text):
    d = re.sub(r"\D", "", text or "")
    d = d[1:] if len(d) == 11 and d.startswith("1") else d
    return f"({d[:3]}) {d[3:6]}-{d[6:]}" if len(d) == 10 else (text or "-")


def split_name(full, family_last):
    """'Mia Lee' -> ('Mia', 'Lee'); 'Mary Ann Smith' -> ('Mary Ann', 'Smith'); 'Mia' -> ('Mia', <signer's last>)."""
    parts = full.split()
    if len(parts) >= 2:
        return " ".join(parts[:-1]), parts[-1]
    return full, family_last


def follow_up_rows(r):
    """One row per participant, the signer first. Children use the signer's phone and email."""
    phone, email = us_phone(r["cell_phone"]), r["email"]
    rows = [[r["rp_first_name"], r["rp_last_name"], phone, us_date(r["rp_dob"]),
             gender_name(r.get("rp_gender")), email, r.get("rp_class_interest") or "-"]]
    for p in r["extra_participants"]:
        first, last = split_name(p["name"], r["rp_last_name"])
        rows.append([first, last, phone, us_date(p["dob"]), gender_name(p.get("gender")), email,
                     p.get("class_interest") or "-"])
    return rows


def build_follow_up_pdf(r):
    """A large-print, one-page list of everyone on a Registering interest form, for staff to call back."""
    pdf = WaiverPDF(format="Letter", orientation="L")
    pdf.record_id = r["record_id"]
    pdf.setup_fonts()
    pdf.set_auto_page_break(True, margin=16)
    pdf.set_margins(14, 14, 14)
    pdf.alias_nb_pages()
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    pdf.font("B", 26)
    pdf.cell(0, 13, pdf.txt("Follow Up: Registering interest"), new_x="LMARGIN", new_y="NEXT")
    pdf.font("", 15)
    where = "Website form" if r["kiosk"] == "website" else f"{r['kiosk']} iPad"
    pdf.cell(0, 8, pdf.txt(f"Submitted {r['signed_at_display']}   |   {where}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    size, line_h, pad = 15, 7.5, 2.5
    rows = follow_up_rows(r)
    labels = ["First", "Last", "Phone", "Birthday", "Gender", "Email", "Program interest"]
    EMAIL = labels.index("Email")
    # Each column gets the room its longest entry needs. If that's too wide for the page, the email
    # column gives way and long addresses wrap at the @.
    def need(i):
        pdf.font("B", size)
        head = max(pdf.get_string_width(pdf.txt(word)) for word in labels[i].split())   # headers may wrap
        pdf.font("", size)
        return max([head] + [pdf.get_string_width(pdf.txt(row[i])) for row in rows]) + 2 * pad + 2 * pdf.c_margin + 1
    # Large print, but step the size down a little when the columns can't fit across the page
    # (the email column can wrap at the @, so it only needs 70 mm).
    while True:
        cols = [need(i) for i in range(len(labels))]
        if size <= 11 or sum(cols) - cols[EMAIL] + 70 <= width:
            break
        size -= 1
        line_h = size / 2
    need = cols
    if sum(need) <= width:
        widths = [w + (width - sum(need)) * w / sum(need) for w in need]
    else:
        widths = need[:]
        widths[EMAIL] = max(width - sum(need) + need[EMAIL], 70)
        if sum(widths) > width:                      # very long names too: shrink the name columns
            over = sum(widths) - width
            for i in (0, 1):
                widths[i] -= over * need[i] / (need[0] + need[1])
        for row in rows:
            if pdf.get_string_width(pdf.txt(row[EMAIL])) + 2 * pad + 2 * pdf.c_margin + 1 > widths[EMAIL] and "@" in row[EMAIL]:
                local, domain = row[EMAIL].split("@", 1)
                row[EMAIL] = f"{local}\n@{domain}"

    def draw_row(values, style, fill):
        pdf.font(style, size)
        lines = [pdf.multi_cell(w - 2 * pad, line_h, pdf.txt(v), dry_run=True, output="LINES")
                 for w, v in zip(widths, values)]
        h = max(len(x) for x in lines) * line_h + 2 * pad
        if pdf.get_y() + h > pdf.page_break_trigger:
            pdf.add_page()
            if style == "":
                draw_row(labels, "B", (225, 232, 242))
                pdf.font(style, size)
        x, y = pdf.l_margin, pdf.get_y()
        for w, v in zip(widths, values):
            if fill:
                pdf.set_fill_color(*fill)
            pdf.rect(x, y, w, h, style="DF" if fill else "D")
            pdf.set_xy(x + pad, y + pad)
            pdf.multi_cell(w - 2 * pad, line_h, pdf.txt(v))
            x += w
        pdf.set_xy(pdf.l_margin, y + h)

    pdf.set_draw_color(120)
    draw_row(labels, "B", (225, 232, 242))
    for i, values in enumerate(rows):
        draw_row(values, "", (246, 248, 251) if i % 2 else None)
    pdf.ln(4)
    pdf.font("", 12)
    pdf.set_text_color(90)
    pdf.multi_cell(0, 6, pdf.txt(f"First row: the adult who filled in the form ({r['signer_name']}). "
                                 f"Children are reached through that adult's phone and email."),
                   new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0)
    return bytes(pdf.output())


# -------------------------------------------------------------------- saving
FORMS_FOLDER = "Liability Forms"      # signed PDFs only
FOLLOW_UP_FOLDER = "Follow Up Guests"   # Registering interest forms: large-print follow-up list
RECORDS_FOLDER = "records"            # one JSON per form: the details, for the status page and Club Automation


def file_name_part(text):
    """Make a name safe for a Windows file name, keeping spaces, accents and apostrophes."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text)
    return re.sub(r"\s+", " ", text).strip(" .")[:40]


def month_folder(root, when, kind=FORMS_FOLDER):
    """data/Liability Forms/2026/Oct (or data/Follow Up Guests/2026/Oct)"""
    return root / kind / f"{when:%Y}" / MONTHS[when.month - 1]


def unique_pdf_path(folder, first, last, suffix="Liability"):
    """'Dana Park Liability.pdf', or 'Dana Park Liability (2).pdf' if that name is taken this month."""
    stem = " ".join(x for x in (file_name_part(first), file_name_part(last)) if x) or "Guest"
    path = folder / f"{stem} {suffix}.pdf"
    n = 2
    while path.exists():
        path = folder / f"{stem} {suffix} ({n}).pdf"
        n += 1
    return path


def save_submission(r):
    s = SETTINGS
    now = r.pop("_signed_at", None) or datetime.now().astimezone()
    r["record_id"] = f"W{now:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
    r["signed_at"] = now.isoformat(timespec="seconds")
    r["signed_at_display"] = now.strftime("%B %d, %Y at %I:%M:%S %p %Z").replace(" 0", " ")
    text = r.get("_waiver_text") or s["waiver_text"]
    r["waiver_version"] = r.pop("_waiver_version", None) or s["waiver_version"]
    r["waiver_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    r["waiver_matches_kiosk"] = r.pop("_waiver_matches", text == s["waiver_text"])

    folder = month_folder(s["data_folder"], now)
    records = s["data_folder"] / RECORDS_FOLDER
    pdf_bytes = build_pdf(r)
    r["pdf_sha256"] = hashlib.sha256(pdf_bytes).hexdigest()

    with write_lock:
        folder.mkdir(parents=True, exist_ok=True)
        records.mkdir(parents=True, exist_ok=True)
        pdf_path = unique_pdf_path(folder, r["rp_first_name"], r["rp_last_name"])
        r["pdf_file"] = str(pdf_path.relative_to(s["data_folder"]))
        follow_path = None
        if r.get("form_type") == "registration":
            follow_folder = month_folder(s["data_folder"], now, FOLLOW_UP_FOLDER)
            follow_folder.mkdir(parents=True, exist_ok=True)
            follow_path = unique_pdf_path(follow_folder, r["rp_first_name"], r["rp_last_name"], "Follow Up")
            follow_path.write_bytes(build_follow_up_pdf(r))
            r["follow_up_file"] = str(follow_path.relative_to(s["data_folder"]))
        record = {k: v for k, v in r.items() if not k.startswith("_")}
        json_path = records / f"{r['record_id']}.json"
        pdf_path.write_bytes(pdf_bytes)
        json_path.write_text(json.dumps(record, indent=2), encoding="utf-8")

        queue = s["data_folder"] / "club_automation_queue"
        queue.mkdir(parents=True, exist_ok=True)
        (queue / f"{r['record_id']}.json").write_text(json.dumps(record, indent=2), encoding="utf-8")

    backup_ok = backup(pdf_path, json_path, now, follow_path)
    copy_to_drive(pdf_path)
    if follow_path:
        copy_to_drive(follow_path, FOLLOW_UP_FOLDER)
    log(f"Saved form {r['record_id']} as {r['pdf_file']} ({len(r['extra_participants'])} extra "
        f"participant(s), kiosk {r['kiosk']})" + ("" if backup_ok else "  WARNING: backup copy failed"))
    return r["record_id"]


backup_problem = None
drive_problem = None
drive_lock = threading.Lock()


DRIVE_KEYS = {FORMS_FOLDER: "drive_folder", FOLLOW_UP_FOLDER: "follow_up_drive_folder"}


def drive_root(kind):
    return SETTINGS[DRIVE_KEYS[kind]]


def drive_available(kind):
    """The Drive folder exists. Follow Up Guests is created automatically, but only when its parent
    (e.g. G:\\My Drive) is there, so nothing is ever created on this PC while Drive is offline."""
    root = drive_root(kind)
    if root.is_dir():
        return True
    if kind == FOLLOW_UP_FOLDER and root.parent.is_dir() and root.parent != root:
        root.mkdir(exist_ok=True)
        log(f"Created the Google Drive folder {root}")
        return True
    return False


def drive_target(pdf_path, kind):
    """<drive folder>/2026/Oct/Name Liability.pdf, mirroring data/<kind>/2026/Oct/."""
    rel = pdf_path.relative_to(SETTINGS["data_folder"] / kind)
    return drive_root(kind) / rel


DRIVE_PENDING = "drive_pending.txt"     # PDFs whose Drive copy failed, waiting for the catch-up check


def drive_pending(change=None, line=None):
    """Read the waiting list, or add (change="add") / remove (change="remove") one line."""
    path = SETTINGS["data_folder"] / DRIVE_PENDING
    try:
        lines = [x for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    except OSError:
        lines = []
    if change == "add" and line not in lines:
        lines.append(line)
    elif change == "remove" and line in lines:
        lines.remove(line)
    else:
        return lines
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(x + "\n" for x in lines), encoding="utf-8")
    return lines


def copy_to_drive(pdf_path, kind=FORMS_FOLDER):
    """Copy one PDF into its Google Drive folder. If Drive isn't available, the PDF goes on the
    waiting list and the catch-up check copies it later. Only PDFs on that list are ever copied
    again, so a PDF someone deletes from Drive stays deleted."""
    global drive_problem
    if not drive_root(kind):
        return True
    line = f"{kind}|{pdf_path.relative_to(SETTINGS['data_folder'] / kind).as_posix()}"
    try:
        with drive_lock:
            if not drive_available(kind):          # never create the main folder: that would hide Drive being offline
                raise OSError(f"the Google Drive folder {drive_root(kind)} isn't available "
                              f"(is Google Drive running and signed in?)")
            dest = drive_target(pdf_path, kind)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pdf_path, dest)
            drive_pending("remove", line)
        drive_problem = None
        return True
    except OSError as e:
        with drive_lock:
            drive_pending("add", line)
        drive_problem = f"{datetime.now():%Y-%m-%d %H:%M} - {e}"
        log(f"Google Drive copy failed for {pdf_path.name} ({e}); will retry")
        return False


def drive_catch_up():
    """Copy the PDFs on the waiting list (their Drive copy failed, e.g. Drive was offline)."""
    global drive_problem
    copied, ok = 0, True
    with drive_lock:
        waiting = drive_pending()
    for line in waiting:
        kind, _, rel = line.partition("|")
        pdf = SETTINGS["data_folder"] / kind / rel
        if kind not in DRIVE_KEYS or not pdf.exists():     # deleted on this PC: nothing to copy
            with drive_lock:
                drive_pending("remove", line)
            continue
        if not copy_to_drive(pdf, kind):
            ok = False
            break
        copied += 1
    if copied:
        log(f"Google Drive: copied {copied} PDF(s) that were missing")
    if ok:
        drive_problem = None
    return copied


class DriveCatchUp(threading.Thread):
    """Every 10 minutes, copy any PDFs the Drive folder is missing."""
    def __init__(self, interval=600):
        super().__init__(daemon=True)
        self.interval = interval

    def run(self):
        while True:
            try:
                drive_catch_up()
            except Exception as e:
                log(f"Google Drive catch-up error: {e}")
            time.sleep(self.interval)


def backup(pdf_path, json_path, now, follow_path=None):
    """Same layout in the backup folder: Liability Forms/<year>/<month>/ and Follow Up Guests/<year>/<month>/
    for PDFs, records/ for JSON."""
    global backup_problem
    target = SETTINGS["backup_folder"]
    if not target:
        return True
    copies = [(pdf_path, month_folder(target, now)), (json_path, target / RECORDS_FOLDER)]
    if follow_path:
        copies.append((follow_path, month_folder(target, now, FOLLOW_UP_FOLDER)))
    try:
        for src, dest in copies:
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / src.name)
        backup_problem = None
        return True
    except OSError as e:
        backup_problem = f"{now:%Y-%m-%d %H:%M} - {e}"
        return False


# ------------------------------------------------------------ website forms
WEBSITE_REJECTED = "website_rejected"
WEBSITE_IMPORTED_IDS = "website_imported_ids.txt"


def signature_from_strokes(vector):
    """Draw the signature again from its pen strokes ("x,y x,y;x,y ..."), as the website showed it.
    Returns a PNG data URL, the same as the iPad form sends."""
    from PIL import Image, ImageDraw        # Pillow comes with fpdf2
    try:
        w, h = int(vector["w"]), int(vector["h"])
        strokes = [[tuple(int(n) for n in pt.split(",")) for pt in s.split()]
                   for s in str(vector["d"]).split(";") if s.strip()]
    except (KeyError, TypeError, ValueError):
        raise BadInput("The signature didn't come through. Please clear it and sign again.")
    if not (50 <= w <= 3000 and 30 <= h <= 2000) or not strokes:
        raise BadInput("Please sign in the signature box.")
    scale = 2                                # draw at twice the size, for a sharp PDF
    img = Image.new("RGB", (w * scale, h * scale), "white")
    pen = ImageDraw.Draw(img)
    ink, width = (13, 27, 46), round(2.6 * scale)
    for s in strokes:
        pts = [(x * scale, y * scale) for x, y in s]
        if len(pts) > 1:
            pen.line(pts, fill=ink, width=width, joint="curve")
        for x, y in (pts[0], pts[-1]):       # round ends, like the pen on screen
            r = width / 2
            pen.ellipse((x - r, y - r, x + r, y + r), fill=ink)
    out = BytesIO()
    img.save(out, "PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii"), len(strokes)


def import_website_form(raw):
    """Turn one website submission into a saved form, exactly like an iPad submission."""
    if isinstance(raw.get("signature_vector"), dict):          # Webflow form: strokes, not a picture
        raw["signature"], raw["signature_strokes"] = signature_from_strokes(raw["signature_vector"])
    record = validate(raw)
    record["kiosk"] = "website"
    record["client_ip"] = "website"
    record["user_agent"] = clean(raw.get("user_agent"), 300)
    try:   # when Google received it, i.e. when the guest signed
        when = datetime.fromisoformat(str(raw.get("received_at", "")).replace("Z", "+00:00"))
        record["_signed_at"] = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone()
    except ValueError:
        pass
    text = str(raw.get("waiver_text") or "").replace("\r\n", "\n").strip()[:30000]
    if text:
        record["_waiver_text"] = text                 # the exact wording this guest read
    elif raw.get("waiver_sha256"):                    # Webflow form: only the fingerprint is sent
        record["_waiver_matches"] = str(raw["waiver_sha256"]).lower() == SETTINGS["waiver_sha256"]
    record["_waiver_version"] = clean(raw.get("waiver_version"), 40)
    return save_submission(record)


class WebsiteImporter(threading.Thread):
    """Every minute: collect waiting website forms from the Google Sheet, save them, report back."""

    def __init__(self, url, key, interval=60):
        super().__init__(daemon=True)
        self.url, self.key, self.interval = url, key, interval
        self.problem = None
        self.last_check = None
        self.wake = threading.Event()
        self.ids_file = SETTINGS["data_folder"] / WEBSITE_IMPORTED_IDS

    def call(self, body):
        req = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "text/plain;charset=utf-8",
                                              "User-Agent": "TFC-Guest-Kiosk/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:    # Google answers via a redirect; followed
                payload = json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Google returned HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise RuntimeError(f"couldn't reach Google ({getattr(e, 'reason', e)})")
        except ValueError:
            raise RuntimeError("Google's reply wasn't readable. Is apps_script_url the web app URL ending in /exec?")
        if not payload.get("ok"):
            raise RuntimeError(f"Google sheet refused: {payload.get('error')}. Check shared_key in settings.ini.")
        return payload

    def imported_ids(self):
        try:
            return set(self.ids_file.read_text(encoding="utf-8").split())
        except OSError:
            return set()

    def check_once(self):
        forms = self.call({"action": "pending", "key": self.key}).get("forms", [])
        done = self.imported_ids()
        results = {}
        for item in forms:
            fid, raw = str(item.get("id", "")), item.get("data") or {}
            if not fid:
                continue
            if fid in done:                       # saved earlier; only the "done" reply was lost
                results[fid] = "Imported"
                continue
            try:
                record_id = import_website_form(raw)
                with self.ids_file.open("a", encoding="utf-8") as f:
                    f.write(fid + "\n")
                results[fid] = f"Imported ({record_id})"
            except BadInput as e:
                folder = SETTINGS["data_folder"] / WEBSITE_REJECTED
                folder.mkdir(parents=True, exist_ok=True)
                raw["_rejected_because"] = str(e)
                (folder / f"{fid}.json").write_text(json.dumps(raw, indent=2), encoding="utf-8")
                results[fid] = f"Rejected: {e}"
                log(f"Website form {fid} rejected ({e}); saved in {WEBSITE_REJECTED}")
        if results:
            self.call({"action": "done", "key": self.key, "results": results})
        return len(results)

    def run(self):
        while True:
            try:
                self.check_once()
                self.problem = None
            except Exception as e:
                self.problem = str(e)
                log(f"Website forms: {e}")
            self.last_check = datetime.now()
            self.wake.wait(self.interval)
            self.wake.clear()


class WebflowImporter(threading.Thread):
    """Every minute: collect new website forms from Webflow's form submissions and save them.
    Each submission is imported once (website_imported_ids.txt). Webflow keeps it for keep_days,
    then the kiosk deletes it there; the PDF and record stay on this PC and in Google Drive."""

    API = "https://api.webflow.com/v2"

    def __init__(self, token, site_id, form_name, keep_days=30, interval=60):
        super().__init__(daemon=True)
        self.token, self.site_id, self.form_name = token, site_id, form_name
        self.keep_days, self.interval = keep_days, interval
        self.problem = None
        self.last_check = None
        self.wake = threading.Event()
        self.ids_file = SETTINGS["data_folder"] / WEBSITE_IMPORTED_IDS
        self.form_ids, self.forms_checked = [], 0.0

    def call(self, path, method="GET"):
        req = urllib.request.Request(self.API + path, method=method,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Accept": "application/json",
                                              "User-Agent": "TFC-Guest-Kiosk/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = resp.read()
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RuntimeError("Webflow refused the api_token in settings.ini (HTTP 401). Make a new site token.")
            if e.code == 403:
                raise RuntimeError("The Webflow api_token needs Forms read and write access (HTTP 403).")
            if e.code == 404 and method == "DELETE":
                return {}                            # already gone
            if e.code == 429:
                raise RuntimeError("Webflow asked the kiosk to slow down (HTTP 429). It will try again.")
            raise RuntimeError(f"Webflow returned HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise RuntimeError(f"couldn't reach Webflow ({getattr(e, 'reason', e)})")
        except ValueError:
            raise RuntimeError("Webflow's reply wasn't readable.")

    def guest_forms(self):
        """The form ids named form_name. Webflow keeps one per domain (webflow.io, tenandfit.com, www)."""
        if self.form_ids and time.time() - self.forms_checked < 3600:
            return self.form_ids
        ids, offset = [], 0
        while True:
            page = self.call(f"/sites/{self.site_id}/forms?limit=100&offset={offset}")
            forms = page.get("forms") or []
            ids += [f["id"] for f in forms if (f.get("displayName") or "").strip() == self.form_name]
            offset += len(forms)
            if not forms or offset >= (page.get("pagination") or {}).get("total", 0):
                break
        if not ids:
            raise RuntimeError(f'No form named "{self.form_name}" on the Webflow site yet. Publish the page '
                               f"with the guest form, or check form_name in settings.ini.")
        self.form_ids, self.forms_checked = ids, time.time()
        return ids

    def submissions(self, form_id):
        offset = 0
        while True:
            page = self.call(f"/forms/{form_id}/submissions?limit=100&offset={offset}")
            items = page.get("formSubmissions") or []
            yield from items
            offset += len(items)
            if not items or offset >= (page.get("pagination") or {}).get("total", 0):
                break

    @staticmethod
    def payload(sub):
        data = sub.get("formResponse") or sub.get("data") or {}
        text = next((v for k, v in data.items() if k.strip().lower() == "payload"), None)
        if not text:
            raise BadInput("the submission has no payload field")
        try:
            raw = json.loads(text)
        except ValueError:
            raise BadInput("the payload wasn't readable (cut short?)")
        if not isinstance(raw, dict):
            raise BadInput("the payload wasn't readable")
        raw["received_at"] = sub.get("dateSubmitted") or ""
        return raw

    def imported_ids(self):
        try:
            return set(self.ids_file.read_text(encoding="utf-8").split())
        except OSError:
            return set()

    def check_once(self):
        done = self.imported_ids()
        now = datetime.now(timezone.utc)
        new = 0
        for form_id in self.guest_forms():
            for sub in list(self.submissions(form_id)):
                sid = str(sub.get("id") or "")
                if not sid:
                    continue
                if sid not in done:
                    self.import_one(sid, sub)
                    done.add(sid)
                    new += 1
                    continue
                try:      # imported earlier: delete it from Webflow once it's older than keep_days
                    when = datetime.fromisoformat(str(sub.get("dateSubmitted", "")).replace("Z", "+00:00"))
                except ValueError:
                    continue
                if self.keep_days >= 0 and (now - when).days >= self.keep_days:
                    self.call(f"/form_submissions/{sid}", method="DELETE")
        return new

    def import_one(self, sid, sub):
        raw = {}
        try:
            raw = self.payload(sub)
            record_id = import_website_form(raw)
            log(f"Website form imported from Webflow ({record_id})")
        except BadInput as e:
            folder = SETTINGS["data_folder"] / WEBSITE_REJECTED
            folder.mkdir(parents=True, exist_ok=True)
            keep = dict(raw) if raw else {"webflow_submission": sub}
            keep["_rejected_because"] = str(e)
            (folder / f"{sid}.json").write_text(json.dumps(keep, indent=2), encoding="utf-8")
            log(f"Website form {sid} rejected ({e}); saved in {WEBSITE_REJECTED}")
        with self.ids_file.open("a", encoding="utf-8") as f:
            f.write(sid + "\n")

    def run(self):
        while True:
            try:
                self.check_once()
                self.problem = None
            except Exception as e:
                self.problem = str(e)
                log(f"Website forms: {e}")
            self.last_check = datetime.now()
            self.wake.wait(self.interval)
            self.wake.clear()


# ---------------------------------------------------------------- web server
def form_page():
    s = SETTINGS
    config = {
        "clubName": s["club_name"], "waiverTitle": s["waiver_title"], "waiverSubtitle": s["waiver_subtitle"],
        "feesNotice": s["fees_notice"], "waiverVersion": s["waiver_version"],
        "resetSeconds": s["reset_seconds"], "adultAge": s["adult_age"],
        "grades": GRADES, "areas": AREAS, "classes": CLASSES, "maxParticipants": MAX_PARTICIPANTS,
    }
    blob = json.dumps(config).replace("<", "\\u003c")
    return s["form_html"].replace("/*__CONFIG__*/null", blob)


def recent_records(limit=25):
    """The saved forms, newest first, read from the JSON files (record IDs start with the date and time)."""
    files = sorted((SETTINGS["data_folder"] / RECORDS_FOLDER).glob("W*.json"), key=lambda f: f.name, reverse=True)
    out = []
    for f in files[:limit]:
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rec["_pdf"] = rec.get("pdf_file", "")
        out.append(rec)
    return files, out


def status_page():
    s = SETTINGS
    files, recent = recent_records()
    today = f"W{date.today():%Y%m%d}-"
    qdir = s["data_folder"] / "club_automation_queue"
    queued = len(list(qdir.glob("*.json"))) if qdir.exists() else 0
    rows = "".join(
        f"<tr><td>{escape(x.get('signed_at', '')[:16].replace('T', ' '))}</td>"
        f"<td>{escape(x.get('rp_first_name', ''))} {escape(x.get('rp_last_name', ''))}</td>"
        f"<td>{escape('; '.join(p.get('name', '') for p in x.get('extra_participants', []))) or '-'}</td>"
        f"<td>{escape(x.get('kiosk', ''))}</td><td>{escape(x['_pdf'])}</td></tr>" for x in recent)
    warn = []
    if not s["backup_folder"]:
        warn.append("No backup folder is set. Agreements exist only on this PC.")
    elif backup_problem:
        warn.append(f"Last backup copy failed: {escape(backup_problem)}")
    if (s["drive_folder"] or s["follow_up_drive_folder"]) and drive_problem:
        warn.append(f"Google Drive copy: {escape(drive_problem)}. Forms are safe on this PC and will be "
                    f"copied when Drive is back.")
    ca = ca_sender.summary(s["data_folder"])
    if not s["send_to_club_automation"]:
        warn.append(f"Club Automation sending is off. {queued} form(s) are queued for it.")
    elif SENDER and SENDER.problem:
        warn.append(f"Club Automation: {escape(SENDER.problem)}")
    if s["website_enabled"] or s["webflow_enabled"]:
        if IMPORTER and IMPORTER.problem:
            warn.append(f"Website forms: {escape(IMPORTER.problem)}")
        rejected = s["data_folder"] / WEBSITE_REJECTED
        n_rejected = len(list(rejected.glob("*.json"))) if rejected.exists() else 0
        if n_rejected:
            warn.append(f"{n_rejected} website form(s) couldn't be saved; see data\\{WEBSITE_REJECTED}.")
    if any(x.get("waiver_matches_kiosk") is False for x in recent):
        warn.append("A recent website form showed different waiver wording than the kiosk. Build the website "
                    "form again from kiosk_form.html and paste it into the website.")
    warnings = "".join(f"<p class=warn>{w}</p>" for w in warn)
    web_today = sum(1 for x in recent if x.get("kiosk") == "website" and x.get("signed_at", "").startswith(date.today().isoformat()))
    web_html = ""
    if s["website_enabled"] or s["webflow_enabled"]:
        checked = f"{IMPORTER.last_check:%I:%M %p}".lstrip("0") if IMPORTER and IMPORTER.last_check else "not yet"
        source = "Webflow" if s["webflow_enabled"] else "the Google Sheet"
        web_html = (f"<h2>Website forms</h2><p>Collecting from {source} every minute. Last checked: "
                    f"<b>{checked}</b> &nbsp; From the website today: <b>{web_today}</b></p>")
    def who(r):
        return escape(f"{r.get('rp_first_name', '?')} {r.get('rp_last_name', '')}".strip())
    ca_rows = "".join(
        f"<tr><td>Failed</td><td>{who(r)}</td><td>{escape(r.get('club_automation', {}).get('last_error', ''))}</td></tr>"
        for r in ca["failed"][-10:])
    ca_rows += "".join(
        f"<tr><td>Waiting</td><td>{who(r)}</td><td>{escape(r.get('club_automation', {}).get('last_error', '') or 'Not sent yet')}</td></tr>"
        for r in ca["queued"][:10])
    ca_rows += "".join(
        f"<tr><td>Needs attention</td><td>{who(r)}</td><td>{escape(' | '.join(r['club_automation']['notes']))}</td></tr>"
        for r in reversed(ca["attention"]))
    ca_html = (f"<h2>Club Automation</h2><p>Sending is <b>{'on' if s['send_to_club_automation'] else 'off'}</b>. "
               f"Sent today: <b>{ca['sent_today']}</b> &nbsp; Waiting: <b>{len(ca['queued'])}</b> &nbsp; "
               f"Failed: <b>{len(ca['failed'])}</b></p>"
               + (f"<table><tr><th></th><th>Responsible party</th><th>Details</th></tr>{ca_rows}</table>" if ca_rows else ""))
    return f"""<!doctype html><html><head><meta charset=utf-8><title>Guest kiosk status</title>
<meta http-equiv=refresh content=30><style>body{{font:15px system-ui,sans-serif;margin:24px;color:#222}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}}
.warn{{background:#fff3cd;padding:8px 12px;border-radius:6px}}</style></head><body>
<h1>Guest kiosk status</h1><p>Running on port {s['port']}. Forms today: <b>{sum(1 for f in files if f.name.startswith(today))}</b>
&nbsp; Total: <b>{len(files)}</b> &nbsp; Saved in: {escape(str(s['data_folder'] / FORMS_FOLDER))}</p>{warnings}
<h2>Most recent</h2><table><tr><th>Signed</th><th>Responsible party</th><th>Extra participants</th>
<th>Signed on</th><th>File</th></tr>{rows}</table>{web_html}{ca_html}</body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "TFCGuestKiosk/1.2"

    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, code, obj):
        self.send(code, json.dumps(obj), "application/json")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self.send(200, form_page())
        if path == "/ping":
            return self.send_json(200, {"ok": True})
        if path == "/status":
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                return self.send(403, "The status page can only be opened on the kiosk PC itself.")
            return self.send(200, status_page())
        self.send(404, "Not found")

    def do_POST(self):
        if urlparse(self.path).path != "/submit":
            return self.send(404, "Not found")
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            return self.send_json(413, {"ok": False, "error": "The form was too large. Please clear the "
                                                               "signature and try again."})
        try:
            raw = json.loads(self.rfile.read(length))
            record = validate(raw)
            record["client_ip"] = self.client_address[0]
            record["user_agent"] = clean(self.headers.get("User-Agent"), 300)
            record_id = save_submission(record)
            self.send_json(200, {"ok": True, "id": record_id})
        except BadInput as e:
            self.send_json(400, {"ok": False, "error": str(e)})
        except ValueError:
            self.send_json(400, {"ok": False, "error": "The form didn't come through. Please try again."})
        except Exception:
            log("ERROR saving a submission:\n" + traceback.format_exc())
            self.send_json(500, {"ok": False, "error": "Something went wrong saving your form. "
                                                       "Please let the front desk know."})


def local_addresses():
    import socket
    found = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))          # no traffic is sent; this just picks the LAN address
        found.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(found)


def main():
    global SETTINGS
    SETTINGS = load_settings()
    SETTINGS["data_folder"].mkdir(parents=True, exist_ok=True)
    try:
        server = ThreadingHTTPServer(("0.0.0.0", SETTINGS["port"]), Handler)
    except OSError as e:
        sys.exit(f"Couldn't start on port {SETTINGS['port']} ({e}). Is the kiosk already running?")
    log(f"Guest kiosk started on port {SETTINGS['port']}.")
    for ip in local_addresses():
        log(f"  iPads open:  http://{ip}:{SETTINGS['port']}/?kiosk=front-desk")
    log(f"  Status page (this PC only):  http://localhost:{SETTINGS['port']}/status")
    if not SETTINGS["backup_folder"]:
        log("  NOTE: no backup folder is set. Agreements are saved only on this PC.")
    if SETTINGS["drive_folder"] or SETTINGS["follow_up_drive_folder"]:
        DriveCatchUp().start()
    if SETTINGS["drive_folder"]:
        log(f"  Signed PDFs are also copied to Google Drive: {SETTINGS['drive_folder']}")
    if SETTINGS["follow_up_drive_folder"]:
        log(f"  Registering interest follow-up lists go to: {SETTINGS['follow_up_drive_folder']}")
    if SETTINGS["send_to_club_automation"]:
        global SENDER
        SENDER = ca_sender.Sender()
        SENDER.start()
        log("  Club Automation sending is ON: queued forms are sent every minute.")
    else:
        log("  Club Automation sending is off (send_to_club_automation = no). Forms are queued.")
    global IMPORTER
    if SETTINGS["webflow_enabled"]:
        if SETTINGS["website_enabled"]:
            log("  Website forms: [webflow] and [website] are both on. Using Webflow; set [website] enabled = no.")
        if SETTINGS["webflow_token"] and SETTINGS["webflow_site_id"]:
            IMPORTER = WebflowImporter(SETTINGS["webflow_token"], SETTINGS["webflow_site_id"],
                                       SETTINGS["webflow_form_name"], SETTINGS["webflow_keep_days"])
            IMPORTER.start()
            log("  Website forms: collecting from Webflow every minute.")
        else:
            log("  Website forms: fill in api_token and site_id under [webflow] in settings.ini.")
    elif SETTINGS["website_enabled"]:
        if SETTINGS["website_url"] and SETTINGS["website_key"]:
            IMPORTER = WebsiteImporter(SETTINGS["website_url"], SETTINGS["website_key"])
            IMPORTER.start()
            log("  Website forms: collecting from the Google Sheet every minute.")
        else:
            log("  Website forms: fill in apps_script_url and shared_key under [website] in settings.ini.")
    log("  Leave this window open. Close it to stop the kiosk.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("Guest kiosk stopped.")


if __name__ == "__main__":
    main()
