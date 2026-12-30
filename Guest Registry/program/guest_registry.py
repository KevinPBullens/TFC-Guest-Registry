"""
guest_registry.py - the guest registry program. It runs in the background on the Check In PC.

Guests fill in the form on the club website, on an iPad or at home. Every minute this program:
  1. Collects new forms from Webflow (and late version 1 forms from the Google Sheet, if that is on).
  2. Checks each form and makes its signed PDF (forms.py).
  3. Sends the PDF to Google Drive, then deletes it from this PC (drive_upload.py).
  4. Creates or updates the guest in Club Automation (ca_sender.py).

It runs as SYSTEM from the "TFC Guest Registry" scheduled task, with no window of its own.
Messages go to logs\\program and to the live log that the "Start Guest Registry" window shows.

    python guest_registry.py           Run the program, as the scheduled task does.
    python guest_registry.py --check   Test every connection once. Changes nothing.
"""
import hashlib
import json
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime, timezone

import ca_sender
import drive_upload
import forms
from common import (APP_DIR, CA_FAILED, CA_QUEUE, DATA_DIR, IMPORTED_IDS, PROGRAM_DIR, REJECTED, SETTINGS_FILE,
                    USER_AGENT, VERSION, VIEWER_DIR, Problem, delete_old_logs, is_yes, log, messages,
                    read_settings, write_file)
from forms import BadInput, import_website_form

FORM_FILE = PROGRAM_DIR / "kiosk_form.html"
WAIVER_RE = re.compile(r'^<script type="text/plain" id="waiver-text">(.*?)^</script>', re.S | re.M)
CHECK_SECONDS = 60


class SetupError(Exception):
    """The program can't start until someone fixes this."""


# ------------------------------------------------------------------ settings
def load_settings():
    if not SETTINGS_FILE.exists():
        raise SetupError(f"{SETTINGS_FILE} is missing. Run the installer again.")
    try:
        cfg = read_settings()
        g = lambda key, default="": cfg.get("registry", key, fallback=default).strip()
        s = {
            "club_name": g("club_name", "The Tennis and Fitness Centre"),
            "waiver_title": g("waiver_title", "Liability Release and Assumption of Risk"),
            "waiver_subtitle": g("waiver_subtitle", "applicable to this and all future visits"),
            "fees_notice": g("fees_notice"),
            "waiver_version": g("waiver_version", "2026-10-21"),
            "adult_age": int(g("adult_age", "18")),
            "keep_logs_days": int(g("keep_logs_days", "14")),
            "send_to_club_automation": is_yes(g("send_to_club_automation", "no")),
            "webflow_token": cfg.get("webflow", "api_token", fallback="").strip(),
            "webflow_site_id": cfg.get("webflow", "site_id", fallback="").strip(),
            "webflow_form_name": cfg.get("webflow", "form_name", fallback="TFC Guest Form").strip(),
            "webflow_keep_days": int(cfg.get("webflow", "keep_days", fallback="30").strip() or "30"),
            "website_enabled": is_yes(cfg.get("website", "enabled", fallback="no")),
            "website_url": cfg.get("website", "apps_script_url", fallback="").strip(),
            "website_key": cfg.get("website", "shared_key", fallback="").strip(),
        }
    except Exception as e:                      # a typing mistake in settings.ini
        raise SetupError(f"settings.ini has a mistake: {e}")
    s["waiver_text"] = load_waiver()
    s["waiver_sha256"] = hashlib.sha256(s["waiver_text"].encode("utf-8")).hexdigest()
    return s


def load_waiver():
    """The waiver wording is inside kiosk_form.html. The website form is built from the same file, so
    the wording guests read and the wording on the PDF are the same."""
    try:
        found = WAIVER_RE.search(FORM_FILE.read_text(encoding="utf-8"))
    except OSError as e:
        raise SetupError(f"{FORM_FILE.name} could not be read ({e}). Run the installer again.")
    text = found.group(1).replace("\r\n", "\n").strip() if found else ""
    if not text:
        raise SetupError(f"The waiver wording is missing from {FORM_FILE.name}.")
    return text


# ----------------------------------------------------------- collecting forms
def imported_ids():
    try:
        return set((DATA_DIR / IMPORTED_IDS).read_text(encoding="utf-8").split())
    except FileNotFoundError:
        return set()


