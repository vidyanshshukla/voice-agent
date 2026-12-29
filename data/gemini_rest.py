import json
import os
import urllib.error
import urllib.request

_GEMINI_CALL_COUNT = 0


def _api_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")


def generate_gemini(
    prompt: str,
    *,
    model: str | None = None,
    json_mode: bool = False,
    timeout: int = 10,
) -> str | None:
    global _GEMINI_CALL_COUNT
    key = _api_key()
    if not key:
        return None

    model_name = (
        model or os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite"
    ).removeprefix("models/")

    _GEMINI_CALL_COUNT += 1
    print(f"[GEMINI #{_GEMINI_CALL_COUNT}] model={model_name} len={len(prompt)}")

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent?key={key}"
    )

    payload: dict = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1},
    }
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip()
    except (urllib.error.URLError, KeyError, IndexError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"[WARN] generate_gemini failed/timed out ({timeout}s): {exc}")
        return None


def embed_gemini(
    text: str,
    *,
    model: str = "gemini-embedding-001",
    timeout: int = 10,
) -> list[float] | None:
    key = _api_key()
    if not key:
        return None

    model_name = (
        os.environ.get("GEMINI_EMBED_MODEL") or model
    ).removeprefix("models/")
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:embedContent?key={key}"
    )
    payload = {
        "model": f"models/{model_name}",
        "content": {"parts": [{"text": text}]},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["embedding"]["values"]
    except (urllib.error.URLError, KeyError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"[WARN] embed_gemini failed/timed out ({timeout}s): {exc}")
        return None