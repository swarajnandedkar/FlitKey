from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Sequence

from .models import Snippet, normalize_hotkey

MAX_IMPORT_FILE_SIZE = 2 * 1024 * 1024  # 2MB
MAX_SNIPPET_COUNT = 1000
MAX_LABEL_LENGTH = 255
MAX_KEYWORD_LENGTH = 100
MAX_EXPANSION_LENGTH = 50_000


def _coerce_str(value: object, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value
    return str(value)


def _unquote_yaml_scalar(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def sanitize_snippet(snippet: Snippet) -> Snippet:
    """Clamp string fields to safe bounds."""
    snippet.label = (snippet.label or "").strip()[:MAX_LABEL_LENGTH]
    if snippet.keyword:
        snippet.keyword = snippet.keyword[:MAX_KEYWORD_LENGTH]
    if snippet.expansion_text:
        snippet.expansion_text = snippet.expansion_text[:MAX_EXPANSION_LENGTH]
    return snippet


def parse_espanso_yaml(content: str) -> list[Snippet]:
    """Parse Espanso YML/YAML configuration files."""
    snippets: list[Snippet] = []

    # Try PyYAML if installed
    try:
        import yaml
    except ImportError:
        yaml = None  # type: ignore[assignment]

    if yaml is not None:
        try:
            data = yaml.safe_load(content)
        except yaml.YAMLError:
            data = None
        if isinstance(data, dict):
            matches = data.get("matches", [])
            if isinstance(matches, list):
                for item in matches:
                    if not isinstance(item, dict):
                        continue
                    raw_replace = item.get("replace")
                    if raw_replace is None:
                        raw_replace = item.get("form")
                    replace_text = _coerce_str(raw_replace)
                    label = _coerce_str(item.get("label")).strip()

                    # Single trigger
                    trigger = item.get("trigger")
                    if trigger is not None and not isinstance(trigger, (dict, list)):
                        trg_str = _coerce_str(trigger)
                        if trg_str:
                            lbl = label or f"Espanso: {trg_str}"
                            snippets.append(
                                Snippet(label=lbl, trigger_type="keyword", keyword=trg_str, expansion_text=replace_text)
                            )

                    # Multiple triggers
                    triggers = item.get("triggers")
                    if isinstance(triggers, list):
                        for trg in triggers:
                            if trg is not None and not isinstance(trg, (dict, list)):
                                trg_str = _coerce_str(trg)
                                if trg_str:
                                    lbl = label or f"Espanso: {trg_str}"
                                    snippets.append(
                                        Snippet(
                                            label=lbl,
                                            trigger_type="keyword",
                                            keyword=trg_str,
                                            expansion_text=replace_text,
                                        )
                                    )
                if snippets:
                    return snippets

    # Built-in lightweight fallback parser for Espanso YAML
    current_trigger: str | None = None
    current_triggers: list[str] = []
    current_replace: str | None = None
    current_label: str | None = None

    match_indent: int | None = None
    in_block_replace = False
    block_style = "|"
    replace_key_indent = 0
    block_indent: int | None = None
    block_lines: list[str] = []
    in_triggers_list = False
    triggers_indent = 0
    skip_section_indent: int | None = None

    def finalize_block_replace() -> None:
        nonlocal current_replace, in_block_replace, block_indent, block_lines
        while block_lines and block_lines[-1] == "":
            block_lines.pop()
        joiner = " " if block_style.startswith(">") else "\n"
        current_replace = joiner.join(block_lines)
        in_block_replace = False
        block_indent = None
        block_lines = []

    def flush_current() -> None:
        nonlocal current_trigger, current_triggers, current_replace, current_label
        exp = current_replace or ""
        if current_trigger and exp:
            lbl = current_label or f"Espanso: {current_trigger}"
            snippets.append(Snippet(label=lbl, trigger_type="keyword", keyword=current_trigger, expansion_text=exp))
        elif current_triggers and exp:
            for trg in current_triggers:
                lbl = current_label or f"Espanso: {trg}"
                snippets.append(Snippet(label=lbl, trigger_type="keyword", keyword=trg, expansion_text=exp))
        current_trigger = None
        current_triggers = []
        current_replace = None
        current_label = None

    for line in content.splitlines():
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()

        if in_block_replace:
            if not stripped:
                if block_indent is not None:
                    block_lines.append("")
                continue
            if block_indent is None:
                if indent > replace_key_indent:
                    block_indent = indent
                    block_lines.append(line[block_indent:])
                    continue
                finalize_block_replace()
            elif indent >= block_indent:
                block_lines.append(line[block_indent:])
                continue
            else:
                finalize_block_replace()

        if not stripped or stripped.startswith("#"):
            continue

        if skip_section_indent is not None:
            if indent > skip_section_indent:
                continue
            skip_section_indent = None

        if in_triggers_list:
            if stripped.startswith("- ") and indent >= triggers_indent:
                trg = _unquote_yaml_scalar(stripped[2:])
                if trg:
                    current_triggers.append(trg)
                continue
            in_triggers_list = False

        if stripped == "matches:":
            match_indent = None
            continue

        on_dash_line = False
        if stripped.startswith("- ") and (match_indent is None or indent <= match_indent):
            flush_current()
            match_indent = indent
            on_dash_line = True
            stripped = stripped[2:].strip()

        effective_indent = indent + 2 if on_dash_line else indent

        # Parse key-value pairs
        if ":" in stripped:
            key, _, raw_val = stripped.partition(":")
            key = key.strip()
            raw_val_stripped = raw_val.strip()

            if key == "vars":
                skip_section_indent = effective_indent
                continue
            if key == "trigger":
                current_trigger = _unquote_yaml_scalar(raw_val_stripped)
            elif key == "label":
                current_label = _unquote_yaml_scalar(raw_val_stripped)
            elif key in ("replace", "form") and (key == "replace" or current_replace is None):
                if raw_val_stripped in ("|", "|-", "|+", ">", ">-", ">+"):
                    in_block_replace = True
                    block_style = raw_val_stripped
                    replace_key_indent = effective_indent
                    block_indent = None
                    block_lines = []
                else:
                    current_replace = _unquote_yaml_scalar(raw_val_stripped)
            elif key == "triggers":
                if raw_val_stripped.startswith("[") and raw_val_stripped.endswith("]"):
                    items = [
                        _unquote_yaml_scalar(x)
                        for x in raw_val_stripped[1:-1].split(",")
                        if _unquote_yaml_scalar(x)
                    ]
                    current_triggers = items
                elif not raw_val_stripped:
                    in_triggers_list = True
                    triggers_indent = effective_indent
            elif not raw_val_stripped:
                skip_section_indent = effective_indent

    if in_block_replace:
        finalize_block_replace()
    flush_current()
    return snippets


def parse_autohotkey(content: str) -> list[Snippet]:
    """Parse AutoHotkey (.ahk) script files for hotstrings and hotkeys."""
    snippets: list[Snippet] = []

    # Match AHK Hotstrings like :*:keyword::expansion or ::keyword::expansion
    # Options can be :*:, ::, :C:, :B0:, etc.
    hotstring_pattern = re.compile(r"^:(?P<opts>[^:]*):(?P<trigger>[^:]+)::(?P<replace>.*)$")
    
    # Match AHK Hotkeys like ^!a::Send, text
    hotkey_pattern = re.compile(r"^(?P<hk>[^:]+)::\s*(?:Send(?:Input|Play|Event)?\s*,?\s*)?(?P<replace>.*)$")

    lines = content.splitlines()
    in_multiline = False
    ml_trigger = ""
    ml_type = "keyword"
    ml_lines: list[str] = []

    for line in lines:
        stripped = line.strip()

        if in_multiline:
            if stripped.lower() in ("return", "}"):
                exp = "\n".join(ml_lines)
                label = f"AHK: {ml_trigger}"
                if ml_type == "keyword":
                    snippets.append(Snippet(label=label, trigger_type="keyword", keyword=ml_trigger, expansion_text=exp))
                else:
                    snippets.append(Snippet(label=label, trigger_type="hotkey", hotkey=ml_trigger, expansion_text=exp))
                in_multiline = False
                ml_lines = []
            elif stripped == "{" and not ml_lines:
                # Skip lone opening brace of a block started on the next line.
                pass
            else:
                # Strip Send commands if present
                clean_line = re.sub(r"^\s*Send(?:Input|Play|Event)?\s*,?\s*", "", line)
                ml_lines.append(clean_line)
            continue

        if not stripped or stripped.startswith(";") or stripped.startswith("//"):
            continue

        # Try Hotstring
        hs_match = hotstring_pattern.match(stripped)
        if hs_match:
            trigger = hs_match.group("trigger").strip()
            replace = hs_match.group("replace").strip()
            if replace and replace != "{":
                snippets.append(Snippet(label=f"AHK: {trigger}", trigger_type="keyword", keyword=trigger, expansion_text=replace))
            else:
                # Multi-line hotstring block (empty body or brace-opened block)
                in_multiline = True
                ml_trigger = trigger
                ml_type = "keyword"
                ml_lines = []
            continue

        # Try Hotkey
        hk_match = hotkey_pattern.match(stripped)
        if hk_match:
            hk = _convert_ahk_hotkey(hk_match.group("hk").strip())
            if not hk:
                continue
            replace = hk_match.group("replace").strip()
            if replace and replace != "{":
                snippets.append(Snippet(label=f"AHK: {hk}", trigger_type="hotkey", hotkey=hk, expansion_text=replace))
            else:
                in_multiline = True
                ml_trigger = hk
                ml_type = "hotkey"
                ml_lines = []
            continue

    return snippets


def _convert_ahk_hotkey(ahk_hk: str) -> str:
    """Convert AHK hotkey symbols (^!+a) to FlitKey format (Ctrl+Alt+Shift+A)."""
    raw = ahk_hk.strip()
    if not raw:
        return ""
    mod_map = {"^": "Ctrl", "!": "Alt", "+": "Shift", "#": "Win"}
    ignored_prefixes = {"<", ">", "*", "~", "$"}
    mods: list[str] = []
    idx = 0
    while idx < len(raw) - 1:
        ch = raw[idx]
        if ch in mod_map:
            mods.append(mod_map[ch])
            idx += 1
        elif ch in ignored_prefixes:
            idx += 1
        else:
            break
    key = raw[idx:].strip()
    if not key:
        return ""
    combined = "+".join(mods + [key]) if mods else key
    return normalize_hotkey(combined)


def parse_csv_tsv(content: str, delimiter: str = ",") -> list[Snippet]:
    """Parse CSV or TSV files containing label/trigger/expansion rows."""
    snippets: list[Snippet] = []
    reader = csv.reader(content.splitlines(), delimiter=delimiter)
    for row in reader:
        if not row or all(not cell.strip() for cell in row):
            continue

        # Skip header if present
        first = row[0].strip().lower()
        if first in ("label", "trigger", "keyword", "shortcut", "name"):
            continue

        if len(row) == 1:
            continue
        elif len(row) == 2:
            trigger = row[0].strip()
            expansion = row[1].strip()
            label = f"Import: {trigger}"
            snippets.append(Snippet(label=label, trigger_type="keyword", keyword=trigger, expansion_text=expansion))
        else:
            label = row[0].strip()
            trigger = row[1].strip()
            expansion = row[2].strip()
            snippets.append(Snippet(label=label, trigger_type="keyword", keyword=trigger, expansion_text=expansion))
    return snippets


def parse_json_snippets(content: str) -> list[Snippet]:
    """Parse JSON format (FlitKey export or generic list of snippet objects)."""
    snippets: list[Snippet] = []
    try:
        data = json.loads(content)
        items = data.get("snippets") if isinstance(data, dict) else data
        if isinstance(items, list):
            for item in items[:MAX_SNIPPET_COUNT]:
                if isinstance(item, dict) and ("keyword" in item or "hotkey" in item or "trigger" in item):
                    raw_kw = item.get("keyword") if item.get("keyword") is not None else item.get("trigger")
                    kw = _coerce_str(raw_kw)
                    hk = _coerce_str(item.get("hotkey"))
                    if not (kw or hk):
                        continue
                    raw_tt = item.get("trigger_type")
                    if raw_tt in ("keyword", "hotkey"):
                        tt = raw_tt
                    else:
                        tt = "hotkey" if (hk and not kw) else "keyword"
                    raw_exp = item.get("expansion_text")
                    if raw_exp is None:
                        raw_exp = item.get("expansion")
                    if raw_exp is None:
                        raw_exp = item.get("text")
                    exp = _coerce_str(raw_exp)
                    lbl = _coerce_str(item.get("label")).strip() or f"Import: {kw or hk}"
                    enabled = bool(item.get("enabled", True))
                    word_boundary = bool(item.get("word_boundary", False)) if tt == "keyword" else False
                    snippets.append(
                        Snippet(
                            label=lbl,
                            trigger_type=tt,  # type: ignore[arg-type]
                            keyword=kw,
                            hotkey=hk,
                            expansion_text=exp,
                            enabled=enabled,
                            word_boundary=word_boundary,
                        )
                    )
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return snippets


def import_snippets_from_file(file_path: Path) -> list[Snippet]:
    """Detect file type by extension or content and parse snippets with size & count limits."""
    if file_path.stat().st_size > MAX_IMPORT_FILE_SIZE:
        raise ValueError(
            f"File size ({file_path.stat().st_size} bytes) exceeds maximum limit of {MAX_IMPORT_FILE_SIZE} bytes."
        )

    text = file_path.read_text(encoding="utf-8", errors="replace")
    ext = file_path.suffix.lower()

    if ext in (".yml", ".yaml"):
        raw = parse_espanso_yaml(text)
    elif ext == ".ahk":
        raw = parse_autohotkey(text)
    elif ext == ".csv":
        raw = parse_csv_tsv(text, delimiter=",")
    elif ext == ".tsv":
        raw = parse_csv_tsv(text, delimiter="\t")
    elif ext == ".json":
        raw = parse_json_snippets(text)
    else:
        # Autodetect by content
        if "matches:" in text:
            raw = parse_espanso_yaml(text)
        elif "::" in text:
            raw = parse_autohotkey(text)
        elif text.strip().startswith("{") or text.strip().startswith("["):
            raw = parse_json_snippets(text)
        else:
            raw = parse_csv_tsv(text, delimiter="," if "," in text else "\t")

    return [sanitize_snippet(s) for s in raw[:MAX_SNIPPET_COUNT]]
