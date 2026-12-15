import datetime
import html
import json
import os
import re
import sys
import requests
from PIL import Image, ImageDraw, ImageFont

USASPENDING_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
DOCS_DIR = "docs"
CARDS_DIR = os.path.join(DOCS_DIR, "cards")
SIGNALS_DIR = os.path.join(DOCS_DIR, "signals")
DATA_FILE = os.path.join(DOCS_DIR, "data.json")

GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.5-flash-lite",
]

TECH_KEYWORDS = [
    "artificial intelligence",
    "autonomous",
    "drone",
    "unmanned",
    "cyber",
    "quantum",
    "satellite",
    "hypersonic",
    "robotics",
    "machine learning",
    "spacecraft",
    "directed energy",
    "laser",
    "missile",
    "radar",
    "electronic warfare",
]

TARGET_AGENCIES = [
    {"type": "awarding", "tier": "toptier", "name": "Department of Defense"},
    {"type": "awarding", "tier": "toptier", "name": "National Aeronautics and Space Administration"},
    {"type": "awarding", "tier": "toptier", "name": "Department of Homeland Security"},
    {"type": "awarding", "tier": "toptier", "name": "Department of Energy"},
]


def get_base_url():
    repo_full = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if "/" in repo_full:
        owner, repo = repo_full.split("/", 1)
        return f"https://{owner.lower()}.github.io/{repo}"
    return ""


def ascii_clean(text):
    if not text:
        return ""
    replacements = {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2026": "...",
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    return re.sub(r"[^\x20-\x7E]", "", text).strip()


def slugify(text):
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(text)).strip("-").lower()
    return (slug[:60] or "signal")


def format_usd(amount):
    val = float(amount or 0)
    if val >= 1_000_000_000:
        return f"${val / 1_000_000_000:.2f}B"
    if val >= 1_000_000:
        return f"${val / 1_000_000:.1f}M"
    if val >= 1_000:
        return f"${val / 1_000:.0f}K"
    return f"${val:,.0f}"


def load_archive():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def query_usaspending(start_date, end_date, min_amount=1_000_000, keywords=None, limit=50):
    filters = {
        "time_period": [{"start_date": start_date, "end_date": end_date}],
        "award_type_codes": ["A", "B", "C", "D"],
        "award_amounts": [{"lower_bound": min_amount}],
        "agencies": TARGET_AGENCIES,
    }
    if keywords:
        filters["keywords"] = keywords

    payload = {
        "fields": [
            "Award ID",
            "Recipient Name",
            "Start Date",
            "Award Amount",
            "Awarding Agency",
            "Awarding Sub Agency",
            "Description",
        ],
        "filters": filters,
        "limit": limit,
        "page": 1,
        "sort": "Award Amount",
        "order": "desc",
    }
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "FedSpendSignalEngine/1.0",
    }
    resp = requests.post(USASPENDING_URL, json=payload, headers=headers, timeout=45)
    resp.raise_for_status()
    return resp.json().get("results", [])


def fetch_candidates(seen_ids):
    today = datetime.date.today()
    end_str = today.isoformat()
    start_str = (today - datetime.timedelta(days=30)).isoformat()

    rows = query_usaspending(start_str, end_str, min_amount=1_000_000, keywords=TECH_KEYWORDS, limit=60)

    def clean_rows(raw_rows):
        out = []
        batch_ids = set()
        for r in raw_rows:
            award_id = str(r.get("Award ID") or "").strip()
            desc = str(r.get("Description") or "").strip()
            amount = float(r.get("Award Amount") or 0)
            if not award_id or award_id in seen_ids or award_id in batch_ids:
                continue
            if amount < 1_000_000 or len(desc) < 20:
                continue
            batch_ids.add(award_id)
            out.append({
                "award_id": award_id,
                "recipient": str(r.get("Recipient Name") or "UNDISCLOSED CONTRACTOR").strip(),
                "amount": amount,
                "agency": str(r.get("Awarding Agency") or "U.S. Government").strip(),
                "sub_agency": str(r.get("Awarding Sub Agency") or "").strip(),
                "start_date": str(r.get("Start Date") or end_str).strip(),
                "description": desc,
                "internal_id": str(r.get("generated_internal_id") or "").strip(),
            })
        return out

    candidates = clean_rows(rows)
    if len(candidates) < 5:
        print("Few keyword matches; running broad Defence/Space fallback query...")
        broad_rows = query_usaspending(start_str, end_str, min_amount=5_000_000, keywords=None, limit=60)
        candidates.extend(clean_rows(broad_rows))

    return candidates[:25]


