"""Refresh permit_packets/content_dates.json: run after changing any page's content, then commit the JSON.

    .venv/bin/python tools/update_content_dates.py
"""
import datetime
import json
import sys
from zoneinfo import ZoneInfo
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app as app_module  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from permit_packets import content_dates, seo  # noqa: E402


def main() -> int:
    client = TestClient(app_module.app)
    old = json.loads(content_dates.DATA_FILE.read_text(encoding="utf-8")) if content_dates.DATA_FILE.exists() else {}
    today = datetime.datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    new: dict = {}
    counts = {"unchanged": 0, "updated": 0, "added": 0}
    for entry in seo.PAGES.values():
        if not (entry.indexable and entry.sitemap in ("pages", "guides")):
            continue
        response = client.get(entry.path)
        if response.status_code != 200:
            print(f"GET {entry.path} returned {response.status_code}", file=sys.stderr)
            return 1
        digest = content_dates.fingerprint(response.text)
        prev = old.get(entry.path)
        if prev is None:
            new[entry.path] = {"sha256": digest, "date": today}
            counts["added"] += 1
        elif prev["sha256"] != digest:
            new[entry.path] = {"sha256": digest, "date": today}
            counts["updated"] += 1
        else:
            new[entry.path] = prev
            counts["unchanged"] += 1
    removed = len(set(old) - set(new))
    content_dates.DATA_FILE.write_text(json.dumps(new, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"unchanged {counts['unchanged']} / updated {counts['updated']} / added {counts['added']} / removed {removed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
