"""
common.py - what every part of the guest registry shares: folders, settings, messages and safe file writing.

Folder layout (C:\\guest registry, open to Administrators and SYSTEM only):
  settings.ini      <- the only file you edit
  program\\          <- this code
  data\\             <- forms that are still on their way to Google Drive or Club Automation
  logs\\             <- daily logs, deleted after keep_days
  watchdog\\         <- phone alert if the program stops
  tools\\            <- tests
  viewer\\           <- live log and Start/Restart files; the only part other users can read
"""
import configparser
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

VERSION = "2.0"
PROGRAM_DIR = Path(__file__).resolve().parent
APP_DIR = PROGRAM_DIR.parent
SETTINGS_FILE = APP_DIR / "settings.ini"
DATA_DIR = APP_DIR / "data"
LOG_DIR = APP_DIR / "logs"
VIEWER_DIR = APP_DIR / "viewer"
LOG_SUBFOLDERS = ("program", "watchdog")
USER_AGENT = "TFC-Guest-Registry/2.0"

DRIVE_QUEUE = "google_drive_queue"            # PDFs waiting for Google Drive
CA_QUEUE = "club_automation_queue"            # forms waiting for Club Automation
CA_FAILED = "club_automation_failed"          # forms Club Automation rejected: add these people by hand
REJECTED = "website_rejected"                 # website forms that couldn't be saved, with the reason
IMPORTED_IDS = "website_imported_ids.txt"     # forms already collected, so none is saved twice


def read_settings():
    """settings.ini as it is now. utf-8-sig, because Notepad can add an invisible mark at the start."""
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(SETTINGS_FILE, encoding="utf-8-sig")
    return cfg


def is_yes(text):
    return str(text).strip().lower() in ("yes", "true", "1", "on")


def write_file(path, content):
    """Write a file in one step. If the program is stopped halfway, the old file (or no file) is there,
    never half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    with temp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


# ---------------------------------------------------------------- messages
# Guests type their own names, and names go into the live log. Control characters could change
# how the Viewer window looks, so they are removed.
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


class Messages:
    """Each message goes to logs\\program and to the live log that the Viewer shows."""
    FEED_MAX_BYTES = 512 * 1024
    FEED_KEEP_LINES = 300

    def __init__(self):
        self.lock = threading.Lock()
        self.feed_file = None

    def use_feed(self, folder, fresh=True):
        """The live log is outside the locked folder, so the Check In account can read it."""
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self.feed_file = folder / "feed.txt"
            if fresh:
                self.feed_file.write_text("", encoding="utf-8")
        except OSError as e:
            self.feed_file = None
            self.write(f"Could not create the live log in {folder} ({e}). Messages still go to logs\\program.")

    def write(self, message):
        now = datetime.now()
        line = f"[{now:%Y-%m-%d %H:%M:%S}] {CONTROL.sub('', str(message))}"
        with self.lock:
            try:
                print(line, flush=True)             # only visible when run by hand
            except (OSError, UnicodeError):
                pass
            self._append(LOG_DIR / "program" / f"program-{now:%Y-%m-%d}.log", line)
            if self.feed_file:
                self._append(self.feed_file, line)
                self._trim_feed()

    @staticmethod
    def _append(path, line):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def _trim_feed(self):
        try:
            if self.feed_file.stat().st_size > self.FEED_MAX_BYTES:
                lines = self.feed_file.read_text(encoding="utf-8", errors="replace").splitlines(True)
                self.feed_file.write_text("".join(lines[-self.FEED_KEEP_LINES:]), encoding="utf-8")
        except OSError:
            pass

    def drop_old_feed_lines(self, keep_days):
        """The live log has guest names too, so it follows the same keep_days as the logs."""
        if not self.feed_file:
            return
        cutoff = f"[{datetime.now() - timedelta(days=keep_days):%Y-%m-%d %H:%M:%S}]"
        with self.lock:
            try:
                lines = self.feed_file.read_text(encoding="utf-8", errors="replace").splitlines(True)
                start = next((i for i, x in enumerate(lines) if x.startswith("[2") and x[:21] >= cutoff), len(lines))
                if start:
                    self.feed_file.write_text("".join(lines[start:]), encoding="utf-8")
            except OSError:
                pass


messages = Messages()
log = messages.write


def delete_old_logs(keep_days):
    """Delete log files older than keep_days. Runs at start and once a day."""
    cutoff = time.time() - keep_days * 86400
    removed = 0
    for sub in LOG_SUBFOLDERS:
        for path in (LOG_DIR / sub).glob("*.log"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                pass
    messages.drop_old_feed_lines(keep_days)
    if removed:
        log(f"Deleted {removed} log file(s) older than {keep_days} days.")


class Problem:
    """A problem that can last for hours, such as no internet. It is logged when it starts, once an
    hour while it lasts, and when it is over. Without this, the log would repeat it every minute."""
    REPEAT_SECONDS = 3600

    def __init__(self, name):
        self.name, self.text, self.logged = name, None, 0.0

    def set(self, text):
        text = str(text)
        if text != self.text or time.monotonic() - self.logged >= self.REPEAT_SECONDS:
            log(f"PROBLEM - {self.name}: {text}")
            self.logged = time.monotonic()
        self.text = text

    def clear(self):
        if self.text:
            log(f"{self.name}: working again.")
        self.text = None