def pick_signal_with_gemini(candidates):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY secret is missing.")

    compact_list = []
    for idx, c in enumerate(candidates):
        compact_list.append({
            "idx": idx,
            "amount_usd": format_usd(c["amount"]),
            "agency": c["sub_agency"] or c["agency"],
            "recipient": c["recipient"],
            "date": c["start_date"],
            "description": c["description"][:350],
        })

    prompt = f"""You are the Lead Investigative Editor for FedSpend Signal, a sharp US Defense, AI, Space & Cyber intelligence tracker.
Analyze these real US federal contracts and pick the SINGLE #1 most unusual, high-tech, strategic, or surprising contract.

STRICT FILTERING RULES:
- REJECT boring routine contracts: building repair, catering, fuel delivery, routine IT helpdesk, health insurance admin, office supplies, generic construction.
- PREFER: AI/ML systems, autonomous drones/robotics, space/satellite tech, cyber warfare,DARPA/R&D, hypersonics, stealth startups, unusual defense tech.
- NEVER invent numbers or facts not supported by the contract data.

CONTRACTS JSON:
{json.dumps(compact_list, indent=2)}

Return ONLY valid JSON with these exact keys:
{{
  "selected_idx": 0,
  "category": "2-3 UPPERCASE WORDS e.g. PENTAGON / AI or SPACE / CYBER",
  "headline": "Sharp, punchy headline under 78 characters. No clickbait emojis.",
  "what_it_buys": "Plain English explanation of what the US government is paying for (max 135 chars).",
  "why_it_matters": "Sharp strategic or market takeaway on why analysts should watch this (max 135 chars).",
  "signal_score": 88,
  "x_post": "Crisp 3-line X/Twitter alert under 230 chars with exact dollar amount and company name."
}}
"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json",
        },
    }

    last_error = None
    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        try:
            resp = requests.post(url, json=payload, timeout=45)
            if resp.status_code != 200:
                last_error = f"{model} HTTP {resp.status_code}: {resp.text[:300]}"
                print(f"Model fallback triggered -> {last_error}")
                continue
            data = resp.json()
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
            match = re.search(r"\{.*\}", raw_text, re.DOTALL)
            if not match:
                raise ValueError(f"Non-JSON response from {model}: {raw_text[:200]}")
            parsed = json.loads(match.group(0))
            print(f"Signal selected using model: {model}")
            return parsed
        except Exception as e:
            last_error = f"{model}: {e}"
            print(f"Error with {model}: {e}")

    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")


def load_font(path_candidates, size):
    for p in path_candidates:
        if os.path.exists(p):
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def wrap_text(draw, text, font, max_width, max_lines):
    words = ascii_clean(text).split()
    lines = []
    current = ""
    for w in words:
        test = f"{current} {w}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = w
            if len(lines) == max_lines - 1:
                break
    if current and len(lines) < max_lines:
        # Append remaining words truncated if needed
        idx_used = sum(len(l.split()) for l in lines)
        rem = " ".join(words[idx_used:])
        while rem and (draw.textbbox((0, 0), rem, font=font)[2] > max_width):
            rem = rem[:-4].rstrip() + "..."
            if len(rem) <= 4:
                break
        lines.append(rem)
    return lines


def generate_card(signal, out_path):
    W, H = 1200, 675
    img = Image.new("RGB", (W, H), "#070B12")
    draw = ImageDraw.Draw(img)

    # Subtle tactical grid
    for x in range(0, W, 48):
        draw.line([(x, 0), (x, H)], fill="#0C1424", width=1)
    for y in range(0, H, 48):
        draw.line([(0, y), (W, y)], fill="#0C1424", width=1)

    # Top emerald bar
    draw.rectangle([(0, 0), (W, 7)], fill="#10B981")

    bold_fonts = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    reg_fonts = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    mono_fonts = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    ]

    f_tag = load_font(mono_fonts, 18)
    f_amount = load_font(mono_fonts, 74)
    f_meta_lbl = load_font(mono_fonts, 15)
    f_meta_val = load_font(bold_fonts, 22)
    f_head = load_font(bold_fonts, 33)
    f_body = load_font(reg_fonts, 21)
    f_foot = load_font(mono_fonts, 16)

    # Header bar
    draw.ellipse([(48, 34), (62, 48)], fill="#10B981")
    draw.text((74, 30), "FEDSPEND SIGNAL  //  DECLASSIFIED RECEIPT", font=f_tag, fill="#94A3B8")

    # Right category + score badge
    badge_text = f"{ascii_clean(signal['category']).upper()}  |  SIGNAL {signal['signal_score']}/100"
    bw = draw.textbbox((0, 0), badge_text, font=f_tag)[2]
    bx = W - bw - 74
    draw.rounded_rectangle([(bx - 16, 23), (W - 48, 57)], radius=6, fill="#0F1D2E", outline="#10B981", width=1)
    draw.text((bx, 30), badge_text, font=f_tag, fill="#34D399")

    draw.line([(48, 76), (W - 48, 76)], fill="#1E293B", width=1)

    # Hero Dollar & Entity block
    amount_str = format_usd(signal["amount"])
    draw.text((48, 98), amount_str, font=f_amount, fill="#10B981")

    amt_w = draw.textbbox((0, 0), amount_str, font=f_amount)[2]
    meta_x = max(380, 48 + amt_w + 42)
    max_meta_w = W - meta_x - 48

    draw.text((meta_x, 100), "RECIPIENT CONTRACTOR", font=f_meta_lbl, fill="#64748B")
    rec_lines = wrap_text(draw, signal["recipient"].upper(), f_meta_val, max_meta_w, 1)
    draw.text((meta_x, 120), rec_lines[0] if rec_lines else "UNDISCLOSED", font=f_meta_val, fill="#F8FAFC")

    draw.text((meta_x, 156), "AWARDING AGENCY", font=f_meta_lbl, fill="#64748B")
    ag_text = (signal["sub_agency"] or signal["agency"]).upper()
    ag_lines = wrap_text(draw, ag_text, f_meta_val, max_meta_w, 1)
    draw.text((meta_x, 176), ag_lines[0] if ag_lines else "U.S. GOVERNMENT", font=f_meta_val, fill="#38BDF8")

    # Headline
    draw.line([(48, 222), (W - 48, 222)], fill="#1E293B", width=1)
    head_lines = wrap_text(draw, signal["headline"], f_head, W - 96, 2)
    y_cursor = 244
    for line in head_lines:
        draw.text((48, y_cursor), line, font=f_head, fill="#FFFFFF")
        y_cursor += 44

    # Intelligence Breakdown Boxes
    box_top = 356
    draw.rounded_rectangle([(48, box_top), (W - 48, box_top + 104)], radius=10, fill="#0D1525", outline="#1E293B", width=1)
    draw.text((68, box_top + 14), "WHAT IT BUYS", font=f_meta_lbl, fill="#10B981")
    buy_lines = wrap_text(draw, signal["what_it_buys"], f_body, W - 136, 2)
    by = box_top + 38
    for line in buy_lines:
        draw.text((68, by), line, font=f_body, fill="#E2E8F0")
        by += 28

    box2_top = box_top + 118
    draw.rounded_rectangle([(48, box2_top), (W - 48, box2_top + 104)], radius=10, fill="#0D1525", outline="#1E293B", width=1)
    draw.text((68, box2_top + 14), "WHY IT MATTERS", font=f_meta_lbl, fill="#F59E0B")
    why_lines = wrap_text(draw, signal["why_it_matters"], f_body, W - 136, 2)
    wy = box2_top + 38
    for line in why_lines:
        draw.text((68, wy), line, font=f_body, fill="#CBD5E1")
        wy += 28

    # Receipt Footer
    draw.rectangle([(0, 608), (W, H)], fill="#0B111E")
    draw.line([(0, 608), (W, 608)], fill="#1E293B", width=1)
    foot_left = f"AWARD ID: {ascii_clean(signal['award_id'])}"
    foot_right = f"DATE: {ascii_clean(signal['start_date'])}  |  SOURCE: USASPENDING.GOV"
    draw.text((48, 632), foot_left, font=f_foot, fill="#94A3B8")
    fr_w = draw.textbbox((0, 0), foot_right, font=f_foot)[2]
    draw.text((W - fr_w - 48, 632), foot_right, font=f_foot, fill="#64748B")

    img.save(out_path, "PNG", optimize=True)


def official_award_url(signal):
    if signal.get("internal_id"):
        return f"https://www.usaspending.gov/award/{signal['internal_id']}"
    return "https://www.usaspending.gov/search"


def build_site(signals):
    base_url = get_base_url()
    os.makedirs(SIGNALS_DIR, exist_ok=True)

    # Disable Jekyll on GitHub Pages
    with open(os.path.join(DOCS_DIR, ".nojekyll"), "w", encoding="utf-8") as f:
        f.write("")

    base_css = """
    :root { --bg:#070b12; --card:#0d1525; --border:#1e293b; --accent:#10b981; --amber:#f59e0b; --text:#f8fafc; --muted:#94a3b8; }
    * { box-sizing:border-box; margin:0; padding:0; }
    body { background:var(--bg); color:var(--text); font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; line-height:1.55; padding:20px 16px 60px; }
    .wrap { max-width:980px; margin:0 auto; }
    header { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; padding-bottom:18px; border-bottom:1px solid var(--border); margin-bottom:26px; }
    .brand { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-weight:800; font-size:1.15rem; letter-spacing:0.06em; color:var(--text); text-decoration:none; }
    .brand span { color:var(--accent); }
    .nav a { color:var(--muted); text-decoration:none; font-size:0.9rem; margin-left:16px; font-family:ui-monospace,monospace; }
    .nav a:hover { color:var(--accent); }
    .stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin-bottom:28px; }
    .stat { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }
    .stat-lbl { font-size:0.75rem; color:var(--muted); font-family:ui-monospace,monospace; text-transform:uppercase; }
    .stat-val { font-size:1.5rem; font-weight:800; color:var(--accent); font-family:ui-monospace,monospace; margin-top:4px; }
    .card { background:var(--card); border:1px solid var(--border); border-radius:12px; overflow:hidden; margin-bottom:22px; }
    .card img { width:100%; display:block; border-bottom:1px solid var(--border); }
    .card-body { padding:18px 20px; }
    .pill { display:inline-block; font-family:ui-monospace,monospace; font-size:0.75rem; color:#34d399; background:#0f1d2e; border:1px solid #10b981; padding:3px 9px; border-radius:6px; margin-bottom:10px; }
    h1, h2 { font-size:1.35rem; line-height:1.3; margin-bottom:10px; }
    h2 a { color:var(--text); text-decoration:none; }
    h2 a:hover { color:var(--accent); }
    .meta { font-family:ui-monospace,monospace; font-size:0.82rem; color:var(--muted); margin-bottom:12px; }
    .box { background:#09101d; border:1px solid var(--border); border-radius:8px; padding:12px 14px; margin-top:10px; font-size:0.95rem; color:#cbd5e1; }
    .box strong { display:block; font-family:ui-monospace,monospace; font-size:0.75rem; margin-bottom:4px; color:var(--accent); }
    .box.amber strong { color:var(--amber); }
    .actions { display:flex; gap:12px; flex-wrap:wrap; margin-top:16px; }
    .btn { display:inline-block; padding:9px 14px; border-radius:8px; font-size:0.86rem; font-weight:600; text-decoration:none; font-family:ui-monospace,monospace; }
    .btn-primary { background:var(--accent); color:#04110b; }
    .btn-ghost { border:1px solid var(--border); color:var(--text); }
    footer { margin-top:48px; padding-top:18px; border-top:1px solid var(--border); color:var(--muted); font-size:0.82rem; text-align:center; }
    """

    # Individual SEO pages
    for s in signals:
        slug = s["slug"]
        title = html.escape(f"{format_usd(s['amount'])} — {s['headline']} | FedSpend Signal")
        desc = html.escape(s["what_it_buys"])
        og_img = f"{base_url}/cards/{slug}.png" if base_url else f"../cards/{slug}.png"
        official_url = official_award_url(s)

        page_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{title}</title>
  <meta name="description" content="{desc}" />
  <meta property="og:title" content="{title}" />
  <meta property="og:description" content="{desc}" />
  <meta property="og:image" content="{og_img}" />
  <meta name="twitter:card" content="summary_large_image" />
  <style>{base_css}</style>
</head>
<body>
  <div class="wrap">
    <header>
      <a class="brand" href="../index.html"><span>●</span> FEDSPEND SIGNAL</a>
      <nav class="nav">
        <a href="../index.html">ARCHIVE</a>
        <a href="../rss.xml">RSS</a>
      </nav>
    </header>
    <article class="card">
      <img src="../cards/{slug}.png" alt="{html.escape(s['headline'])}" />
      <div class="card-body">
        <div class="pill">{html.escape(s['category'])} · SIGNAL {s['signal_score']}/100</div>
        <h1>{html.escape(s['headline'])}</h1>
        <div class="meta">AMOUNT: {format_usd(s['amount'])} · RECIPIENT: {html.escape(s['recipient'])} · AGENCY: {html.escape(s['sub_agency'] or s['agency'])} · AWARD ID: {html.escape(s['award_id'])}</div>
        <div class="box"><strong>WHAT IT BUYS</strong>{html.escape(s['what_it_buys'])}</div>
        <div class="box amber"><strong>WHY IT MATTERS</strong>{html.escape(s['why_it_matters'])}</div>
        <div class="box"><strong>RAW U.S. TREASURY DESCRIPTION</strong>{html.escape(s['description'])}</div>
        <div class="actions">
          <a class="btn btn-primary" href="{official_url}" target="_blank" rel="noopener">VERIFY ON USASPENDING.GOV ↗</a>
          <a class="btn btn-ghost" href="../index.html">← BACK TO LIVE RADAR</a>
        </div>
      </div>
    </article>
    <footer>Automated public-domain intelligence sourced directly from U.S. Treasury api.usaspending.gov.</footer>
  </div>
</body>
</html>"""
        with open(os.path.join(SIGNALS_DIR, f"{slug}.html"), "w", encoding="utf-8") as f:
            f.write(page_html)

    # Index Page
    total_usd = sum(float(s.get("amount", 0)) for s in signals)
    cards_html = []
    for s in signals:
        slug = s["slug"]
        cards_html.append(f"""
        <article class="card">
          <a href="signals/{slug}.html"><img src="cards/{slug}.png" alt="{html.escape(s['headline'])}" loading="lazy" /></a>
          <div class="card-body">
            <div class="pill">{html.escape(s['category'])} · SIGNAL {s['signal_score']}/100</div>
            <h2><a href="signals/{slug}.html">{html.escape(s['headline'])}</a></h2>
            <div class="meta">{format_usd(s['amount'])} · {html.escape(s['recipient'])} · {html.escape(s['start_date'])}</div>
            <div class="box"><strong>WHAT IT BUYS</strong>{html.escape(s['what_it_buys'])}</div>
            <div class="actions">
              <a class="btn btn-primary" href="signals/{slug}.html">OPEN RECEIPT DOSSIER</a>
              <a class="btn btn-ghost" href="{official_award_url(s)}" target="_blank" rel="noopener">OFFICIAL RECORD ↗</a>
            </div>
          </div>
        </article>""")

    index_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>FedSpend Signal — Daily U.S. Defense, Space & AI Contract Radar</title>
  <meta name="description" content="Automated daily radar surfacing the highest-signal Pentagon, DARPA, NASA, and AI federal contracts directly from U.S. Treasury data." />
  <link rel="alternate" type="application/rss+xml" title="FedSpend Signal RSS" href="rss.xml" />
  <style>{base_css}</style>
</head>
<body>
  <div class="wrap">
    <header>
      <a class="brand" href="index.html"><span>●</span> FEDSPEND SIGNAL</a>
      <nav class="nav">
        <a href="rss.xml">RSS FEED</a>
        <a href="data.json">JSON API</a>
      </nav>
    </header>
    <section class="stats">
      <div class="stat"><div class="stat-lbl">SIGNALS LOGGED</div><div class="stat-val">{len(signals)}</div></div>
      <div class="stat"><div class="stat-lbl">CONTRACTS SURFACED</div><div class="stat-val">{format_usd(total_usd)}</div></div>
      <div class="stat"><div class="stat-lbl">DATA SOURCE</div><div class="stat-val" style="font-size:1.1rem;padding-top:6px;">USASPENDING.GOV</div></div>
    </section>
    {''.join(cards_html)}
    <footer>Autonomous Follow-The-Money Signal Engine · Public Domain U.S. Treasury Data</footer>
  </div>
</body>
</html>"""

    with open(os.path.join(DOCS_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(index_html)

    # RSS Feed
    rss_items = []
    for s in signals[:20]:
        link = f"{base_url}/signals/{s['slug']}.html" if base_url else f"signals/{s['slug']}.html"
        rss_items.append(f"""    <item>
      <title>{html.escape(format_usd(s['amount']) + ' — ' + s['headline'])}</title>
      <link>{html.escape(link)}</link>
      <guid>{html.escape(s['award_id'])}</guid>
      <description>{html.escape(s['what_it_buys'] + ' ' + s['why_it_matters'])}</description>
    </item>""")

    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>FedSpend Signal</title>
    <link>{html.escape(base_url or 'https://github.com')}</link>
    <description>Daily high-signal U.S. Defense, Space, Cyber, and AI federal contracts.</description>
{''.join(rss_items)}
  </channel>
</rss>"""
    with open(os.path.join(DOCS_DIR, "rss.xml"), "w", encoding="utf-8") as f:
        f.write(rss_xml)

    # Sitemap
    if base_url:
        urls = [f"  <url><loc>{base_url}/</loc></url>"]
        for s in signals:
            urls.append(f"  <url><loc>{base_url}/signals/{s['slug']}.html</loc></url>")
        sitemap = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(urls) + "\n</urlset>"
        with open(os.path.join(DOCS_DIR, "sitemap.xml"), "w", encoding="utf-8") as f:
            f.write(sitemap)


def main():
    os.makedirs(CARDS_DIR, exist_ok=True)
    os.makedirs(SIGNALS_DIR, exist_ok=True)

    archive = load_archive()
    seen_ids = {item["award_id"] for item in archive}

    print("Fetching fresh $1M+ federal contracts from api.usaspending.gov...")
    candidates = fetch_candidates(seen_ids)
    if not candidates:
        print("No unseen candidates found today.")
        sys.exit(0)

    print(f"Found {len(candidates)} unseen contracts. Sending to Gemini investigative filter...")
    ai_pick = pick_signal_with_gemini(candidates)

    idx = int(ai_pick.get("selected_idx", 0))
    if idx < 0 or idx >= len(candidates):
        idx = 0
    chosen = candidates[idx]

    slug = slugify(chosen["award_id"])
    signal = {
        "slug": slug,
        "award_id": chosen["award_id"],
        "internal_id": chosen["internal_id"],
        "recipient": chosen["recipient"],
        "amount": chosen["amount"],
        "agency": chosen["agency"],
        "sub_agency": chosen["sub_agency"],
        "start_date": chosen["start_date"],
        "description": chosen["description"],
        "category": str(ai_pick.get("category", "DEFENSE / TECH"))[:28],
        "headline": str(ai_pick.get("headline", f"{chosen['recipient']} awarded {format_usd(chosen['amount'])}"))[:110],
        "what_it_buys": str(ai_pick.get("what_it_buys", chosen["description"][:135])),
        "why_it_matters": str(ai_pick.get("why_it_matters", "Notable federal defense and technology spending signal.")),
        "signal_score": max(70, min(99, int(ai_pick.get("signal_score", 88)))),
        "x_post": str(ai_pick.get("x_post", "")),
        "published_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }

    card_path = os.path.join(CARDS_DIR, f"{slug}.png")
    print(f"Rendering Receipt Card -> {card_path}")
    generate_card(signal, card_path)

    archive.insert(0, signal)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(archive, f, indent=2)

    print("Rebuilding live HTML archive, RSS feed, and sitemap...")
    build_site(archive)
    print(f"SUCCESS: Published {signal['award_id']} ({format_usd(signal['amount'])}) -> {signal['headline']}")


if __name__ == "__main__":
    main()
