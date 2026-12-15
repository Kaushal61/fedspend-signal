import datetime
import json
import os
import sys
import requests

DATA_FILE = "docs/data.json"
NEWSLETTER_URL = "https://fedspendsignal.beehiiv.com/"


def get_base_url():
    repo_full = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if "/" in repo_full:
        owner, repo = repo_full.split("/", 1)
        return f"https://{owner.lower()}.github.io/{repo}"
    return ""


def main():
    handle = os.environ.get("BSKY_HANDLE", "").strip().lstrip("@")
    password = os.environ.get("BSKY_APP_PASSWORD", "").strip()
    if not handle or not password:
        print("BSKY_ERROR: BSKY_HANDLE or BSKY_APP_PASSWORD secret missing.")
        sys.exit(1)

    if not os.path.exists(DATA_FILE):
        print("No data.json found; skipping.")
        return

    with open(DATA_FILE, "r", encoding="utf-8") as f:
        archive = json.load(f)
    if not archive:
        return

    latest = archive[0]
    if latest.get("bsky_posted"):
        print(f"Already posted {latest['award_id']} to Bluesky.")
        return

    # 1. Login via AT Protocol (100% free)
    s_resp = requests.post(
        "https://bsky.social/xrpc/com.atproto.server.createSession",
        json={"identifier": handle, "password": password},
        timeout=30,
    )
    if s_resp.status_code != 200:
        print(f"BSKY_LOGIN_ERROR HTTP {s_resp.status_code}: {s_resp.text[:300]}")
        sys.exit(1)

    session = s_resp.json()
    jwt = session["accessJwt"]
    did = session["did"]
    pds = "https://bsky.social"
    for svc in session.get("didDoc", {}).get("service", []):
        if svc.get("id") == "#atproto_pds" and svc.get("serviceEndpoint"):
            pds = svc["serviceEndpoint"].rstrip("/")
            break

    # 2. Upload Receipt Card PNG
    card_path = os.path.join("docs", "cards", f"{latest['slug']}.png")
    embed = None
    if os.path.exists(card_path):
        with open(card_path, "rb") as img_f:
            img_bytes = img_f.read()
        u_resp = requests.post(
            f"{pds}/xrpc/com.atproto.repo.uploadBlob",
            headers={"Authorization": f"Bearer {jwt}", "Content-Type": "image/png"},
            data=img_bytes,
            timeout=45,
        )
        if u_resp.status_code == 200:
            embed = {
                "$type": "app.bsky.embed.images",
                "images": [{
                    "alt": f"{latest['headline']} ({latest['recipient']})",
                    "image": u_resp.json()["blob"],
                    "aspectRatio": {"width": 1200, "height": 675},
                }],
            }
        else:
            print(f"Image upload warning HTTP {u_resp.status_code}: {u_resp.text[:200]}")

    # 3. Build post text (strict <= 300 chars) + clickable link & hashtag facets
    base_url = get_base_url()
    signal_url = f"{base_url}/signals/{latest['slug']}.html" if base_url else NEWSLETTER_URL
    blob_txt = f"{latest.get('category', '')} {latest.get('agency', '')} {latest.get('headline', '')}".lower()
    words = blob_txt.replace("/", " ").split()
    if any(k in blob_txt for k in ("space", "nasa", "satellite", "orbit")):
        tags = ["Space", "DefenseTech", "OSINT"]
    elif any(k in blob_txt for k in ("cyber", "electronic warfare")):
        tags = ["Cybersecurity", "DefenseTech", "OSINT"]
    elif "ai" in words or any(k in blob_txt for k in ("autonomous", "drone", "robot")):
        tags = ["AI", "DefenseTech", "OSINT"]
    else:
        tags = ["DefenseTech", "OSINT", "GovTech"]

    link_prefix = "\n\nReceipt: "
    tag_str = "\n\n" + " ".join(f"#{t}" for t in tags)
    max_body = max(60, 295 - len(link_prefix) - len(signal_url) - len(tag_str))
    body = (latest.get("x_post") or latest["headline"]).strip()
    if len(body) > max_body:
        body = body[: max_body - 3].rstrip() + "..."

    post_text = f"{body}{link_prefix}{signal_url}{tag_str}"
    start_byte = len((body + link_prefix).encode("utf-8"))
    end_byte = start_byte + len(signal_url.encode("utf-8"))
    facets = [{
        "index": {"byteStart": start_byte, "byteEnd": end_byte},
        "features": [{"$type": "app.bsky.richtext.facet#link", "uri": signal_url}],
    }]
    cursor = end_byte + 2
    for t in tags:
        t_bytes = len(f"#{t}".encode("utf-8"))
        facets.append({
            "index": {"byteStart": cursor, "byteEnd": cursor + t_bytes},
            "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": t}],
        })
        cursor += t_bytes + 1

    record = {
        "$type": "app.bsky.feed.post",
        "text": post_text,
        "createdAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "facets": facets,
    }
    if embed:
        record["embed"] = embed

    p_resp = requests.post(
        f"{pds}/xrpc/com.atproto.repo.createRecord",
        headers={"Authorization": f"Bearer {jwt}", "Content-Type": "application/json"},
        json={"repo": did, "collection": "app.bsky.feed.post", "record": record},
        timeout=30,
    )
    if p_resp.status_code != 200:
        print(f"BSKY_POST_ERROR HTTP {p_resp.status_code}: {p_resp.text[:300]}")
        sys.exit(1)

    latest["bsky_posted"] = True
    latest["bsky_uri"] = p_resp.json().get("uri", "")
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(archive, f, indent=2)
    print(f"SUCCESS: Auto-posted Receipt Card to Bluesky -> {latest['bsky_uri']}")


if __name__ == "__main__":
    main()
