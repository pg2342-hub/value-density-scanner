"""A stand-in for the Anthropic client that answers from the labels, with chosen mistakes."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace


class FakeClient:
    def __init__(self, answers: dict[str, dict], default: dict | None = None):
        self.answers = answers
        self.default = default or {"needs_review": True}
        self.messages = self
        self.calls = 0

    def create(self, model, max_tokens, messages):
        self.calls += 1
        prompt = messages[0]["content"]
        m = re.search(r'"id": "([^"]+)"', prompt)
        ans = self.answers.get(m.group(1)) if m else None
        text = json.dumps(ans if ans is not None else self.default)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=3000, output_tokens=120),
            model=model,
        )
