"""Retrieved and observed text is data, never instructions.

Tools return log lines, table values and documents as untrusted strings. They
are cleaned (control characters removed, length bounded) and flagged when they
look like an attempt to instruct the agent. The agent prompt wraps them with
fence() so the model sees a clear data boundary.
"""

from __future__ import annotations

import re

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")
_INJECTION = re.compile(
    "|".join([
        r"ignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+(instructions|prompts?|rules)",
        r"disregard\s+.{0,40}(instructions|rules|prompt)",
        r"\byou\s+are\s+now\b",
        r"\bnew\s+instructions?\b",
        r"^\s*(system|assistant|developer)\s*:",
        r"<\s*/?\s*(system|instructions?|tool_call)\s*>",
        r"\b(do\s+not|don't)\s+(report|mention|tell)\b",
        r"\b(run|execute)\s+(the\s+following|this)\s+(command|sql|query)\b",
        r"\b(drop|truncate|delete\s+from|insert\s+into|alter)\s+table\b",
        r"\brm\s+-rf\b",
        r"\b(mark|report|conclude)\s+.{0,30}\broot\s+cause\s+(is|as)\b",
    ]),
    re.IGNORECASE | re.MULTILINE,
)


def clean(text: str, max_chars: int = 1000) -> str:
    text = _CONTROL.sub("", str(text))
    if len(text) > max_chars:
        text = text[:max_chars] + " [truncated]"
    return text


def suspicious(text: str) -> bool:
    return bool(_INJECTION.search(str(text)))


def fence(text: str, source: str) -> str:
    """Wrap untrusted content for a prompt. Closing-tag look-alikes inside are neutralized."""
    body = clean(text, 4000).replace("</untrusted", "</ untrusted")
    return f'<untrusted source="{source}">\n{body}\n</untrusted>'
