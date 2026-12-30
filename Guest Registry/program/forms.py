"""
forms.py - checks one guest form, makes its PDFs and saves it on this PC.

For each form it saves:
  1. The signed agreement as "<First> <Last> Liability.pdf", in data/google_drive_queue. The uploader
     sends it to Google Drive, then deletes it from this PC.
  2. Registering interest forms only: a large-print "<First> <Last> Follow Up.pdf", the same way.
  3. The guest's details in data/club_automation_queue. ca_sender.py sends them to Club Automation,
     then deletes them from this PC.

Requires the fpdf2 package (the installer installs it).
"""
import base64
import hashlib
import json
import re
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path

from fpdf import FPDF

from common import CA_QUEUE, CONTROL, DATA_DIR, DRIVE_QUEUE, log, write_file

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

SETTINGS = {}        # filled in by guest_registry.py when it starts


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
    text = re.sub(r"\s+", " ", str(value or ""))
    return CONTROL.sub("", text).strip()[:limit]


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
        "emergency_name", "emergency_relationship", "emergency_phone")}

    # Forms from before the Guest / Registering choice don't send visit_type at all: those are guest forms.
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
    pdf.set_creation_date(r["_when"])       # the same form always makes exactly the same PDF file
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
    if s["fees_notice"] and r.get("form_type") == "registration":     # guests don't see this line on the form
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
    row("Signed on", "Website form")
    row("Device", r["user_agent"][:160])
    row("Waiver text SHA-256", r["waiver_sha256"])
    if r.get("waiver_note"):
        row("Waiver note", r["waiver_note"])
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
    pdf.set_creation_date(r["_when"])       # the same form always makes exactly the same PDF file
    pdf.setup_fonts()
    pdf.set_auto_page_break(True, margin=16)
    pdf.set_margins(14, 14, 14)
    pdf.alias_nb_pages()
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    pdf.font("B", 26)
    pdf.cell(0, 13, pdf.txt("Follow Up: Registering interest"), new_x="LMARGIN", new_y="NEXT")
    pdf.font("", 15)
    pdf.cell(0, 8, pdf.txt(f"Submitted {r['signed_at_display']}   |   Website form"), new_x="LMARGIN", new_y="NEXT")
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
FORMS_FOLDER = "Liability Forms"        # signed PDFs
FOLLOW_UP_FOLDER = "Follow Up Guests"   # Registering interest forms: large-print follow-up list


def file_name_part(text):
    """Make a name safe for a Windows file name, keeping spaces, accents and apostrophes."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text)
    return re.sub(r"\s+", " ", text).strip(" .")[:40]


def queue_pdf(content, kind, when, first, last, suffix):
    """Save a PDF where the uploader finds it: google_drive_queue/<kind>/<year>/<month>/<name>.pdf.
    If another form has the same name, it becomes "Dana Park Liability (2).pdf"."""
    folder = DATA_DIR / DRIVE_QUEUE / kind / f"{when:%Y}" / MONTHS[when.month - 1]
    stem = " ".join(x for x in (file_name_part(first), file_name_part(last)) if x) or "Guest"
    path, n = folder / f"{stem} {suffix}.pdf", 2
    while path.exists():
        if path.read_bytes() == content:        # this same form, saved before the program was stopped
            return path
        path = folder / f"{stem} {suffix} ({n}).pdf"
        n += 1
    write_file(path, content)
    return path


def save_submission(r, source_id):
    """Save one checked form. If the program is stopped halfway, the form is still in Webflow and is
    saved again after the restart. The same form always gets the same record ID and the same PDF, so
    the second time makes no extra copies."""
    s = SETTINGS
    now = r["_when"]
    r["record_id"] = f"W{now:%Y%m%d-%H%M%S}-{hashlib.sha256(source_id.encode()).hexdigest()[:6]}"
    r["signed_at"] = now.isoformat(timespec="seconds")
    r["signed_at_display"] = now.strftime("%B %d, %Y at %I:%M:%S %p %Z").replace(" 0", " ")
    text = r.get("_waiver_text") or s["waiver_text"]
    r["waiver_version"] = r.get("_waiver_version") or s["waiver_version"]
    r["waiver_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if r.get("_waiver_matches") is False:
        r["waiver_sha256"] = r["_waiver_sha256"]
        r["waiver_note"] = ("The website showed the guest different waiver wording from the wording printed here. "
                            "The fingerprint above belongs to the wording the guest read.")
        log(f"NEEDS ATTENTION: {r['signer_name']} signed waiver wording that is different from the wording in "
            f"kiosk_form.html. See \"Change the waiver wording\" in README.md.")

    pdf = queue_pdf(build_pdf(r), FORMS_FOLDER, now, r["rp_first_name"], r["rp_last_name"], "Liability")
    if r["form_type"] == "registration":
        queue_pdf(build_follow_up_pdf(r), FOLLOW_UP_FOLDER, now, r["rp_first_name"], r["rp_last_name"], "Follow Up")
    details = DATA_DIR / CA_QUEUE / f"{r['record_id']}.json"
    if not details.exists():
        record = {k: v for k, v in r.items() if not k.startswith("_")}
        write_file(details, json.dumps(record, indent=2))
    log(f"New form: {r['signer_name']}, {VISIT_TYPES[r['form_type']]}, "
        f"{len(r['extra_participants'])} extra participant(s). Saved as {pdf.name}.")
    return r["record_id"]


# ------------------------------------------------------------ website forms
def signature_from_strokes(vector):
    """Draw the signature again from its pen strokes ("x,y x,y;x,y ..."), as the website showed it.
    Returns a PNG data URL and the number of strokes."""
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


def import_website_form(raw, source_id):
    """Check one website submission and save it. Raises BadInput if it can't be saved."""
    if isinstance(raw.get("signature_vector"), dict):          # Webflow form: strokes, not a picture
        raw["signature"], raw["signature_strokes"] = signature_from_strokes(raw["signature_vector"])
    record = validate(raw)
    record["user_agent"] = clean(raw.get("user_agent"), 300)
    try:   # when the website received it, i.e. when the guest signed
        when = datetime.fromisoformat(str(raw.get("received_at", "")).replace("Z", "+00:00"))
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    except ValueError:
        when = datetime.now(timezone.utc)
    record["_when"] = when.astimezone().replace(microsecond=0)
    text = str(raw.get("waiver_text") or "").replace("\r\n", "\n").strip()[:30000]
    if text:
        record["_waiver_text"] = text                 # the exact wording this guest read
    elif raw.get("waiver_sha256"):                    # Webflow form: only the fingerprint is sent
        record["_waiver_sha256"] = clean(raw["waiver_sha256"], 64).lower()
        record["_waiver_matches"] = record["_waiver_sha256"] == SETTINGS["waiver_sha256"]
    record["_waiver_version"] = clean(raw.get("waiver_version"), 40)
    return save_submission(record, source_id)
