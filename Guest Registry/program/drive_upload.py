"""
drive_upload.py - sends PDFs from data/google_drive_queue to Google Drive, then deletes them here.

It talks to a small Google Apps Script in the club's Google account (google/drive_upload.gs). It does
not use the G: drive or the Google Drive app, so it works from the locked SYSTEM account and when
nobody is signed in.

A PDF is deleted from this PC only after Google answers that it saved exactly the same file. If the
answer gets lost, the PDF is sent again. The script then sees that it already has it, and makes no
second copy.
"""
import base64
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request

from common import DATA_DIR, DRIVE_QUEUE, USER_AGENT, Problem, log, read_settings

COPY_NUMBER = re.compile(r" \(\d+\)(?=\.pdf$)")      # "Dana Park Liability (2).pdf"


class UploadError(Exception):
    """Nothing can be uploaded right now: no internet, wrong key, script not set up."""


class Refused(Exception):
    """Google answered, but did not save this PDF."""


def call(body):
    cfg = read_settings()
    url = cfg.get("google_drive", "upload_url", fallback="").strip()
    key = cfg.get("google_drive", "upload_key", fallback="").strip()
    if not url or not key:
        raise UploadError("fill in upload_url and upload_key under [google_drive] in settings.ini. "
                          "PDFs wait on this PC until then.")
    req = urllib.request.Request(url, data=json.dumps({**body, "key": key}).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "text/plain;charset=utf-8", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:      # Google answers through a redirect
            answer = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise UploadError(f"Google returned HTTP {e.code}. If this continues, check that the script is still "
                          f"deployed for \"Anyone\"")
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise UploadError(f"couldn't reach Google ({getattr(e, 'reason', e)})")
    except ValueError:
        raise UploadError("Google's answer wasn't readable. upload_url must be the web app link that ends in /exec, "
                          "and the script must be deployed for \"Anyone\"")
    if not isinstance(answer, dict):
        raise UploadError("Google's answer wasn't readable")
    if not answer.get("ok"):
        if answer.get("stop"):              # wrong key, or setup not run: every PDF would fail the same way
            raise UploadError(answer.get("error"))
        raise Refused(answer.get("error") or "no reason given")
    return answer


def upload(path):
    """Send one PDF. Returns the name Google Drive gave it."""
    kind, year, month, name = path.relative_to(DATA_DIR / DRIVE_QUEUE).parts
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    answer = call({"action": "save", "folder": kind, "year": year, "month": month,
                   "name": COPY_NUMBER.sub("", name),       # the script finds the next free number in Drive
                   "sha256": digest, "pdf": base64.b64encode(content).decode("ascii")})
    if answer.get("sha256") != digest:
        raise Refused("the saved file was not the same as the one on this PC")
    return answer.get("saved_as") or name


def waiting():
    """PDFs that are not in Google Drive yet, oldest first."""
    def age(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return 0
    return sorted((DATA_DIR / DRIVE_QUEUE).glob("*/*/*/*.pdf"), key=age)


def upload_all():
    """Send every waiting PDF. Returns a list of refusals. One bad PDF doesn't hold up the others."""
    refused = []
    for path in waiting():
        try:
            saved_as = upload(path)
        except Refused as e:
            refused.append(f"{path.name}: {e}")
            continue
        path.unlink()
        log(f"Google Drive: saved {saved_as}. Deleted it from this PC.")
        for folder in (path.parent, path.parent.parent):        # tidy away an empty month and year folder
            try:
                folder.rmdir()
            except OSError:
                break
    return refused


class Uploader(threading.Thread):
    """Runs inside the program: sends waiting PDFs every minute, or right away when a form is saved."""
    def __init__(self, interval=60):
        super().__init__(daemon=True, name="Google Drive")
        self.interval = interval
        self.problem = Problem("Google Drive")
        self.wake = threading.Event()

    def run(self):
        while True:
            self.wake.clear()
            try:
                refused = upload_all()
                if refused:
                    self.problem.set(f"Google did not save {len(refused)} PDF(s). They are still on this PC. "
                                     + "; ".join(refused[:5]))
                else:
                    self.problem.clear()
            except UploadError as e:
                self.problem.set(e)
            except Exception as e:
                self.problem.set(f"unexpected error: {type(e).__name__}: {e}")
            self.wake.wait(self.interval)
            time.sleep(1)
