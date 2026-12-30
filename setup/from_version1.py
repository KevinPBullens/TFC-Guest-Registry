"""
from_version1.py - the installer runs this on the first install.

    python from_version1.py <settings.example.ini> <new program folder> [old version 1 folder]

It makes settings.ini from the example. If there is an old folder, it copies the club's settings and keys
from it, plus any forms and PDFs that version 1 had not sent yet. It never changes the old folder and
never shows a key.
"""
import configparser
import re
import shutil
import sys
from pathlib import Path

# new section -> (old section, the settings to bring over)
BRING = {
    "registry": ("kiosk", ["club_name", "waiver_title", "waiver_subtitle", "fees_notice", "waiver_version",
                           "adult_age", "send_to_club_automation"]),
    "webflow": ("webflow", ["api_token", "site_id", "form_name", "keep_days"]),
    "daxko": ("daxko", ["client_id", "client_secret", "scope"]),
    "website": ("website", ["enabled", "apps_script_url", "shared_key"]),
}


def read_old(folder):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(folder / "settings.ini", encoding="utf-8-sig")
    return cfg


def make_settings(example, old):
    """The example text, with the old values filled in. The comments stay."""
    section, out = "", []
    for line in example.splitlines():
        head = re.match(r"\s*\[(.+)\]\s*$", line)
        item = re.match(r"\s*([a-z_]+)\s*=", line)
        if head:
            section = head.group(1)
        elif item and old and section in BRING:
            old_section, keys = BRING[section]
            key = item.group(1)
            value = old.get(old_section, key, fallback="").strip() if key in keys else ""
            if value:
                line = f"{key} = " + re.sub(r"\s*\n\s*", " ", value)
        out.append(line)
    return "\r\n".join(out) + "\r\n"


def bring_forms(old_folder, old, new_folder):
    """Forms version 1 collected but did not finish. Returns (forms, PDFs) copied."""
    data = Path(old.get("kiosk", "data_folder", fallback="data").strip() or "data")
    data = data if data.is_absolute() else old_folder / data
    new = new_folder / "data"
    if (data / "website_imported_ids.txt").exists():
        shutil.copy2(data / "website_imported_ids.txt", new / "website_imported_ids.txt")
    forms = sorted((data / "club_automation_queue").glob("*.json"))
    for f in forms:
        (new / "club_automation_queue").mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, new / "club_automation_queue" / f.name)
    pdfs = 0
    pending = data / "drive_pending.txt"
    for line in pending.read_text(encoding="utf-8").splitlines() if pending.exists() else []:
        kind, _, rel = line.strip().partition("|")
        src = data / kind / rel
        if kind in ("Liability Forms", "Follow Up Guests") and ".." not in rel and src.is_file():
            dest = new / "google_drive_queue" / kind / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            pdfs += 1
    return len(forms), pdfs


def main():
    example, new_folder = Path(sys.argv[1]), Path(sys.argv[2])
    old_folder = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    old = read_old(old_folder) if old_folder else None
    text = make_settings(example.read_text(encoding="utf-8-sig"), old)
    (new_folder / "data").mkdir(parents=True, exist_ok=True)
    if old_folder:
        forms, pdfs = bring_forms(old_folder, old, new_folder)
        print(f"   Brought the settings and keys from {old_folder}.")
        print(f"   Brought {forms} form(s) waiting for Club Automation and {pdfs} PDF(s) waiting for Google Drive.")
    # Last, because the installer takes "settings.ini is there" to mean "this part is done".
    (new_folder / "settings.ini").write_bytes(text.encode("utf-8"))


if __name__ == "__main__":
    main()
