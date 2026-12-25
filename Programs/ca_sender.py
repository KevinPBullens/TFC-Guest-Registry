"""
ca_sender.py - sends kiosk forms from data/club_automation_queue to Club Automation.

For each form:
  1. Responsible party: finds them in Club Automation by first name, last name and birthday. If
     they're new, creates a guest profile (name, email, birthday, phones, address, emergency
     contact). If they're already there, updates their email, phones, address, emergency contact
     and gender from the form (blank fields are left alone). Either way, sets Liability Waiver = yes.
  2. Extra participants: found the same way, by first name, last name and birthday. New ones get a
     guest profile (using the parent's email, address and emergency contact) and are linked to the
     parent as dependents. Existing ones get the family's address, emergency contact and their
     gender updated, and are not re-linked. Every participant's Liability Waiver flag is set to yes.
  If several profiles match, the oldest is used and the form notes the others as possible duplicates.
  3. Moves the form to data/club_automation_sent (or club_automation_failed if Club Automation
     rejects it), with the Club Automation IDs and any notes added to the file.

The signed PDFs stay in Liability Forms on this PC; Club Automation doesn't take the document.

Progress is saved after every step, so a form that's interrupted (internet down, Daxko busy)
picks up where it left off and never creates the same person twice.

    python ca_sender.py --dry-run   Show what would be sent for each queued form. Sends nothing.
    python ca_sender.py --once      Send the queue once now, showing every step.

When send_to_club_automation = yes in settings.ini, the kiosk does this by itself every minute.
"""

import argparse
import base64
import configparser
import json
import re
import shutil
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent    # the kiosk folder (this file is in Programs)
SETTINGS_FILE = APP_DIR / "settings.ini"
LOG_DIR = APP_DIR / "logs"
AUTH_URL = "https://api.partners.daxko.com/auth/token"
API_URL = "https://api.partners.daxko.com/api/v1"
USER_AGENT = "TFC-Guest-Kiosk/1.0"
RETRY_MINUTES = [1, 5, 15, 60, 180]       # waits after temporary problems; the last one repeats
QUEUE, SENT, FAILED = "club_automation_queue", "club_automation_sent", "club_automation_failed"
GENDER_GUEST = {"M": "Male", "F": "Female"}           # POST /guests only accepts these two
GENDER_FAMILY = {"M": 1, "F": 2}                       # update-member-profile: 1 Male, 2 Female
# Unspecified (U) is left blank in Club Automation on purpose: its third choice means "Other".


class CAError(Exception):
    """retry=True: a temporary problem (network, Daxko busy, permissions) - leave the form queued."""
    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


