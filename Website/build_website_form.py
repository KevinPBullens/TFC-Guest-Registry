"""Build website_form.html (for a Squarespace Code Block) from the kiosk's kiosk_form.html.

The two forms stay identical (fields, waiver wording, checks). The website copy differs only where
it must:
  - It sends forms to the Google Apps Script inbox instead of the kiosk PC.
  - The club details the kiosk PC normally fills in are built in.
  - It sends the exact waiver wording and version, for the PDF.
  - All styles are kept inside the form, so they don't change the rest of the Squarespace page.
  - No iPad-only behavior: no idle timer, no fixed bars or full-screen overlays.

    python build_website_form.py <kiosk_form.html> <website_form.html>
"""
import json
import re
import sys

SUBMIT_URL = ("https://script.google.com/macros/s/AKfycbyAlY3XaWy2JxeklRlkL43cM-crMHuxa63U076kkZduA-"
              "wf_VEDVDFfOeiHknuSGWcr/exec")
ROOT = "#tfcgf"

# Same values the kiosk PC sends (guest_kiosk.py defaults). Change here if settings.ini differs.
CONFIG = {
    "clubName": "The Tennis and Fitness Centre",
    "waiverTitle": "Liability Release and Assumption of Risk",
    "waiverSubtitle": "applicable to this and all future visits",
    "feesNotice": "Fees for each class are to be paid before the class begins.",
    "waiverVersion": "2026-10-21",
    "resetSeconds": 120, "adultAge": 18,
    "grades": ["Pre-K", "K", "1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th", "10th",
               "11th", "12th", "College", "Not in school"],
    "areas": ["Tennis", "Pickleball", "Racquetball/Handball", "Fitness Classes", "Personal Training",
              "Indoor Cycling", "TRX", "Yoga", "Pilates", "Cardio", "Weights"],
    "classes": ["Kids Tennis", "Adult Tennis", "Pickleball", "None"],
    "maxParticipants": 8,
}

EXTRA_CSS = f"""
  /* website: sit inside the Squarespace page */
  {ROOT} {{ border-radius: 16px; overflow: hidden; text-align: left; }}
  {ROOT} header {{ position: static; }}
  {ROOT} main {{ padding-bottom: 8px; }}
  {ROOT} .submit-bar {{ position: static; background: transparent; border-top: 0; padding: 0 20px 28px; }}
  {ROOT} .done {{ position: static; min-height: 460px; }}
  {ROOT}.sent main, {ROOT}.sent .submit-bar, {ROOT}.sent header {{ display: none; }}
  {ROOT} button {{ font-family: inherit; letter-spacing: normal; text-transform: none; line-height: 1.2; cursor: pointer; }}
  {ROOT} h1, {ROOT} h2 {{ font-family: inherit; letter-spacing: normal; text-transform: none; line-height: 1.25; }}
  {ROOT} header h1 {{ color: #fff; }}
  {ROOT} p, {ROOT} label, {ROOT} input, {ROOT} select {{ font-family: inherit; letter-spacing: normal; text-transform: none; }}
  {ROOT} .trap {{ position: absolute; left: -10000px; width: 1px; height: 1px; overflow: hidden; }}
"""


def prefix_css(css):
    """Put ROOT in front of every selector, so the styles only reach the form."""
    out, stack, pos = [], [], 0          # stack: for each open block, is it an @media block?
    for m in re.finditer(r"([^{}]*)([{}])", css):
        head, brace = m.group(1), m.group(2)
        pos = m.end()
        if brace == "}":
            out.append(head + "}")
            stack.pop()
            continue
        sel = head.strip()
        if not sel.startswith("@") and (not stack or stack[-1]):
            parts = [ROOT if x.strip() in (":root", "html", "body") else f"{ROOT} {x.strip()}"
                     for x in sel.split(",")]
            lead = head[:len(head) - len(head.lstrip())]
            head = f"{lead}{', '.join(dict.fromkeys(parts))} "
        out.append(head + "{")
        stack.append(sel.startswith("@media"))
    out.append(css[pos:])
    return "".join(out)


def sub(text, old, new, count=1):
    n = text.count(old)
    if n != count:
        sys.exit(f"Couldn't find this in the kiosk form ({n} times, expected {count}):\n{old}")
    return text.replace(old, new)


