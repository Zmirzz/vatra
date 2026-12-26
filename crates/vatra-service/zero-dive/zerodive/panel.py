"""The card that a right-click on the bar opens: the model that thinks, the one that writes down speech, and the other settings."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import font as tkfont

from . import models, natural
from .look import BACK, KEY, NEXT, TICK, font, on_canvas
from .models import CONFIG, EARS, PC_EARS, PROVIDERS, SPEECH, TITLES, ModelError, Offer, provider_of
from .system import MAC, PC, desktop

BG, PLATE, OVER, INK, DIM, FAINT = "#585858", "#484848", "#6b6b6b", "#ffffff", "#d2d2d2", "#b0b0b0"
BLUE, DARK, BAD = "#92c7f9", "#13202c", "#ffb4b4"
NAMES = {"none": "Off", "minimal": "Minimal", "low": "Low", "medium": "Medium", "high": "High", "xhigh": "X-high", "max": "Max"}
SHORT = {**NAMES, "minimal": "Min", "medium": "Med"}
LOCAL = ("ollama", "lmstudio", "pc")


class Panel:
    def __init__(self, app):
        self.app, self.shown, self.page = app, False, ""
        self.high = 0                       # what the page needs, for the card around it
        self.note, self.bad = "", False     # the line under the thinking efforts
        self.trying = ""                    # the model that is being tried out
        self.ears_note, self.ears_bad = "", False      # the line under the transcription model
        self.voice_note, self.voice_bad = "", False    # the line under the voices
        self.ears = False                   # the pages are about the transcription model
        self.provider = ""                  # the one whose models are listed
        self.offers: dict[tuple, list[Offer]] = {}     # by what they are for and the provider
        self.focused = False                # the card has had the keyboard, so losing it means a click elsewhere
        self.turn = 0                       # answers for a page that is gone are ignored
        self.art: dict = {}
        self.keys = False                   # it was opened with the keyboard, and gives the keyboard back
        self.items: list[tuple] = []        # what can be chosen on this page: (canvas, tag, action, light, its words)
        self.at: dict[str, str] = {}        # which one the arrow keys are on, for each page
        self.fresh = False                  # a page that has not been read out yet
        self.heading = self.about = ""
        self.sought, self.counting = "", None
        px = self.px = lambda n: round(n * app.unit)
        self.wide = app.card_wide - 2 * px(7)
        self.frame = tk.Frame(app.card, bg=BG)
        look = dict(bg=BG, highlightthickness=0, bd=0, width=self.wide)
        self.head, self.body = tk.Canvas(self.frame, height=1, **look), tk.Canvas(self.frame, height=1, yscrollincrement=1, **look)
        self.head.pack(side="top", fill="x")
        self.body.pack(side="top", fill="both", expand=True)
        self.field = tk.Entry(self.head, bg=PLATE, fg=INK, insertbackground=INK, relief="flat", bd=0, highlightthickness=0, font=font(px(14)))
        self.field.bind("<KeyRelease>", self._typed)
        for key, step in (("<Down>", 1), ("<Up>", -1), ("<Tab>", 1), ("<Shift-Tab>", -1)):
            app.card.bind(key, lambda _e, s=step: self._move(s))
        app.card.bind("<Return>", self._enter)
        app.card.bind("<space>", lambda e: None if e.widget is self.field else self._enter())
        app.card.bind("<Escape>", self._escaped)
        app.card.bind("<MouseWheel>", self._wheel)
        if MAC and tk.TkVersion >= 8.7:     # two fingers on a trackpad are an event of their own there
            app.card.bind("<TouchpadScroll>", self._two_fingers)
        self.fonts = {name: tkfont.Font(root=app.root, font=font(px(size), bold)) for name, size, bold in
                      (("text", 14, False), ("bold", 14, True), ("small", 12, False))}

    # --- open and close -------------------------------------------------------------------
    def toggle(self) -> None:
        self.close() if self.shown else self.open()

    def open(self, keys: bool = False) -> None:
        self.shown, self.focused, self.keys = True, False, keys       # from now on a running task waits
        self.at.clear()
        self.app._show_part()
        self.main()
        self.app._reachable()
        self.app._show_status()
        self.app.card.focus_force()
        if MAC or keys:
            desktop.take_keyboard(self.app.parts[1])
        model = self.app.model
        if model and model.levels is None and not self.trying:      # OpenRouter knows the efforts of each model
            self._load(model.provider, self._learned)

    def close(self) -> None:
        if not self.shown:
            return
        self.app._give_back()               # before the task goes on
        if self.keys:
            self.app._return_keyboard()     # while the card is still there; afterwards Windows picks a window itself
        self.shown, self.page = False, ""
        self.turn += 1
        self.field.delete(0, "end")
        self.app._show_part()
        self.app._reachable()
        self.app._settings_closed()

    # --- with the keyboard ------------------------------------------------------------------
    def _choices(self) -> list[tuple]:
        return sorted(self.items, key=lambda i: i[0] is self.head)       # Back and the key come last

    def _here(self) -> tuple | None:
        tag = self.at.get(self.page)
        return next((i for i in self.items if i[1] == tag), None)

    def _move(self, step: int) -> str | None:
        """The arrow keys and Tab light up one choice after the other."""
        if not (self.shown and self.app.screen_reader):
            return None
        found, here = self._choices(), self._here()
        if found:
            n = found.index(here) + step if here else 0 if step > 0 else -1
            if here:
                here[3](False)
            self.at[self.page] = found[n % len(found)][1]
            self._light()
            self.app._announce(f"{self._words()}, {n % len(found) + 1} of {len(found)}")
        return "break"

    def _light(self) -> None:
        """Show where the arrow keys are, and scroll there."""
        here = self._here()
        if not here:
            return
        here[3](True)
        if here[0] is self.body and self.length > self.view:
            _, top, _, end = self.body.bbox(here[1])
            seen = self.body.canvasy(0)
            if top < seen or end > seen + self.view:
                self.body.yview_moveto(max(0, top - self.view / 2) / self.length)
                self._thumb()

    def _words(self) -> str:
        here = self._here()
        return here[4] if here else ""

    def _enter(self, _event=None) -> str | None:
        """Enter or the space bar chooses what is lit up; otherwise Enter takes what was typed."""
        if not self.shown:
            return None
        here, page = self._here(), self.page
        if here:
            here[2]()
            if self.shown and self.page == page:       # a switch: say what it is now
                self.app._announce(self._words())
        elif page in ("models", "key"):
            self._entered()
        return "break"

    def _escaped(self, _event) -> None:
        if self.shown:
            if self.app.agent:
                self.app.agent.hands.ignore_esc()      # it must not stop the task as well
            self.back()

    def back(self) -> None:
        if self.page == "main":
            self.close()
        elif self.page in ("providers", "voices", "mic"):
            self.main()
        else:
            self.providers(self.ears)

    def _learned(self, offers: list[Offer]) -> None:
        model = self.app.model
        offer = next((o for o in offers if model and o.id == model.name), None)
        if offer:
            model.levels, model.title, model.most = offer.levels or [], offer.title, offer.most
        if self.page == "main":
            self.main()

    # --- drawing ----------------------------------------------------------------------------
    def _plate(self, c: tk.Canvas, x, y, w, h, radius, colour, tag="") -> int:
        return c.create_image(x, y, anchor="nw", image=self._on(w, h, radius, colour, BG), tags=tag)

    def _short(self, text: str, room: int, font: str = "text") -> str:
        measure = self.fonts[font].measure
        if measure(text) <= room:
            return text
        while text and measure(text + "\u2026") > room:
            text = text[:-1]
        return text.rstrip() + "\u2026"

    def _press(self, c: tk.Canvas, tag: str, action, normal=None, words: str = "") -> None:
        """Lights up under the mouse, and does something on a click. `normal` is what lights up: (item, its image, the bright one)."""
        def look(inside: bool):
            c.configure(cursor="hand2" if inside else "")
            if normal:
                c.itemconfigure(normal[0], image=normal[2 if inside else 1], state="normal")
        def light(on: bool):
            if normal:
                c.itemconfigure(normal[0], image=normal[2 if on else 1], state="normal")
        self.items.append((c, tag, action, light, words))
        c.tag_bind(tag, "<Enter>", lambda _e: look(True))
        c.tag_bind(tag, "<Leave>", lambda _e: look(False))
        c.tag_bind(tag, "<ButtonRelease-1>", lambda _e: (c.configure(cursor=""), action()))

    def _row(self, c: tk.Canvas, y: int, tag: str, title: str, action, value: str = "", under: str = "", mark: str = "", on: str = BG) -> int:
        """A line to click: what it is on the left, its value or a sign on the right, and maybe a smaller line under it."""
        px, h = self.px, self.px(46 if under else 34)
        look = lambda colour: self._on(self.wide - px(8), h, px(9), colour, on)
        plate = c.create_image(px(4), y, anchor="nw", image=look(on), tags=tag)
        right = self.wide - px(14)
        if mark:
            on_canvas(c, right, y + h / 2, mark, px(12), BLUE if mark == TICK else FAINT, anchor="e", tags=tag)
            right -= px(20)
        room = right - px(14)
        if value:
            shown = self._short(value, room - self.fonts["text"].measure(title) - px(14))
            c.create_text(right, y + h / 2, anchor="e", text=shown, fill=DIM, font=self.fonts["text"], tags=tag)
            room -= self.fonts["text"].measure(shown) + px(10)
        c.create_text(px(14), y + (px(15) if under else h / 2), anchor="w", text=self._short(title, room), fill=INK, font=self.fonts["text"], tags=tag)
        if under:
            c.create_text(px(14), y + px(32), anchor="w", text=self._short(under, room, "small"), fill=FAINT, font=self.fonts["small"], tags=tag)
        self._press(c, tag, action, (plate, look(on), look(OVER)), ", ".join(x for x in ("Transcription model" if tag == "ears-model" else title, value, under, "chosen" if mark == TICK else "") if x))
        return y + h

    def _on(self, w, h, radius, colour, ground):
        """A rounded shape on that background, drawn once and kept."""
        look = (w, h, radius, colour, ground)
        if look not in self.art:
            self.art[look] = self.app._plate(*look)
        return self.art[look]

    def _begin(self, page: str) -> None:
        if page != self.page or page in ("models", "key"):
            self.fresh, self.heading, self.about = True, "", ""
            if page in ("models", "key"):
                self.at.pop(page, None)
        self.page = page
        self.turn += 1
        self.items.clear()
        self.sought = ""
        if self.shown and self.app.root.focus_get() is self.field:
            self.app.card.focus_set()              # the arrow keys and Enter must not go to a field that is gone
        for c in (self.head, self.body):
            c.delete("all")
            c.configure(cursor="")
        self.field.delete(0, "end")
        self.field.configure(show="")

    def _end(self, head: int, body: int, most: int = 372) -> None:
        """Give both parts their height. A long list scrolls."""
        self.length, self.view = body, min(body, self.px(most) - head)
        self.head.configure(height=max(1, head))
        self.body.configure(height=self.view, scrollregion=(0, 0, self.wide, max(body, self.view)))
        self.body.yview_moveto(0)
        self._thumb()
        self.high = head + self.view
        self.app._fit()
        self._light()
        if self.fresh and self.shown:
            self.fresh = False
            self.app._announce(". ".join(x.rstrip(".") for x in (self.heading or "Settings. Arrow keys to move, Enter to choose, Escape to go back", self.about, self._words()) if x))

    def _thumb(self) -> None:
        self.body.delete("thumb")
        if self.length > self.view:
            top, high = self.body.canvasy(0), max(self.px(24), self.view * self.view / self.length)
            y = top + (self.view - high) * top / (self.length - self.view)
            self.body.create_line(self.wide - self.px(2), y + self.px(3), self.wide - self.px(2), y + high - self.px(3), width=self.px(3), capstyle="round", fill="#8a8a8a", tags="thumb")

    def _wheel(self, event) -> None:
        if self.shown and self.length > self.view:
            notch = 1 if MAC and abs(event.delta) < 30 else 120        # what the older Tk of a Mac counts
            self.body.yview_scroll(round(-event.delta / notch * self.px(20 if notch == 1 else 60)), "units")
            self._thumb()

    def _two_fingers(self, event) -> None:
        down = event.delta & 0xFFFF
        if self.shown and self.length > self.view:
            self.body.yview_scroll(-(down - 0x10000 if down & 0x8000 else down), "units")
            self._thumb()

    def _title(self, text: str, key: bool = False) -> int:
        """The top of a page: back, where we are, and maybe the key."""
        c, px = self.head, self.px
        self.heading = text
        look = [self._on(px(28), px(28), px(14), colour, BG) for colour in (BG, OVER)]
        plate = c.create_image(px(4), px(3), anchor="nw", image=look[0], tags="back")
        on_canvas(c, px(18), px(17), BACK, px(12), INK, tags="back")
        self._press(c, "back", self.back, (plate, *look), "Back")
        c.create_text(px(40), px(17), anchor="w", text=self._short(text, self.wide - px(90), "bold"), fill=INK, font=self.fonts["bold"])
        if key:
            x = self.wide - px(32)
            plate = c.create_image(x, px(3), anchor="nw", image=look[0], tags="key")
            on_canvas(c, x + px(14), px(17), KEY, px(15), DIM, tags="key")
            self._press(c, "key", lambda: self.key(self.provider), (plate, *look), "Change the key")
        return px(38)

    def _input(self, y: int, hint: str) -> int:
        px = self.px
        self._plate(self.head, px(4), y, self.wide - px(8), px(34), px(9), PLATE)
        self.head.create_window(px(14), y + px(17), anchor="w", window=self.field, width=self.wide - px(28), height=px(22))
        self.hint = hint
        self._hint()
        self.field.focus_force()
        return y + px(34)

    def _hint(self) -> None:
        """What to type, shown in the empty field."""
        if not hasattr(self, "hint_label"):
            self.hint_label = tk.Label(self.field, bg=PLATE, fg=FAINT, font=self.fonts["text"], bd=0, padx=0, pady=0, cursor="xterm")
            self.hint_label.bind("<Button-1>", lambda _e: self.field.focus_force())
        self.hint_label.configure(text=self.hint)
        self.hint_label.place_forget() if self.field.get() else self.hint_label.place(x=2, rely=0.5, anchor="w")

    # --- the pages --------------------------------------------------------------------------
    def main(self) -> None:
        self._begin("main")
        self.ears = False
        app, c, px, model = self.app, self.body, self.px, self.app.model
        levels = (model.levels or []) if model else []
        waiting = bool(model and model.levels is None)
        note = self.note
        if not note and levels:
            note = "ZeroDive acts at once, and thinks this hard only when it is stuck."
        elif not note and waiting:
            note = "Looking up its thinking efforts\u2026"
        elif not note and model:
            note = "Claude sets this itself here. Through OpenRouter you can choose." if model.provider == "anthropic" else "This model has no thinking efforts to choose from."
        elif not note:
            note = "Choose a provider and add its key to begin."
        words = c.create_text(px(14), 0, anchor="nw", width=self.wide - px(28), text=note, font=self.fonts["small"], fill=BAD if self.bad else FAINT)
        tall = c.bbox(words)[3] - c.bbox(words)[1]
        group = px(4) + 2 * px(34) + px(30) + (px(34) if levels else 0) + tall + px(10)
        self._plate(c, 0, 0, self.wide, group, px(11), PLATE)
        y = px(4)
        y = self._row(c, y, "provider", "Provider", self.providers, TITLES[model.provider] if model else "Choose", mark=NEXT, on=PLATE)
        y = self._row(c, y, "model", "Model", lambda: self.models(model.provider) if model else self.providers(),
                      model.title if model else "None yet", mark=NEXT, on=PLATE)
        c.create_text(px(14), y + px(16), anchor="w", text="Thinking effort", fill=INK, font=self.fonts["text"])
        y += px(30)
        if levels:
            now = models.nearest(model.effort or "none", levels)
            names, w, h = NAMES if len(levels) <= 5 else SHORT, (self.wide - px(20)) // len(levels), px(28)
            for n, level in enumerate(levels):
                x, tag, chosen = px(10) + n * w, f"level-{level}", level == now and not model.refused
                usual, bright = (self._on(w - px(3), h, px(8), colour, PLATE) for colour in ((BLUE, BLUE) if chosen else ("#5f5f5f", "#777777")))
                plate = c.create_image(x + px(1.5), y, anchor="nw", image=usual, tags=tag)
                c.create_text(x + w / 2, y + h / 2, text=names[level], fill=DARK if chosen else INK, font=self.fonts["small"], tags=tag)
                self._press(c, tag, lambda e=level: self.effort(e), (plate, usual, bright), f"Thinking effort {NAMES[level]}" + (", chosen" if chosen else ""))
            y += px(34)
        c.coords(words, px(14), y)
        c.tag_raise(words)
        y = self._hearing(group + px(6)) + px(6)

        def after(action):
            return lambda: (self.close(), action())
        y = self._row(c, y, "voice", "Voice", self.voices, natural.VOICES.get(app.voice, ("Built-in",))[0], mark=NEXT)
        y = self._row(c, y, "mic", "Turn the mic off when quiet", self.mic, self._minutes(app.mic_minutes), mark=NEXT)
        y = self._row(c, y, "subtitles", "Subtitles when I ask something", lambda: (app.toggle_subtitles(), self.main()), "On" if app.subtitles else "Off")
        y = self._row(c, y, "reader", "Screen reader support", lambda: (app.toggle_screen_reader(), self.main()), "On" if app.screen_reader else "Off")
        if self.keys:                       # with the mouse, these are the buttons on the bar
            y = self._row(c, y, "listen", "Microphone", lambda: (app.toggle_mic(), self.main()), "On" if app.ear and app.ear.on else "Off")
            y = self._row(c, y, "speak", "Speak the answers", lambda: (app.toggle_speaker(), self.main()), "On" if app.speaker else "Off")
        y = self._row(c, y, "chat", "Hide the chat" if app.opened else "Show the chat", after(app.toggle_chat))
        y = self._row(c, y, "new", "New chat", after(app.new_chat))
        y = self._row(c, y, "home", "Move back to the top centre", after(app.move_home))
        y = self._row(c, y, "quit", "Close ZeroDive", app.quit)
        self._end(0, y, 580)

    def _hearing(self, top: int) -> int:
        """The second plate: who writes down speech."""
        c, px, spec = self.body, self.px, self.app.hearing()
        provider = spec.partition(":")[0]
        note = self.ears_note or ("Words appear while you speak." if models.listens_live(spec) else f"Free, and your voice stays on this {PC}." if spec == PC_EARS else "Words appear when you finish speaking.")
        words = c.create_text(px(14), 0, anchor="nw", width=self.wide - px(28), text=note, font=self.fonts["small"], fill=BAD if self.ears_bad else FAINT)
        tall = c.bbox(words)[3] - c.bbox(words)[1]
        high = px(4) + 2 * px(34) + tall + px(10)
        self._plate(c, 0, top, self.wide, high, px(11), PLATE)
        y = self._row(c, top + px(4), "ears-provider", "Transcription", lambda: self.providers(True), TITLES.get(provider, "Choose"), mark=NEXT, on=PLATE)
        y = self._row(c, y, "ears-model", "Model", lambda: self.models(provider, True) if provider in SPEECH and self._has_key(provider) else self.providers(True),
                      (EARS.get("title") if EARS.get("model") == spec else "") or models.speech_title(spec) or "None yet", mark=NEXT, on=PLATE)
        c.coords(words, px(14), y)
        c.tag_raise(words)
        return top + high

    @staticmethod
    def _minutes(n: int) -> str:
        return f"{n} min" if n else "Never"

    def mic(self) -> None:
        """After how many quiet minutes the microphone turns itself off."""
        self._begin("mic")
        self.ears = False
        head, c, px, y = self._title("Turn the mic off when quiet"), self.body, self.px, 0
        for n in self.app.MIC_MINUTES:
            y = self._row(c, y, f"mic-{n}", f"After {n} minutes" if n else "Never", lambda n=n: (self.app.set_mic_minutes(n), self.main()),
                          mark=TICK if n == self.app.mic_minutes else "")
        item = c.create_text(px(14), y + px(6), anchor="nw", width=self.wide - px(28), font=self.fonts["small"], fill=FAINT,
                             text="With Never it listens until you turn it off, and everything it hears is written down by the transcription you chose.")
        self._end(head, c.bbox(item)[3] + px(8), 420)

    def voices(self) -> None:
        """Who speaks the answers. A click chooses one and lets it speak."""
        self._begin("voices")
        self.ears = False
        head, c, px, y = self._title("Voice"), self.body, self.px, 0
        for name, (title, kind) in {**natural.VOICES, natural.BUILT_IN: ("Built-in", "macOS" if MAC else "Windows")}.items():
            y = self._row(c, y, f"v-{name}", title, lambda n=name: self._try_voice(n), kind, mark=TICK if name == self.app.voice else "")
        item = c.create_text(px(14), y + px(6), anchor="nw", width=self.wide - px(28), font=self.fonts["small"], fill=BAD if self.voice_bad else FAINT,
                             text=self.voice_note or f"Free. The words are spoken on this {PC} and go nowhere.")
        self._end(head, c.bbox(item)[3] + px(8), 420)

    def _try_voice(self, name: str) -> None:
        if self.trying:
            return
        self.trying = name

        def say(words: str, bad: bool = False):
            self.voice_note, self.voice_bad = words, bad
            if self.page == "voices":
                self.voices()

        def done(words: str, bad: bool):
            self.trying = ""
            say(words, bad)
            if self.page == "voices":
                self.app._announce(words)
            if bad and self.page != "voices":
                self.app._add("bad", words)
            self.voice_note, self.voice_bad = "", False
        say("One moment\u2026")
        self.app.try_voice(name, say, done)

    def _has_key(self, name: str) -> bool:
        return name not in LOCAL and bool(CONFIG.get(provider_of(name).key))

    def _spec(self) -> str:
        """What is in use now, as provider:model."""
        return self.app.hearing() if self.ears else self.app.model.spec if self.app.model else ""

    def providers(self, ears: bool = False) -> None:
        self._begin("providers")
        self.ears = ears
        head, y = self._title("Transcription provider" if ears else "Provider"), 0
        current, ready = self._spec().partition(":")[0], self._has_key
        for name in sorted(SPEECH if ears else PROVIDERS, key=lambda n: (n != current, not ready(n), n in LOCAL, n == "custom")):
            state = "No key needed" if name == "pc" else f"On this {PC}" if name in LOCAL else "Key saved" if ready(name) else "Add an address" if name == "custom" else "Add a key"
            if name == "custom" and CONFIG.get("ZERODIVE_BASE_URL"):
                state = "Address saved"
            has = name in LOCAL or state.endswith("saved")
            y = self._row(self.body, y, f"p-{name}", TITLES[name], lambda n=name, h=has: self._try_ears(PC_EARS, models.speech_title(PC_EARS)) if n == "pc" else self.models(n) if h else self.key(n), state,
                          mark=TICK if name == current else NEXT)
        self._end(head, y)

    def key(self, provider: str, problem: str = "") -> None:
        """The user pastes a key here. It is hidden, kept in .env on this PC, and sent to that provider only."""
        self.provider = provider
        custom = provider == "custom"
        self.wants = "ZERODIVE_BASE_URL" if custom else provider_of(provider).key
        self._begin("key")
        y = self._title(TITLES[provider])
        self.field.configure(show="" if custom else "\u2022")
        self.about = words = problem or ("The address of any service that speaks the OpenAI format. If it needs a key, put ZERODIVE_API_KEY in the .env file."
                                         if custom else f"Make one on your {TITLES[provider]} account page. It is saved in ZeroDive\u2019s .env file on this {PC} and sent only to {TITLES[provider]}.")
        self.heading += ". Type the address, then press Enter" if custom else ". Paste your API key, then press Enter"
        y = self._input(y, "https://\u2026/v1" if custom else "Paste your API key")
        item = self.body.create_text(self.px(14), self.px(8), anchor="nw", width=self.wide - self.px(28), text=words, font=self.fonts["small"], fill=BAD if problem else FAINT)
        y2 = self.body.bbox(item)[3] + self.px(10)
        w, h = self.wide - self.px(8), self.px(34)
        usual, bright = self._on(w, h, h // 2, BLUE, BG), self._on(w, h, h // 2, "#b4d9fb", BG)
        plate = self.body.create_image(self.px(4), y2, anchor="nw", image=usual, tags="save")
        self.body.create_text(self.wide / 2, y2 + h / 2, text="Save", fill=DARK, font=self.fonts["bold"], tags="save")
        self._press(self.body, "save", self._entered, (plate, usual, bright), "Save")
        self._end(y, y2 + h + self.px(4))

    def models(self, provider: str, ears: bool | None = None) -> None:
        self.provider = provider
        self.ears = self.ears if ears is None else ears
        self._begin("models")
        head = self._title(TITLES[provider], key=provider not in LOCAL)
        self.head_high = self._input(head, "Search models") + self.px(6)
        if len(self.offers.get((self.ears, provider), [])) > 1:      # a single one may be a limit of the key, lifted meanwhile
            self._list()
            return
        self._say("Getting the list of models\u2026")
        self._load(provider, lambda _offers: (self._list(), self.app._announce(self.about)))

    def _say(self, words: str, bad: bool = False) -> None:
        self.body.delete("all")
        self.items = [i for i in self.items if i[0] is not self.body]
        self.about = words
        if not self.fresh:
            self.app._announce(words)
        item = self.body.create_text(self.px(14), self.px(8), anchor="nw", width=self.wide - self.px(28), text=words, font=self.fonts["small"], fill=BAD if bad else FAINT)
        self._end(self.head_high, self.body.bbox(item)[3] + self.px(8))

    def _load(self, provider: str, then) -> None:
        turn, ears = self.turn, self.ears

        def work():
            try:
                found, problem = (models.list_transcribers if ears else models.list_models)(provider), None
            except ModelError as e:
                found, problem = [], e

            def show():
                if found:
                    self.offers[ears, provider] = found
                if turn != self.turn or not self.shown:
                    return
                if not problem:
                    then(found)
                elif self.page == "models":
                    self.key(provider, f"{problem}.") if problem.status == 401 else self._say(f"{problem}. You can still type a model\u2019s exact name above and press Enter.", True)
                elif self.page == "main":
                    self.note, self.bad = f"{problem}.", True
                    self.main()
                    self.note, self.bad = "", False
            self.app.ui.put(show)
        threading.Thread(target=work, daemon=True).start()

    def _list(self) -> None:
        words = self.field.get().lower().split()
        found = [o for o in self.offers.get((self.ears, self.provider), []) if all(x in f"{o.id} {o.title}".lower() for x in words)]
        c, y = self.body, 0
        c.delete("all")
        self.items = [i for i in self.items if i[0] is not c]
        self.about = f"{len(found) or 'No'} model{'' if len(found) == 1 else 's'}. Type to search, down arrow for the list"
        c.configure(cursor="")
        now = self._spec()
        found.sort(key=lambda o: f"{self.provider}:{o.id}" != now)
        for n, o in enumerate(found):
            under = o.price if self.ears else " \u00b7 ".join(x for x in (o.price and (o.price if o.price == "Free" else o.price + " per million tokens"), "" if o.vision else "no pictures") if x)
            y = self._row(c, y, f"m-{n}", o.title, lambda o=o: self.choose(o), under=under or (o.id if o.id != o.title else ""),
                          mark=TICK if f"{self.provider}:{o.id}" == now else "")
        if self.provider == "openrouter" and len(self.offers.get((self.ears, self.provider), [])) == 1:
            item = c.create_text(self.px(14), y + self.px(6), anchor="nw", width=self.wide - self.px(28), font=self.fonts["small"], fill=FAINT,
                                 text="Your OpenRouter key allows only this one. To see more, change what the key may use on openrouter.ai, or add another key at the top right.")
            y = c.bbox(item)[3] + self.px(8)
        exact = self.field.get().strip()
        if exact and not found:
            y = self._row(c, y, "typed", f"Use \u201c{exact}\u201d", lambda: self.choose(Offer(exact, exact.rpartition("/")[2])), under="Not in the list. It must be the exact name.")
        self._end(self.head_high, y, 420)

    # --- what the user does -------------------------------------------------------------------
    def _typed(self, event) -> None:
        self._hint()
        if self.field.get() == self.sought:        # an arrow key, Tab or Shift
            return
        self.sought = self.field.get()
        self.at.pop(self.page, None)
        if self.page == "models" and event.keysym not in ("Return", "Escape") and ((self.ears, self.provider) in self.offers or self.field.get().strip()):
            self._list()
            if self.counting:
                self.app.root.after_cancel(self.counting)
            self.counting = self.app.root.after(700, lambda: self.page == "models" and self.app._announce(self.about.partition(".")[0]))

    def _entered(self, _event=None) -> None:
        words = self.field.get().strip()
        if self.page == "models":
            known = self.offers.get((self.ears, self.provider), [])
            first = next((o for o in known if words.lower() in (o.id.lower(), o.title.lower())), None)
            if words and (first or not known):
                self.choose(first or Offer(words, words.rpartition("/")[2]))
        elif self.page == "key" and words:
            if self.wants == "ZERODIVE_BASE_URL" and not words.startswith(("http://", "https://")):
                return self.key(self.provider, f"The address has to start with https:// (or http:// on this {PC}).")
            try:
                models.save_env(self.wants, words)
            except (ValueError, OSError) as e:
                return self.key(self.provider, f"That could not be saved: {e}.")
            self.offers.pop((False, self.provider), None)
            self.offers.pop((True, self.provider), None)
            self.models(self.provider)

    def choose(self, offer: Offer) -> None:
        old = self.app.model
        spec = f"{self.provider}:{offer.id}"
        if self.ears:
            return self._try_ears(spec, offer.title)
        levels = offer.levels if offer.levels is not None else models.levels_of(self.provider, offer.id)
        self._try(spec, models.nearest(old.effort if old else "none", levels),
                  {"title": offer.title, "levels": levels, "vision": offer.vision, "most": offer.most})

    def effort(self, level: str) -> None:
        m = self.app.model
        if m and not self.trying and (level != models.nearest(m.effort or "none", m.levels or []) or m.refused):
            self._try(m.spec, level, {"title": m.title, "levels": m.levels, "vision": m.vision, "most": m.most})

    def _try(self, spec: str, effort: str, known: dict) -> None:
        if self.trying:
            return
        self.trying = spec
        self.note, self.bad = f"Trying {known['title']}\u2026", False
        self.main()
        self.app._announce(self.note)
        self.app.try_model(spec, effort, known, self._tried)

    def _try_ears(self, spec: str, title: str) -> None:
        if self.trying:
            return
        self.trying = spec
        self.ears_note, self.ears_bad = f"Trying {title}\u2026", False
        self.main()
        self.app._announce(self.ears_note)
        self.app.try_ears(spec, title, self._tried_ears)

    def _tried_ears(self, words: str, bad: bool) -> None:
        self.trying, self.ears_note, self.ears_bad = "", words, bad
        if self.page == "main":
            self.main()
            self.app._announce(words)
        elif bad:
            self.app._add("bad", words)
        self.ears_note, self.ears_bad = "", False

    def progress(self, words: str) -> None:
        self.note = words
        if self.page == "main":
            self.main()
            self.app._announce(words)

    def _tried(self, words: str, bad: bool) -> None:
        self.trying, self.note, self.bad = "", words, bad
        if self.page == "main":
            self.main()
            self.app._announce(words)
        elif bad:
            self.app._add("bad", words)
        self.note, self.bad = "", False