def log(message, echo=True):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {message}"
    if echo:
        print(line, flush=True)
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with (LOG_DIR / f"club_automation_{date.today():%Y-%m}.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def short(value, limit=300):
    text = value if isinstance(value, str) else json.dumps(value)
    return text if len(text) <= limit else text[:limit] + "..."


# ------------------------------------------------------------------ settings
def load_daxko_settings():
    cfg = configparser.ConfigParser()
    cfg.read(SETTINGS_FILE, encoding="utf-8")
    g = lambda key, default="": cfg.get("daxko", key, fallback=default).strip()
    d = {"client_id": g("client_id"), "client_secret": g("client_secret"), "scope": g("scope", "CA_tfc")}
    missing = [k for k in ("client_id", "client_secret", "scope") if not d[k]]
    if missing:
        raise CAError(f"fill in {', '.join(missing)} under [daxko] in settings.ini", retry=True)
    folder = Path(cfg.get("kiosk", "data_folder", fallback="data").strip() or "data")
    d["data_folder"] = folder if folder.is_absolute() else APP_DIR / folder
    return d


# ----------------------------------------------------------------- API client
class Daxko:
    def __init__(self, settings, verbose=False):
        self.s = settings
        self.verbose = verbose
        self.token = None
        self.expires = 0
        self.calls = 0

    def _http(self, method, url, body=None, token=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", USER_AGENT)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise CAError(f"couldn't reach Club Automation ({getattr(e, 'reason', e)})", retry=True)
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = raw.decode(errors="replace")
        return status, payload

    def login(self):
        status, payload = self._http("POST", AUTH_URL, {
            "client_id": self.s["client_id"], "client_secret": self.s["client_secret"],
            "scope": self.s["scope"], "grant_type": "client_credentials"})
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if not token:
            raise CAError(f"Club Automation login failed (HTTP {status}): {short(payload)}", retry=True)
        self.token = token
        try:
            life = int(payload.get("expires_in") or 3600)
        except (TypeError, ValueError):
            life = 3600
        self.expires = time.time() + max(60, life - 120)

    def call(self, method, path, body=None, params=None):
        if not self.token or time.time() > self.expires:
            self.login()
        url = API_URL + path + ("?" + urllib.parse.urlencode(params) if params else "")
        for attempt in (1, 2):
            status, payload = self._http(method, url, body, self.token)
            if status == 401 and attempt == 1:          # token expired early: log in again once
                self.login()
                continue
            break
        if self.verbose:
            shown = {k: ("<pdf>" if k == "attachments" else v) for k, v in body.items()} if isinstance(body, dict) else body
            print(f"    {method} {path} {short(params) if params else ''} {short(shown, 400) if shown else ''}")
            print(f"      -> HTTP {status}: {short(payload, 400)}")
        if status in (403,):
            raise CAError(f"Club Automation refused {method} {path} (HTTP 403, missing permission?): "
                          f"{short(payload)}", retry=True)
        if status in (401, 408, 429) or status >= 500:
            raise CAError(f"Club Automation is busy or unavailable ({method} {path}: HTTP {status})", retry=True)
        ok = isinstance(payload, dict) and payload.get("success", True) is not False and status < 400
        if not ok:
            detail = payload.get("error") or payload.get("errors") or payload.get("messages") or payload \
                if isinstance(payload, dict) else payload
            raise CAError(f"Club Automation rejected {method} {path} (HTTP {status}): {short(detail)}")
        return payload.get("data") if isinstance(payload, dict) else payload


# -------------------------------------------------------------- what we send
def digits10(phone):
    d = re.sub(r"\D", "", phone or "")
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return d if len(d) == 10 else ""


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


def drop_empty(body):
    return {k: v for k, v in body.items() if v not in ("", None, [])}


def split_name(full, fallback_last):
    parts = full.split()
    if len(parts) >= 2:
        return " ".join(parts[:-1]), parts[-1]
    return full.strip(), fallback_last


def extras_of(rec):
    """Extra participants, from current records ("extra_participants") or early test ones."""
    if "extra_participants" in rec:
        return rec["extra_participants"]
    out = []
    for p in rec.get("participants", []):
        if not p.get("is_responsible_party"):
            out.append({"name": p.get("name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip(),
                        "dob": p.get("dob", ""), "gender": p.get("gender", "")})
    return out


def rp_guest_body(rec):
    return drop_empty({
        "firstName": rec["rp_first_name"], "lastName": rec["rp_last_name"], "email": rec["email"],
        "dateOfBirth": rec.get("rp_dob"), "gender": GENDER_GUEST.get(rec.get("rp_gender", "")),
        "cellPhone": digits10(rec.get("cell_phone")), "homePhone": digits10(rec.get("home_phone")),
        "workPhone": digits10(rec.get("work_phone")),
        "contactAddressLine1": rec.get("street"), "contactCity": rec.get("city"),
        "contactState": state_code(rec.get("state")), "contactZip": rec.get("zip"),
        "emergencyContactName": rec.get("emergency_name"),
        "emergencyContactPhone": digits10(rec.get("emergency_phone")),
        "liabilityWaiver": True,
    })


def kid_guest_body(rec, first, last, p):
    return drop_empty({
        "firstName": first, "lastName": last, "email": rec["email"],     # the parent's email
        "dateOfBirth": p.get("dob"), "gender": GENDER_GUEST.get(p.get("gender", "")),
        "contactAddressLine1": rec.get("street"), "contactCity": rec.get("city"),
        "contactState": state_code(rec.get("state")), "contactZip": rec.get("zip"),
        "emergencyContactName": rec.get("emergency_name"),
        "emergencyContactPhone": digits10(rec.get("emergency_phone")),
        "liabilityWaiver": True,
    })


def link_body(rec, first, last, p, parent_id):
    return drop_empty({
        "formConfigurationName": "new_dependent_member_form", "parentId": parent_id,
        "firstName": first, "lastName": last, "birthDate": p.get("dob"),
        "gender": GENDER_FAMILY.get(p.get("gender", "")),
        "email": rec["email"], "addressLine1": rec.get("street"), "city": rec.get("city"),
        "state": state_code(rec.get("state")), "zip": rec.get("zip"),
        "emergencyContactName": rec.get("emergency_name"),
        "emergencyContactPhone": digits10(rec.get("emergency_phone")),
        "emergencyContactRelationship": rec.get("emergency_relationship"),
    })


# ------------------------------------------------------------- finding people
def norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def find_users(dx, first, last, dob):
    """Everyone in Club Automation with this first name, last name and birthday, oldest profile first.
    Capitals and extra spaces don't matter. A profile with no birthday on file never matches."""
    if not dob:
        return []
    found = dx.call("GET", "/users/bulksearch", params={"name": f"{first} {last}", "limit": 100}) or []
    matches = [u for u in (found if isinstance(found, list) else [])
               if norm(u.get("firstName")) == norm(first) and norm(u.get("lastName")) == norm(last)
               and str(u.get("dateOfBirth") or "")[:10] == dob and str(u.get("userId") or "").isdigit()]
    return sorted({int(u["userId"]) for u in matches})


def find_user(dx, first, last, dob, notes=None):
    """The matching profile, or None. If several profiles match, use the oldest (most likely the real
    one) and tell staff about the others, so they can merge them."""
    ids = find_users(dx, first, last, dob)
    if not ids:
        return None
    if len(ids) > 1 and notes is not None:
        notes.append(f"{first} {last} (born {dob}) has {len(ids)} profiles in Club Automation: IDs "
                     f"{', '.join(map(str, ids))}. Used the oldest, {ids[0]}. The others may be duplicates to merge.")
    return ids[0]


def rp_update_body(rec):
    """Details that replace what Club Automation has for an adult who is already there.
    Blank fields on the form are left alone, so nothing on file gets erased."""
    return drop_empty({
        "email": rec.get("email"), "gender": GENDER_GUEST.get(rec.get("rp_gender", "")),
        "cellPhone": digits10(rec.get("cell_phone")), "homePhone": digits10(rec.get("home_phone")),
        "workPhone": digits10(rec.get("work_phone")),
        "contactAddressLine1": rec.get("street"), "contactCity": rec.get("city"),
        "contactState": state_code(rec.get("state")), "contactZip": rec.get("zip"),
        "emergencyContactName": rec.get("emergency_name"),
        "emergencyContactPhone": digits10(rec.get("emergency_phone")),
    })


def kid_update_body(rec, p):
    """For a child who is already there: the family's address and emergency contact, and gender.
    The child's own email and phones are left alone."""
    return drop_empty({
        "gender": GENDER_GUEST.get(p.get("gender", "")),
        "contactAddressLine1": rec.get("street"), "contactCity": rec.get("city"),
        "contactState": state_code(rec.get("state")), "contactZip": rec.get("zip"),
        "emergencyContactName": rec.get("emergency_name"),
        "emergencyContactPhone": digits10(rec.get("emergency_phone")),
    })


def update_existing(dx, uid, body, who, notes):
    """Bring an existing profile up to date. A rejected detail never stops the form: staff get a note."""
    if not body:
        return True
    try:
        dx.call("PUT", f"/users/{uid}/profile", body)
        return True
    except CAError as e:
        if e.retry:
            raise
        notes.append(f"{who}: found in Club Automation (ID {uid}) and waiver set, but their details "
                     f"couldn't be updated ({e}). Update them by hand.")
        return False


def new_id_from(data):
    """POST /guests returns a list of strings; pull the new user ID out of it if it's there."""
    found = set()
    for item in data if isinstance(data, list) else [data]:
        if isinstance(item, int):
            found.add(item)
        elif isinstance(item, dict):
            for k in ("userId", "id", "user_id"):
                if str(item.get(k, "")).isdigit():
                    found.add(int(item[k]))
        elif isinstance(item, str):
            found.update(int(x) for x in re.findall(r"\b\d{2,}\b", item))
    return found.pop() if len(found) == 1 else None


def create_guest(dx, body, dob_for_search=None):
    data = dx.call("POST", "/guests", body)
    uid = new_id_from(data)
    if uid is None:      # not in the reply: look the new profile up (the newest one is ours)
        ids = find_users(dx, body["firstName"], body["lastName"], dob_for_search)
        uid = ids[-1] if ids else None
    if uid is None:
        raise CAError(f"created a guest profile for {body['firstName']} {body['lastName']} but couldn't find its "
                      f"ID (reply: {short(data)}). Check Club Automation before sending this form again.")
    return int(uid)


# ----------------------------------------------------------------- one form
def process(rec, dx, data_folder, save):
    """Send one form. Saves progress (rec['club_automation']) after every step."""
    if not rec.get("rp_first_name") or not rec.get("email"):
        raise CAError("this form is from an early test version and can't be sent")
    st = rec.setdefault("club_automation", {})
    notes = st.setdefault("notes", [])
    if rec.get("state") and not state_code(rec["state"]) and "bad_state" not in st:
        st["bad_state"] = True
        notes.append(f"State '{rec['state']}' isn't a US state code, so it was left off the profile. Add it by hand.")
    first, last, email = rec["rp_first_name"], rec["rp_last_name"], rec["email"]

    # 1. responsible party
    if not st.get("rp_user_id"):
        uid = find_user(dx, first, last, rec.get("rp_dob"), notes)
        if uid:
            st.update(rp_user_id=int(uid), rp_existing=True)
        else:
            st.update(rp_user_id=create_guest(dx, rp_guest_body(rec), dob_for_search=rec.get("rp_dob")),
                      rp_existing=False)
        save()
    rp = st["rp_user_id"]
    if not st.get("rp_waiver"):            # always set it, even right after creating the profile
        dx.call("PUT", f"/users/{rp}/profile", {"liabilityWaiver": True})
        st["rp_waiver"] = True
        save()
    if st.get("rp_existing") and "rp_updated" not in st:     # already there: bring their details up to date
        st["rp_updated"] = update_existing(dx, rp, rp_update_body(rec), f"{first} {last}", notes)
        save()

    # 2. extra participants
    extras = extras_of(rec)
    plist = st.setdefault("participants", [{} for _ in extras])
    for p, ps in zip(extras, plist):
        if ps.get("done"):
            continue
        kf, kl = split_name(p.get("name", ""), last)
        who = f"{kf} {kl}"
        if not ps.get("user_id"):
            uid = find_user(dx, kf, kl, p.get("dob"), notes)
            if uid:
                ps.update(user_id=int(uid), existing=True)
            else:
                try:
                    ps.update(user_id=create_guest(dx, kid_guest_body(rec, kf, kl, p), dob_for_search=p.get("dob")),
                              existing=False)
                except CAError as e:
                    if e.retry:
                        raise
                    ps.update(done=True, error=str(e))
                    notes.append(f"{who}: couldn't create a profile ({e}). Add them by hand.")
                    save()
                    continue
            save()
        kid = ps["user_id"]
        if not ps.get("existing") and "linked" not in ps:
            try:
                dx.call("PUT", f"/users/update-member-profile/{kid}", link_body(rec, kf, kl, p, rp))
                ps["linked"] = True
            except CAError as e:
                if e.retry:
                    raise
                ps["linked"] = False
                notes.append(f"{who}: profile created (ID {kid}) but couldn't link to "
                             f"{first} {last} ({e}). Link them by hand.")
            save()
        if not ps.get("waiver"):
            dx.call("PUT", f"/users/{kid}/profile", {"liabilityWaiver": True})
            ps["waiver"] = True
            if ps.get("existing"):
                st.setdefault("info", []).append(f"{who}: already in Club Automation (ID {kid}); waiver flag "
                                                 f"set and details updated, not re-linked.")
            save()
        if ps.get("existing") and "updated" not in ps:
            ps["updated"] = update_existing(dx, kid, kid_update_body(rec, p), who, notes)
            save()
        ps["done"] = True
        save()
    st["sent_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return st


def describe(rec):
    """Plain-language plan for --dry-run."""
    lines = []
    if not rec.get("rp_first_name") or not rec.get("email"):
        return ["  Early test form: can't be sent. Delete it from the queue."]
    first, last = rec["rp_first_name"], rec["rp_last_name"]
    lines.append(f"  1. Look up {first} {last} (born {rec.get('rp_dob')}). If new, create guest profile:")
    lines.append("     " + json.dumps(rp_guest_body(rec)))
    lines.append("     Then set Liability Waiver = yes. If already there, set the waiver and update:")
    lines.append("     " + json.dumps(rp_update_body(rec)))
    for i, p in enumerate(extras_of(rec), 2):
        kf, kl = split_name(p.get("name", ""), last)
        lines.append(f"  {i}. Look up {kf} {kl} (born {p.get('dob')}). If new, create guest profile:")
        lines.append("     " + json.dumps(kid_guest_body(rec, kf, kl, p)))
        lines.append(f"     then link to {first} {last} as a dependent, and set Liability Waiver = yes.")
        lines.append("     If already there: set the waiver and update " + json.dumps(kid_update_body(rec, p)))
    return lines


# ------------------------------------------------------------------ the queue
def move(path, folder):
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / path.name
    shutil.move(str(path), str(dest))
    return dest


def run_queue(dx, data_folder, verbose=False):
    """Send every queued form that's due. Stops early if Club Automation is unreachable."""
    queue = data_folder / QUEUE
    if not queue.exists():
        return 0
    sent = 0
    for path in sorted(queue.glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            log(f"{path.name}: unreadable ({e}); moved to {FAILED}")
            move(path, data_folder / FAILED)
            continue
        st = rec.setdefault("club_automation", {})
        if st.get("next_try") and datetime.fromisoformat(st["next_try"]) > datetime.now():
            continue
        name = f"{rec.get('rp_first_name', '?')} {rec.get('rp_last_name', '')}".strip()
        save = lambda: path.write_text(json.dumps(rec, indent=2), encoding="utf-8")
        if verbose:
            print(f"\n{path.name} ({name}):")
        try:
            st = process(rec, dx, data_folder, save)
            st.pop("next_try", None)
            st.pop("last_error", None)
            save()
            move(path, data_folder / SENT)
            sent += 1
            extra = f"; NEEDS ATTENTION: {' | '.join(st['notes'])}" if st.get("notes") else ""
            log(f"Sent {rec.get('record_id')} ({name}) -> Club Automation ID {st.get('rp_user_id')}"
                f"{' (existing)' if st.get('rp_existing') else ' (new)'}, "
                f"{len(extras_of(rec))} extra participant(s){extra}")
        except CAError as e:
            st["last_error"] = str(e)
            if e.retry:
                st["attempts"] = st.get("attempts", 0) + 1
                wait = RETRY_MINUTES[min(st["attempts"], len(RETRY_MINUTES)) - 1]
                st["next_try"] = (datetime.now() + timedelta(minutes=wait)).isoformat(timespec="seconds")
                save()
                log(f"{rec.get('record_id')} ({name}): {e}. Will try again in {wait} min.")
                break                       # Club Automation is having trouble: stop this round
            save()
            move(path, data_folder / FAILED)
            log(f"FAILED {rec.get('record_id')} ({name}): {e}. Moved to {FAILED}; add by hand.")
        except Exception as e:
            st["last_error"] = f"unexpected error: {type(e).__name__}: {e}"
            save()
            move(path, data_folder / FAILED)
            log(f"FAILED {rec.get('record_id')} ({name}) with an unexpected error:\n{traceback.format_exc()}")
    return sent


class Sender(threading.Thread):
    """Runs inside the kiosk: sends the queue every minute."""
    def __init__(self, interval=60):
        super().__init__(daemon=True)
        self.interval = interval
        self.problem = None
        self.last_run = None
        self.wake = threading.Event()

    def run(self):
        dx = None
        while True:
            try:
                settings = load_daxko_settings()
                if dx is None:
                    dx = Daxko(settings)
                run_queue(dx, settings["data_folder"])
                self.problem = None
            except CAError as e:
                self.problem = str(e)
                log(f"Club Automation sender: {e}", echo=False)
            except Exception as e:
                self.problem = f"unexpected error: {e}"
                log("Club Automation sender crashed this round:\n" + traceback.format_exc(), echo=False)
            self.last_run = datetime.now()
            self.wake.wait(self.interval)
            self.wake.clear()


def summary(data_folder):
    """Counts and problem forms, for the kiosk status page."""
    def load(folder):
        out = []
        for f in sorted((data_folder / folder).glob("*.json")) if (data_folder / folder).exists() else []:
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                out.append({"record_id": f.stem, "club_automation": {"last_error": "unreadable file"}})
        return out
    queued, failed, sent = load(QUEUE), load(FAILED), load(SENT)
    today = date.today().isoformat()
    return {
        "queued": queued, "failed": failed,
        "sent_today": sum(1 for r in sent if (r.get("club_automation", {}).get("sent_at") or "").startswith(today)),
        "attention": [r for r in sent if r.get("club_automation", {}).get("notes")][-10:],
    }


# ----------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Send kiosk forms to Club Automation.")
    ap.add_argument("--dry-run", action="store_true", help="show what would be sent; send nothing")
    ap.add_argument("--once", action="store_true", help="send the queue once now, showing every step")
    args = ap.parse_args()
    try:
        settings = load_daxko_settings() if not args.dry_run else None
    except CAError as e:
        sys.exit(str(e))
    data_folder = settings["data_folder"] if settings else None
    if args.dry_run:
        cfg = configparser.ConfigParser()
        cfg.read(SETTINGS_FILE, encoding="utf-8")
        folder = Path(cfg.get("kiosk", "data_folder", fallback="data").strip() or "data")
        data_folder = folder if folder.is_absolute() else APP_DIR / folder
        files = sorted((data_folder / QUEUE).glob("*.json")) if (data_folder / QUEUE).exists() else []
        print(f"{len(files)} form(s) in the queue. Nothing will be sent.\n")
        for f in files:
            rec = json.loads(f.read_text(encoding="utf-8"))
            print(f"{f.name}:")
            print("\n".join(describe(rec)))
            print()
        return
    if not args.once:
        ap.print_help()
        return
    dx = Daxko(settings, verbose=True)
    n = run_queue(dx, data_folder, verbose=True)
    left = len(list((data_folder / QUEUE).glob("*.json"))) if (data_folder / QUEUE).exists() else 0
    print(f"\nDone. Sent {n} form(s); {left} still queued. API calls used: {dx.calls}.")


if __name__ == "__main__":
    main()
