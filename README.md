# TFC Digital Guest Registry

This program replaces the paper guest form at The Tennis and Fitness Centre.
Guests fill in and sign the form on an iPad or on the club website.
The program saves a signed PDF, copies it to Google Drive, and updates the guest's profile in Club Automation.

The code was written with Claude, an AI model from Anthropic.

## Versions

| Version | Website forms wait in | Status |
|---|---|---|
| [v1](https://github.com/KevinPBullens/TFC-Guest-Registry/tree/b03c294) | A Google Sheet, through Google Apps Script | Live |
| [v2](https://github.com/KevinPBullens/TFC-Guest-Registry/tree/main) (this one) | Webflow form submissions. No Google Sheet. | Website form is live. Kiosk program not installed yet |

Click a version to see its code.

## Update the PC from v1 to v2

1. On this page, click **Code**, then **Download ZIP**. Unzip it.
2. Close the kiosk window on the PC.
3. Make a copy of the whole `digital guest registry` folder, in case you need to go back.
4. Copy `Programs`, `Tools` and `Setup` from the ZIP into the folder. Replace the old files.
   Do not touch `settings.ini`, `data` or `logs`.
5. Open `settings.ini` in Notepad. Add the `[webflow]` part from `settings.example.ini` at the end.
   Paste the Webflow API token after `api_token =`.
6. Leave `[website] enabled = yes` and `[webflow] enabled = no` for now. Start the kiosk and check
   that the iPads still work.
7. In Webflow, delete any test forms under **Forms > TFC Guest Form**. The program would import them.
8. The new Webflow form is on the website already (since 2026-12-25). New forms wait in Webflow.
9. Wait 5 minutes, so the program collects the last forms from the Google Sheet.
10. Set `[website] enabled = no` and `[webflow] enabled = yes`. Restart the kiosk.
11. Send one test form from the website. Check the PDF, Google Drive and Club Automation.

If both parts say `yes`, the program collects from Webflow only.

## What the form asks

The iPad version of the club's paper guest form, front and back. The form starts with a required
choice:

- **Guest** (First time or Touring the club): the adult (the responsible party) fills in their
  details (including gender: Male, Female or Unspecified) and an emergency contact, optionally lists **Extra participants** such as children (name,
  gender, birthday, with "+ Add another participant" for more), and optionally picks
  their **Interests** (areas of interest, how they heard about TFC, referred by member).
- **Registering interest** (Booking a court or signing up for a class): the same details and
  emergency contact, then a **Program interests** table instead (Participant name, Gender,
  Birthday, Class interest: Kids Tennis, Adult Tennis, Pickleball or None). The first row is the person
  signing, with their name, gender and birthday filled in from their details; they pick their class
  interest (None if it's only for their kids). "+ Add another participant" adds others. Every row needs a class interest
  or None. The Interests section is hidden.

Gender is required for the adult and for every listed participant. Either way they read the agreement, tick the two boxes at the end of it, and sign. The iPad is
only a screen: everything is saved by this PC.

```
iPad (Safari, locked with Guided Access)
   │  staff Wi-Fi
   ▼
This PC: Programs\guest_kiosk.py ──► signed PDF in data\Liability Forms\  (+ backup copy, + Google Drive)
                         ├─► Registering interest only: large-print follow-up list in
                         │   data\Follow Up Guests\  (+ Google Drive "Follow Up Guests")
                         └─► Club Automation: guest profile with Liability Waiver = yes,
                             extra participants linked to the parent (ca_sender.py)
```

## Files

```
digital guest registry\
  Start guest kiosk.bat     Starts the kiosk. The only file staff need.
  settings.ini              Club name, waiver version, folders, port, Club Automation and website keys. Secret.
  settings.example.ini      A blank copy of settings.ini, without the secrets.
  README.md                 This file.
  Programs\                 The program itself. Don't move these files.
  Tools\                    Club Automation helpers.
  Setup\                    One-time setup.
  Website\                  The website version of the form. The PC does not need it.
  data\                     Created automatically. Signed forms and records. Private.
  logs\                     Created automatically. One line per form saved, and any errors.
```

| File | What it is |
|---|---|
| `Start guest kiosk.bat` | Starts the server. Keep its window open while the club is open. |
| `settings.ini` | Club name, waiver version, backup and Drive folders, port, timeouts, keys. |
| `Programs\guest_kiosk.py` | The server. |
| `Programs\kiosk_form.html` | The form the iPads show. The waiver wording is inside it, in the WAIVER TEXT block. |
| `Programs\ca_sender.py` | Sends forms to Club Automation. The kiosk runs it every minute when sending is on. |
| `Tools\Club Automation - preview.bat` | Shows exactly what would be sent for each queued form. Sends nothing. |
| `Tools\Club Automation - send now.bat` | Sends the queue once, showing every step. For testing. |
| `Setup\Install requirements.bat` | One-time: installs the PDF library (fpdf2). |
| `Setup\Allow kiosk through firewall.bat` | One-time: lets iPads reach port 8090. Right-click → Run as administrator. |
| `data\Liability Forms\` | Signed PDFs, in year and month folders. |
| `data\Follow Up Guests\` | Large-print follow-up lists for Registering interest forms. |
| `data\records\` | One JSON file of details per form. |
| `data\club_automation_queue\`, `_sent\`, `_failed\` | Forms waiting for, sent to, or rejected by Club Automation. |
| `data\website_rejected\` | Website forms the kiosk couldn't save, with the reason. |
| `data\website_imported_ids.txt` | Website forms already collected, so none is imported twice. Don't delete. |
| `data\drive_pending.txt` | PDFs waiting to be copied to Google Drive (only while Drive was offline). |

## One-time setup on the PC

1. Install Python from python.org (tick "Add to PATH") if this PC doesn't have it.
2. Double-click `Setup\Install requirements.bat`.
3. Give this PC a fixed address in the router (DHCP reservation).
4. Right-click `Setup\Allow kiosk through firewall.bat` → **Run as administrator**. (Or add an inbound
   Windows Firewall rule for TCP port 8090 on Private networks yourself.)
5. If there is no `settings.ini`, copy `settings.example.ini`, name the copy `settings.ini`, and fill
   in the blank keys. Then set `backup_folder` (see "Before going live").
6. Double-click `Start guest kiosk.bat`. The window shows the address for the iPads, e.g.
   `http://192.168.1.50:8090/?kiosk=front-desk`. Leave the window open.
7. To start it automatically: press Windows+R, type `shell:startup`, Enter, and put a shortcut to
   `Start guest kiosk.bat` in that folder. It then starts whenever this PC's user logs in.

## Setting up each iPad

1. Connect it to the **staff** Wi-Fi (not the guest network).
2. In Safari, open the address from step 6. Change the end to name the iPad, e.g.
   `?kiosk=front-desk` or `?kiosk=lobby`. The name is recorded on each waiver.
3. Tap Share → **Add to Home Screen**. Open it from the new icon: it runs full screen with no
   address bar.
4. Settings → Accessibility → **Guided Access** → turn on, set a passcode only staff know.
5. Open the kiosk icon and triple-click the side (or Home) button → Start. Guests can't leave the
   form. To exit: triple-click and enter the passcode.
6. Keep it plugged in. Settings → Display & Brightness → Auto-Lock → Never (or rely on Guided
   Access's own setting).

## How a submission is handled

1. The form checks the basics on the iPad, then sends everything to this PC.
2. The PC checks again. Guest or Registering interest must be chosen. The responsible party must
   be 18 or older (`adult_age`). Extra participants are optional (up to 8); a row that's filled in
   needs a name, gender and birthday (and, when registering, a class interest), and a row left blank is
   ignored.
3. It saves the signed form as a PDF named `<First> <Last> Liability.pdf` in
   `data\Liability Forms\<year>\<month>\`, e.g. `data\Liability Forms\2026\Oct\Dana Park Liability.pdf`.
   If that name is already used that month (same person signing again), it adds ` (2)`, ` (3)`...
   The PDF has everything, laid out like the paper form. Its heading says **Guest / Touring** or
   **Registering interest**. Then the responsible party, emergency contact, then either extra
   participants and interests (Guest) or the Program interests table with the signer on the first
   row (Registering interest), the full waiver, signature, date/time, kiosk
   name, waiver version and a fingerprint (SHA-256) of the exact waiver text. **This is the legal
   record.** To find someone, search the `Liability Forms` folder in File Explorer for their name.
4. It saves the same details as `data\records\<record ID>.json` (kept out of Liability Forms).
   The status page and the Club Automation link read these. The record ID starts with the date
   and time (`W20261020-131421` = Oct 20, 2026, 1:14:21 PM) and is printed at the bottom of each
   PDF page. If `backup_folder` is set, the PDF and JSON are copied there in the same layout.
5. **Registering interest forms only:** it also makes a large-print follow-up list,
   `data\Follow Up Guests\<year>\<month>\<First> <Last> Follow Up.pdf` (see "Follow Up Guests" below).
6. It queues the form in `data\club_automation_queue\` for Club Automation (next section).
7. The iPad shows "You're all set" and clears itself after 8 seconds. An unfinished form clears
   after `idle_reset_seconds` without a touch (with a 15-second warning).

**Status page:** on this PC, open `http://localhost:8090/status` for today's count, the 25 most
recent forms and any warnings. It can't be opened from the iPads.

## Google Drive copy

Set `google_drive_folder` in `settings.ini` to a folder in Google Drive as it appears in File
Explorer (e.g. `G:\My Drive\Liability Forms`). Every signed PDF is copied there as soon as it's
saved, in the same `<year>\<month>` folders, and the Google Drive app uploads it. Only the PDFs
go to Drive; the JSON records stay on this PC.

- Create the folder in Drive first. The kiosk never creates it, so it can tell when Drive isn't
  running (otherwise PDFs could land in a local folder that never uploads).
- If Drive is closed, signed out or offline, forms are still saved on this PC, the status page
  shows a warning, and the PDF goes on a waiting list (`data\drive_pending.txt`). Every 10 minutes
  the kiosk copies what's on that list.
- Only PDFs on the waiting list are ever copied again. **A PDF you delete from Drive stays
  deleted.** To remove a form completely, delete it from Drive and from `data\Liability Forms`
  (and `data\Follow Up Guests`) on this PC.
- Google Drive for desktop must be running and signed in to the **club** account on this PC.

## Follow Up Guests

Every **Registering interest** form (iPad or website) also makes a one-page, large-print list for
the staff who call people back, named `<First> <Last> Follow Up.pdf`. It has one row per
participant, the signer first: **First, Last, Phone, Birthday, Gender, Email, Program interest**.
The print gets a little smaller when the columns can't fit across the page. Children
are listed with the parent's cell phone and email. A child entered with only a first name gets the
parent's last name.

It's saved in `data\Follow Up Guests\<year>\<month>\` and copied to the Google Drive folder
**Follow Up Guests**, next to Liability Forms (`G:\My Drive\Follow Up Guests`). The kiosk creates
that Drive folder itself the first time it's needed (only while Drive is running, so nothing is
created on this PC by mistake). To use a different folder, add `follow_up_drive_folder = <path>`
under `[kiosk]` in `settings.ini`. Guest forms don't make a follow-up list.

## Website forms

Guests can also fill out the form on the club website. It's the same form, with the same waiver
and signature box. The kiosk collects website forms every minute and saves each one exactly like an
iPad form: a PDF in `Liability Forms` (marked **Signed on: Website form** and dated when the guest
submitted it), then Club Automation. The status page shows when it last checked.

**How the Webflow page is built.** The page has two parts:

- A Code Embed that holds `Website/webflow_form.html`. This is the form guests see.
- A hidden Webflow form block. It receives each form, so Webflow stores it as a form submission.
  Its names must be exact:

| Part | Setting |
|---|---|
| Div around the form block | ID `tfc-wf`, class `tfc-wf-hidden` (display: none) |
| Form | Name `TFC Guest Form`, ID `tfc-wf-form`, method POST |
| Text area | Name `payload`, ID `tfc-wf-payload`, not required |
| Page footer code | Paste `Website/webflow_page_footer.html` (Page settings > Custom code > before the end of body) |

The website has Webflow's bot protection turned on. The bot check must be able to load on the page,
or Webflow refuses every form with error 422. The footer code shows the bot check, keeps the other
parts hidden, and waits for the check before the form is sent. Do not leave it out.

Forms wait in Webflow under **Forms > TFC Guest Form**. Turn it on in `settings.ini`:

```
[webflow]
enabled = yes
api_token = (Webflow site API token with Forms: Read and write. Secret.)
site_id = 6af36cd1dad518c40b9d6b07
form_name = TFC Guest Form
keep_days = 30
```

The kiosk deletes each form from Webflow `keep_days` days after it was submitted. The PDF and
record stay on this PC and in Google Drive. The form sends only a fingerprint of the waiver
wording. If it doesn't match `kiosk_form.html`, the status page shows a warning. Build the file
again and paste it into the Code Embed:

```
cd Website
python build_site_form.py --webflow ../Programs/kiosk_form.html webflow_form.html
```

**Going back to v1.** Forms can still wait in the Google Sheet, under `[website]` in
`settings.ini`. `python build_site_form.py ../Programs/kiosk_form.html site_form.html` makes the
matching website form.

## Club Automation

When `send_to_club_automation = yes`, the kiosk sends each queued form within about a minute:

Everyone is matched by **first name, last name and birthday** (capitals and extra spaces don't
matter). Email isn't used for matching. A profile with no birthday in Club Automation never
matches. If several profiles match, the oldest is used, and the form gets a note under **Needs
attention** listing the others as possible duplicates to merge.

1. **Responsible party:** new → a guest profile is created with their details. Already there →
   their email, phones, address, emergency contact and gender are updated from the form (blank
   fields are left alone). Either way, their **Liability Waiver** flag is set to **yes**.
2. **Extra participants:** new → a guest profile (using the parent's email, address and emergency
   contact), **linked to the parent as a dependent**. Already there → their address, emergency
   contact and gender are updated, and they aren't re-linked (so a child in another family is
   never moved). Every participant's Liability Waiver flag is set to yes.

Gender: Male and Female are sent. Unspecified is left blank, because Club Automation's only other
choice is "Other". If Club Automation rejects a details update, the waiver is still set and staff
get a note to update the details by hand.
3. The form moves to `data\club_automation_sent\`, with the Club Automation IDs written into it.

The signed PDF stays in `Liability Forms` on this PC; Club Automation doesn't accept the document
through the API. Class interests are on the PDF (and in the record) only; they aren't sent to
Club Automation.

API use: about 3 calls for an adult alone, plus about 4 per extra participant, out of the club's
1,000 a day.

**When something goes wrong**
- *Internet down or Daxko busy:* the form stays queued and is retried (1, 5, 15, 60, then every
  180 minutes). Progress is saved after every step, so nobody is ever created twice.
- *Club Automation rejects the responsible party:* the form moves to
  `data\club_automation_failed\`. Add that person by hand from their PDF.
- *A child's profile is rejected or can't be linked:* the form is still sent, and the status page
  lists it under **Needs attention** with what to do by hand.
- *"HTTP 403, missing permission":* the API account can't search users. Ask Daxko API Support to
  enable **User - Access To List All Users** and **User - fuzzySearch** for it. Forms wait in
  the queue until then.

All of this is on the status page, and every step is logged in `logs\club_automation_<month>.log`.

**First-time test**
1. Fill in `[daxko]` in `settings.ini` (copy client_id and client_secret from the turnstile PC).
2. Submit one form on the iPad with your own details (add a test child to test linking).
3. Double-click `Tools\Club Automation - preview.bat` to see what will be sent.
4. Double-click `Tools\Club Automation - send now.bat`. This creates **real profiles**. Read the output.
5. Check the profiles in Club Automation: Liability Waiver = yes, child linked to the parent.
6. If it's right, set `send_to_club_automation = yes` and restart the kiosk.

## Before going live

- [ ] **Waiver text:** the WAIVER TEXT block in `kiosk_form.html` has the paper form's wording, front (liability release) and back
      (payment, make-up, refund, photography release, severability). Change
      `waiver_version` (e.g. `2026-11-v1`) whenever the wording changes, then restart the kiosk.
- [ ] **Backups:** set `backup_folder` to an external drive or network folder, and also copy the
      data folder off-site regularly. Waivers are legal records.
- [ ] **Encryption:** turn on BitLocker on this PC. The files contain birth dates and contact details.
- [ ] **Club Automation:** run the first-time test above, then turn on `send_to_club_automation`.
- [ ] Test on each iPad: an adult, a minor with a guardian, and Start over.

## Troubleshooting

- **iPad says it can't connect:** is the kiosk window open on this PC? Is the iPad on the staff
  Wi-Fi? Did the PC's address change (check the router reservation)? Is the firewall rule there?
- **"Couldn't start on port 8090":** the kiosk is already running in another window, or another
  program uses that port. (Port 8080 is taken by the turnstile program's status page.) Change `port` in `settings.ini` and in the iPad bookmark.
- **"fpdf2 package is missing":** double-click `Setup\Install requirements.bat`.
- **Guest sees "Something went wrong saving your form":** details are in `logs\`. The usual cause is
  the data folder being unavailable (disk full, drive disconnected).
- **"settings.ini is missing":** `settings.ini` must sit next to `Start guest kiosk.bat`, not inside
  `Programs`.
- **Status page warns the backup failed:** the backup drive or folder isn't reachable. Waivers are
  still saved locally; fix the drive and copy the missing files over.
