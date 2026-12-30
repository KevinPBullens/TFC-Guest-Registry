/**
 * Guest registry: saves PDFs from the Check In PC in Google Drive.
 *
 * Runs in the club's Google account. It can only add PDFs to "Liability Forms" and "Follow Up Guests",
 * in year and month folders. It never sends a file, a file name list or a link back, and it never
 * changes or deletes a file.
 *
 * Setup (the README has the full steps):
 *   1. Choose "setup" in the menu at the top and click Run. Allow access.
 *   2. Copy the upload key from the log into settings.ini on the PC.
 *   3. Deploy > New deployment > Web app. Execute as: Me. Who has access: Anyone.
 *   4. Copy the web app link into settings.ini on the PC.
 *
 * To make a new key, run "newKey". The old key stops working right away.
 */
const FOLDERS = ["Liability Forms", "Follow Up Guests"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MAX_BYTES = 20 * 1024 * 1024;

function setup() {
  const props = PropertiesService.getScriptProperties();
  for (const name of FOLDERS) {
    const known = props.getProperty("folder " + name);
    if (known) {
      console.log(name + ": already set. " + DriveApp.getFolderById(known).getUrl());
      continue;
    }
    const found = [];
    const it = DriveApp.getFoldersByName(name);
    while (it.hasNext()) {
      const f = it.next();
      if (!f.isTrashed()) found.push(f);
    }
    if (found.length > 1) {
      throw new Error("There are " + found.length + " folders named \"" + name + "\". Rename the ones the guest "
                      + "registry should not use, then run setup again:\n" + found.map((f) => f.getUrl()).join("\n"));
    }
    const folder = found.length ? found[0] : DriveApp.createFolder(name);
    props.setProperty("folder " + name, folder.getId());
    console.log(name + ": " + (found.length ? "using your folder " : "made a new folder ") + folder.getUrl());
  }
  if (!props.getProperty("key")) newKey();
  else console.log("Upload key: " + props.getProperty("key"));
}

function newKey() {
  const key = (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, "");
  PropertiesService.getScriptProperties().setProperty("key", key);
  console.log("Upload key: " + key);
}

function doGet() {
  return reply({ok: true, message: "The guest registry upload script is on."});
}

function doPost(e) {
  try {
    return reply(handle(JSON.parse(e.postData.contents)));
  } catch (err) {
    return reply({ok: false, error: "the script had an error: " + err.message});
  }
}

function reply(answer) {
  return ContentService.createTextOutput(JSON.stringify(answer)).setMimeType(ContentService.MimeType.JSON);
}

function handle(r) {
  const props = PropertiesService.getScriptProperties();
  const key = props.getProperty("key");
  if (!key) return {ok: false, stop: true, error: "the Google script is not set up yet. Run setup in the script"};
  if (r.key !== key) return {ok: false, stop: true, error: "wrong upload_key in settings.ini"};
  if (r.action === "check") {
    for (const name of FOLDERS) {
      if (rootFolder(name).isTrashed()) return {ok: false, stop: true, error: "the folder " + name + " is in the trash"};
    }
    return {ok: true};
  }
  if (r.action !== "save") return {ok: false, error: "unknown action"};

  if (FOLDERS.indexOf(r.folder) < 0 || !/^20\d\d$/.test(r.year) || MONTHS.indexOf(r.month) < 0
      || typeof r.name !== "string" || r.name.length > 150 || !/^[^\/\\]+\.pdf$/.test(r.name)) {
    return {ok: false, error: "the folder or file name is not allowed"};
  }
  const bytes = Utilities.base64Decode(r.pdf);
  if (bytes.length > MAX_BYTES) return {ok: false, error: "the PDF is too large"};
  if (Utilities.newBlob(bytes.slice(0, 5)).getDataAsString() !== "%PDF-") return {ok: false, error: "this is not a PDF"};
  if (sha256(bytes) !== r.sha256) return {ok: false, error: "the PDF was damaged on the way"};

  const lock = LockService.getScriptLock();        // one PDF at a time, so no folder or name is made twice
  if (!lock.tryLock(30000)) return {ok: false, error: "busy, try again"};
  try {
    const root = rootFolder(r.folder);
    if (root.isTrashed()) return {ok: false, stop: true, error: "the folder " + r.folder + " is in the trash"};
    const folder = subfolder(subfolder(root, r.year), r.month);
    const stem = r.name.slice(0, -4);
    for (let n = 1; n < 100; n++) {
      const name = n === 1 ? r.name : stem + " (" + n + ").pdf";
      const same = folder.getFilesByName(name);
      if (!same.hasNext()) {
        const file = folder.createFile(Utilities.newBlob(bytes, "application/pdf", name));
        if (file.getSize() !== bytes.length) return {ok: false, error: "Google saved an incomplete file"};
        return {ok: true, saved_as: name, sha256: r.sha256};
      }
      while (same.hasNext()) {                     // sent before, but the PC never got the answer
        const file = same.next();
        if (file.getSize() === bytes.length && sha256(file.getBlob().getBytes()) === r.sha256) {
          return {ok: true, saved_as: name, sha256: r.sha256};
        }
      }
    }
    return {ok: false, error: "too many files with this name"};
  } finally {
    lock.releaseLock();
  }
}

function rootFolder(name) {
  const id = PropertiesService.getScriptProperties().getProperty("folder " + name);
  if (!id) throw new Error("run setup in the script first");
  return DriveApp.getFolderById(id);
}

function subfolder(parent, name) {
  const it = parent.getFoldersByName(name);
  return it.hasNext() ? it.next() : parent.createFolder(name);
}

function sha256(bytes) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes)
    .map((b) => ("0" + (b & 0xff).toString(16)).slice(-2)).join("");
}
