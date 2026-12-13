"""The agent's actions and the three ways a model can send them: tools, json, text."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Action:
    kind: str                  # "command" | "save" | "restore"
    command: str = ""
    intent: str = ""
    notes: str | None = None
    notebook: list[str] | None = None            # replace the whole list
    notebook_add: list[str] | None = None        # append without re-sending it
    notebook_drop: list[int | str] | None = None  # remove by number (as shown) or by a word
    subgoal: str | None = None
    slot: str = ""
    label: str | None = None     # the name the model gives a save, e.g. "before the well"
    call_id: str | None = None  # tool call id, when the model used native tools
    tool_name: str | None = None

    def describe(self) -> str:
        if self.kind == "command":
            return self.command
        return f"{self.kind.upper()} {self.slot}"


class ProtocolError(ValueError):
    """The model's reply could not be turned into an Action."""


# --------------------------------------------------------------------------- tool definitions

_COMMON = {
    "intent": {"type": "string", "description": "One short sentence: what you expect this to achieve."},
    "notes": {"type": "string", "description": "Optional. Your full updated notes (they replace the old notes). Omit to keep them."},
    "notebook": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Optional. Your notebook: up to 8 short items (reminders, facts worth keeping, "
                       "things to come back to). It replaces the old list, so copy forward what you "
                       "still need and drop what you don't. Omit to leave it unchanged.",
    },
    "notebookAdd": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Optional. Append these short items to the notebook. Refused if the page is "
                       "full (8 items) — drop something first.",
    },
    "notebookDrop": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Optional. Remove notebook items by their number in the NOTEBOOK block "
                       "('2'), or by a word that appears in the line. Fastest way to prune.",
    },
    "subgoal": {"type": "string", "description": "Optional. Your new current subgoal. Omit to keep it."},
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "game_command",
        "description": "Type one command into the game, exactly as a player would (e.g. 'open mailbox', 'n', 'take lamp').",
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string", "description": "The command to type."}, **_COMMON},
            "required": ["command", "intent"],
            "additionalProperties": False,
        },
    },
    {
        "name": "save_game",
        "description": "Save the game to a named slot (see SAVES in the state for what that costs).",
        "input_schema": {
            "type": "object",
            "properties": {
                "slot": {"type": "string", "description": "Slot letter: a, b or c."},
                "name": {"type": "string", "description": "Short name for this save, e.g. 'before the troll'. "
                                                          "It is how you will recognise the slot later."},
                **_COMMON,
            },
            "required": ["slot", "intent"],
            "additionalProperties": False,
        },
    },
    {
        "name": "restore_game",
        "description": "Go back to a saved slot. Use it after dying or getting stuck.",
        "input_schema": {
            "type": "object",
            "properties": {"slot": {"type": "string", "description": "Slot to restore."}, **_COMMON},
            "required": ["slot", "intent"],
            "additionalProperties": False,
        },
    },
]


def tools_for(saves_enabled: bool) -> list[dict[str, Any]]:
    return [t for t in TOOLS if saves_enabled or t["name"] == "game_command"]


def openai_tools(saves_enabled: bool) -> list[dict[str, Any]]:
    """The same tools in OpenAI / Ollama function format."""
    return [
        {"type": "function", "function": {"name": t["name"], "description": t["description"],
                                          "parameters": t["input_schema"]}}
        for t in tools_for(saves_enabled)
    ]


def action_from_tool(name: str, args: Any, call_id: str | None = None) -> Action:
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError as e:
            raise ProtocolError(f"tool arguments are not valid JSON: {e}") from e
    if not isinstance(args, dict):
        raise ProtocolError("tool arguments must be a JSON object")
    common: dict[str, Any] = dict(
        intent=_str(args.get("intent")),
        notes=_opt(args.get("notes")),
        notebook=_items(args.get("notebook")),
        notebook_add=_items(args.get("notebookAdd")),
        notebook_drop=_refs(args.get("notebookDrop")),
        subgoal=_opt(args.get("subgoal")),
        call_id=call_id,
        tool_name=name,
    )
    if name == "game_command":
        cmd = _str(args.get("command")).strip()
        if not cmd:
            raise ProtocolError("game_command needs a non-empty 'command'")
        return Action("command", command=_one_line(cmd), **common)
    if name in ("save_game", "restore_game"):
        slot = _str(args.get("slot")).strip()
        if not slot:
            raise ProtocolError(f"{name} needs a 'slot'")
        return Action("save" if name == "save_game" else "restore", slot=slot,
                      label=_one_line(_str(args.get("name") or args.get("label"))) or None,
                      **common)
    raise ProtocolError(f"unknown tool {name!r}")


