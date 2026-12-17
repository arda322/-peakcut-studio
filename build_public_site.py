"""Build the public Clipify preview from the two existing presentation pages.

Never copy the repository, editor backend, account database, jobs or secrets.
No network or payment service is used at runtime by the generated site.
"""
from pathlib import Path
import re
import shutil
import tempfile

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "public-site"

CSP = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'none'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"

def replace_required(html, old, new):
    if old not in html:
        raise ValueError("Source page changed; review public preview before deploying: " + old)
    return html.replace(old, new)

def pages(output):
    assets = output / "assets"
    assets.mkdir()
    for source, target in (("home.html", "index.html"), ("demo-checkout.html", "demo-checkout.html")):
        html = (ROOT / source).read_text(encoding="utf-8")
        html = replace_required(html, 'href="/editor"', 'href="/editor-preview.html"')
        if source == "home.html":
            html = replace_required(html, 'href="/editor?signin=1"', 'href="/editor-preview.html"')
            html = replace_required(html, 'href="/editor#legal"', 'href="/legal.html"')
            html = replace_required(html, 'href="/demo-checkout?plan=', 'href="/demo-checkout.html?plan=')
            html = replace_required(html, '>Sign in<', '>Editor status<')
            html = replace_required(html, 'Start editing free', 'Preview the editor')
            html = replace_required(html, 'Start editing ', 'Preview editor ')
            html = replace_required(html, 'Start free trial</a>', 'Plan preview</a>')
            html = replace_required(html, '7-day free trial · 2 video edits per day · No automatic charges', 'Public preview · Editing access is not open yet · No payments')
            html = replace_required(html, 'Try Clipify free for 7 days with up to 2 source video edits each day.', 'A seven-day trial with two edits per day is planned for the full editor.')
            html = replace_required(html, 'Upload a video and discover a simpler way to edit.', 'Explore the planned editing workflow while the public editor is being prepared.')
            html = replace_required(html, '<main id="main">', '<main id="main"><div class="public-preview-notice" role="status">Public preview — video uploads, sign-in and real payments are not available here yet.</div>')
            html = replace_required(html, "</style>", "\n.public-preview-notice{padding:12px 16px;text-align:center;font-size:13px;background:var(--panel);border-bottom:1px solid var(--line);color:var(--text)}\n</style>")
        else:
            html = replace_required(html, 'action="/demo-checkout"', 'action="/demo-checkout.html"')
            html = replace_required(html, 'Return to editor', 'View editor status')
        if re.search(r'\b(?:on\w+)\s*=', html, re.I) or re.search(r'<(?:iframe|object|embed)\b', html, re.I):
            raise ValueError("Unexpected active content in " + source)
        scripts = []
        def externalize(match):
            js = match.group(1).strip()
            if re.search(r'\b(?:fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon)\b', js):
                raise ValueError("Unexpected network-capable code in " + source)
            name = f"{source[:-5]}-{len(scripts)}.js"
            scripts.append(name)
            (assets / name).write_text(js + "\n", encoding="utf-8")
            return f'<script src="/assets/{name}"></script>'
        html = re.sub(r'<script>(.*?)</script>', externalize, html, flags=re.S)
        if len(scripts) != 2 or re.search(r'<script\b(?! src="/assets/)', html, re.I):
            raise ValueError("Review script changes before publishing " + source)
        if re.search(r'\b(?:href|src|action)="(?:https?:|//|javascript:|/api/|/editor(?:[?#"]|/))', html, re.I):
            raise ValueError("Unexpected external or backend URL in " + source)
        (output / target).write_text(html, encoding="utf-8")
    def page(title, content):
        return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Clipify — {title}</title><style>body{{margin:0;background:#100d19;color:#f7f5ff;font:16px/1.65 system-ui,sans-serif}}main{{max-width:720px;margin:auto;padding:65px 24px}}a{{color:#bb9bff}}h1{{font-size:clamp(32px,6vw,52px);letter-spacing:-.04em;line-height:1.15}}p,li{{color:#b4aec5}}.brand{{font-size:24px;font-weight:800;color:#f7f5ff;text-decoration:none}}.cta{{display:inline-block;padding:12px 20px;border-radius:10px;background:#f2edff;color:#201138;font-weight:700;text-decoration:none;margin-top:20px}}a:focus-visible{{outline:2px solid #bb9bff;outline-offset:4px}}</style></head><body><main><a class="brand" href="/">Clipify.</a><h1>{title}</h1>{content}<a class="cta" href="/">Back to homepage</a></main></body></html>'''
    (output / "editor-preview.html").write_text(page("The editor is in private testing.", "<p>Clipify's public homepage and checkout demo are available. Video processing, account creation and uploads are not enabled on the public preview yet.</p><p>Explore the <a href=\"/#features\">editing features</a> or <a href=\"/demo-checkout.html\">try the no-payment demo</a>.</p>"), encoding="utf-8")
    (output / "legal.html").write_text(page("Credits &amp; legal", "<p>Clipify Video Editor is an independent video-editing project, not affiliated with YouTube, TikTok or Instagram.</p><h2>Respect content rights</h2><p>Only edit material you own or have permission to use. Confirm permission for footage, music and people appearing in it before publishing.</p><h2>Public preview privacy</h2><p>This version has no account registration, video uploads or live payments. It stores a theme preference locally in your browser. The hosting provider may process standard web requests for operation and security.</p><h2>Memberships</h2><p>Prices and features are proposed. Demo checkout does not charge money or activate a subscription.</p>"), encoding="utf-8")
    (output / ".clipify-generated").write_text("Generated public preview; no account data.\n", encoding="utf-8")
    assert {p.name for p in output.iterdir()} == {"assets", "index.html", "demo-checkout.html", "editor-preview.html", "legal.html", ".clipify-generated"}

def main():
    if OUTPUT.is_symlink() or (OUTPUT.exists() and not (OUTPUT / ".clipify-generated").is_file()):
        raise SystemExit("Refusing to overwrite an unrecognized public-site directory.")
    with tempfile.TemporaryDirectory(prefix=".clipify-public-", dir=ROOT) as temp:
        new = Path(temp) / "build"
        new.mkdir()
        pages(new)
        if OUTPUT.exists():
            shutil.rmtree(OUTPUT)
        new.rename(OUTPUT)
    print("Built Clipify public preview in public-site (no backend, secrets or payments).")

if __name__ == "__main__":
    main()
