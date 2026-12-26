# SPDX-License-Identifier: GPL-3.0-or-later
"""The window: open gate for the ZV-E1 without a console. Open it with Tragaluz.cmd.

It runs the same steps as 1-check, 2-load, 3-status and permanent.cmd, with the same checks. flow.py decides what is seen; this only draws it, in the
language that is chosen on the bottom line of every screen."""
from __future__ import annotations

import ctypes
import json
import locale
import re
import sys
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, font as tkfont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    import flow as F  # noqa: E402
except ImportError as missing:                                 # a folder that is not whole
    ctypes.windll.user32.MessageBoxW(None, f"This folder is not complete. Download it again.\nEsta carpeta no est\u00e1 completa. Desc\u00e1rgala otra vez.\n\n{missing}", "Tragaluz", 0x10)
    raise

W, H = 1040, 660
INK, PALE, BLUE = "#101c28", "#f4fafc", "#2f86cb"
LANGUAGES = ("en", "es", "pt", "fr", "de", "it", "ru", "ja", "ko", "zh")
LATIN = (("Bahnschrift SemiBold Condensed", "normal"), ("Bahnschrift", "normal"))
FONTS = {"ja": (("Yu Gothic UI Semibold", "normal"), ("Yu Gothic UI", "normal")), "ko": (("Malgun Gothic", "bold"), ("Malgun Gothic", "normal")),
         "zh": (("Microsoft YaHei UI", "bold"), ("Microsoft YaHei UI", "normal"))}
NO_START = "、。，．・：；？！）」』】〉》”’ーぁぃぅぇぉっゃゅょァィゥェォッャュョ%…)"            # these do not begin a line
NO_END = "（「『【〈《“‘("                                       # nor these end one
LEFT, WIDE, TOP, FOOT = 92, 416, 98, 566                        # where the words go: on the light of the skylight


def words(lang: str) -> dict:
    return json.loads((HERE / "texts" / f"{lang}.json").read_text(encoding="utf8"))


def of_windows() -> str:
    """The language of Windows, if it is one of these; if not, English."""
    code = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0xFFFF, "en")[:2]
    return code if code in LANGUAGES else "en"


def moves() -> bool:
    """Windows' own setting: show animations."""
    on = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    return bool(on.value)