# --------------------------------------------------------------------------- json protocol

JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "action": {"type": "string", "enum": ["command", "save", "restore"]},
        "command": {"type": "string"},
        "slot": {"type": "string"},
        "name": {"type": "string"},
        "intent": {"type": "string"},
        "notes": {"type": "string"},
        "notebook": {"type": "array", "items": {"type": "string"}},
        "notebookAdd": {"type": "array", "items": {"type": "string"}},
        "notebookDrop": {"type": "array", "items": {"type": "string"}},
        "subgoal": {"type": "string"},
    },
    "required": ["thought", "action", "command", "intent"],
}

JSON_INSTRUCTIONS = """\
Reply with exactly one JSON object and nothing else:
{"thought": "<your reasoning, brief>", "action": "command", "command": "<what to type>",
 "intent": "<one sentence: what you expect>", "notes": "<optional: full updated notes>",
 "subgoal": "<optional: new subgoal>", "notebook": ["<optional: short item>", "..."],
 "notebookAdd": ["<optional: item to append>"], "notebookDrop": ["<optional: number or word>"]}
To save or restore instead, set "action" to "save" or "restore", put the slot letter in "slot"
and leave "command" empty. A save takes an optional "name" — a few words for what you are about
to attempt ("before the well", "with the key") — which is how you will tell the slots apart later.
"notebook" replaces the whole list (up to 8 short items); "notebookAdd" appends without
re-sending it; "notebookDrop" removes by the number shown in NOTEBOOK, or by a word from the line.
Use add/drop for one-item changes — they cannot lose the lines you did not mention."""


def action_from_json(text: str) -> tuple[Action, str]:
    """Parse the json protocol. Returns (action, thought)."""
    obj = _find_json_object(text)
    if obj is None:
        raise ProtocolError("no JSON object found in the reply")
    kind = _str(obj.get("action") or "command").lower()
    thought = _str(obj.get("thought"))
    if kind in ("save", "restore"):
        return action_from_tool("save_game" if kind == "save" else "restore_game", obj), thought
    return action_from_tool("game_command", obj), thought


# --------------------------------------------------------------------------- text protocol

TEXT_INSTRUCTIONS = """\
Reply in this format (each label at the start of a line):
THOUGHT: <your reasoning, brief>
NOTES: <optional: full updated notes, may span several lines>
NOTEBOOK: <optional: short items separated by | — it replaces the list>
NOTEBOOK-ADD: <optional: items separated by | to append>
NOTEBOOK-DROP: <optional: numbers or words separated by | to remove>
SUBGOAL: <optional: new subgoal>
INTENT: <one sentence: what you expect>
COMMAND: <exactly what to type into the game>
To save or restore instead of a command, write SAVE: <slot> | <name> or RESTORE: <slot> in place
of COMMAND. The name is optional and is how you will tell the slots apart later."""

_LABELS = ("THOUGHT", "NOTES", "NOTEBOOK-ADD", "NOTEBOOK-DROP", "NOTEBOOK", "SUBGOAL",
           "INTENT", "COMMAND", "SAVE", "RESTORE")
_LABEL_RE = re.compile(r"^\s*[*_#]*\s*(" + "|".join(_LABELS) + r")\s*[*_]*\s*:\s*[*_]*\s*", re.I | re.M)


