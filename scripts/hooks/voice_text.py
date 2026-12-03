#!/usr/bin/env python3
"""Turn a Claude reply (Markdown) into a short, speakable summary.

Stdlib only so the Stop hook can run it with any python3. Reads the reply on
stdin and prints the text to speak (empty output means "say nothing").
"""

from __future__ import annotations

import re
import sys

detailsSuffix = "Details are on screen."
fencePattern = re.compile(r"```.*?(```|\Z)", re.DOTALL)
urlPattern = re.compile(r"https?://\S+?(?=[.,;:!?)]*(?:\s|$))")
mdLinkPattern = re.compile(r"\[([^\]]+)\]\([^)]+\)")
inlineCodePattern = re.compile(r"`([^`\n]+)`")
pathPattern = re.compile(r"(?<![\w.])(?:~|\.{1,2})?(?:/?[\w.@-]+)+/([\w.@-]+)")
sentencePattern = re.compile(r"(?<=[.!?])\s+")


def speakInline(code: str) -> str:
    """Keeps short identifiers, reduces paths to their base name, and drops long snippets."""
    if "/" in code:
        return code.rstrip("/").rsplit("/", 1)[-1]
    if len(code) <= 40 and " " not in code.strip():
        return code
    return ""


def toSpeech(markdown: str, maxChars: int = 350, maxSentences: int = 3) -> str:
    """Returns at most `maxSentences` sentences of plain text, flagging when detail was dropped."""
    if not markdown or not markdown.strip():
        return ""
    dropped = False
    text = markdown

    if fencePattern.search(text):
        dropped = True
        text = fencePattern.sub(" ", text)

    keptLines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            dropped = True
            continue
        if re.match(r"^(diff --git|@@|[+-]{3} )", stripped):
            dropped = True
            continue
        stripped = re.sub(r"^#{1,6}\s*", "", stripped)
        stripped = re.sub(r"^([-*+]|\d+[.)])\s+", "", stripped)
        if stripped:
            # Bullet and heading lines become their own sentences.
            keptLines.append(stripped if re.search(r"[.!?:]$", stripped) else stripped + ".")
    text = " ".join(keptLines)

    text = mdLinkPattern.sub(r"\1", text)
    if urlPattern.search(text):
        dropped = True
        text = urlPattern.sub("a link", text)
    text = inlineCodePattern.sub(lambda m: speakInline(m.group(1)), text)
    text = pathPattern.sub(lambda m: m.group(1), text)
    text = re.sub(r"[*_~>#]+", "", text)
    text = re.sub(r"\s+([.,!?;:])", r"\1", text)
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text or not re.search(r"[A-Za-z]", text):
        return detailsSuffix if dropped else ""

    sentences = [s for s in sentencePattern.split(text) if s.strip()]
    spoken: list[str] = []
    for sentence in sentences[:maxSentences]:
        if spoken and len(" ".join(spoken + [sentence])) > maxChars:
            break
        spoken.append(sentence)
    if len(spoken) < len(sentences):
        dropped = True
    result = " ".join(spoken)
    if len(result) > maxChars:
        result = result[:maxChars].rsplit(" ", 1)[0].rstrip(",;:") + "."
        dropped = True
    if dropped:
        result = f"{result} {detailsSuffix}"
    return result


if __name__ == "__main__":
    try:
        sys.stdout.write(toSpeech(sys.stdin.read()))
    except Exception as error:  # never break the hook; say nothing instead
        sys.stderr.write(f"voice_text: {error}\n")
        sys.exit(0)
