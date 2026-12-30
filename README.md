# TFC Digital Guest Registry

This program replaces the paper guest form at The Tennis and Fitness Centre.
Guests fill in and sign the form on the club website, on an iPad at the front desk or at home.
The program collects each form, saves a signed PDF in Google Drive, and updates the guest in Club Automation.

The code was written with Claude, an AI model from Anthropic.

## Versions

| Version | How it works | Status |
|---|---|---|
| [v1](https://github.com/KevinPBullens/TFC-Guest-Registry/tree/b03c294) | iPads use a form on the Check In PC. Website forms wait in a Google Sheet. A window must stay open. | Live |
| [v2](https://github.com/KevinPBullens/TFC-Guest-Registry/tree/main) (this one) | Everyone uses the website form. Forms wait in Webflow. The program runs in the background. | Built, not installed yet |

Click a version to see its code.

## How it works

1. A guest fills in the form at `tenandfit.com/guest-form`.
2. Webflow holds the form. The program collects new forms every minute.
3. The program checks the form and makes a signed PDF. A Registering interest form also gets a Follow Up list.
4. The program sends each PDF to a Google Apps Script. The script saves it in Google Drive.
5. Google confirms that it saved the same file. Then the program deletes the PDF from the PC.
6. The program creates or updates the guest in Club Automation. Then it deletes the guest's details from the PC.
7. Webflow keeps each form for 30 days. Then the program deletes it there.

If the internet, Google or Club Automation is down, the form waits on the PC and the program tries again.
If the program is stopped, new forms wait in Webflow.

## Every day

| Shortcut | What it does |
|---|---|
| **Start Guest Registry** | Starts the program if it isn't running, then opens the live log. |
| **Restart Guest Registry** | Stops the program, starts it again, then opens the live log. Use it after changing `settings.ini`. |

The window title says **RUNNING** or **STOPPED**. Closing the window does not stop the program.

After a PC restart, sign in as Check In and double-click **Start Guest Registry**.

In the live log:

- **Yellow, NEEDS ATTENTION:** a person must do something, such as merge two profiles in Club Automation.
- **Red, PROBLEM:** something is not working, such as the internet. The program keeps trying.

## Install

You need about 45 minutes, an administrator account on the Check In PC, and the club's Google account.
Version 1 keeps working until step C1.

### A. Google Drive script

1. Sign in to the Google account that owns the **Liability Forms** folder. Open [script.google.com](https://script.google.com) and click **New project**.
2. Name it `Guest registry upload`. This is a new script. Do not change the version 1 script.
3. Delete the text in the editor. Paste everything from [`google/drive_upload.gs`](google/drive_upload.gs). Save.
4. Choose **setup** in the menu at the top and click **Run**. Allow access when Google asks.
5. Read the log at the bottom. It must say that it is **using your folder** for Liability Forms. If it made a new folder, you are in the wrong Google account.
6. Copy the **upload key** from the log. Keep it private.
7. Click **Deploy > New deployment**. Choose **Web app**. Set **Execute as** to **Me** and **Who has access** to **Anyone**. Click **Deploy**.
8. Copy the web app link. It ends in `/exec`.

"Anyone" is needed because the PC does not sign in to Google. The key protects the script. With the key, a person can add PDFs. They cannot see, change or delete files.

### B. Webflow token

In Webflow, open **Site settings > Apps & integrations > API access**. Make a site token with **Forms: read and write**. Copy it. Webflow shows it only once.

### C. The Check In PC

1. Set the iPads to open `https://www.tenandfit.com/guest-form`. The old iPad address stops working in version 2.
2. Close the version 1 black window.
3. On this GitHub page, click **Code**, then **Download ZIP**. Unzip it.
4. Double-click **Install Guest Registry.bat**. Click **Yes** when Windows asks for permission.
   The installer brings over the settings, the keys and any unsent forms from version 1. It does not change the version 1 folder.
5. Open Command Prompt as an administrator and run:
   ```
   notepad "C:\guest registry\settings.ini"
   ```
   Paste the Webflow token after `api_token =`. Paste the web app link after `upload_url =`. Paste the upload key after `upload_key =`. Save.
6. As an administrator, run `C:\guest registry\tools\Check connections.bat`. Every line must say **OK**.
7. Run `notepad "C:\guest registry\watchdog\watchdog_settings.ini"` in the same Command Prompt. Type the ntfy topic after `topic =`. Use the same topic as the turnstile. Save.
8. Sign in as Check In. Delete the version 1 shortcuts that the installer listed. Double-click **Start Guest Registry**.
9. As an administrator, run `C:\guest registry\tools\Test watchdog now.bat`. Your phone gets a test alert.

At this point the program still collects the version 1 website form from the Google Sheet. Nothing on the website has changed yet.

### D. The website

1. In Webflow, delete any test forms under **Forms > TFC Guest Form**. The program would save them as real guests.
2. Publish the version 2 form page at `/guest-form`.
3. Send one test form from the website. Within 2 minutes, check the live log, the PDF in Google Drive and the guest in Club Automation.
4. After one week, set `enabled = no` under `[website]` in `settings.ini` and click **Restart Guest Registry**. Until then, the program also collects late forms from the Google Sheet.
5. When all is well, decide what to do with the version 1 folder. It still holds the old PDFs, guest details and keys.

## Update

Download the ZIP again and run the installer again. It keeps `settings.ini`, the data and the logs. Then double-click **Start Guest Registry**.

## What is in C:\guest registry

Only Administrators and SYSTEM can open this folder. Other users can read `viewer\` and nothing else.

| Item | What it is |
|---|---|
| `settings.ini` | All settings and keys. Secret. |
| `program\` | The program code. The waiver wording is inside `kiosk_form.html`. |
| `data\google_drive_queue\` | PDFs that are not in Google Drive yet. Usually empty. |
| `data\club_automation_queue\` | Guests that are not in Club Automation yet. Usually empty. |
| `data\club_automation_failed\` | Guests that Club Automation rejected. Add them by hand, then delete the file. |
| `data\website_rejected\` | Forms that could not be saved, with the reason. |
| `data\website_imported_ids.txt` | The IDs of forms already collected. Do not delete it. |
| `logs\` | Daily logs. The program deletes them after 14 days. |
| `watchdog\` | The watchdog and its settings. |
| `tools\` | Tests. Run them as an administrator. |
| `viewer\` | The live log and the Start and Restart files. The live log shows guest names. |

## The form

- **Guest** (first time or touring the club): the adult's details, an emergency contact, up to 8 extra participants, and interests.
- **Registering interest** (booking a court or signing up for a class): the same details, and a class interest for each person.

The adult must be 18 or older. Everyone needs a name, gender and birthday. The guest reads the waiver, ticks two boxes and signs.

The PDF has all the details, the full waiver, the signature, the time, and a fingerprint (SHA-256) of the waiver wording. It is the legal record. Its name is `<First> <Last> Liability.pdf`, in a year and month folder. If the name is taken, it gets `(2)`.

## Google Drive

- PDFs go to **Liability Forms** and **Follow Up Guests**, in year and month folders. You can move or rename these two folders. The script still finds them.
- The Google Drive app and the G: drive are not used.
- A PDF that you delete from Drive stays deleted. Google keeps it in the trash for 30 days.
- **New key:** run **newKey** in the script. Paste the new key in `settings.ini` and click **Restart Guest Registry**.
- **After changing the script:** click **Deploy > Manage deployments**, edit the deployment, and choose **New version**. The link stays the same.

## Club Automation

The program matches people by **first name, last name and birthday**. Capitals and extra spaces don't matter. A profile without a birthday never matches.

- **New person:** it creates a guest profile. Extra participants are linked to the adult.
- **Person already there:** it updates the address, emergency contact and gender. For the adult, it also updates the email and phones. Blank fields change nothing. It does not link an existing child again.
- **Everyone:** it sets Liability Waiver to yes.
- **Two or more matches:** it uses the oldest profile. The live log says NEEDS ATTENTION and lists the profile IDs, so you can merge them by hand.
- **Gender Unspecified** is left blank, because the only other choice in Club Automation is "Other".

If Club Automation is down, the program tries again after 1, 5, 15 and 60 minutes, then every 3 hours.

To test without sending: set `send_to_club_automation = no`, restart, and run `tools\Club Automation - preview.bat`.

## Watchdog

The watchdog sends a phone alert if the program stops. The installer sets it up as the **TFC Guest Registry Watchdog** task. It works like the turnstile watchdog.

- It checks every 5 minutes, even when nobody is signed in.
- It sends one alert when the program stops, and one when it runs again.
- After a PC restart, it sends a down alert until someone double-clicks **Start Guest Registry**.
- It can't alert you if the PC is off or has no internet.
- It checks only that the program is running. Other problems show in the live log.

To pause it, run the first line in Command Prompt as an administrator. The second line turns it back on.

```
schtasks /change /tn "TFC Guest Registry Watchdog" /disable
schtasks /change /tn "TFC Guest Registry Watchdog" /enable
```

## Change the waiver wording

The website and the program must have the same wording. If they differ, the live log says NEEDS ATTENTION and the PDF has a note.

1. Change the WAIVER TEXT block in `Guest Registry/program/kiosk_form.html`.
2. Build the website form again:
   ```
   cd Website
   python build_site_form.py --webflow "../Guest Registry/program/kiosk_form.html" webflow_form.html
   ```
3. Paste `webflow_form.html` into the Code Embed on the Webflow page, and publish.
4. Run the installer again on the PC. Change `waiver_version` in `settings.ini`. Click **Restart Guest Registry**.

## How the Webflow page is built

- A Code Embed holds `Website/webflow_form.html`. This is the form guests see.
- A hidden Webflow form block receives each form. Its names must be exact:

| Part | Setting |
|---|---|
| Div around the form block | ID `tfc-wf`, class `tfc-wf-hidden` (display: none) |
| Form | Name `TFC Guest Form`, ID `tfc-wf-form`, method POST |
| Text area | Name `payload`, ID `tfc-wf-payload`, not required |
| Page footer code | Paste `Website/webflow_page_footer.html` (Page settings > Custom code > before the end of body) |

The website has Webflow's bot protection turned on. The footer code lets the bot check load. Without it, Webflow refuses every form with error 422.

## Troubleshooting

- **The window title says STOPPED:** double-click **Start Guest Registry**. If it stops again, read the last lines of the live log.
- **"The guest registry cannot start":** the live log says what is wrong in `settings.ini`.
- **Start says the task is missing or blocked:** run the installer again.
- **"wrong upload_key":** copy the key from the Google script again. Run **setup** to see it.
- **"Google's answer wasn't readable":** the script must be deployed for **Anyone**, and `upload_url` must end in `/exec`.
- **"Webflow refused the api_token":** make a new token in Webflow.
- **"HTTP 403, missing permission":** ask Daxko API Support to turn on **User - Access To List All Users** and **User - fuzzySearch**.
- **A guest sees "Couldn't send your form":** ask them to refresh the page with Ctrl + Shift + R. On an iPad, close the page and open it again.

## Go back to version 1

1. In Webflow, publish the version 1 form page at `/guest-form`.
2. Wait 5 minutes, so version 2 collects the last forms.
3. In PowerShell as an administrator, run:
   ```
   Stop-ScheduledTask -TaskName "TFC Guest Registry"
   Disable-ScheduledTask -TaskName "TFC Guest Registry"
   Disable-ScheduledTask -TaskName "TFC Guest Registry Watchdog"
   ```
4. Start version 1 from its old folder. Set the iPads to the old address.

Never run both versions at the same time.
