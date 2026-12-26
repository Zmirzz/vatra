"""The small language a model writes. One action per line, so each line can run the moment it arrives."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

VERBS = {"open", "focus", "close", "minimize", "maximize", "click", "doubleclick", "rightclick", "type", "press", "scroll", "drag", "turn", "hover", "wait",
         "expect", "mark", "draw", "write", "erase", "undo", "look", "goal", "say", "ask", "ignore", "done"}
ALIASES = {"dblclick": "doubleclick", "double_click": "doubleclick", "right_click": "rightclick", "key": "press",
           "hotkey": "press", "launch": "open", "activate": "focus", "screenshot": "look", "answer": "done",
           "finish": "done", "point": "mark", "sketch": "draw", "clear": "erase", "minimise": "minimize", "maximise": "maximize", "quit": "close",
           "exit": "close", "move": "hover", "mousemove": "hover"}
_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|#(\d+)|(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)|(=+|[^\s"#=]+|\S)')
_ROLES = {"button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radio", "slider", "spinner",
          "tab", "treeitem", "cell", "document", "text", "image", "header", "seen", "taskbar", "minimize", "maximize", "close"}
_PLACES = re.compile(r"\b(?:(top|bottom|upper|lower)[\s-]*(left|right)|(top|bottom|left|right|middle|cent(?:er|re)|lowest|highest|upper|lower)|(task[\s-]?bar|dock))\b", re.I)


SHAPES = {"circle": "circle", "loop": "circle", "ellipse": "circle", "oval": "circle", "ring": "circle", "box": "box", "rectangle": "box",
          "rect": "box", "square": "box", "underline": "underline", "highlight": "highlight", "cross": "cross", "x": "cross", "tick": "tick",
          "check": "tick", "checkmark": "tick", "arrow": "arrow", "line": "line", "path": "path", "stroke": "path", "polyline": "path",
          "curve": "path"}
COLOURS = {"orange", "red", "blue", "green", "yellow", "pink", "purple", "white", "black", "cyan"}
SIZES = {"big": 1.7, "bigger": 1.7, "large": 1.7, "thick": 1.7, "thicker": 1.7, "huge": 2.6, "small": 0.7, "thin": 0.6}


class BadLine(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    """What to act on: a listed control (#4), a control by name ("Save"), or a point (x,y)."""
    id: int | None = None
    name: str | None = None
    role: str | None = None
    point: tuple[float, float] | None = None
    near: str = ""                       # which of several with that name: the one next to these words

    def __str__(self) -> str:
        if self.id is not None:
            return f"#{self.id}"
        if self.role == "dot":
            return f"{self.name} dot {self.point[0]:g},{self.point[1]:g}"
        if self.point:
            return f"{self.point[0]:g},{self.point[1]:g}"
        return (f"{self.role} " if self.role else "") + f'"{self.name}"' + (f' by "{self.near}"' if self.near else "")


@dataclass(frozen=True)
class Action:
    verb: str
    target: Target | None = None
    target2: Target | None = None
    text: str = ""
    amount: int = 0
    words: tuple[str, ...] = field(default=())
    raw: str = ""
    shape: str = ""                      # for drawings, with their colour, thickness and corner points
    colour: str = ""
    size: float = 1.0
    points: tuple = field(default=())
    more: tuple = field(default=())      # further targets, for one click on each


def place_named(words: str) -> str:
    """"the bottom left corner" is "bottom left". Empty when it names no place on the screen."""
    m = _PLACES.search(words)
    if not m:
        return ""
    same = {"upper": "top", "highest": "top", "lower": "bottom", "lowest": "bottom", "center": "middle", "centre": "middle"}
    name = lambda word: same.get(word.lower(), word.lower())
    return "taskbar" if m[4] else f"{name(m[1])} {name(m[2])}" if m[1] else name(m[3])


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s)


def _tokens(rest: str) -> list[tuple[str, object]]:
    out: list[tuple[str, object]] = []
    for m in _TOKEN.finditer(rest):
        quoted, cid, x, y, word = m.groups()
        if quoted is not None:
            out.append(("str", _unescape(quoted)))
        elif cid is not None:
            out.append(("id", int(cid)))
        elif x is not None:
            out.append(("point", (float(x), float(y))))
        else:
            out.append(("word", word))
    return out


