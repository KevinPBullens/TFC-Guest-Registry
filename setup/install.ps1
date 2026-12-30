# TFC Guest Registry version 2 installer. Run it through "Install Guest Registry.bat" (it asks for admin rights).
#
# What it does:
#   1. Checks that version 1 is closed and that Python 3.10 or newer is installed for all users.
#   2. Installs the PDF software (fpdf2).
#   3. Makes C:\guest registry and locks it to Administrators and SYSTEM. Only its viewer folder is
#      readable by other users.
#   4. Copies the program there.
#   5. On the first install, brings over the settings, the keys and any unsent forms from version 1.
#      It does not change the version 1 folder.
#   6. Creates the "TFC Guest Registry" task. It runs the program as SYSTEM, only when started (not at boot).
#   7. Lets standard users (like Check In) start and stop that task.
#   8. Creates the "TFC Guest Registry Watchdog" task. It checks the program every 5 minutes and sends phone alerts.
#   9. Puts "Start Guest Registry" and "Restart Guest Registry" shortcuts on every user's desktop.
# Running it again updates the program and keeps settings.ini, data and logs.

param([string]$OldFolder = "")

# "Continue", because Windows PowerShell 5 stops on any text a program writes to its error output.
$ErrorActionPreference = "Continue"
$setup = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Split-Path -Parent $setup
$from = "$src\Guest Registry"
$dest = "C:\guest registry"
$viewer = "$dest\viewer"
$taskName = "TFC Guest Registry"
$watchdogTask = "TFC Guest Registry Watchdog"
$admins = "*S-1-5-32-544"; $system = "*S-1-5-18"; $users = "*S-1-5-32-545"

function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "   $text" -ForegroundColor Green }
function Note($text) { Write-Host "   $text" }
function Warn($text) { Write-Host "   $text" -ForegroundColor Yellow }
function Fail($text) { Write-Host ""; Write-Host "STOPPED: $text" -ForegroundColor Red; Write-Host "The installer did not finish. Fix this, then run it again."; exit 1 }

Write-Host "TFC Guest Registry version 2 installer" -ForegroundColor Cyan

# --- 1. Checks -----------------------------------------------------------------
Step "Checking that the guest registry is closed"
if (-not (Test-Path "$from\program\guest_registry.py")) { Fail "Unzip the whole download first, then run the installer from the unzipped folder." }
$old = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%' OR Name LIKE 'py.exe'" |
       Where-Object { $_.CommandLine -match 'guest_kiosk\.py' }
if ($old) { Fail "Version 1 is still running. Close its black window." }
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Note "Stopped the running guest registry so it can be updated."
}
Ok "No guest registry is running."

Step "Finding Python"
function Find-Python($exe, $extra) {
    try {
        $out = & $exe @extra -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return "$out".Trim() }
    } catch { }
    return $null
}
$py = Find-Python "py" @("-3")
if (-not $py) { $py = Find-Python "python" @() }
if (-not $py) { Fail "Python was not found. Install Python 3.10 or newer from python.org with 'Install Python for all users' ticked." }
Note "Found: $py"
$newEnough = & $py -c "import sys; print(sys.version_info >= (3, 10))" 2>$null
if ("$newEnough".Trim() -ne "True") { Fail "$py is older than Python 3.10. Install a newer Python from python.org for all users." }
if ($py -like "C:\Users\*") {
    Fail ("Python is installed for one Windows account only ($py). The guest registry runs as SYSTEM, and " +
          "a copy under C:\Users can be changed by that account. Reinstall Python from python.org, " +
          "choose 'Customize installation' and tick 'Install Python for all users'. Then run this again.")
}
$pyw = Join-Path (Split-Path -Parent $py) "pythonw.exe"
if (-not (Test-Path $pyw)) { Fail "pythonw.exe was not found next to $py." }
Ok "Python is installed for all users."

# --- 2. PDF software ----------------------------------------------------------------
Step "Installing the PDF software (fpdf2)"
# -s ignores packages in one user's own folder, because SYSTEM can't see them.
& $py -s -m pip install --upgrade --quiet --disable-pip-version-check fpdf2 2>&1 | Out-Host
& $py -s -c "import fpdf, PIL; from fpdf import FPDF; FPDF.set_creation_date" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "fpdf2 did not install. Check the internet connection." }
Ok "fpdf2 is installed."