def import_one(form_id, get_raw, original):
    """Save one website form and remember its ID. Returns what happened, for the Google Sheet."""
    raw = None
    try:
        raw = get_raw()
        result = f"Imported ({import_website_form(raw, form_id)})"
    except BadInput as e:
        keep = {**(raw or {"original": original}), "_rejected_because": str(e)}
        name = re.sub(r"[^\w-]", "_", form_id)[:80] + ".json"
        write_file(DATA_DIR / REJECTED / name, json.dumps(keep, indent=2))
        log(f"NEEDS ATTENTION: a website form could not be saved ({e}). Details: data\\{REJECTED}\\{name}.")
        result = f"Rejected: {e}"
    ids = DATA_DIR / IMPORTED_IDS
    ids.parent.mkdir(parents=True, exist_ok=True)
    with ids.open("a", encoding="utf-8") as f:
        f.write(form_id + "\n")
    return result


class Failures:
    """Forms that failed for an unexpected reason in one round. They are tried again next minute,
    and they don't stop the other forms."""
    def __init__(self):
        self.errors = []

    def add(self, form_id, error):
        self.errors.append(f"form {form_id}: {type(error).__name__}: {error}")

    def finish(self):
        if self.errors:
            raise RuntimeError(f"{len(self.errors)} form(s) could not be saved and will be tried again. "
                               + "; ".join(self.errors[:3]))


class WebflowForms:
    """New forms from Webflow's form submissions. Webflow keeps each one for keep_days. Then this
    program deletes it there."""

    API = "https://api.webflow.com/v2"
    name = "Webflow"

    def __init__(self, token, site_id, form_name, keep_days=30):
        self.token, self.site_id, self.form_name, self.keep_days = token, site_id, form_name, keep_days
        self.form_ids, self.forms_checked = [], 0.0

    def call(self, path, method="GET"):
        req = urllib.request.Request(self.API + path, method=method,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Accept": "application/json",
                                              "User-Agent": USER_AGENT})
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
                raise RuntimeError("Webflow asked the program to slow down (HTTP 429). It will try again.")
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
            if len(forms) < 100:      # last page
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
            if len(items) < 100:      # last page (Webflow can report a total of 0, so don't trust it)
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

    def check_once(self, saved=lambda: None):
        done = imported_ids()
        now = datetime.now(timezone.utc)
        new, failures = 0, Failures()
        for form_id in self.guest_forms():
            for sub in list(self.submissions(form_id)):
                sid = str(sub.get("id") or "").strip()
                if not sid:
                    continue
                if sid not in done:
                    try:
                        import_one(sid, lambda: self.payload(sub), sub)
                    except Exception as e:
                        failures.add(sid, e)
                        continue
                    done.add(sid)
                    new += 1
                    saved()
                    continue
                try:      # saved earlier: delete it from Webflow once it's older than keep_days
                    when = datetime.fromisoformat(str(sub.get("dateSubmitted", "")).replace("Z", "+00:00"))
                except ValueError:
                    continue
                if self.keep_days >= 0 and (now - when).days >= self.keep_days:
                    self.call(f"/form_submissions/{sid}", method="DELETE")
        failures.finish()
        return new

    def test(self):
        ids = self.guest_forms()
        count = sum(1 for i in ids for _ in self.submissions(i))
        return f"OK. Webflow holds {count} form(s)."


class SheetForms:
    """Late forms from the version 1 website form, which wait in a Google Sheet. A phone can keep the
    old form page open for a while, so this stays on for the first days of version 2."""

    name = "Google Sheet (version 1 forms)"

    def __init__(self, url, key):
        self.url, self.key = url, key

    def call(self, body):
        req = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "text/plain;charset=utf-8",
                                              "User-Agent": USER_AGENT})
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

    def check_once(self, saved=lambda: None):
        waiting = self.call({"action": "pending", "key": self.key}).get("forms", [])
        done = imported_ids()
        results, failures = {}, Failures()
        for item in waiting:
            fid = str(item.get("id", "")).strip()
            if not fid:
                continue
            if fid in done:                       # saved earlier; only the "done" reply was lost
                results[fid] = "Imported"
                continue
            try:
                results[fid] = import_one(fid, lambda: dict(item.get("data") or {}), item)
                saved()
            except Exception as e:
                failures.add(fid, e)
        if results:
            self.call({"action": "done", "key": self.key, "results": results})
        failures.finish()
        return len(results)

    def test(self):
        return f"OK. {len(self.call({'action': 'pending', 'key': self.key}).get('forms', []))} form(s) waiting."


class Collector(threading.Thread):
    """Every minute: collect new forms from each place where they wait."""

    def __init__(self, sources, saved, interval=CHECK_SECONDS):
        super().__init__(daemon=True, name="Website forms")
        self.sources = [(source, Problem(source.name)) for source in sources]
        self.saved, self.interval = saved, interval

    def run(self):
        while True:
            for source, problem in self.sources:
                try:
                    source.check_once(self.saved)
                    problem.clear()
                except Exception as e:
                    problem.set(e)
            time.sleep(self.interval)


