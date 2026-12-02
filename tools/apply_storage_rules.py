"""Apply the bucket's lifecycle (retention) and CORS rules from the code, so the bucket and the code never disagree.

Run it after changing permit_packets/retention.py or storage.UPLOAD_ORIGINS:

    CLOUDFLARE_API_TOKEN=... R2_ACCOUNT_ID=... R2_BUCKET=... python tools/apply_storage_rules.py

The token needs the "Workers R2 Storage: Edit" permission. Pass --check to compare the bucket with the code without
changing anything; it exits 1 when they differ.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from permit_packets.retention import lifecycle_rules  # noqa: E402
from permit_packets.storage import UPLOAD_ORIGINS  # noqa: E402

API = "https://api.cloudflare.com/client/v4"


def cors_rules() -> list[dict]:
    return [{
        "id": "browser-uploads",
        "allowed": {"origins": list(UPLOAD_ORIGINS), "methods": ["PUT"], "headers": ["content-type"]},
        "maxAgeSeconds": 3600,
    }]


def _request(client: httpx.Client, method: str, path: str, body: dict | None = None) -> dict:
    response = client.request(method, path, json=body)
    data = response.json()
    if response.status_code >= 400 or not data.get("success"):
        raise SystemExit(f"{method} {path} failed ({response.status_code}): {json.dumps(data.get('errors'))}")
    return data.get("result") or {}


def main() -> int:
    check = "--check" in sys.argv[1:]
    token, account, bucket = (os.environ.get(name, "").strip() for name in ("CLOUDFLARE_API_TOKEN", "R2_ACCOUNT_ID", "R2_BUCKET"))
    if not (token and account and bucket):
        raise SystemExit("Set CLOUDFLARE_API_TOKEN, R2_ACCOUNT_ID and R2_BUCKET")
    base = f"{API}/accounts/{account}/r2/buckets/{bucket}"
    with httpx.Client(base_url=base, headers={"Authorization": f"Bearer {token}"}, timeout=30) as client:
        wanted = {"lifecycle": lifecycle_rules(), "cors": cors_rules()}
        if check:
            current = {name: _request(client, "GET", f"/{name}").get("rules", []) for name in wanted}
            differ = [name for name in wanted if _normalized(current[name]) != _normalized(wanted[name])]
            print("in step" if not differ else "differs: " + ", ".join(differ))
            return 1 if differ else 0
        for name, rules in wanted.items():
            _request(client, "PUT", f"/{name}", {"rules": rules})
            print(f"applied {len(rules)} {name} rule(s) to {bucket}")
    return 0


def _normalized(rules: list[dict]) -> str:
    return json.dumps(sorted(rules, key=lambda rule: rule.get("id", "")), sort_keys=True)


if __name__ == "__main__":
    raise SystemExit(main())