# --- 3. Lock the folder -------------------------------------------------------------
# Locked before the keys are copied in, so no other account can read them at any moment.
Step "Making $dest and locking it to Administrators and SYSTEM"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
icacls $dest /inheritance:r /grant:r "${admins}:(OI)(CI)F" "${system}:(OI)(CI)F" /Q | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "Could not lock $dest." }
icacls $dest /remove:g $users "*S-1-5-11" "*S-1-1-0" /Q | Out-Null
New-Item -ItemType Directory -Force -Path "$dest\data", "$dest\logs", "$dest\watchdog", $viewer | Out-Null
Ok "Only Administrators and SYSTEM can open $dest."

# --- 4. Copy files -----------------------------------------------------------------
Step "Copying the program to $dest"
robocopy "$from\program" "$dest\program" /MIR /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Fail "Could not copy the program." }
robocopy "$from\tools" "$dest\tools" /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
robocopy "$from\viewer" $viewer viewer.py "Start Guest Registry.bat" "Restart Guest Registry.bat" /NFL /NDL /NJH /NJS /NP | Out-Null
Copy-Item "$from\watchdog\watchdog.py" "$dest\watchdog\watchdog.py" -Force
if (-not (Test-Path "$dest\watchdog\watchdog_settings.ini")) {
    Copy-Item "$from\watchdog\watchdog_settings.example.ini" "$dest\watchdog\watchdog_settings.ini"
}
Copy-Item "$src\README.md" "$dest\README.md" -Force
Ok "Program, viewer, tools and watchdog copied."

