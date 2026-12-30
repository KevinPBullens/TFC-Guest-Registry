"""
Guest registry live log. Shows the program's messages as they happen: new forms, uploads to Google
Drive, Club Automation, possible duplicates and any problems. The window title says whether the guest
registry is RUNNING or STOPPED. It only reads, so it can't change anything.
Closing this window does NOT stop the guest registry.
"""
import datetime
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FEED = os.path.join(HERE, "feed.txt")
SHOW_AT_START = 40          # lines from earlier shown when the window opens
CHECK_SECONDS = 2           # how often to check that the guest registry is running
STOPPED_AFTER = 10          # it must be gone this long before the window says STOPPED (a restart takes a few seconds)

RED, YELLOW, GREEN, PLAIN = "\x1b[91m", "\x1b[93m", "\x1b[92m", "\x1b[0m"

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def registry_running():
    """True, False, or None if Windows can't say. While the guest registry runs, it holds a Windows
    "mutex" named TFC_Guest_Registry. The Check In account may not open it, but Windows still tells
    us whether it exists: "access denied" means it does, "not found" means it doesn't."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenMutexW.restype = wintypes.HANDLE
    kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenMutexW(0x00100000, False, "Global\\TFC_Guest_Registry")     # SYNCHRONIZE
    if handle:
        kernel32.CloseHandle(handle)
        return True
    error = ctypes.get_last_error()
    if error == 5:              # ERROR_ACCESS_DENIED
        return True
    if error == 2:              # ERROR_FILE_NOT_FOUND
        return False
    return None


def set_title(text):
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW(text)


class Status:
    """Keeps the window title right, and prints one line when the guest registry stops or comes back."""

    def __init__(self):
        self.shown = None           # "RUNNING" or "STOPPED"
        self.next_check = 0
        self.gone_since = None

    def update(self):
        now = time.monotonic()
        if now < self.next_check:
            return
        self.next_check = now + CHECK_SECONDS
        running = registry_running()
        if running is None:
            return
        if running:
            self.gone_since = None
            self.show("RUNNING")
        else:
            if self.gone_since is None:
                self.gone_since = now
            if now - self.gone_since >= STOPPED_AFTER:
                self.show("STOPPED")

    def show(self, state):
        if state == self.shown:
            return
        before, self.shown = self.shown, state
        set_title(f"Guest registry: {state}   (closing this window does not stop the guest registry)")
        clock = f"[{datetime.datetime.now():%H:%M:%S}]"
        if state == "STOPPED":
            print(f"{RED}{clock} THE GUEST REGISTRY IS STOPPED. New forms wait in Webflow. "
                  f"Double-click Start Guest Registry.{PLAIN}", flush=True)
        elif before == "STOPPED":
            print(f"{GREEN}{clock} The guest registry is running again.{PLAIN}", flush=True)


def colored(line):
    if "NEEDS ATTENTION" in line:
        return f"{YELLOW}{line}{PLAIN}"
    if "PROBLEM - " in line:
        return f"{RED}{line}{PLAIN}"
    return line


def follow():
    if os.name == "nt":
        os.system("")               # turns on colors in the Windows command window
    print("Guest registry - live log. Closing this window does not stop the guest registry.")
    print("The title of this window says if the guest registry is RUNNING or STOPPED.")
    print("=" * 78, flush=True)
    status = Status()
    position = 0
    first = True
    while True:
        try:
            size = os.path.getsize(FEED)
            if size < position:                 # the guest registry restarted or trimmed the feed
                position = 0
                if not first:
                    print("-" * 78, flush=True)
            if size > position:
                with open(FEED, encoding="utf-8", errors="replace") as f:
                    f.seek(position)
                    text = f.read()
                    position = f.tell()
                lines = text.splitlines()
                if first:
                    lines = lines[-SHOW_AT_START:]
                for line in lines:
                    print(colored(line))
                sys.stdout.flush()
            first = False
        except OSError:
            pass                                # no feed yet: the guest registry has not started
        status.update()
        time.sleep(0.3)


if __name__ == "__main__":
    try:
        follow()
    except KeyboardInterrupt:
        pass