def _target(tokens: list, verb: str) -> Target:
    """Take one target off the front of the token list."""
    while tokens and tokens[0][0] == "word" and tokens[0][1].lower() in ("on", "in", "into", "at", "the", "to", "->"):
        tokens.pop(0)
    role = None
    # orange dot 370,605: the nearest small thing of that colour
    if len(tokens) > 2 and tokens[0][0] == "word" and tokens[0][1].lower() in COLOURS and tokens[1][0] == "word" and tokens[1][1].lower() in ("dot", "pin", "marker"):
        near = next((t for t in tokens[2:] if t[0] == "point"), None)
        if near is None:
            raise BadLine("a dot needs a position near it, such as orange dot 370,605")
        colour = tokens[0][1].lower()
        del tokens[:tokens.index(near) + 1]
        return Target(name=colour, role="dot", point=near[1])
    if len(tokens) > 1 and tokens[0][0] == "word" and tokens[0][1].lower() in _ROLES and tokens[1][0] == "str":
        role = tokens.pop(0)[1].lower()
    if not tokens or tokens[0][0] == "word":
        raise BadLine(f'{verb} needs a target such as #4, "Save" or 640,360')
    kind, value = tokens.pop(0)
    near = ""
    if kind == "str" and len(tokens) > 1 and tokens[0][0] == "word" and tokens[0][1].lower() in ("by", "near", "beside", "for") and tokens[1][0] == "str":
        near = tokens[1][1]                  # click "Add to cart" by "Oat milk"
        del tokens[:2]
    return Target(id=value) if kind == "id" else Target(point=value) if kind == "point" else Target(name=value, role=role, near=near)


def _drawing(verb: str, rest: str, raw: str) -> Action:
    """mark #12 "Click here" | draw circle #4 "words" red big | draw arrow 100,200 -> #5 | draw path 1,2 3,4 5,6 | write 500,300 "Hi" blue"""
    tokens = _tokens(re.sub(r"(?<=\d)\s*->\s*", " -> ", rest))
    shape, colour, size, kept = "", "", 1.0, []
    for n, (kind, value) in enumerate(tokens):
        word = str(value).lower().strip(",.") if kind == "word" else ""
        role = word in _ROLES and n + 1 < len(tokens) and tokens[n + 1][0] == "str"
        if word in SHAPES and not shape and verb == "draw":
            shape = SHAPES[word]
        elif word in COLOURS:
            colour = word
        elif word in SIZES:
            size = SIZES[word]
        elif kind != "word" or role:
            kept.append((kind, value))   # words such as "a", "around", "from", "to" say nothing new
    places, points, text = [], [], ""
    needed = 2 if shape in ("arrow", "line") or any(t == ("word", "->") for t in tokens) else 1
    while kept:
        kind, value = kept[0]
        named = kind == "str" and (bool(text) if verb == "write" else len(places) < needed)   # draw circle "Save" "words"
        if kind == "str" and not named:
            text = value
            kept.pop(0)
            continue
        if kind == "point":
            points.append(value)
        places.append(_target(kept, verb))
    if verb == "write":
        if not text:
            raise BadLine('write needs quoted text, such as write 500,300 "Hello"')
        return Action("draw", target=places[0] if places else None, text=str(text)[:300], raw=raw, shape="text", colour=colour, size=size)
    if verb == "mark":
        if not places:
            raise BadLine('mark needs a target such as #4, "Save" or 640,360')
        return Action(verb, target=places[0], text=str(text)[:200], raw=raw, shape="circle", colour=colour, size=size)
    shape = shape or ("path" if len(points) > 2 else "circle")
    if shape == "path" and len(points) < 2 or shape in ("arrow", "line") and len(places) < 2 or not places:
        raise BadLine({"path": "draw path needs at least two points, such as 100,200 150,180 200,220",
                       "arrow": "draw arrow needs a start and an end, such as 100,200 -> #5",
                       "line": "draw line needs a start and an end, such as 100,200 -> 300,200"}.get(shape, "draw needs a target or an area, such as #4 or 100,100 -> 300,200"))
    return Action(verb, target=places[0], target2=places[1] if len(places) > 1 else None, text=str(text)[:200], raw=raw, shape=shape,
                  colour=colour, size=size, points=tuple(points) if shape == "path" else ())


