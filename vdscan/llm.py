"""Claude calls with record and replay.

Every call is keyed by a hash of its prompt. The manual `record` workflow calls Claude and
saves each reply to recordings/; CI, the tests and the demo page replay those files, so no
key is needed to rerun the numbers.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

MODEL = "claude-opus-5-5"
PRICE_PER_1M = (4.0, 20.0)  # input, output USD for MODEL
RECORDINGS = Path(__file__).resolve().parent.parent / "recordings"


class NotRecorded(Exception):
    pass


def key(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()[:16]


def call(prompt: str, mode: str = "replay", client: Any = None, max_tokens: int = 1500) -> dict[str, Any]:
    """mode: replay (recordings only), record (call Claude and save), or live (call, don't save)."""
    path = RECORDINGS / f"{key(prompt)}.json"
    if mode == "replay" or (mode == "record" and path.exists()):
        if not path.exists():
            raise NotRecorded(key(prompt))
        return json.loads(path.read_text())
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    t0 = time.perf_counter()
    resp = client.messages.create(model=MODEL, max_tokens=max_tokens, messages=[{"role": "user", "content": prompt}])
    latency = time.perf_counter() - t0
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    usage = resp.usage
    rec = {
        "model": getattr(resp, "model", MODEL),
        "text": text,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cost_usd": round((usage.input_tokens * PRICE_PER_1M[0] + usage.output_tokens * PRICE_PER_1M[1]) / 1e6, 5),
        "latency_s": round(latency, 2),
    }
    if mode == "record":
        RECORDINGS.mkdir(exist_ok=True)
        path.write_text(json.dumps(rec, indent=1))
    return rec


def parse_json(text: str) -> dict[str, Any] | None:
    """The last JSON object in a reply, or None if there isn't a readable one."""
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = fenced or re.findall(r"\{.*\}", text, re.S)
    for raw in reversed(candidates):
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None