def build(src):
    html = open(src, encoding="utf-8").read()
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    body = re.search(r"<body>(.*)</body>", html, re.S).group(1)

    # ---- page text
    body = sub(body, '<p>Thank you! Please let the front desk know you\'ve finished.</p>',
               '<p>Thank you! Your form was sent. Please check in at the front desk when you arrive.</p>\n'
               '  <button type="button" class="restart" id="again" style="margin-top:26px">Fill out another form</button>')
    body = sub(body, "Adult / parent / guardian: sign with your finger.",
               "Adult / parent / guardian: sign with your finger or mouse.")
    body = sub(body, '<span class="hint" style="margin:0">Use your finger or a stylus.</span>',
               '<span class="hint" style="margin:0">Use your finger, a stylus or your mouse.</span>')
    body = sub(body, '<form id="form" autocomplete="off" novalidate>',
               '<form id="form" autocomplete="off" novalidate>\n'
               '  <label class="trap" aria-hidden="true">Leave this empty<input type="text" name="website_url" tabindex="-1" autocomplete="off"></label>')

    # ---- script
    body = sub(body, "const CFG = /*__CONFIG__*/null ||", f"const CFG = {json.dumps(CONFIG)} ||")
    body = sub(body, 'const kiosk = new URLSearchParams(location.search).get("kiosk") || "ipad";',
               f'const kiosk = "website";\n  const SUBMIT_URL = "{SUBMIT_URL}";\n'
               f'  const root = document.getElementById("{ROOT[1:]}");')
    body = sub(body, "const $ = (id) => document.getElementById(id);", "const $ = (id) => root.querySelector(\"#\" + id);")
    body = sub(body, 'document.querySelectorAll("#rows .prow")', 'root.querySelectorAll("#rows .prow")')
    body = sub(body, 'document.querySelectorAll(".invalid")', 'root.querySelectorAll(".invalid")', 2)
    body = sub(body, '''    data.kiosk = kiosk;
    const btn = $("submit"); btn.disabled = true; btn.textContent = "Saving...";
    try {
      const res = await fetch("/submit", {method: "POST", headers: {"Content-Type": "application/json"},
                                          body: JSON.stringify(data)});''', '''    data.kiosk = kiosk;
    data.website_url = val("website_url");
    data.waiver_text = $("waiver-text").textContent.trim();
    data.waiver_version = CFG.waiverVersion;
    data.user_agent = navigator.userAgent;
    const btn = $("submit"); btn.disabled = true; btn.textContent = "Sending...";
    try {
      const res = await fetch(SUBMIT_URL, {method: "POST", headers: {"Content-Type": "text/plain;charset=utf-8"},
                                           body: JSON.stringify(data)});''')
    body = sub(body, '''      else fail(out.error || "Something went wrong. Please let the front desk know.");
    } catch (err) {
      fail("Couldn't reach the front desk computer. Please let the front desk know.");''', '''      else fail(out.error || "Something went wrong. Please try again, or call the front desk.");
    } catch (err) {
      fail("Couldn't send your form. Please check your internet connection and try again.");''')
    # done: stay on the thank-you message; no idle timer on the website
    body = sub(body, '''    $("done").classList.add("hidden");
    window.scrollTo(0, 0);''', '''    $("done").classList.add("hidden"); root.classList.remove("sent");
    root.scrollIntoView({block: "start"});''')
    body = sub(body, '''    $("done").classList.remove("hidden");
    setTimeout(reset, 8000);''', '''    $("done").classList.remove("hidden"); root.classList.add("sent");
    root.scrollIntoView({block: "start"});''')
    body = sub(body, '$("done").addEventListener("click", reset);', '$("again").addEventListener("click", reset);')
    body = sub(body, '''  function touch() {
    clearTimeout(idleTimer);''', '''  function touch() {
    return;                                      // website: no idle timer
    clearTimeout(idleTimer);''')
    body = sub(body, '["pointerdown", "keydown", "input", "scroll"].forEach(ev => document.addEventListener(ev, touch, {passive: true, capture: true}));',
               "")
    body = sub(body, "setDates(); addRow(false); refreshMode(); sizeCanvas(); touch();",
               "setDates(); addRow(false); refreshMode(); sizeCanvas();")

    css = prefix_css(style) + EXTRA_CSS
    notice = ("<!-- TFC guest form for the website. Paste this whole file into a Squarespace Code Block\n"
              "     (Display Source off). Built from the kiosk's kiosk_form.html; to change the form,\n"
              "     change kiosk_form.html and build this file again. Test it on the live page, not in the editor. -->\n")
    return f'{notice}<style>{css}</style>\n<div id="{ROOT[1:]}">{body}</div>\n'


if __name__ == "__main__":
    src, dest = sys.argv[1], sys.argv[2]
    open(dest, "w", encoding="utf-8", newline="\n").write(build(src))
    print(f"Wrote {dest}")