def parse(line: str) -> Action | None:
    """Returns None for blank lines and chatter such as code fences."""
    raw = line.strip()
    text = re.sub(r"^(?:[-*]|\d+[.)])\s+", "", raw).strip("`").strip()
    if not text or text.startswith(("//", "# ")) or raw.startswith("```"):
        return None
    head, _, rest = text.partition(" ")
    verb = head.lower().rstrip(":")
    verb = ALIASES.get(verb, verb)
    if verb in SHAPES and verb != "x":           # circle #4 | underline "Total"
        verb, rest = "draw", f"{verb} {rest}"
    if verb not in VERBS:
        raise BadLine(f"unknown action {head!r}")
    if verb in ("draw", "write", "mark"):
        return _drawing(verb, rest, raw)
    tokens = _tokens(rest)

    if verb in ("goal", "say", "ask", "done", "open", "focus"):
        words = tokens[0][1] if len(tokens) == 1 and tokens[0][0] == "str" else rest.strip().strip('"')
        if verb != "done" and not words:
            raise BadLine(f"{verb} needs text")
        return Action(verb, text=str(words), raw=raw)
    if verb in ("close", "minimize", "maximize"):  # close "Brave" | close | minimize all
        tab = re.match(r"(?:(?:the|this|current)\s+)?tab\b\s*(.*)$", rest.strip(), re.I)
        if tab and verb == "close":            # close tab | close tab "YouTube"
            return Action(verb, text=tab[1].strip().strip('"'), words=("tab",), raw=raw)
        words = str(tokens[0][1]) if tokens and tokens[0][0] == "str" else rest.strip().strip('"')
        words = re.sub(r"^window\s+", "", words)
        return Action(verb, text="" if words.lower() in ("it", "this", "that", "window", "this window") else words, raw=raw)
    if verb in ("look", "erase", "undo", "ignore"):
        return Action(verb, raw=raw)
    if verb == "hover":                      # hover taskbar | hover bottom left | hover left 200 | hover #4 slowly
        slow = 1 if any(t[0] == "word" and t[1].lower() in ("slow", "slowly") for t in tokens) else 0
        tokens = [t for t in tokens if not (t[0] == "word" and t[1].lower() in ("slow", "slowly"))]
        bare = bool(tokens) and all(t[0] == "word" for t in tokens)
        place = place_named(rest) if bare or len(tokens) == 1 and tokens[0][0] == "str" and _PLACES.fullmatch(tokens[0][1].strip()) else ""
        number = next((int(t[1]) for t in tokens if t[0] == "word" and t[1].isdigit()), 0) if bare else 0
        if number and place in ("left", "right", "top", "bottom", "") and (m := re.search(r"\b(left|right|up|down)\b", rest, re.I)):
            return Action(verb, target=Target(name=m[1].lower(), role="by"), amount=number, raw=raw)
        if place:
            return Action(verb, target=Target(name=place, role="place"), amount=slow, raw=raw)
        return Action(verb, target=_target(tokens, verb), amount=slow, raw=raw)
    if verb in ("click", "doubleclick", "rightclick"):
        first = _target(tokens, verb)
        rest_ids = [t for t in tokens if t[0] != "word"]
        many = verb == "click" and first.id is not None and rest_ids and all(t[0] == "id" for t in rest_ids)     # click #7 #4 #9
        return Action(verb, target=first, more=tuple(Target(id=t[1]) for t in rest_ids) if many else (), raw=raw)
    if verb == "type":
        strings = [i for i, t in enumerate(tokens) if t[0] == "str"]
        if not strings:
            raise BadLine('type needs quoted text, such as type #3 "hello"')
        # type "text" | type #3 "text" | type "Field" "text" | type "text" into #3
        last = strings[-1]
        after = [t for t in tokens[last + 1:] if t[0] in ("id", "point")]
        if after:
            return Action(verb, target=_target(after, verb), text=tokens[last][1], raw=raw)
        if any(t[0] == "word" and t[1].lower() in ("into", "in") for t in tokens) and len(strings) == 2:
            field_tokens = tokens[strings[0] + 1:]
            return Action(verb, target=_target(field_tokens, verb), text=tokens[strings[0]][1], raw=raw)
        before = tokens[:last]
        return Action(verb, target=_target(before, verb) if before else None, text=tokens[last][1], raw=raw)
    if verb == "press":
        combo = tokens[0][1] if len(tokens) == 1 and tokens[0][0] == "str" else rest.strip().strip('"')
        times = re.search(r"\s+x?(\d+)(?:\s+times)?$", str(combo))
        count = int(times.group(1)) if times else 1
        combo = str(combo)[: times.start()] if times else str(combo)
        from .hands import parse_combo
        try:
            parse_combo(combo.replace(" ", ""))
        except ValueError as e:
            raise BadLine(str(e)) from None
        return Action(verb, text=combo.replace(" ", ""), amount=max(1, min(count, 50)), raw=raw)
    if verb == "scroll":
        words = [t[1].lower() for t in tokens if t[0] == "word"]
        direction = next((x for x in words if x in ("up", "down", "left", "right")), None)
        if not direction:
            raise BadLine("scroll needs up, down, left or right")
        number = next((int(x) for x in words if x.isdigit()), 5)
        rest_tokens = [t for t in tokens if t[0] in ("id", "point", "str")]
        return Action(verb, target=_target(rest_tokens, verb) if rest_tokens else None, text=direction,
                      amount=max(1, min(number, 50)), raw=raw)
    if verb == "turn":                       # turn east 2 | turn the globe west
        words = [t[1].lower() for t in tokens if t[0] == "word"]
        same = {"right": "east", "left": "west", "up": "north", "down": "south"}
        direction = next((same.get(x, x) for x in words if x in same or x in same.values()), None)
        if not direction:
            raise BadLine("turn needs east, west, north or south")
        number = next((int(x) for x in words if x.isdigit()), 1)
        return Action(verb, text=direction, amount=max(1, min(number, 8)), raw=raw)
    if verb == "drag":
        first = _target(tokens, verb)
        return Action(verb, target=first, target2=_target(tokens, verb), raw=raw)
    if verb == "wait":
        if tokens and tokens[0][0] == "str":
            longest = next((int(t[1]) for t in tokens[1:] if t[0] == "word" and t[1].isdigit()), 0)   # wait "Finished" 30
            return Action(verb, text=tokens[0][1], amount=min(longest, 120), raw=raw)
        number = re.search(r"\d+(?:\.\d+)?", rest)
        value = float(number.group()) if number else 500
        ms = value * 1000 if value <= 20 and "ms" not in rest else value
        return Action(verb, amount=int(min(ms, 20000)), raw=raw)
    # expect window "Save As" | expect gone "Loading" | expect #3 = "text" | expect "Saved"
    words = tuple(t[1].lower() for t in tokens if t[0] == "word")
    if "window" in words[:1] or "gone" in words[:1]:
        value = next((t[1] for t in tokens if t[0] == "str"), None)
        if value is None:
            raise BadLine(f"expect {words[0]} needs quoted text")
        return Action(verb, text=value, words=(words[0],), raw=raw)
    if any("!" in x for x in words):
        raise BadLine('expect has no "not equal"; use expect gone "old text"')
    if any(x in ("=", "==", "is", "contains") for x in words):
        value = tokens[-1][1] if tokens[-1][0] == "str" else None
        if value is None:
            raise BadLine("expect needs quoted text after =")
        return Action(verb, target=_target(tokens, verb), text=value, words=("value",), raw=raw)
    value = next((t[1] for t in tokens if t[0] == "str"), None)
    if value is None:
        raise BadLine('expect needs quoted text, such as expect "Saved"')
    quoted = [t[1] for t in tokens if t[0] == "str"]
    if len(quoted) > 1:                          # expect "Review" by "Thursday"
        return Action(verb, target=Target(name=quoted[1]), text=value, words=("beside",), raw=raw)
    return Action(verb, text=value, words=("text",), raw=raw)
