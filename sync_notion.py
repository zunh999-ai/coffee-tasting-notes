from datetime import datetime, timezone
import json, os, urllib.request

TOKEN = os.environ["NOTION_TOKEN"]
DB_ID = os.environ.get("NOTION_DATABASE_ID", "438357285452806aa3fedeb3841e127d").replace("-", "")
HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}

def prop_text(p):
    if not p: return ""
    t = p.get("type")
    if t in ("title", "rich_text"):
        return "".join(x.get("plain_text", "") for x in p.get(t, [])).strip()
    if t == "select":
        return (p.get("select") or {}).get("name", "").strip()
    if t == "multi_select":
        return ",".join(x.get("name", "") for x in p.get("multi_select", []))
    if t == "date":
        return (p.get("date") or {}).get("start", "")[:10]
    if t == "number":
        v = p.get("number")
        return "" if v is None else str(v)
    return ""

def prop_bool(p): return bool(p and p.get("checkbox"))
    
def fetch_all():
    rows, cursor = [], None
    while True:
        body = {"page_size": 100}
        if cursor: body["start_cursor"] = cursor
        req = urllib.request.Request(
            f"https://api.notion.com/v1/databases/{DB_ID}/query",
            data=json.dumps(body).encode("utf-8"),
            headers=HEADERS,
            method="POST",
        )
        with urllib.request.urlopen(req) as res:
            data = json.loads(res.read().decode("utf-8"))
        rows.extend(data.get("results", []))
        if not data.get("has_more"): break
        cursor = data.get("next_cursor")
    return rows

def main():
    items = []
    for row in fetch_all():
        pr = row.get("properties", {})
        fl_raw = prop_text(pr.get("향미 노트"))
        flavors = [s.strip() for s in fl_raw.split(",") if s.strip()]
        items.append({
            "n": prop_text(pr.get("원두명")),
            "d": prop_text(pr.get("시음일")),
            "r": prop_text(pr.get("로스터리")),
            "o": prop_text(pr.get("원산지")),
            "p": prop_text(pr.get("가공방식")),
            "rt": prop_text(pr.get("배전도")),
            "b": prop_text(pr.get("추출 방식")),
            "f": flavors,
            "ac": prop_text(pr.get("산미")),
            "sw": prop_text(pr.get("단맛")),
            "bd": prop_text(pr.get("바디감")),
            "sc": prop_text(pr.get("총점")),
            "m": prop_text(pr.get("메모")),
"fav": prop_bool(pr.get("인생커피")),
        })
    items.sort(key=lambda x: x["d"], reverse=True)
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump({"updated_at": datetime.now(timezone.utc).isoformat(), "notes": items}, f, ensure_ascii=False, indent=2)
    print(f"Synced {len(items)} notes to data.json")

if __name__ == "__main__":
    main()
