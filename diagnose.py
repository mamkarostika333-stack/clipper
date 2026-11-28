from dotenv import load_dotenv

load_dotenv()
import json
import os
import urllib.error
import urllib.request

KEY = os.environ["GEMINI_API_KEY"]
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"

BODIES = [
    ("input as string", {"model": MODEL, "input": "hi"}),
    ("input as list", {"model": MODEL, "input": [{"type": "text", "text": "hi"}]}),
]

AUTHS = [
    ("header", lambda req: req.add_header("x-goog-api-key", KEY)),
    ("url param", lambda req: None),
]


def run(url: str, body: dict, use_header: bool, label: str) -> None:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    if use_header:
        req.add_header("x-goog-api-key", KEY)
    else:
        url = f"{url}?key={KEY}"
    req.add_header("User-Agent", "clipper/1.0")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            print(f"[{label}] STATUS {resp.status}")
            print(resp.read()[:600].decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        print(f"[{label}] STATUS {e.code}")
        print(e.read()[:600].decode("utf-8", "ignore"))
    except Exception as e:
        print(f"[{label}] FAILED: {e}")
    print("-" * 60)


for body_label, body in BODIES:
    for auth_label, _ in AUTHS:
        run(URL, body, auth_label == "header", f"{body_label} + {auth_label}")

print("GET models list:")
try:
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models?key={KEY}",
        headers={"User-Agent": "clipper/1.0"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode())
        for m in data.get("models", [])[:30]:
            print("  ", m.get("name"))
except urllib.error.HTTPError as e:
    print("  STATUS", e.code, e.read()[:300].decode("utf-8", "ignore"))