def action_from_text(text: str) -> tuple[Action, str]:
    """Lenient parser for the text protocol. Returns (action, thought)."""
    fields: dict[str, str] = {}
    matches = list(_LABEL_RE.finditer(text))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        fields[m.group(1).upper()] = text[m.end():end].strip()
    thought = fields.get("THOUGHT", "")
    common: dict[str, Any] = dict(intent=fields.get("INTENT", ""), notes=fields.get("NOTES") or None,
                                  notebook=_items(fields.get("NOTEBOOK")),
                                  notebook_add=_items(fields.get("NOTEBOOK-ADD")),
                                  notebook_drop=_refs(fields.get("NOTEBOOK-DROP")),
                                  subgoal=fields.get("SUBGOAL") or None)
    for kind in ("SAVE", "RESTORE"):
        if fields.get(kind):
            slot, _, label = _one_line(fields[kind]).partition("|")
            return Action(kind.lower(), slot=slot.strip(), label=label.strip() or None, **common), thought
    cmd = fields.get("COMMAND", "")
    if not cmd:
        # Last resort: a final line like "> open door"
        m = re.findall(r"^\s*>\s*(\S.*)$", text, re.M)
        if m:
            cmd = m[-1]
    cmd = _one_line(cmd).strip("`\"' ")
    if not cmd:
        raise ProtocolError("no COMMAND: line found in the reply")
    return Action("command", command=cmd, **common), thought or text.split("COMMAND")[0].strip()


# --------------------------------------------------------------------------- <think> splitting

_THINK_BLOCK = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.I | re.S)


def strip_thinking(text: str) -> str:
    """Remove <think>…</think> from reply text, and an unterminated trailing block.

    Reasoning is streamed to the watcher as Thinking events but is never history: it is the largest
    part of a reply and the least useful thing to pay context for twice.
    """
    if not text:
        return text
    out = _THINK_BLOCK.sub("", text)
    open_tag = ThinkSplitter.OPEN.search(out)
    if open_tag:
        out = out[:open_tag.start()]
    return out.strip()


class ThinkSplitter:
    """Separates <think>...</think> (and <thinking>) from streamed text, chunk by chunk."""

    OPEN = re.compile(r"<think(?:ing)?>", re.I)
    CLOSE = re.compile(r"</think(?:ing)?>", re.I)

    def __init__(self) -> None:
        self.inside = False
        self.buf = ""

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        """Return [(kind, text)] with kind 'thinking' or 'text'."""
        self.buf += chunk
        out: list[tuple[str, str]] = []
        while self.buf:
            pat = self.CLOSE if self.inside else self.OPEN
            m = pat.search(self.buf)
            if m:
                if m.start():
                    out.append(("thinking" if self.inside else "text", self.buf[: m.start()]))
                self.buf = self.buf[m.end():]
                self.inside = not self.inside
                continue
            # Hold back a possible partial tag at the end.
            cut = self.buf.rfind("<")
            if cut != -1 and len(self.buf) - cut < 12:
                emit, self.buf = self.buf[:cut], self.buf[cut:]
            else:
                emit, self.buf = self.buf, ""
            if emit:
                out.append(("thinking" if self.inside else "text", emit))
            break
        return out

    def flush(self) -> list[tuple[str, str]]:
        rest, self.buf = self.buf, ""
        return [("thinking" if self.inside else "text", rest)] if rest else []


# --------------------------------------------------------------------------- helpers

def _str(v: Any) -> str:
    return "" if v is None else str(v)


def _opt(v: Any) -> str | None:
    s = _str(v).strip()
    return s or None


def _items(v: Any) -> list[str] | None:
    """A notebook list from a model that may send an array, a pipe-separated string, or nothing."""
    if v is None:
        return None
    if isinstance(v, str):
        parts = re.split(r"\s*\|\s*|\n", v)
        return [p for p in (p.strip(" -•\t") for p in parts) if p]
    if isinstance(v, (list, tuple)):
        return [str(p) for p in v if str(p).strip()]
    return None


def _refs(v: Any) -> list[int | str] | None:
    """Notebook removals: numbers as shown in the block, or words from the line."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return [int(v)]
    if isinstance(v, str):
        if "|" in v or "\n" in v:
            return _refs([p.strip() for p in re.split(r"\s*\|\s*|\n", v) if p.strip()])
        v = [v.strip()]
    if isinstance(v, (list, tuple)):
        out: list[int | str] = []
        for item in v:
            text = str(item).strip()
            if not text:
                continue
            out.append(int(text) if text.lstrip("-").isdigit() else text)
        return out
    return None


def _one_line(s: str) -> str:
    for line in s.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _find_json_object(text: str) -> dict | None:
    text = ThinkSplitter.CLOSE.split(text)[-1] if ThinkSplitter.CLOSE.search(text) else text
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.M)
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(text[i:])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return None


@dataclass
class ProtocolStats:
    failures: int = 0
    by_protocol: dict[str, int] = field(default_factory=dict)
    downgrades: list[str] = field(default_factory=list)
