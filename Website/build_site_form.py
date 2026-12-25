"""Build the guest form for the Webflow site (tenandfit.com/guest-form), styled like the site.

It takes the website form (same fields, waiver and checks as the iPad) and gives it the look of
the site's Schedule Your Visit form: beige page, navy text, Montserrat headings, Figtree text,
2px navy field borders, and a wide layout (up to 1180px).

    python build_site_form.py <kiosk_form.html> <out.html>            sends to the Google Sheet
    python build_site_form.py --webflow <kiosk_form.html> <out.html>  sends to Webflow form submissions
"""
import re
import sys

import build_website_form as web
import build_webflow_form as wf

sub = web.sub

THEME_CSS = """
  /* ---- site look (matches the Schedule Your Visit form) ---- */
  #tfcgf { --navy: #002B58; --navy-2: #002B58; --ink: #1a1a1a; --muted: #4a5563; --line: #002B58;
    --bg: #EFEEE5; --pick: #002B58; --accent: #002B58;
    width: 100%; max-width: none; margin: 0; border-radius: 0; overflow: visible;
    padding: 64px 24px 80px; font-family: Figtree, Arial, sans-serif; font-size: 17px; }
  #tfcgf .tfcgf-main { max-width: 1180px; margin: 0 auto; padding: 0; }
  #tfcgf header { display: block; position: static; background: transparent; color: var(--navy);
    text-align: center; padding: 0; max-width: 1180px; margin: 0 auto 40px; }
  #tfcgf header h1 { font-family: Montserrat, Arial, sans-serif; color: var(--navy); font-size: 36px;
    font-weight: 700; line-height: 1.2; margin: 0 0 12px; }
  #tfcgf header p { font-family: Montserrat, Arial, sans-serif; color: var(--navy); font-size: 20px;
    font-weight: 700; opacity: 1; margin: 0; }
  #tfcgf header .restart { margin-top: 18px; border: 2px solid var(--navy); color: var(--navy);
    border-radius: 4px; padding: 8px 18px; font-size: 15px; font-weight: 600; background: transparent; }
  #tfcgf section.card { background: transparent; box-shadow: none; border-radius: 0; padding: 0;
    margin: 0 0 40px; }
  #tfcgf h2 { font-family: Montserrat, Arial, sans-serif; color: var(--navy); font-size: 24px;
    font-weight: 700; line-height: 1.3; margin: 0 0 6px; }
  #tfcgf h2 small { color: var(--navy); font-weight: 400; font-size: 17px; font-family: Figtree, Arial, sans-serif; }
  #tfcgf .hint { color: var(--muted); font-size: 16px; margin: 0 0 16px; }
  #tfcgf label, #tfcgf .gender-label, #tfcgf .question { font-family: Figtree, Arial, sans-serif;
    color: var(--navy); font-size: 17px; font-weight: 600; margin-bottom: 14px; }
  #tfcgf .opt { color: var(--navy); font-weight: 400; }
  #tfcgf input[type=text], #tfcgf input[type=email], #tfcgf input[type=tel], #tfcgf input[type=date],
  #tfcgf select { margin-top: 6px; min-height: 48px; height: 48px; padding: 10px 14px; font-size: 17px;
    font-family: Figtree, Arial, sans-serif; color: var(--ink); border: 2px solid var(--navy);
    border-radius: 6px; background-color: #fff; }
  #tfcgf input:focus, #tfcgf select:focus { border-color: var(--navy); box-shadow: none;
    outline: 3px solid var(--navy); outline-offset: 2px; }
  #tfcgf .grid { grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0 16px; }
  #tfcgf .grid .full { grid-column: span 2; }
  #tfcgf .grid .wide { grid-column: 1 / -1; }
  #tfcgf .grid-3, #tfcgf .grid-phones { gap: 0 16px; }
  #tfcgf .grid-3 { grid-template-columns: 2fr 1fr 1fr; }
  #tfcgf .seg span { border: 2px solid var(--navy); border-radius: 6px; background: #fff; color: var(--navy);
    font-size: 17px; min-height: 48px; }
  #tfcgf .seg span small { color: inherit; opacity: .8; }
  #tfcgf .seg input:checked + span { background: var(--navy); color: #fff; box-shadow: none; border-color: var(--navy); }
  #tfcgf .seg.cols-2 { max-width: 760px; }
  #tfcgf .areas { grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4px 16px; }
  #tfcgf .areas span { border: 0; background: transparent; padding: 6px 0; min-height: 0; font-weight: 400;
    color: var(--navy); }
  #tfcgf .areas span::before { border: 2px solid var(--navy); border-radius: 3px; width: 20px; height: 20px; }
  #tfcgf .areas input:checked + span { background: transparent; color: var(--navy); }
  #tfcgf .areas input:checked + span::before { background: var(--navy); box-shadow: inset 0 0 0 3px #fff; }
  #tfcgf .prow.head { color: var(--navy); font-size: 16px; }
  #tfcgf .prow.signer { background: rgba(0,43,88,.06); }
  #tfcgf .prow input[readonly] { background: #f6f5ef; }
  #tfcgf .btn-add { border: 2px dashed var(--navy); color: var(--navy); background: transparent; border-radius: 6px;
    font-size: 17px; padding: 14px; }
  #tfcgf .btn-remove { color: var(--navy); }
  #tfcgf .notice { background: #fff; border-left: 4px solid var(--navy); color: var(--navy); }
  #tfcgf .waiver { border: 2px solid var(--navy); border-radius: 6px; background: #fff; height: 380px; font-size: 16px; }
  #tfcgf .agree-box { border-top: 2px solid #d9d6c8; }
  #tfcgf .check { color: var(--ink); }
  #tfcgf .check input { width: 26px; height: 26px; accent-color: var(--navy); }
  #tfcgf .sig-wrap { border: 2px dashed var(--navy); border-radius: 6px; height: 200px; }
  #tfcgf .sig-date { color: var(--navy); }
  #tfcgf .btn-link { color: var(--navy); text-decoration: underline; }
  #tfcgf .submit-bar { max-width: 1180px; margin: 0 auto; padding: 8px 0 0; }
  #tfcgf .submit-bar .inner { max-width: none; }
  #tfcgf .submit { background: var(--navy); border-radius: 4px; font-family: Montserrat, Arial, sans-serif;
    font-size: 20px; font-weight: 700; padding: 16px 40px; min-width: 0; }
  #tfcgf .submit:hover { background: #00427F; }
  #tfcgf .done { background: var(--navy); border-radius: 8px; max-width: 1180px; margin: 0 auto; }
  #tfcgf .done .tick { background: #fff; color: var(--navy); }
  #tfcgf .done .restart { border: 2px solid #fff; color: #fff; border-radius: 4px; }
  #tfcgf.sent header { display: none; }
  #tfcgf header p{display:none;}
  #tfcgf section.card:first-of-type{text-align:center;}
  #tfcgf section.card:first-of-type .hint,#tfcgf section.card:nth-of-type(3) .hint{display:none;}
  #tfcgf section.card:first-of-type h2,#tfcgf section.card:nth-of-type(3) h2{margin-bottom:16px;}
  #tfcgf #seg-visit{margin:0 auto;}
  @media (max-width: 991px) {
    #tfcgf .grid { grid-template-columns: 1fr 1fr; }
    #tfcgf .grid .full { grid-column: 1 / -1; }
    #tfcgf .areas { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  }
  @media (max-width: 700px) {
    #tfcgf { padding: 40px 16px 56px; }
    #tfcgf header h1 { font-size: 28px; color: var(--navy); }
    #tfcgf header p { font-size: 17px; }
    #tfcgf .grid, #tfcgf .grid-3, #tfcgf .grid-phones { grid-template-columns: 1fr; }
    #tfcgf .areas { grid-template-columns: 1fr 1fr; }
    #tfcgf .submit { width: 100%; }
  }
"""


