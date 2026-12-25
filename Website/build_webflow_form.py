"""Build webflow_form.html (for a Webflow Code Embed) from the kiosk's kiosk_form.html.

It starts from the website form (build_website_form.py), so the fields, waiver wording and checks
stay identical. Then it changes how the form is sent:
  - The form goes to Webflow's own form submissions, not the Google Sheet. The page also needs a
    real Webflow form block (built in the Designer, not in this file). This file fills it in and
    sends it. The block is a hidden div with the ID "tfc-wf". It holds a form named
    "TFC Guest Form" with the ID "tfc-wf-form", and one text area named "payload" with the
    ID "tfc-wf-payload".
  - The signature is sent as its pen strokes (a few KB), not as a picture. The kiosk PC draws the
    picture again from the strokes, for the PDF.
  - The waiver wording isn't sent. Only its fingerprint (SHA-256) is sent, and the kiosk PC checks
    that it matches the wording in kiosk_form.html.

    python build_webflow_form.py <kiosk_form.html> <webflow_form.html>
"""
import sys

import build_website_form as web

sub = web.sub

def build(src):
    html = web.build(src)
    html = sub(html, """<!-- TFC guest form for the website. Paste this whole file into a Squarespace Code Block
     (Display Source off). Built from the kiosk's kiosk_form.html; to change the form,
     change kiosk_form.html and build this file again. Test it on the live page, not in the editor. -->""",
               """<!-- TFC guest form for the Webflow site. Paste this whole file into one Webflow Code Embed.
     Built from the kiosk's kiosk_form.html by build_webflow_form.py; to change the form, change
     kiosk_form.html and build this file again. The page must also hold the hidden Webflow form
     block "TFC Guest Form" (div ID tfc-wf). Forms arrive in Webflow under that name.
     Test it on the published site, not in the Designer. -->""")
    html = sub(html, f'  const SUBMIT_URL = "{web.SUBMIT_URL}";\n', "")

    # ---- signature: keep the pen strokes as well as drawing them
    html = sub(html, "let strokes = 0, drawing = false, last = null;",
               "let strokes = 0, drawing = false, last = null, paths = [], path = null;")
    html = sub(html, '    strokes = 0; $("sig-placeholder").classList.remove("hidden");',
               '    strokes = 0; paths = []; path = null; $("sig-placeholder").classList.remove("hidden");')
    html = sub(html, "    drawing = true; last = pos(e);",
               "    drawing = true; last = pos(e);\n"
               "    path = [[Math.round(last.x), Math.round(last.y)]]; paths.push(path);")
    html = sub(html, "    const p = pos(e);",
               "    const p = pos(e);\n"
               "    const q = [Math.round(p.x), Math.round(p.y)], z = path[path.length - 1];\n"
               "    if (q[0] !== z[0] || q[1] !== z[1]) path.push(q);")
    html = sub(html, '''  function signaturePNG() {''', '''  function signatureStrokes() {
    // "x,y x,y;x,y ..." in screen pixels: strokes split by ";", points by " ".
    const r = canvas.getBoundingClientRect();
    return {w: Math.round(r.width), h: Math.round(r.height),
            d: paths.map(s => s.map(pt => pt.join(",")).join(" ")).join(";")};
  }
  async function sha256(text) {
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, "0")).join("");
  }
  function sendThroughWebflow(text) {
    // Webflow's own script sends the hidden form and then shows "done" or "fail".
    return new Promise((resolve, reject) => {
      const box = document.getElementById("tfc-wf"), wf = document.getElementById("tfc-wf-form");
      if (!box || !wf) return reject(new Error("missing form"));
      const done = box.querySelector(".w-form-done"), bad = box.querySelector(".w-form-fail");
      done.style.display = ""; bad.style.display = ""; wf.style.display = "";
      document.getElementById("tfc-wf-payload").value = text;
      const shown = (el) => el.style.display === "block";
      const timer = setInterval(() => {
        if (shown(done)) { clearInterval(timer); clearTimeout(stop); wf.reset(); wf.style.display = ""; done.style.display = ""; resolve(); }
        else if (shown(bad)) { clearInterval(timer); clearTimeout(stop); reject(new Error("Webflow refused")); }
      }, 200);
      const stop = setTimeout(() => { clearInterval(timer); reject(new Error("timed out")); }, 30000);
      if (wf.requestSubmit) wf.requestSubmit(); else wf.querySelector("[type=submit]").click();
    });
  }
  function signaturePNG() {''')

    # ---- submit: one compact payload through the hidden Webflow form
    html = sub(html, '''    data.signature = signaturePNG();''', '''    data.signature_vector = signatureStrokes();''')
    html = sub(html, '''    data.waiver_text = $("waiver-text").textContent.trim();''',
               '''    data.waiver_sha256 = await sha256($("waiver-text").textContent.replace(/\\r\\n/g, "\\n").trim());''')
    html = sub(html, '''      const res = await fetch(SUBMIT_URL, {method: "POST", headers: {"Content-Type": "text/plain;charset=utf-8"},
                                           body: JSON.stringify(data)});
      const out = await res.json().catch(() => ({ok: false}));
      if (out.ok) showDone();
      else fail(out.error || "Something went wrong. Please try again, or call the front desk.");
    } catch (err) {''', '''      await sendThroughWebflow(JSON.stringify(data));
      showDone();
    } catch (err) {''')
    return html


if __name__ == "__main__":
    src, dest = sys.argv[1], sys.argv[2]
    out = build(src)
    open(dest, "w", encoding="utf-8", newline="\n").write(out)
    print(f"Wrote {dest} ({len(out):,} characters; a Webflow Code Embed holds up to 50,000)")
