import json
import os
from pathlib import Path


class Unreadable(Exception):
    pass


def _rows(path):
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        raise Unreadable("a transcript is missing")
    lines = raw.split("\n")
    rows = []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            if index == len(lines) - 1:
                continue
            raise Unreadable("a transcript line could not be read")
    return rows


def said(path):
    texts = []
    for row in _rows(path):
        if not isinstance(row, dict) or row.get("type") != "assistant" or row.get("isSidechain"):
            continue
        content = (row.get("message") or {}).get("content")
        if isinstance(content, str):
            texts.append((row.get("timestamp"), content))
            continue
        for part in content or []:
            if isinstance(part, dict) and part.get("type") == "text":
                texts.append((row.get("timestamp"), part.get("text") or ""))
    return texts


def _models_in(path):
    found = set()
    for row in _rows(path):
        if not isinstance(row, dict) or row.get("type") != "assistant":
            continue
        model = (row.get("message") or {}).get("model")
        if model == "<synthetic>":
            continue
        found.add(model if isinstance(model, str) and model else "unknown")
    return found


def models(transcript, session_id):
    if not transcript or not os.path.isfile(transcript):
        raise Unreadable("the transcript of session %s is missing" % session_id)
    found = _models_in(transcript)
    subagents = Path(transcript).with_suffix("") / "subagents"
    for child in sorted(subagents.glob("**/*.jsonl")):
        found |= _models_in(child)
    return found
