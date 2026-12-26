import datetime
import html
import json
import os
import re
import requests
from PIL import Image, ImageDraw, ImageFont

USASPENDING_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
NEWSLETTER_URL = "https://fedspendsignal.beehiiv.com/"
SUBSCRIBE_URL = "https://fedspendsignal.beehiiv.com/subscribe"
GUMROAD_URL = "https://koushalmishra.gumroad.com/l/fedspend-top50-csv"
GSC_VERIFICATION = "RO61yxQ0YIZpVJYKlrSABD1hstE3EX-wQx9xTbqR4Tg"

AFFILIATE_LABEL = "GOVCON BD TOOL · SNOV.IO"
AFFILIATE_TEXT = "Find verified contractor & buyer emails from any winning company domain in seconds."
AFFILIATE_URL = "https://snov.io?fp_ref=kaushal-3de4f4"

DOCS_DIR = "docs"
CARDS_DIR = os.path.join(DOCS_DIR, "cards")
SIGNALS_DIR = os.path.join(DOCS_DIR, "signals")
DATA_FILE = os.path.join(DOCS_DIR, "data.json")

GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-3.0-flash",
    "gemini-3.5-flash-lite",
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
    "sensor",
    "software",
]

DOD_AGENCY = [
    {"type": "awarding", "tier": "toptier", "name": "Department of Defense"},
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


def one_line(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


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


def parse_date(date_str):
    try:
        return datetime.date.fromisoformat(str(date_str).strip()[:10])
    except Exception:
        return None


def smart_hashtags(signal):
    blob = f"{signal.get('category', '')} {signal.get('agency', '')} {signal.get('headline', '')}".lower()
    words = blob.replace("/", " ").split()
    if any(k in blob for k in ("space", "nasa", "satellite", "orbit")):
        return "#Space #DefenseTech #OSINT"
    if any(k in blob for k in ("cyber", "electronic warfare")):
        return "#Cybersecurity #DefenseTech #OSINT"
    if "ai" in words or any(k in blob for k in ("autonomous", "drone", "robot")):
        return "#AI #DefenseTech #OSINT"
    return "#DefenseTech #OSINT #GovTech"


def load_archive():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def purge_legacy_entries(archive):
    cutoff = datetime.date.today() - datetime.timedelta(days=365)
    kept = []
    for item in archive:
        dt = parse_date(item.get("start_date", ""))
        if dt and dt >= cutoff:
            kept.append(item)
        else:
            slug = item.get("slug", "")
            print(f"Purging legacy contract {item.get('award_id')} (date: {item.get('start_date')})")
            if slug:
                for p in [
                    os.path.join(CARDS_DIR, f"{slug}.png"),
                    os.path.join(SIGNALS_DIR, f"{slug}.html"),
                ]:
                    if os.path.exists(p):
                        os.remove(p)
    return kept


def query_usaspending(
    start_date,
    end_date,
    min_amount=1_000_000,
    keywords=None,
    limit=100,
    new_awards_only=True,
    agencies=None,
):
    tp = {"start_date": start_date, "end_date": end_date}
    if new_awards_only:
        tp["date_type"] = "new_awards_only"

    filters = {
        "time_period": [tp],
        "award_type_codes": ["A", "B", "C", "D"],
        "award_amounts": [{"lower_bound": min_amount}],
        "agencies": agencies if agencies is not None else TARGET_AGENCIES,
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
        "sort": "Start Date",
        "order": "desc",
    }
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "FedSpendSignalEngine/3.1",
    }
    resp = requests.post(USASPENDING_URL, json=payload, headers=headers, timeout=45)
    if resp.status_code >= 400 and new_awards_only:
        print(f"new_awards_only returned HTTP {resp.status_code}; retrying standard date filter...")
        return query_usaspending(
            start_date,
            end_date,
            min_amount=min_amount,
            keywords=keywords,
            limit=limit,
            new_awards_only=False,
            agencies=agencies,
        )
    resp.raise_for_status()
    return resp.json().get("results", [])


def fetch_candidates(seen_ids, recent_agencies=None):
    today = datetime.date.today()
    end_str = today.isoformat()
    max_future = today + datetime.timedelta(days=45)
    batch_ids = set()
    candidates = []

    def add_clean_rows(raw_rows, cutoff_dt, priority):
        added = 0
        for r in raw_rows:
            award_id = str(r.get("Award ID") or "").strip()
            desc = str(r.get("Description") or "").strip()
            amount = float(r.get("Award Amount") or 0)
            s_dt = parse_date(r.get("Start Date", ""))
            if not award_id or award_id in seen_ids or award_id in batch_ids:
                continue
            if not s_dt or s_dt < cutoff_dt or s_dt > max_future:
                continue
            if amount < 1_000_000 or len(desc) < 20:
                continue
            batch_ids.add(award_id)
            candidates.append({
                "award_id": award_id,
                "recipient": str(r.get("Recipient Name") or "UNDISCLOSED CONTRACTOR").strip(),
                "amount": amount,
                "agency": str(r.get("Awarding Agency") or "U.S. Government").strip(),
                "sub_agency": str(r.get("Awarding Sub Agency") or "").strip(),
                "start_date": s_dt.isoformat(),
                "description": desc,
                "internal_id": str(r.get("generated_internal_id") or "").strip(),
                "priority": priority,
            })
            added += 1
        return added

    for window_days in (45, 90, 180):
        cutoff_dt = today - datetime.timedelta(days=window_days)
        start_str = cutoff_dt.isoformat()
        print(f"Querying newly signed contracts from {start_str} to {end_str}...")

        kw_rows = query_usaspending(start_str, end_str, min_amount=1_000_000, keywords=TECH_KEYWORDS, limit=100)
        add_clean_rows(kw_rows, cutoff_dt, priority=2)

        if len(candidates) < 6:
            broad_rows = query_usaspending(start_str, end_str, min_amount=2_000_000, keywords=None, limit=100)
            add_clean_rows(broad_rows, cutoff_dt, priority=1)

        if len(candidates) >= 6:
            break

    dod_cutoff = today - datetime.timedelta(days=135)
    dod_start = dod_cutoff.isoformat()
    print(f"Running dedicated Pentagon (DoD) scan from {dod_start} to {end_str}...")
    try:
        dod_kw = query_usaspending(
            dod_start, end_str, min_amount=1_000_000, keywords=TECH_KEYWORDS, limit=100, agencies=DOD_AGENCY
        )
        dod_added = add_clean_rows(dod_kw, dod_cutoff, priority=2)
        if dod_added < 5:
            dod_broad = query_usaspending(
                dod_start, end_str, min_amount=5_000_000, keywords=None, limit=100, agencies=DOD_AGENCY
            )
            add_clean_rows(dod_broad, dod_cutoff, priority=1)
    except Exception as e:
        print(f"Dedicated DoD scan warning (continuing with main pool): {e}")

    buckets = {}
    for c in candidates:
        key = c["agency"].strip().lower()
        buckets.setdefault(key, []).append(c)

    for items in buckets.values():
        items.sort(key=lambda x: (x["priority"], x["start_date"], x["amount"]), reverse=True)

    last_agency = recent_agencies[0].strip().lower() if recent_agencies else ""
    ordered_keys = sorted(buckets.keys(), key=lambda k: (1 if k == last_agency else 0, k))

    balanced = []
    round_idx = 0
    while len(balanced) < 30:
        added_this_round = False
        for k in ordered_keys:
            if round_idx < len(buckets[k]):
                balanced.append(buckets[k][round_idx])
                added_this_round = True
                if len(balanced) >= 30:
                    break
        if not added_this_round:
            break
        round_idx += 1

    return balanced


def pick_signal_fallback(candidates, recent_agencies=None):
    boring = ("janitorial", "catering", "furniture", "roof repair", "paving", "fuel delivery", "landscaping", "laundry")
    last_agency = recent_agencies[0].strip().lower() if recent_agencies else ""
    best_idx = 0
    best_score = -1
    for idx, c in enumerate(candidates):
        desc_l = c.get("description", "").lower()
        score = 0
        if c.get("priority", 0) >= 2:
            score += 20
        if any(k in desc_l for k in TECH_KEYWORDS):
            score += 25
        if any(b in desc_l for b in boring):
            score -= 30
        if c.get("agency", "").strip().lower() != last_agency:
            score += 10
        amt = float(c.get("amount") or 0)
        if amt >= 100_000_000:
            score += 12
        elif amt >= 25_000_000:
            score += 8
        elif amt >= 5_000_000:
            score += 4
        if score > best_score:
            best_score = score
            best_idx = idx
    ch = candidates[best_idx]
    ag = ch.get("sub_agency") or ch.get("agency") or "U.S. Gov"
    ag_l = (ch.get("agency", "") + " " + ch.get("description", "")).lower()
    if any(k in ag_l for k in ("space", "nasa", "satellite", "orbit")):
        cat = "SPACE / TECH"
    elif any(k in ag_l for k in ("cyber", "electronic warfare")):
        cat = "CYBER / DEFENSE"
    elif any(k in ag_l for k in ("autonomous", "drone", "robot", "artificial intelligence")):
        cat = "AI / AUTONOMY"
    else:
        cat = "DEFENSE / TECH"
    amt_str = format_usd(ch.get("amount", 0))
    rec = one_line(ch.get("recipient", "Contractor"))
    desc_clean = ascii_clean(one_line(ch.get("description", "")))
    what_buys = desc_clean[:132].rsplit(" ", 1)[0] + "..." if len(desc_clean) > 135 else desc_clean
    headline = f"{rec} awarded {amt_str} by {ag}"[:78]
    why_matters = f"Verified {amt_str} {cat.lower()} award signals active federal spend in this sector."[:135]
    x_post = f"{amt_str} federal award: {ag} -> {rec}. {what_buys[:90]}"[:200]
    print(f"Pure-Python fallback selected idx={best_idx} ({ch.get('award_id')})")
    return {
        "selected_idx": best_idx,
        "category": cat,
        "headline": headline,
        "what_it_buys": what_buys,
        "why_it_matters": why_matters,
        "signal_score": max(75, min(92, 72 + best_score // 4)),
        "x_post": x_post,
    }


def pick_signal_with_gemini(candidates, recent_agencies=None):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("GEMINI_API_KEY secret missing; using pure-Python fallback.")
        return pick_signal_fallback(candidates, recent_agencies=recent_agencies)

    compact_list = []
    for idx, c in enumerate(candidates):
        compact_list.append({
            "idx": idx,
            "amount_usd": format_usd(c["amount"]),
            "agency": c["sub_agency"] or c["agency"],
            "top_agency": c["agency"],
            "recipient": c["recipient"],
            "signed_date": c["start_date"],
            "description": c["description"][:380],
        })

    recent_str = ", ".join(recent_agencies[:3]) if recent_agencies else "None"

    prompt = f"""You are the Lead Investigative Editor for FedSpend Signal, a sharp US Defense, AI, Space & Cyber intelligence tracker.
Analyze these newly-signed real US federal contracts and pick the SINGLE #1 most unusual, high-tech, strategic, or surprising contract.

STRICT FILTERING RULES:
- REJECT routine/boring contracts: building maintenance, roof repair, catering, fuel delivery, routine IT helpdesk, generic office furniture, health insurance admin, janitorial services, paving/construction.
- PREFER: AI/ML systems, autonomous drones/robotics, space/satellite tech, cyber warfare, DARPA/R&D, hypersonics, missiles, radar, stealth startups, high-leverage defense/space tech.
- AGENCY ROTATION RULE: Recently published agencies (newest first): {recent_str}. Avoid repeating the exact same top_agency back-to-back — strongly prefer a compelling Department of Defense / Pentagon, Cyber, AI, DHS, or DOE contract if the last post was NASA (and vice versa), unless no strong non-routine alternative exists.
- PREFER newer signed_date when signal quality is similar.
- NEVER invent numbers, timelines, or claims not supported by the contract data.

CONTRACTS JSON:
{json.dumps(compact_list, indent=2)}

Return ONLY valid JSON with these exact keys:
{{
  "selected_idx": 0,
  "category": "2-3 UPPERCASE WORDS e.g. PENTAGON / AI or SPACE / CYBER",
  "headline": "Sharp, punchy headline under 78 characters. No emojis or hype.",
  "what_it_buys": "Plain English explanation of what the US government is paying for (max 135 chars).",
  "why_it_matters": "Sharp strategic or defense-market takeaway on why analysts should watch this (max 135 chars).",
  "signal_score": 88,
  "x_post": "Crisp 3-line OSINT-style X post under 200 chars with exact dollar amount, agency, company, and what it buys. No hashtag spam."
}}
"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.25,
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

    print(f"All Gemini models failed ({last_error}); using pure-Python fallback.")
    return pick_signal_fallback(candidates, recent_agencies=recent_agencies)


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
        idx_used = sum(len(l.split()) for l in lines)
        rem = " ".join(words[idx_used:])
        while len(rem) > 4 and (draw.textbbox((0, 0), rem, font=font)[2] > max_width):
            rem = rem[:-4].rstrip() + "..."
        lines.append(rem)
    return lines


def generate_card(signal, out_path):
    W, H = 1200, 675
    img = Image.new("RGB", (W, H), "#070B12")
    draw = ImageDraw.Draw(img)

    for x in range(0, W, 48):
        draw.line([(x, 0), (x, H)], fill="#0C1424", width=1)
    for y in range(0, H, 48):
        draw.line([(0, y), (W, y)], fill="#0C1424", width=1)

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
    f_foot = load_font(mono_fonts, 15)

    draw.ellipse([(48, 34), (62, 48)], fill="#10B981")
    draw.text((74, 30), "FEDSPEND SIGNAL  //  DECLASSIFIED RECEIPT", font=f_tag, fill="#94A3B8")

    badge_text = f"{ascii_clean(signal['category']).upper()}  |  SIGNAL {signal['signal_score']}/100"
    bw = draw.textbbox((0, 0), badge_text, font=f_tag)[2]
    bx = W - bw - 74
    draw.rounded_rectangle([(bx - 16, 23), (W - 48, 57)], radius=6, fill="#0F1D2E", outline="#10B981", width=1)
    draw.text((bx, 30), badge_text, font=f_tag, fill="#34D399")

    draw.line([(48, 76), (W - 48, 76)], fill="#1E293B", width=1)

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

    draw.line([(48, 222), (W - 48, 222)], fill="#1E293B", width=1)
    head_lines = wrap_text(draw, signal["headline"], f_head, W - 96, 2)
    y_cursor = 244
    for line in head_lines:
        draw.text((48, y_cursor), line, font=f_head, fill="#FFFFFF")
        y_cursor += 44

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

    draw.rectangle([(0, 608), (W, H)], fill="#0B111E")
    draw.line([(0, 608), (W, 608)], fill="#1E293B", width=1)
    foot_left = f"AWARD ID: {ascii_clean(signal['award_id'])}  |  SIGNED: {ascii_clean(signal['start_date'])}"
    foot_right = "USASPENDING.GOV  |  FEDSPENDSIGNAL.BEEHIIV.COM"
    draw.text((48, 633), foot_left, font=f_foot, fill="#94A3B8")
    fr_w = draw.textbbox((0, 0), foot_right, font=f_foot)[2]
    draw.text((W - fr_w - 48, 633), foot_right, font=f_foot, fill="#34D399")

    img.save(out_path, "PNG", optimize=True)


def official_award_url(signal):
    if signal.get("internal_id"):
        return f"https://www.usaspending.gov/award/{signal['internal_id']}"
    return "https://www.usaspending.gov/search"


BASE_CSS = """
:root { --bg:#070b12; --card:#0d1525; --border:#1e293b; --accent:#10b981; --amber:#f59e0b; --text:#f8fafc; --muted:#94a3b8; }
* { box-sizing:border-box; margin:0; padding:0; }
body { background:var(--bg); color:var(--text); font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; line-height:1.55; padding:20px 16px 60px; }
.wrap { max-width:980px; margin:0 auto; }
header { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; padding-bottom:18px; border-bottom:1px solid var(--border); margin-bottom:24px; }
.brand { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-weight:800; font-size:1.12rem; letter-spacing:0.06em; color:var(--text); text-decoration:none; }
.brand span { color:var(--accent); }
.nav { display:flex; align-items:center; flex-wrap:wrap; gap:14px; }
.nav a { color:var(--muted); text-decoration:none; font-size:0.86rem; font-family:ui-monospace,monospace; }
.nav a:hover { color:var(--accent); }
.nav a.nav-cta { background:var(--accent); color:#04110b; font-weight:700; padding:7px 12px; border-radius:7px; }
.stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin-bottom:22px; }
.stat { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }
.stat-lbl { font-size:0.75rem; color:var(--muted); font-family:ui-monospace,monospace; text-transform:uppercase; }
.stat-val { font-size:1.45rem; font-weight:800; color:var(--accent); font-family:ui-monospace,monospace; margin-top:4px; }
.funnel { background:linear-gradient(135deg,#0c1c28 0%,#0d1525 100%); border:1px solid #10b981; border-radius:12px; padding:20px; margin-bottom:26px; }
.funnel-kicker { font-family:ui-monospace,monospace; font-size:0.75rem; color:#34d399; letter-spacing:0.08em; margin-bottom:6px; }
.funnel h2, .funnel h3 { font-size:1.2rem; margin-bottom:6px; color:#ffffff; }
.funnel p { font-size:0.92rem; color:#cbd5e1; margin-bottom:14px; }
.sub-form { display:flex; gap:10px; flex-wrap:wrap; }
.sub-form input { flex:1; min-width:210px; background:#070b12; border:1px solid var(--border); color:#ffffff; padding:11px 14px; border-radius:8px; font-size:0.95rem; }
.sub-form button { background:var(--accent); color:#04110b; border:none; padding:11px 18px; border-radius:8px; font-weight:800; font-family:ui-monospace,monospace; cursor:pointer; }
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
.btn { display:inline-block; padding:9px 14px; border-radius:8px; font-size:0.86rem; font-weight:600; text-decoration:none; font-family:ui-monospace,monospace; cursor:pointer; border:none; }
.btn-primary { background:var(--accent); color:#04110b; }
.btn-ghost { border:1px solid var(--border); color:var(--text); background:transparent; }
pre.copy-box { white-space:pre-wrap; word-break:break-word; background:#070b12; border:1px solid var(--border); border-radius:8px; padding:14px; font-family:ui-monospace,monospace; font-size:0.85rem; color:#e2e8f0; margin-top:10px; max-height:180px; overflow:auto; }
footer { margin-top:48px; padding-top:18px; border-top:1px solid var(--border); color:var(--muted); font-size:0.82rem; text-align:center; }
"""


def newsletter_funnel_html():
    return f"""
    <section class="funnel">
      <div class="funnel-kicker">● FREE WEEKLY INTELLIGENCE BRIEF</div>
      <h3>Get the 5 Wildest Pentagon, NASA &amp; AI Contracts Every Sunday</h3>
      <p>Zero fluff. Verified U.S. Treasury receipts ($1M+ defense, space &amp; cyber awards) distilled into a 2-minute Sunday brief.</p>
      <form class="sub-form" action="{SUBSCRIBE_URL}" method="GET" target="_blank" rel="noopener">
        <input type="email" name="email" placeholder="Enter your email address..." required />
        <button type="submit">SUBSCRIBE FREE →</button>
      </form>
    </section>
    """


def revenue_cta_html():
    snov_block = ""
    if AFFILIATE_URL.strip() and AFFILIATE_TEXT.strip():
        lbl = html.escape(AFFILIATE_LABEL.strip() or "RECOMMENDED TOOL")
        txt = html.escape(AFFILIATE_TEXT.strip())
        url = html.escape(AFFILIATE_URL.strip())
        snov_block = (
            f'<div class="box amber"><strong>{lbl}</strong>{txt} '
            f'<div class="actions"><a class="btn btn-ghost" href="{url}" target="_blank" rel="noopener">TRY SNOV.IO FREE ↗</a></div></div>'
        )
    return f"""
    <section class="card">
      <div class="card-body">
        <div class="pill">GOVCON LEAD DATA &amp; TOOLS</div>
        <h3>Weekly Top 50 Federal Contracts CSV Pack ($19)</h3>
        <p class="meta">Filterable sheet of recent $1M+ DoD, NASA, DHS &amp; DOE awards with direct USAspending.gov links. Built for GovCon BD &amp; capture teams.</p>
        <div class="actions">
          <a class="btn btn-primary" href="{GUMROAD_URL}" target="_blank" rel="noopener">GET TOP 50 CSV ($19) ↗</a>
        </div>
        {snov_block}
      </div>
    </section>
    """


def build_digest_page(signals, base_url):
    top5 = sorted(signals[:14], key=lambda x: (x.get("signal_score", 0), x.get("amount", 0)), reverse=True)[:5]
    latest = signals[0] if signals else None

    latest_link = f"{base_url}/signals/{latest['slug']}.html" if (latest and base_url) else NEWSLETTER_URL
    x_copy = ""
    download_btn = ""
    if latest:
        base_x = ascii_clean(
            latest.get("x_post") or f"{format_usd(latest['amount'])} federal contract: {latest['headline']}"
        )
        tags = smart_hashtags(latest)
        x_copy = f"{base_x}\n\nReceipt: {latest_link}\n\n{tags}"
        download_btn = f'<a class="btn btn-ghost" href="cards/{latest["slug"]}.png" download="{latest["slug"]}.png">DOWNLOAD CARD PNG ↓</a>'

    from urllib.parse import quote
    x_buyer_query = '("SAM.gov" OR "USASpending" OR "GovCon") (tracking OR scraping OR CSV OR spreadsheet OR pipeline OR subcontracting) -crypto -airdrop -filter:retweets lang:en'
    x_buyer_url = f"https://x.com/search?q={quote(x_buyer_query)}&src=typed_query&f=live"

    def short_agency(name):
        txt = ascii_clean(one_line(name))
        for full, short in (
            ("National Aeronautics and Space Administration", "NASA"),
            ("Transportation Security Administration", "TSA"),
            ("Department of the Air Force", "USAF"),
            ("Department of the Army", "U.S. Army"),
            ("Department of the Navy", "U.S. Navy"),
            ("Department of Homeland Security", "DHS"),
            ("Department of Defense", "DoD"),
            ("Department of Energy", "DOE"),
            ("U.S. Coast Guard", "USCG"),
        ):
            txt = txt.replace(full, short)
        return txt

    def cap_x(txt, limit=250):
        txt = one_line(txt)
        if len(txt) <= limit:
            return txt
        cut = txt[:limit - 3].rsplit(" ", 1)[0].rstrip(" ,;:-.(")
        return cut + "..."

    today_label = datetime.date.today().strftime("%b %d, %Y")
    top5_total = format_usd(sum(float(s.get("amount", 0)) for s in top5))
    nl_title = f"FedSpend Signal: {top5_total} in Fresh U.S. Defense, Space & AI Contracts ({today_label})"

    html_parts = [
        '<div style="font-family:Arial,sans-serif;color:#111827;line-height:1.6;max-width:600px;">',
        f'<p style="font-size:15px;">Top newly signed $1M+ U.S. Defense, Space, AI &amp; Cyber contracts surfaced directly from official U.S. Treasury records ({html.escape(today_label)}). Zero fluff, only verified receipts.</p>',
    ]
    for s in top5:
        link = f"{base_url}/signals/{s['slug']}.html" if base_url else official_award_url(s)
        cat = html.escape(one_line(s.get("category", "DEFENSE / TECH")))
        amt = html.escape(format_usd(s.get("amount", 0)))
        rec = html.escape(one_line(s.get("recipient", "")))
        ag = html.escape(one_line(s.get("sub_agency") or s.get("agency", "")))
        buys = html.escape(one_line(s.get("what_it_buys", "")))
        why = html.escape(one_line(s.get("why_it_matters", "")))
        aid = html.escape(one_line(s.get("award_id", "")))
        sdate = html.escape(one_line(s.get("start_date", "")))
        html_parts.append(
            '<div style="border-left:4px solid #10B981;background:#F8FAFC;padding:14px 16px;margin:18px 0;border-radius:6px;">'
            f'<p style="margin:0;font-size:12px;font-weight:bold;color:#059669;text-transform:uppercase;">{cat} &bull; {amt}</p>'
            f'<h3 style="margin:6px 0 8px 0;font-size:17px;color:#070B12;">{rec} &times; {ag}</h3>'
            f'<p style="margin:0 0 8px 0;font-size:14px;"><strong>What it buys:</strong> {buys}</p>'
            f'<p style="margin:0 0 8px 0;font-size:14px;"><strong>Why it matters:</strong> {why}</p>'
            f'<p style="margin:0;font-size:12px;color:#64748B;">Award ID: {aid} | Signed: {sdate} | '
            f'<a href="{html.escape(link)}" style="color:#059669;font-weight:bold;">View Receipt &rarr;</a></p>'
            '</div>'
        )
    archive_link = html.escape(base_url or NEWSLETTER_URL)
    aff_html = ""
    if AFFILIATE_URL.strip() and AFFILIATE_TEXT.strip():
        aff_lbl = html.escape(AFFILIATE_LABEL.strip() or "SPONSORED TOOL")
        aff_txt = html.escape(AFFILIATE_TEXT.strip())
        aff_url = html.escape(AFFILIATE_URL.strip())
        aff_html = (
            '<div style="background:#F1F5F9;border-left:4px solid #F59E0B;padding:12px 14px;margin-top:14px;border-radius:6px;">'
            f'<p style="margin:0 0 4px 0;font-size:11px;font-weight:bold;color:#B45309;text-transform:uppercase;">{aff_lbl}</p>'
            f'<p style="margin:0;font-size:13px;color:#1E293B;">{aff_txt} '
            f'<a href="{aff_url}" style="color:#059669;font-weight:bold;">Check it out &rarr;</a></p></div>'
        )
    html_parts.append(
        '<p style="margin-top:22px;font-size:14px;">Explore every daily declassified receipt card in our live archive:<br>'
        f'<a href="{archive_link}" style="color:#059669;font-weight:bold;">View Live FedSpend Radar &rarr;</a></p>'
        f'{aff_html}'
        '<div style="background:#0f1d2e;border:1px solid #10b981;border-radius:8px;padding:14px 16px;margin-top:18px;color:#f8fafc;">'
        '<p style="margin:0 0 6px 0;font-size:12px;font-weight:bold;color:#34d399;text-transform:uppercase;">WEEKLY CSV LEAD PACK ($19)</p>'
        '<p style="margin:0 0 8px 0;font-size:14px;color:#e2e8f0;">Want all Top 50 recent $1M+ DoD, NASA, DHS &amp; DOE contracts in a clean, filterable CSV with direct USAspending.gov links?</p>'
        f'<a href="{GUMROAD_URL}" style="color:#10b981;font-weight:bold;text-decoration:none;">Download the Latest Top 50 CSV Pack &rarr;</a></div></div>'
    )
    nl_html_single = one_line("".join(html_parts))

    def md_cell(val, limit=48):
        txt = ascii_clean(one_line(val)).replace("|", "/")
        if len(txt) > limit:
            txt = txt[:limit - 3].rsplit(" ", 1)[0].rstrip(" ,;:-.(") + "..."
        return txt

    if top5:
        reddit_lines = [
            f"Top 5 Fresh $1M+ Federal Contracts This Week ({today_label} - {top5_total} total)",
            "",
            "| Amount | Agency | Contractor | What It Buys | Receipt |",
            "|---|---|---|---|---|",
        ]
        for s in top5:
            r_amt = md_cell(format_usd(s.get("amount", 0)), 14)
            r_ag_raw = short_agency(s.get("sub_agency") or s.get("agency", "U.S. Gov"))
            r_ag = md_cell(r_ag_raw, 26)
            r_rec = md_cell(s.get("recipient", "Undisclosed"), 28)
            r_buy = md_cell(s.get("what_it_buys", s.get("headline", "")), 46)
            r_url = f"{base_url}/signals/{s['slug']}.html" if base_url else official_award_url(s)
            reddit_lines.append(f"| {r_amt} | {r_ag} | {r_rec} | {r_buy} | [Record]({r_url}) |")
        reddit_lines.extend([
            "",
            "Pulled directly from the public USASpending API (no scraping paywalls). I compile a free Sunday roundup and archive at fedspendsignal.beehiiv.com if anyone wants the weekly sheet.",
        ])
        reddit_post = "\n".join(reddit_lines)
    else:
        reddit_post = "No signals logged yet."

    pin_reply = f"Want all Top-50 weekly USASpending awards in one clean CSV (agencies, primes, amounts)? Grab this week's pack here: {GUMROAD_URL}"
    if latest:
        l_amt = format_usd(latest.get("amount", 0))
        l_ag_raw = short_agency(latest.get("sub_agency") or latest.get("agency", "U.S. Gov"))
        l_ag = md_cell(l_ag_raw, 30)
        l_rec = md_cell(latest.get("recipient", "contractor"), 30)
        promo_hook = cap_x(f"{l_amt} just moved from {l_ag} to {l_rec}. Tracking federal awards manually eats hours in SAM.gov exports - I post daily USASpending receipts free here. DM your NAICS for a custom feed.", 260)
        promo_reply = f"Full receipt ({l_amt}): {latest_link}\nWeekly Top-50 roundup (free): {NEWSLETTER_URL}"
    else:
        promo_hook = "Tracking federal contract awards manually wastes hours in SAM.gov exports. I post the biggest daily USASpending signals here for free - DM your NAICS if you want a custom feed."
        promo_reply = f"Full weekly Top-50 breakdown drops Sunday (free): {NEWSLETTER_URL}"
    method_b_pitch = "Tired of refreshing SAM.gov manually? I wire automated USASpending award feeds filtered to your exact NAICS code, delivered cleanly every day ($99 one-time setup). Drop your NAICS for a sample."

    copy_js = """
    function copyBox(id, btn, singleLine) {
      var el = document.getElementById(id);
      if (!el) return;
      var text = el.textContent || "";
      if (singleLine) {
        text = text.replace(/[\\r\\n]+/g, " ").trim();
      }
      function done() {
        if (!btn) return;
        if (!btn.dataset.orig) btn.dataset.orig = btn.innerText;
        btn.innerText = "COPIED!";
        clearTimeout(btn._t);
        btn._t = setTimeout(function() { btn.innerText = btn.dataset.orig; }, 1600);
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done).catch(function() {
          var ta = document.createElement("textarea");
          ta.value = text;
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          document.body.removeChild(ta);
          done();
        });
      } else {
        var ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        done();
      }
    }
    """

    top_cards = []
    for rank, s in enumerate(top5, 1):
        top_cards.append(f"""
        <article class="card">
          <div class="card-body">
            <div class="pill">#{rank} · {html.escape(s['category'])} · SIGNAL {s['signal_score']}/100</div>
            <h2><a href="signals/{s['slug']}.html">{format_usd(s['amount'])} — {html.escape(s['headline'])}</a></h2>
            <div class="meta">{html.escape(s['recipient'])} · {html.escape(s['sub_agency'] or s['agency'])} · SIGNED {html.escape(s['start_date'])}</div>
            <div class="box"><strong>WHAT IT BUYS</strong>{html.escape(s['what_it_buys'])}</div>
            <div class="box amber"><strong>WHY IT MATTERS</strong>{html.escape(s['why_it_matters'])}</div>
          </div>
        </article>""")

    snov_kit_html = ""
    if AFFILIATE_URL.strip():
        snov_kit_html = f"""
        <div class="box">
          <strong>ACTIVE AFFILIATE · SNOV.IO</strong>
          <pre id="snov-link" class="copy-box">{html.escape(AFFILIATE_URL)}</pre>
          <div class="actions">
            <button class="btn btn-primary" onclick="copyBox('snov-link', this, true)">COPY SNOV LINK</button>
            <a class="btn btn-ghost" href="{html.escape(AFFILIATE_URL)}" target="_blank" rel="noopener">OPEN SNOV.IO ↗</a>
          </div>
        </div>"""

    digest_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Weekly Digest — FedSpend Signal</title>
  <style>{BASE_CSS}</style>
</head>
<body>
  <div class="wrap">
    <header>
      <a class="brand" href="index.html"><span>●</span> FEDSPEND SIGNAL</a>
      <nav class="nav">
        <a href="index.html">LIVE RADAR</a>
        <a href="rss.xml">RSS</a>
        <a class="nav-cta" href="{NEWSLETTER_URL}" target="_blank" rel="noopener">SUBSCRIBE FREE</a>
      </nav>
    </header>
    <h1>Top Contracts — Ready Weekly Brief</h1>
    <p class="meta">Auto-compiled from the latest verified U.S. Treasury signals.</p>
    <section class="card">
      <div class="card-body">
        <div class="pill">CASH &amp; OUTREACH KIT</div>
        <h2>Reddit Table, Gumroad $19, Snov.io &amp; Method B $99</h2>
        <div class="box">
          <strong>REDDIT r/govcon TOP 5 TABLE + SOFT FOOTER</strong>
          <pre id="reddit-post" class="copy-box">{html.escape(reddit_post)}</pre>
          <div class="actions">
            <button class="btn btn-primary" onclick="copyBox('reddit-post', this, false)">COPY REDDIT POST</button>
            <a class="btn btn-ghost" href="https://www.reddit.com/r/govcon/submit" target="_blank" rel="noopener">OPEN r/govcon ↗</a>
          </div>
        </div>
        <div class="box amber">
          <strong>PINNED TWEET REMINDER + GUMROAD REPLY ($19)</strong>
          <pre id="pin-reply" class="copy-box">{html.escape(pin_reply)}</pre>
          <div class="actions">
            <button class="btn btn-primary" onclick="copyBox('pin-reply', this, true)">COPY GUMROAD REPLY</button>
            <a class="btn btn-ghost" href="{GUMROAD_URL}" target="_blank" rel="noopener">GUMROAD LIVE ↗</a>
          </div>
        </div>
        {snov_kit_html}
        <div class="box">
          <strong>TOP SIGNAL PROMO HOOK + SELF-REPLY</strong>
          <pre id="promo-hook" class="copy-box">{html.escape(promo_hook)}</pre>
          <pre id="promo-reply" class="copy-box">{html.escape(promo_reply)}</pre>
          <div class="actions">
            <button class="btn btn-primary" onclick="copyBox('promo-hook', this, true)">COPY PROMO</button>
            <button class="btn btn-ghost" onclick="copyBox('promo-reply', this, false)">COPY SELF-REPLY</button>
          </div>
        </div>
        <div class="box amber">
          <strong>X GOVCON BUYER SEARCH + $99 SETUP PITCH (METHOD B)</strong>
          <pre id="method-b-pitch" class="copy-box">{html.escape(method_b_pitch)}</pre>
          <div class="actions">
            <button class="btn btn-primary" onclick="copyBox('method-b-pitch', this, true)">COPY $99 PITCH</button>
            <a class="btn btn-ghost" href="{x_buyer_url}" target="_blank" rel="noopener">BUYER SEARCH ↗</a>
          </div>
        </div>
      </div>
    </section>
    {newsletter_funnel_html()}
    {''.join(top_cards)}
    <section class="card">
      <div class="card-body">
        <div class="pill">1-TAP PUBLISHING KIT</div>
        <h2>Ready-to-Post Copy (X &amp; Beehiiv Mobile)</h2>
        <div class="box">
          <strong>LATEST X / SOCIAL ALERT</strong>
          <pre id="x-copy" class="copy-box">{html.escape(x_copy)}</pre>
          <div class="actions">
            <button class="btn btn-primary" onclick="copyBox('x-copy', this, false)">COPY X POST</button>
            {download_btn}
          </div>
        </div>
        <div class="box">
          <strong>SUNDAY BEEHIIV TITLE (1-TAP)</strong>
          <pre id="nl-title" class="copy-box">{html.escape(nl_title)}</pre>
          <div class="actions">
            <button class="btn btn-primary" onclick="copyBox('nl-title', this, true)">COPY TITLE</button>
          </div>
        </div>
        <div class="box amber">
          <strong>SUNDAY BEEHIIV HTML SNIPPET (SINGLE-LINE FOR MOBILE /html)</strong>
          <pre id="nl-copy" class="copy-box">{html.escape(nl_html_single)}</pre>
          <div class="actions">
            <button class="btn btn-primary" onclick="copyBox('nl-copy', this, true)">COPY BEEHIIV HTML</button>
            <a class="btn btn-ghost" href="https://app.beehiiv.com/" target="_blank" rel="noopener">OPEN BEEHIIV ↗</a>
          </div>
        </div>
      </div>
    </section>
    <footer>FedSpend Signal · Public Domain U.S. Treasury Intelligence</footer>
  </div>
  <script>{copy_js}</script>
</body>
</html>"""
    with open(os.path.join(DOCS_DIR, "digest.html"), "w", encoding="utf-8") as f:
        f.write(digest_html)


def build_site(signals):
    base_url = get_base_url()
    os.makedirs(SIGNALS_DIR, exist_ok=True)

    with open(os.path.join(DOCS_DIR, ".nojekyll"), "w", encoding="utf-8") as f:
        f.write("")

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
  <meta property="og:type" content="article" />
  <meta property="og:title" content="{title}" />
  <meta property="og:description" content="{desc}" />
  <meta property="og:image" content="{og_img}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{title}" />
  <meta name="twitter:description" content="{desc}" />
  <meta name="twitter:image" content="{og_img}" />
  <style>{BASE_CSS}</style>
</head>
<body>
  <div class="wrap">
    <header>
      <a class="brand" href="../index.html"><span>●</span> FEDSPEND SIGNAL</a>
      <nav class="nav">
        <a href="../index.html">ARCHIVE</a>
        <a href="../digest.html">WEEKLY DIGEST</a>
        <a href="../rss.xml">RSS</a>
        <a class="nav-cta" href="{NEWSLETTER_URL}" target="_blank" rel="noopener">SUBSCRIBE FREE</a>
      </nav>
    </header>
    <article class="card">
      <img src="../cards/{slug}.png" alt="{html.escape(s['headline'])}" />
      <div class="card-body">
        <div class="pill">{html.escape(s['category'])} · SIGNAL {s['signal_score']}/100</div>
        <h1>{html.escape(s['headline'])}</h1>
        <div class="meta">AMOUNT: {format_usd(s['amount'])} · RECIPIENT: {html.escape(s['recipient'])} · AGENCY: {html.escape(s['sub_agency'] or s['agency'])} · SIGNED: {html.escape(s['start_date'])} · AWARD ID: {html.escape(s['award_id'])}</div>
        <div class="box"><strong>WHAT IT BUYS</strong>{html.escape(s['what_it_buys'])}</div>
        <div class="box amber"><strong>WHY IT MATTERS</strong>{html.escape(s['why_it_matters'])}</div>
        <div class="box"><strong>RAW U.S. TREASURY DESCRIPTION</strong>{html.escape(s['description'])}</div>
        <div class="actions">
          <a class="btn btn-primary" href="{official_url}" target="_blank" rel="noopener">VERIFY ON USASPENDING.GOV ↗</a>
          <a class="btn btn-ghost" href="../index.html">← BACK TO LIVE RADAR</a>
        </div>
      </div>
    </article>
    {newsletter_funnel_html()}
    {revenue_cta_html()}
    <footer>Automated public-domain intelligence sourced directly from U.S. Treasury api.usaspending.gov.</footer>
  </div>
</body>
</html>"""
        with open(os.path.join(SIGNALS_DIR, f"{slug}.html"), "w", encoding="utf-8") as f:
            f.write(page_html)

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
            <div class="meta">{format_usd(s['amount'])} · {html.escape(s['recipient'])} · SIGNED {html.escape(s['start_date'])}</div>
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
  <meta name="google-site-verification" content="{GSC_VERIFICATION}" />
  <title>FedSpend Signal — Daily U.S. Defense, Space &amp; AI Contract Radar</title>
  <meta name="description" content="Automated daily radar surfacing newly signed Pentagon, DARPA, NASA, and AI federal contracts directly from U.S. Treasury data." />
  <link rel="alternate" type="application/rss+xml" title="FedSpend Signal RSS" href="rss.xml" />
  <style>{BASE_CSS}</style>
</head>
<body>
  <div class="wrap">
    <header>
      <a class="brand" href="index.html"><span>●</span> FEDSPEND SIGNAL</a>
      <nav class="nav">
        <a href="digest.html">WEEKLY DIGEST</a>
        <a href="rss.xml">RSS</a>
        <a href="data.json">JSON</a>
        <a class="nav-cta" href="{NEWSLETTER_URL}" target="_blank" rel="noopener">SUBSCRIBE FREE</a>
      </nav>
    </header>
    <section class="stats">
      <div class="stat"><div class="stat-lbl">SIGNALS LOGGED</div><div class="stat-val">{len(signals)}</div></div>
      <div class="stat"><div class="stat-lbl">CONTRACTS SURFACED</div><div class="stat-val">{format_usd(total_usd)}</div></div>
      <div class="stat"><div class="stat-lbl">DATA SOURCE</div><div class="stat-val" style="font-size:1.05rem;padding-top:6px;">USASPENDING.GOV</div></div>
    </section>
    {newsletter_funnel_html()}
    {revenue_cta_html()}
    {''.join(cards_html)}
    <footer>Autonomous Follow-The-Money Signal Engine · Public Domain U.S. Treasury Data</footer>
  </div>
</body>
</html>"""

    with open(os.path.join(DOCS_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(index_html)

    build_digest_page(signals, base_url)
    build_seo_files(signals, base_url)


def build_seo_files(signals, base_url):
    from email.utils import format_datetime

    root_url = (base_url or NEWSLETTER_URL).rstrip("/")
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today_iso = now_utc.strftime("%Y-%m-%d")

    rss_items = []
    for s in signals[:25]:
        slug = s.get("slug", "")
        if not slug:
            continue
        link = f"{root_url}/signals/{slug}.html" if base_url else official_award_url(s)
        title_txt = f"{format_usd(s.get('amount', 0))} - {one_line(s.get('headline', slug))}"
        desc_txt = f"{one_line(s.get('recipient', ''))} | {one_line(s.get('sub_agency') or s.get('agency', ''))} - {one_line(s.get('what_it_buys', ''))}"
        dt = parse_date(s.get("start_date", ""))
        pub_dt = datetime.datetime(dt.year, dt.month, dt.day, 12, 0, tzinfo=datetime.timezone.utc) if dt else now_utc
        rss_items.append(
            f"    <item>\n"
            f"      <title>{html.escape(title_txt, quote=True)}</title>\n"
            f"      <link>{html.escape(link, quote=True)}</link>\n"
            f"      <guid isPermaLink=\"true\">{html.escape(link, quote=True)}</guid>\n"
            f"      <pubDate>{format_datetime(pub_dt)}</pubDate>\n"
            f"      <description>{html.escape(desc_txt, quote=True)}</description>\n"
            f"    </item>"
        )

    rss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n'
        '  <channel>\n'
        '    <title>FedSpend Signal</title>\n'
        f'    <link>{html.escape(root_url, quote=True)}</link>\n'
        '    <description>Daily U.S. Defense, Space, Cyber and AI federal contract receipts from USASpending.gov.</description>\n'
        '    <language>en-us</language>\n'
        f'    <lastBuildDate>{format_datetime(now_utc)}</lastBuildDate>\n'
        + "\n".join(rss_items)
        + '\n  </channel>\n</rss>\n'
    )
    with open(os.path.join(DOCS_DIR, "rss.xml"), "w", encoding="utf-8") as f:
        f.write(rss_xml)

    robots_lines = ["User-agent: *", "Allow: /"]
    if base_url:
        robots_lines.append(f"Sitemap: {root_url}/sitemap.xml")
    with open(os.path.join(DOCS_DIR, "robots.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(robots_lines) + "\n")

    if base_url:
        url_entries = [
            f"  <url><loc>{html.escape(root_url + '/', quote=True)}</loc><lastmod>{today_iso}</lastmod></url>",
            f"  <url><loc>{html.escape(root_url + '/digest.html', quote=True)}</loc><lastmod>{today_iso}</lastmod></url>",
        ]
        for s in signals:
            slug = s.get("slug", "")
            if not slug:
                continue
            dt = parse_date(s.get("start_date", ""))
            lm = dt.isoformat() if dt else today_iso
            url_entries.append(
                f"  <url><loc>{html.escape(root_url + '/signals/' + slug + '.html', quote=True)}</loc><lastmod>{lm}</lastmod></url>"
            )
        sitemap_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(url_entries)
            + '\n</urlset>\n'
        )
        with open(os.path.join(DOCS_DIR, "sitemap.xml"), "w", encoding="utf-8") as f:
            f.write(sitemap_xml)

    latest = signals[0] if signals else None
    aff_on = bool(globals().get("AFFILIATE_URL", "").strip() and globals().get("AFFILIATE_TEXT", "").strip())
    status_data = {
        "updated_utc": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "signals_count": len(signals),
        "rss_items": len(rss_items),
        "affiliate_active": aff_on,
        "latest_award_id": latest.get("award_id", "") if latest else "",
        "latest_amount": format_usd(latest.get("amount", 0)) if latest else "",
        "latest_signed_date": latest.get("start_date", "") if latest else "",
    }
    with open(os.path.join(DOCS_DIR, "build_status.json"), "w", encoding="utf-8") as f:
        json.dump(status_data, f, indent=2)

    if base_url:
        idx_key = "e4b7c9d2a1f84e60b3c5d7a9e2f1048b"
        with open(os.path.join(DOCS_DIR, f"{idx_key}.txt"), "w", encoding="utf-8") as f:
            f.write(idx_key)
        try:
            host = base_url.replace("https://", "").split("/")[0]
            urls = [f"{root_url}/", f"{root_url}/digest.html"]
            if latest and latest.get("slug"):
                urls.append(f"{root_url}/signals/{latest['slug']}.html")
            requests.post(
                "https://api.indexnow.org/indexnow",
                json={"host": host, "key": idx_key, "keyLocation": f"{root_url}/{idx_key}.txt", "urlList": urls},
                timeout=10,
            )
        except Exception:
            pass


def run_daily_build():
    os.makedirs(CARDS_DIR, exist_ok=True)
    os.makedirs(SIGNALS_DIR, exist_ok=True)

    archive = purge_legacy_entries(load_archive())
    seen_ids = {item["award_id"] for item in archive}
    recent_agencies = [item.get("agency", "") for item in archive[:3] if item.get("agency")]

    print("Fetching fresh newly-signed $1M+ federal contracts from api.usaspending.gov...")
    candidates = fetch_candidates(seen_ids, recent_agencies=recent_agencies)
    if not candidates:
        print("No unseen fresh candidates found today.")
        build_site(archive)
        return

    print(f"Found {len(candidates)} balanced unseen contracts. Sending to Gemini investigative filter...")
    ai_pick = pick_signal_with_gemini(candidates, recent_agencies=recent_agencies)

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
        "category": str(ai_pick.get("category", "DEFENSE / TECH"))[:38],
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

    print("Rebuilding live HTML archive, weekly digest, RSS feed, robots.txt, and sitemap...")
    build_site(archive)
    print(f"SUCCESS: Published {signal['award_id']} ({format_usd(signal['amount'])}, signed {signal['start_date']}) -> {signal['headline']}")


def main():
    run_daily_build()


if __name__ == "__main__":
    main()