def form_sources(s):
    """(places to collect from, what is missing)"""
    sources, missing = [], []
    if s["webflow_token"] and s["webflow_site_id"]:
        sources.append(WebflowForms(s["webflow_token"], s["webflow_site_id"], s["webflow_form_name"],
                                    s["webflow_keep_days"]))
    else:
        missing.append("Webflow is OFF: fill in api_token and site_id under [webflow] in settings.ini.")
    if s["website_enabled"]:
        if s["website_url"] and s["website_key"]:
            sources.append(SheetForms(s["website_url"], s["website_key"]))
        else:
            missing.append("The Google Sheet is OFF: fill in apps_script_url and shared_key under [website].")
    return sources, missing


# ----------------------------------------------------------------- the program
def already_running():
    """True if another copy is running. Two copies would save and send each form twice. The Viewer and
    this check use the same Windows "mutex"."""
    if os.name != "nt":
        return False
    import ctypes
    kernel32 = ctypes.windll.kernel32
    already_running.handle = kernel32.CreateMutexW(None, False, "Global\\TFC_Guest_Registry")
    return kernel32.GetLastError() == 183      # ERROR_ALREADY_EXISTS


def log_thread_crash(args):
    log(f"PROBLEM - {args.thread.name if args.thread else 'program'} stopped: "
        + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)).strip())


def count(folder, pattern="*.json"):
    return len(list((DATA_DIR / folder).glob(pattern)))


def report_open_items():
    """What still needs a person, or is still on its way. Logged at start and once a day, because the
    live log starts empty."""
    pdfs, queued = len(drive_upload.waiting()), count(CA_QUEUE)
    if pdfs:
        log(f"{pdfs} PDF(s) are waiting for Google Drive.")
    if queued:
        log(f"{queued} form(s) are waiting for Club Automation.")
    if count(CA_FAILED):
        log(f"NEEDS ATTENTION: {count(CA_FAILED)} form(s) in data\\{CA_FAILED} were not sent to Club Automation. "
            f"Add these people by hand, then delete the files.")
    if count(REJECTED):
        log(f"NEEDS ATTENTION: {count(REJECTED)} website form(s) in data\\{REJECTED} could not be saved.")


def main():
    running = already_running()
    messages.use_feed(VIEWER_DIR, fresh=not running)
    if running:
        log("The guest registry is already running. A second copy was started and stopped.")
        return 0
    log(f"Guest registry version {VERSION} starting.")
    try:
        s = load_settings()
    except SetupError as e:
        log(f"PROBLEM - The guest registry cannot start. {e}")
        log("Fix this, then click Restart Guest Registry. No forms are lost: they wait in Webflow.")
        return 1
    threading.excepthook = log_thread_crash
    forms.SETTINGS.update(s)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    delete_old_logs(s["keep_logs_days"])

    sources, missing = form_sources(s)
    for text in missing:
        log(f"PROBLEM - {text}")
    uploader = drive_upload.Uploader()
    uploader.start()
    if s["send_to_club_automation"]:
        ca_sender.Sender().start()
    else:
        log("Club Automation sending is OFF (send_to_club_automation = no). Forms wait on this PC.")
    report_open_items()
    if sources:
        Collector(sources, uploader.wake.set).start()
        log(f"Guest registry is running. Collecting forms every minute from: "
            f"{', '.join(source.name for source in sources)}.")
    while True:
        time.sleep(86400)
        delete_old_logs(s["keep_logs_days"])
        report_open_items()


def check():
    """Test every connection once, for the "Check connections" tool."""
    print(f"Guest registry version {VERSION}, {APP_DIR}\n")
    s = load_settings()
    sources, missing = form_sources(s)
    tests = [(source.name, source.test) for source in sources]
    tests.append(("Google Drive", lambda: drive_upload.call({"action": "check"}) and "OK."))
    tests.append(("Club Automation", lambda: ca_sender.Daxko(ca_sender.load_daxko_settings()).login() or "OK."))
    for text in missing:
        print(f"  {text}")
    bad = len(missing)
    for name, test in tests:
        try:
            print(f"  {name}: {test()}")
        except Exception as e:
            bad += 1
            print(f"  {name}: FAILED. {e}")
    if not s["send_to_club_automation"]:
        print("  Note: send_to_club_automation = no, so guests are not sent to Club Automation.")
    print("\nEverything is connected." if not bad else f"\n{bad} item(s) need fixing in settings.ini.")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(check() if "--check" in sys.argv else main())
    except KeyboardInterrupt:
        pass
    except SetupError as e:
        sys.exit(str(e))
    except Exception:
        log("PROBLEM - The guest registry stopped because of an error:\n" + traceback.format_exc().strip())
        sys.exit(1)