# --- 5. Settings, and unsent forms from version 1 (first install only) --------------------
if (Test-Path "$dest\settings.ini") {
    Note "settings.ini is already there. Kept as it is."
} else {
    Step "Bringing the settings from version 1"
    if (-not $OldFolder) {
        $places = @("C:", "D:")
        foreach ($u in Get-ChildItem "C:\Users" -Directory -ErrorAction SilentlyContinue) {
            foreach ($sub in "Desktop", "Documents", "Downloads", "OneDrive\Desktop", "Desktop\API") { $places += "$($u.FullName)\$sub" }
        }
        $found = @($places | ForEach-Object { "$_\digital guest registry" } |
                   Where-Object { (Test-Path "$_\settings.ini") -and (Test-Path "$_\Programs\guest_kiosk.py") })
        if ($found.Count -eq 1) {
            $OldFolder = $found[0]
        } else {
            if ($found.Count -gt 1) {
                Warn "Found more than one version 1 folder:"
                $found | ForEach-Object { Note $_ }
            } else { Note "The version 1 folder was not found in the usual places." }
            Write-Host "   Type the full path of the version 1 folder that this PC uses, then press Enter."
            $OldFolder = "$(Read-Host '   To start with blank settings, press Enter')".Trim().Trim('"')
        }
    }
    $arguments = @("-s", "$setup\from_version1.py", "$from\settings.example.ini", $dest)
    if ($OldFolder) {
        $OldFolder = $OldFolder.TrimEnd("\")
        if (-not (Test-Path "$OldFolder\settings.ini")) { Fail "There is no settings.ini in $OldFolder." }
        $arguments += $OldFolder
    }
    & $py @arguments 2>&1 | Out-Host
    if (-not (Test-Path "$dest\settings.ini")) { Fail "Could not make settings.ini." }
    Ok "settings.ini is ready to fill in."
}

# Give every file the folder's own rules, then open only the viewer folder for reading.
icacls "$dest\*" /reset /T /C /Q | Out-Null
icacls $viewer /grant "${users}:(OI)(CI)RX" /Q | Out-Null
# Users still can't open or list C:\guest registry itself. Windows lets them reach the viewer
# folder by its full path ("bypass traverse checking", on by default), which the shortcuts use.
Ok "Other users can read $viewer only, and cannot change it."

# --- 6. The scheduled task -------------------------------------------------------------
Step "Creating the '$taskName' task"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "-s `"$dest\program\guest_registry.py`"" -WorkingDirectory $dest
$principal = New-ScheduledTaskPrincipal -UserId "NT AUTHORITY\SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
try {
    Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Settings $settings -Force `
        -Description "TFC guest registry, version 2. Runs as SYSTEM. Started by the Start Guest Registry shortcut, not at boot." `
        -ErrorAction Stop | Out-Null
} catch { Fail "Could not create the task: $($_.Exception.Message)" }
Ok "Task created. It has no start-up trigger: it only runs when started."

# --- 7. Let standard users start and stop it ----------------------------------------------
Step "Letting standard users start and stop the guest registry"
try {
    $service = New-Object -ComObject Schedule.Service
    $service.Connect()
    $task = $service.GetFolder("\").GetTask($taskName)
    $sd = $task.GetSecurityDescriptor(4)
    if ($sd -notmatch "\(A;;GRGX;;;BU\)") { $task.SetSecurityDescriptor($sd + "(A;;GRGX;;;BU)", 0) }
    Ok "Users can start and stop the task. They still can't open $dest."
} catch {
    Warn "WARNING: could not let standard users start the task ($($_.Exception.Message))."
    Warn "Check In may get 'Access is denied' from Start Guest Registry. Tell Claude."
}

# --- 8. The watchdog ----------------------------------------------------------------------
Step "Creating the '$watchdogTask' task"
$wdAction = New-ScheduledTaskAction -Execute $pyw -Argument "`"$dest\watchdog\watchdog.py`"" -WorkingDirectory "$dest\watchdog"
$wdTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)
$wdSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 4) `
              -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
try {
    Register-ScheduledTask -TaskName $watchdogTask -Action $wdAction -Trigger $wdTrigger -Principal $principal `
        -Settings $wdSettings -Force -Description "Checks every 5 minutes that the guest registry is running, and sends a phone alert if it is not." `
        -ErrorAction Stop | Out-Null
    Ok "The watchdog checks the guest registry every 5 minutes."
} catch {
    Warn "WARNING: could not create the watchdog task ($($_.Exception.Message)). The guest registry still works."
}
if (-not (Select-String -Path "$dest\watchdog\watchdog_settings.ini" -Pattern '^\s*topic\s*=\s*\S' -Quiet)) {
    Warn "No phone alerts yet: fill in topic in $dest\watchdog\watchdog_settings.ini."
}

# --- 9. Shortcuts ------------------------------------------------------------------------
Step "Adding desktop shortcuts for every user"
$desktop = [Environment]::GetFolderPath("CommonDesktopDirectory")
$shell = New-Object -ComObject WScript.Shell
foreach ($name in "Start Guest Registry", "Restart Guest Registry") {
    $lnk = $shell.CreateShortcut("$desktop\$name.lnk")
    $lnk.TargetPath = "$viewer\$name.bat"
    $lnk.WorkingDirectory = $viewer
    $lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll," + $(if ($name -like "Start*") { 137 } else { 238 })
    $lnk.Save()
}
Ok "Shortcuts added to the shared desktop."

# A version 1 shortcut would start version 1 again, and both would collect the same forms.
$oldLinks = @()
foreach ($u in Get-ChildItem "C:\Users" -Directory -ErrorAction SilentlyContinue) {
    foreach ($sub in "Desktop", "OneDrive\Desktop", "AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup") {
        foreach ($f in Get-ChildItem "$($u.FullName)\$sub" -Filter "*.lnk" -ErrorAction SilentlyContinue) {
            if ($shell.CreateShortcut($f.FullName).TargetPath -like "*Start guest kiosk.bat") { $oldLinks += $f.FullName }
        }
    }
}
if ($oldLinks) {
    Warn "Delete these version 1 shortcuts. Version 1 and version 2 must never run at the same time:"
    $oldLinks | ForEach-Object { Warn "  $_" }
}

Write-Host ""
Write-Host "Done. Version 2 is installed." -ForegroundColor Green
Write-Host "Next (the README has every step):"
Write-Host "  1. Open Command Prompt as an administrator and run:  notepad `"$dest\settings.ini`""
Write-Host "     Fill in api_token, upload_url and upload_key, then save."
Write-Host "  2. Run $dest\tools\Check connections.bat. Every line should say OK."
Write-Host "  3. Sign in as Check In and double-click Start Guest Registry."