class Window:
    def __init__(self, root: tk.Tk, flow: F.Flow, lang: str | None = None, scale: float | None = None):
        self.root, self.flow = root, flow
        dpi = ctypes.windll.user32.GetDpiForSystem()
        room = (root.winfo_screenwidth() - 20) / W, (root.winfo_screenheight() - 90) / H
        self.k = scale or max(k for k in (1, 1.5, 2) if k == 1 or k <= min(dpi / 96 + .13, *room))
        root.title("Tragaluz")
        root.resizable(False, False)
        self.art = {p.stem: tk.PhotoImage(master=root, file=str(p)) for p in (HERE / "art" / f"{self.k * 100:.0f}").glob("*.png")}
        self.icon = tk.PhotoImage(master=root, file=str(HERE / "art/icon.png"))
        root.iconphoto(True, self.icon)
        self.c = tk.Canvas(root, width=int(W * self.k), height=int(H * self.k), highlightthickness=0)
        self.c.pack()
        self.families, self.made, self.blocks, self.move = set(tkfont.families(root)), {}, {}, moves()
        self.lang = lang or flow.memory.lang or of_windows()
        self.lang = self.lang if self.lang in LANGUAGES else "en"
        self.names = {x: words(x)["name"] for x in LANGUAGES}
        self.words = words(self.lang)
        self.drawn = self.page = self.wide = None
        self.focus, self.spots = 0, []
        self.press_at = self.panel = None
        self.beat = 0
        root.protocol("WM_DELETE_WINDOW", self.close)
        for key, what in (("<Tab>", lambda e: self.step(1)), ("<Shift-Tab>", lambda e: self.step(-1)), ("<Down>", lambda e: self.step(1)), ("<Up>", lambda e: self.step(-1)),
                          ("<Return>", lambda e: self.go()), ("<KeyPress-space>", lambda e: self.go(True)), ("<KeyRelease-space>", lambda e: self.let_go()),
                          ("<Escape>", lambda e: self.detail(False)), ("<FocusOut>", lambda e: self.let_go())):
            root.bind(key, what)
        self.c.bind("<ButtonRelease-1>", lambda e: self.let_go())
        self.draw()

    # ------------------------------------------------------------ words
    def font(self, head: bool, size: float, lang: str | None = None):
        family, weight = FONTS.get(lang or self.lang, LATIN)[not head]
        if family not in self.families:
            family, weight = "Segoe UI", "bold" if head else "normal"
        key = family, weight, int(size * self.k)
        if key not in self.made:
            self.made[key] = tkfont.Font(root=self.root, family=family, weight=weight, size=-key[2])
        return self.made[key]

    def say(self, key: str) -> str:
        """The words of a key. `next:<key>` puts those inside "Next: ...", and `stop.wait:<n>` is a count."""
        name, _, more = key.partition(":")
        values = self.values
        if name == "next":
            values = {**values, "what": self.words[more]}
        elif name == "stop.wait":
            values = {**values, "n": more}
        said = self.words[name].format(**values).replace("NORMAL 16:9", "NORMAL\u00a016:9").replace("OPEN GATE", "OPEN\u00a0GATE")
        return re.sub(r" ([:;?!»])", "\u00a0\\1", said).replace("« ", "«\u00a0")          # these stay together

    def lines(self, text: str, f, wide: float) -> list[str]:
        """Cut to that width. Chinese and Japanese have no spaces: they are cut between characters, with their rules for the ends of a line."""
        out = []
        for part in text.split("\n"):
            bits, line = [], ""
            for ch in part:
                if self.lang in ("ja", "zh") and ord(ch) > 0x2E7F:
                    if bits and (ch in NO_START or bits[-1][-1] in NO_END):
                        bits[-1] += ch
                    else:
                        bits.append(ch)
                elif bits and not bits[-1].endswith(" ") and (ord(bits[-1][-1]) <= 0x2E7F or self.lang not in ("ja", "zh")):
                    bits[-1] += ch
                else:
                    bits.append(ch)
            for b in bits:
                if line and f.measure((line + b).rstrip()) > wide * self.k:
                    out.append(line.rstrip())
                    line = b
                else:
                    line += b
            out.append(line.rstrip())
        return out

    def text(self, x, y, text, f, fill, anchor="nw", **k):
        return self.c.create_text(x * self.k, y * self.k, text=text, font=f, fill=fill, anchor=anchor, **k)

    def block(self, text, f, wide) -> list[tuple]:
        """The lines of a text, with how far in each one goes. The numbers of a list stay outside."""
        if (known := self.blocks.get(key := (text, str(f), wide, self.lang))) is not None:
            return known
        out, far = [], f.measure("0. ") / self.k
        for part in text.split("\n"):
            if part[1:3] == ". " and part[0].isdigit():
                rest = self.lines(part[3:], f, wide - far)
                out += [(far, x, part[:2] if n == 0 else "") for n, x in enumerate(rest)]
            else:
                out += [(0, x, "") for x in self.lines(part, f, wide)]
        self.blocks[key] = out
        return out

    def put(self, x, y, text, f, fill, wide, gap=1.0, **k) -> float:
        """A block of words. Returns where it ends."""
        tall = f.metrics("linespace") / self.k * gap
        for far, line, number in self.block(text, f, wide):
            if number:
                self.text(x, y, number, f, fill, **k)
            if line:
                self.text(x + far, y, line, f, fill, **k)
            y += tall if line else tall * .55
        return y

    def height(self, text, f, wide, gap=1.0) -> float:
        return sum(1 if x else .55 for _, x, _ in self.block(text, f, wide)) * f.metrics("linespace") / self.k * gap

    # ------------------------------------------------------------ drawing
    def rect(self, x0, y0, x1, y1, fill="", line="", width=0, **k):
        s = self.k
        return self.c.create_rectangle(x0 * s, y0 * s, x1 * s, y1 * s, fill=fill, outline=line, width=width * s, **k)

    def sizes(self, p: F.Page):
        """The biggest letters with which everything fits on the light."""
        for head, body in ((50, 18), (44, 18), (40, 17), (36, 16), (33, 15), (30, 14), (27, 13)):
            h, b, s = self.font(True, head), self.font(False, body), self.font(False, body - 1)
            y = TOP + self.height(self.say(p.title), h, WIDE, .98) + 12
            y += self.height(self.say(p.body), b, WIDE) + 16 if p.body else 0
            y += self.height(self.say(p.small), s, WIDE) + 14 if p.small else 0
            y += self.act_height(p, body)
            if y <= FOOT:
                break
        self.fits = y <= FOOT
        return h, b, s, body

    def act_height(self, p, body) -> float:
        if p.act == "menu":
            return sum(self.item_height(c, body) for c in p.choices)
        return {"hold": 58, "buttons": 52 * len(p.choices) + 10 * (len(p.choices) - 1), "wait": 26, "busy": 20, "count": 110}.get(p.act, 0)

    def item_height(self, choice, body) -> float:
        return self.below() + 4 + self.height(self.say(choice[2]), self.font(False, body - 3), WIDE - 20) + 10

    def below(self) -> float:
        """Where the small words of a choice go, under its name."""
        return 8 + self.font(True, 26).metrics("linespace") / self.k

    def draw(self) -> None:
        c, p = self.c, self.flow.page()
        self.values = self.flow.values()
        if self.page is None or p.key != self.page.key:
            self.focus = 0
        self.page, self.drawn = p, (p, self.lang)
        c.delete("all")
        c.configure(cursor="")
        self.spots, self.press_at = [], None
        dark = p.sky in ("night", "red")
        ink = self.ink = PALE if dark else INK
        side = self.side = INK if p.sky == "day" else PALE
        sky = p.sky + str(p.level if p.sky == "day" else 3 * round(p.level / 3))
        c.create_image(0, 0, image=self.art[sky], anchor="nw")
        self.light = "#%02x%02x%02x" % self.art[sky].get(int(300 * self.k), int(300 * self.k))[:3]
        self.picture(p.art)
        h, b, s, size = self.sizes(p)
        y = self.put(LEFT, TOP, self.say(p.title), h, ink, WIDE, .98) + 12
        if p.body:
            y = self.put(LEFT + 1, y, self.say(p.body), b, ink, WIDE) + 16
        if p.small:
            tall = self.height(self.say(p.small), s, WIDE - 14)
            self.rect(LEFT + 1, y + 2, LEFT + 5, y + tall, fill=BLUE)
            y = self.put(LEFT + 15, y, self.say(p.small), s, ink, WIDE - 14) + 14
        getattr(self, "act_" + (p.act or "none"))(p, y, size)
        self.way(p)
        self.links(p)
        self.tongues()
        self.ring()

    def picture(self, art: str) -> None:
        s, c = self.k, self.c
        self.moving = None
        if art == "card":
            c.create_image(744 * s, 122 * s, image=self.art["card"], anchor="nw")
            return
        c.create_image(612 * s, 92 * s, image=self.art["camera"], anchor="nw")
        if art in ("plugged", "out", "moving"):
            self.moving = c.create_image((928 if art == "out" else 866) * s, 179 * s, image=self.art["cable"], anchor="nw")
        elif art == "battery":
            self.moving = c.create_image(716 * s, 284 * s, image=self.art["battery"], anchor="nw")

    def spot(self, name: str, tag: str, box: tuple, hold: float = 0) -> None:
        """Something that can be pressed, with the mouse or with the keyboard."""
        n = len(self.spots)
        self.spots.append((name, box, hold))
        self.c.tag_bind(tag, "<Enter>", lambda e: self.c.configure(cursor="hand2"))
        self.c.tag_bind(tag, "<Leave>", lambda e: self.c.configure(cursor=""))
        self.c.tag_bind(tag, "<ButtonPress-1>", lambda e: (setattr(self, "focus", n), self.go(True)))

    def act_none(self, p, y, size):
        pass

    def act_menu(self, p, y, size):
        self.items = []
        for n, (name, title, below) in enumerate(p.choices):
            tall, tag = self.item_height((name, title, below), size), f"menu{n}"
            back = self.rect(LEFT - 8, y, LEFT + WIDE + 6, y + tall - 6, tags=tag)
            first = len(self.c.find_all())
            self.text(LEFT + 6, y + 6, self.say(title), self.font(True, 26), self.ink, tags=tag)
            self.put(LEFT + 6, y + self.below(), self.say(below), self.font(False, size - 3), self.ink, WIDE - 20, tags=tag)
            self.items.append((back, list(self.c.find_all())[first:]))
            self.spot(name, tag, (LEFT - 8, y, LEFT + WIDE + 6, y + tall - 6))
            self.c.tag_bind(tag, "<Enter>", lambda e, n=n: (self.c.configure(cursor="hand2"), setattr(self, "focus", n), self.ring()))
            y += tall

    def button(self, name, label, y, tall, full=True, hold=0):
        tag, x1 = "do_" + name, LEFT + 376
        fill, words_ = (self.ink, INK if self.ink == PALE else PALE) if full else (self.light, self.ink)
        self.rect(LEFT + 1, y, x1, y + tall, fill=fill, line=self.ink, width=2, tags=tag)
        if hold:
            self.fill = self.rect(LEFT + 1, y, LEFT + 1, y + tall, fill=BLUE, tags=tag, state="hidden")
            self.fill_box = LEFT + 1, y, x1, y + tall
        size = 21
        while self.font(True, size).measure(label) > 356 * self.k and size > 12:
            size -= 1
        self.text((LEFT + 1 + x1) / 2, y + tall / 2, label, self.font(True, size), words_, "center", tags=tag)
        self.spot(name, tag, (LEFT + 1, y, x1, y + tall), hold)

    def act_buttons(self, p, y, size):
        for n, (name, label) in enumerate(p.choices):
            self.button(name, self.say(label), y, 52, n == 0)
            y += 62

    def act_hold(self, p, y, size):
        self.button("hold", self.say(p.label), y, 58, True, p.seconds)

    def act_wait(self, p, y, size):
        self.dots = []
        if p.label:
            self.dots = [self.rect(LEFT + 2 + n * 15, y + 6, LEFT + 11 + n * 15, y + 15, fill=self.ink) for n in range(3)]
            self.put(LEFT + 56, y, self.say(p.label), self.font(False, size), self.ink, WIDE - 56)

    def act_busy(self, p, y, size):
        self.rect(LEFT + 1, y + 4, LEFT + 407, y + 16, fill="#c46a2a")
        self.bar, self.bar_y = self.rect(LEFT + 1, y + 4, LEFT + 111, y + 16, fill=INK), y + 4

    def act_count(self, p, y, size):
        self.number = self.text(LEFT, y - 8, "10", self.font(True, 100), self.ink)

    def way(self, p) -> None:
        """How much is done, and how much is left."""
        if p.at is None or p.sky == "red":
            return
        now, mark = F.L.phase(p.at), self.side
        if p.at < len(F.L.WAY):
            self.text(716, 352, self.words["step"].format(n=p.at + 1, m=len(F.L.WAY)), self.font(False, 15), mark)
        for n in range(5):
            y, f = 384 + n * 35, self.font(n <= now, 22 if n == now else 19)
            self.text(716, y + 13, self.words[f"p{n}"], f, mark, "w")
            if n < now:
                self.c.create_line(*(v * self.k for v in (690, y + 13, 696, y + 19, 706, y + 6)), fill=mark, width=3 * self.k)
            elif n == now:
                self.rect(690, y + 7, 703, y + 20, fill=mark)

    def links(self, p) -> None:
        y = 594
        for name in p.links:
            if name == "detail" and not self.logs():
                continue
            t = self.text(1008, y, self.words[name], self.font(False, 14), self.side, "e", tags="link_" + name)
            x0, y0, x1, y1 = (v / self.k for v in self.c.bbox(t))
            self.c.create_line(x0 * self.k, (y1 - 1) * self.k, x1 * self.k, (y1 - 1) * self.k, fill=self.side, tags="link_" + name)
            self.spot(name, "link_" + name, (x0, y0, x1, y1))
            y -= 27

    def tongues(self) -> None:
        """Every language, by its own name, on every screen: one press."""
        fonts = {x: self.font(False, 14, x) for x in LANGUAGES}
        wide = self.wide = self.wide or {x: fonts[x].measure(self.names[x]) / self.k for x in LANGUAGES}
        gap = (W - 48 - sum(wide.values())) / (len(LANGUAGES) - 1)
        x = 24.0
        for n in LANGUAGES:
            here, tag = n == self.lang, "tongue_" + n
            self.rect(x - 9, 619, x + wide[n] + 9, 648, fill=self.side if here else "", tags=tag)
            self.text(x, 633, self.names[n], fonts[n], (INK if self.side == PALE else PALE) if here else self.side, "w", tags=tag)
            self.spot(tag, tag, (x - 9, 619, x + wide[n] + 9, 648))
            x += wide[n] + gap

    def ring(self) -> None:
        """Where the keyboard is."""
        self.c.delete("ring")
        if not self.spots:
            return
        name, (x0, y0, x1, y1), _ = self.spots[self.focus % len(self.spots)]
        for n, (back, inside) in enumerate(self.items if self.page.act == "menu" else ()):
            here = n == self.focus
            self.c.itemconfigure(back, fill=self.ink if here else "")
            for t in inside:
                self.c.itemconfigure(t, fill=PALE if here and self.ink == INK else INK if here else self.ink)
        if getattr(self, "keys", False):
            self.rect(x0 - 4, y0 - 4, x1 + 4, y1 + 4, line=BLUE, width=3, tags="ring")

    # ------------------------------------------------------------ hands
    def step(self, by: int) -> str:
        if self.spots:
            self.keys, self.focus = True, (self.focus + by) % len(self.spots)
            self.ring()
        return "break"

    def go(self, down: bool = False) -> None:
        """Press what has the focus. A step that writes needs it held: Enter alone does not do."""
        if not self.spots or self.press_at is not None:
            return
        name, _, hold = self.spots[self.focus % len(self.spots)]
        if self.panel and not name.startswith("tongue_"):      # what is behind the detail cannot be pressed, but the languages can be seen
            return
        if hold:
            self.press_at = self.flow.clock() if down else None
            return
        if name.startswith("tongue_"):
            self.speak(name[7:])
        elif name == "detail":
            self.detail(True)
        elif name == "keep":
            if to := filedialog.askdirectory(parent=self.root, title=self.words["keep.ok"], mustexist=True):
                self.flow.keep(to)
        else:
            self.flow.press(name)
        self.refresh()

    def let_go(self) -> None:
        if self.press_at is not None:
            self.press_at = None
            self.c.itemconfigure(self.fill, state="hidden")

    def speak(self, lang: str) -> None:
        self.lang, self.words = lang, words(lang)
        self.flow.memory.lang = lang
        self.flow.memory.save()
        self.draw()
        if self.panel:
            self.detail(True)

    def close(self) -> None:
        if self.flow.close():
            self.root.destroy()
        else:
            self.refresh()

    # ------------------------------------------------------------ what the tools said
    def logs(self) -> list[Path]:
        return sorted((F.P.REPORTS / "window").glob("*.txt"))

    def detail(self, on: bool) -> None:
        if self.panel:
            self.panel.destroy()
            self.panel = None
        if not on or not (logs := self.logs()):
            return
        f = tk.Frame(self.c, bg=INK)
        bar = tk.Frame(f, bg=INK)
        for words_, do in ((self.words["detail_close"], lambda: self.detail(False)), (self.words["folder"], lambda: self.flow.press("folder"))):
            tk.Button(bar, text=words_, command=do, font=self.font(True, 17), bg=PALE, fg=INK, relief="flat", padx=14, pady=4, cursor="hand2").pack(side="left", padx=(0, 10))
        bar.pack(side="top", anchor="w", padx=14, pady=12)
        roll = tk.Scrollbar(f)
        t = tk.Text(f, wrap="word", bg=INK, fg=PALE, insertbackground=PALE, relief="flat", padx=14, font=("Cascadia Mono" if "Cascadia Mono" in self.families else "Consolas", -int(13 * self.k)),
                    yscrollcommand=roll.set)
        roll.configure(command=t.yview)
        roll.pack(side="right", fill="y")
        t.pack(side="left", fill="both", expand=True)
        t.insert("1.0", logs[-1].name + "\n\n" + logs[-1].read_text(encoding="utf8", errors="replace"))
        t.configure(state="disabled")
        t.see("end")
        self.panel = f
        f.place(x=int(24 * self.k), y=int(24 * self.k), width=int((W - 48) * self.k), height=int(580 * self.k))

    # ------------------------------------------------------------ time
    def refresh(self) -> None:
        if (self.flow.page(), self.lang) != self.drawn:
            self.draw()

    def animate(self) -> None:
        self.beat += 1
        c, s, p, n = self.c, self.k, self.page, self.beat
        if self.press_at is not None:
            part = (self.flow.clock() - self.press_at) / self.spots[self.focus][2]
            x0, y0, x1, y1 = self.fill_box
            c.itemconfigure(self.fill, state="normal")
            c.coords(self.fill, x0 * s, y0 * s, (x0 + (x1 - x0) * min(1, part)) * s, y1 * s)
            if part >= 1:
                self.press_at = None
                self.flow.held()
                self.refresh()
                return
        if p.act == "count" and self.flow.count is not None:
            c.itemconfigure(self.number, text=str(max(0, int(self.flow.count - self.flow.clock() + .99))))
        if p.act == "busy":
            at = (n * 5) % 592 if self.move else 148
            c.coords(self.bar, (LEFT + 1 + max(0, min(406, at - 110))) * s, self.bar_y * s, (LEFT + 1 + max(0, min(406, at))) * s, (self.bar_y + 12) * s)
        if p.act == "wait":
            for i, dot in enumerate(self.dots):
                c.itemconfigure(dot, state="normal" if not self.move or (n // 12) % 4 > i else "hidden")
        if p.art == "moving" and self.move:
            f = n % 100
            d = min(1, f / 18) if f < 50 else max(0, 1 - (f - 50) / 18)
            c.coords(self.moving, (866 + 62 * d * d * (3 - 2 * d)) * s, 179 * s)

    def loop(self) -> None:
        self.root.after(33, self.loop)                         # first: whatever happens here, the window goes on looking
        if self.beat % 6 == 0:
            self.beat += 1
            self.flow.tick()
            self.refresh()
        self.animate()


def alone() -> bool:
    """One window at a time: two would ask the camera at once."""
    global _lock
    _lock = ctypes.windll.kernel32.CreateMutexW(None, False, "Tragaluz ZV-E1 " + str(F.ROOT).lower().replace("\\", "/"))
    return ctypes.windll.kernel32.GetLastError() != 183


def fault(*what) -> None:
    """Something that was not foreseen: it is written down, and said once. There is no console where it could be read."""
    said = "".join(traceback.format_exception(*what))
    where = HERE.parent / "reports/window/fault.txt"
    first, again = not fault.said, said == fault.said
    fault.said = said
    if again:
        return
    try:
        where.parent.mkdir(parents=True, exist_ok=True)
        with where.open("a", encoding="utf8") as f:
            f.write(said + "\n")
    except OSError:
        pass
    if first:
        ctypes.windll.user32.MessageBoxW(None, f"{said[-900:]}\n{where}", "Tragaluz", 0x10)


fault.said = ""


def main() -> int:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Tragaluz.ZV-E1")
    if not alone():
        if there := ctypes.windll.user32.FindWindowW("TkTopLevel", "Tragaluz"):
            ctypes.windll.user32.SetForegroundWindow(there)
        return 1
    F.P.REPORTS.mkdir(exist_ok=True)
    root = tk.Tk()
    root.report_callback_exception = fault
    Window(root, F.Flow(F.Hands())).loop()
    root.mainloop()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        fault(*sys.exc_info())