def theme(html):
    # The Webflow page already has a <main>, so the form uses a plain div instead.
    html = sub(html, "<main>", '<div class="tfcgf-main">')
    html = sub(html, "</main>", "</div>")
    html = html.replace("#tfcgf main ", "#tfcgf .tfcgf-main ").replace("#tfcgf.sent main,", "#tfcgf.sent .tfcgf-main,")
    # Page title like the other pages: what the form is, then the club name.
    html = sub(html, '<div><h1 id="club"></h1><p>Guest agreement, registration and waiver</p></div>',
               '<div><h1>Guest Agreement and Waiver</h1><p id="club"></p></div>')
    # Wide layout: the emergency contact fits on one row; Other interest spans the row.
    html = sub(html, '''    <div class="grid">
      <label class="full">Name<input type="text" name="emergency_name"''', '''    <div class="grid-phones">
      <label>Name<input type="text" name="emergency_name"''')
    html = sub(html, '<label class="full">Other interest<input', '<label class="wide">Other interest<input')
    html = sub(html, "</style>", THEME_CSS + "</style>")
    return html


def compact(html):
    """Shrink the file so it fits in one Webflow Code Embed (50,000 characters).
    Only spaces and CSS comments go; the waiver wording is left exactly as it is."""
    def css(m):
        body = re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)
        body = re.sub(r"\s+", " ", body)
        body = re.sub(r"\s*([{};,>])\s*", r"\1", body)
        return "<style>" + body.strip() + "</style>"
    html = re.sub(r"<style>(.*?)</style>", css, html, count=1, flags=re.S)
    waiver = re.search(r'<script type="text/plain" id="waiver-text">.*?</script>', html, re.S).group(0)
    html = html.replace(waiver, "\0WAIVER\0")
    html = re.sub(r"(?m)^[ \t]+", "", html)
    return html.replace("\0WAIVER\0", waiver)


def build(src, webflow=False):
    html = wf.build(src) if webflow else web.build(src)
    html = theme(html)
    if not webflow:
        html = sub(html, """<!-- TFC guest form for the website. Paste this whole file into a Squarespace Code Block
     (Display Source off).""", """<!-- TFC guest form for the Webflow site (Guest Form page). Paste this whole file into the
     page's Code Embed. Sends to the Google Sheet.""")
    return compact(html)


if __name__ == "__main__":
    args = sys.argv[1:]
    webflow = "--webflow" in args
    args = [a for a in args if a != "--webflow"]
    out = build(args[0], webflow)
    open(args[1], "w", encoding="utf-8", newline="\n").write(out)
    print(f"Wrote {args[1]} ({len(out):,} characters; a Webflow Code Embed holds up to 50,000)")
