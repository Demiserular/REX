import json
import os
import pathlib
import sys
import urllib.error
import urllib.request


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _load_dotenv_fallback(dotenv_path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not dotenv_path.exists():
        return values

    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'").strip()
            if k and v:
                values[k] = v
    except Exception:
        return values

    return values


def main() -> int:
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    dotenv = _load_dotenv_fallback(repo_root / ".env")

    base_url = (_env("FANOUT_URL") or dotenv.get("FANOUT_URL") or "http://127.0.0.1:8099").rstrip("/")
    api_key = _env("GEMINI_API_KEY") or dotenv.get("GEMINI_API_KEY", "")

    if not api_key:
        print(
            "ERROR: GEMINI_API_KEY is not set.\n"
            "Set GEMINI_API_KEY in your shell, or add it to recursion/.env (this script will read recursion/.env without extra deps)."
        )
        return 2

    req_payload = {
        "request_id": "smoke-1",
        "deadline_ms": 30000,
        "calls": [
            {
                "call_id": "c1",
                "model": "google/gemini-2.0-flash",
                "prompt": "Return exactly the word: ping",
                "max_tokens": 16,
                "temperature": 0,
            }
        ],
    }

    req_bytes = json.dumps(req_payload).encode("utf-8")
    req = urllib.request.Request(
        url=f"{base_url}/fanout",
        data=req_bytes,
        headers={
            "Content-Type": "application/json",
            "X-Gemini-Key": api_key,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            print(f"HTTP {resp.status}")
            print(body)
            return 0 if resp.status == 200 else 1
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else str(e)
        print(f"HTTP ERROR {e.code}")
        print(body)
        return 1
    except Exception as e:
        print(f"ERROR: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
