"""Atom's Wada gallery. Keep the display palette independent of Qt and Sway.

Reference RGB approximations and combination numbers from
https://wada.ask2a.com/combinations/348/ (replace 348 with the entry number).
Role order matches the Atom-Wada mockup. Names are local to Atom.
"""
from functools import lru_cache
from typing import NamedTuple


class Palette(NamedTuple):
    name: str
    chips: tuple
    # Indices for night, paper, night accent, day accent, sky, horizon, sun.
    roles: str
    initial: str


def _entry(name, chips, roles, initial="night"):
    return Palette(name, tuple("#" + c for c in chips.split()), roles, initial)


PALETTES = {
    348: _entry("Мох", "c1c494 437742 253122 501345", "2001130"),
    318: _entry("Хвоя", "806e4b 42533e 004f46 112f2c", "3002210"),
    284: _entry("Лагуна", "e2625e ffdd00 00b49b 004f46", "3123320", "day"),
    302: _entry("Прибой", "fdbf68 c2ae93 bce4e5 007190", "3203320", "day"),
    279: _entry("Вечер у моря", "bb7125 eea78c c2ae93 12354e", "3210312"),
    330: _entry("Лёд", "c1c494 bce4e5 97acc8 099197", "2113210", "day"),
    296: _entry("Песок", "f5ecc2 d8a37b 71502f 34454c", "2012310", "day"),
    288: _entry("Янтарь", "f99d1b 644b1e 7a4456 111314", "3001210"),
    328: _entry("Глина", "a84222 f68c50 4b3317 00908a", "2110310", "day"),
    307: _entry("Слива", "cc1236 b5b1d8 a36aa5 501345", "3113210", "day"),
    331: _entry("Сумерки", "c53c69 1e0e3f 9a72aa 4f4086", "1223130"),
    340: _entry("Графит", "f15a30 00b49b b6bfc1 111314", "3200310"),
}
CLASSIC = "classic"
MODES = {"night": "Ночь", "day": "День"}
NAMES = {CLASSIC: "Atom · классика"}
NAMES.update({f"wada-{n}-{mode}": f"{n} · {p.name} · {label}"
              for n, p in PALETTES.items() for mode, label in MODES.items()})


def mix(a, b, amount):
    def channel(i):
        x, y = int(a[i:i+2], 16), int(b[i:i+2], 16)
        return int(x * (1 - amount) + y * amount + .5)
    return "#" + "".join(f"{channel(i):02x}" for i in (1, 3, 5))


def luminance(color):
    def linear(i):
        c = int(color[i:i+2], 16) / 255
        return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
    return sum(linear(i) * weight for i, weight in zip((1, 3, 5), (.2126, .7152, .0722)))


def contrast(a, b):
    low, high = sorted((luminance(a), luminance(b)))
    return (high + .05) / (low + .05)


class Theme(NamedTuple):
    base: str
    rail: str
    selected: str
    accent: str
    text: str
    dim: str
    edge: str
    alert: str
    sky: tuple
    sun: str
    hills: tuple


@lru_cache(maxsize=25)
def get(key):
    if key == CLASSIC:
        return None
    if key not in NAMES:
        raise ValueError("Неизвестная палитра Atom")
    _, number, mode = key.split("-")
    p = PALETTES[int(number)]
    night, paper, shine, mark, high, low, disc = (p.chips[int(i)] for i in p.roles)
    day = mode == "day"
    white, ink = "#ffffff", "#0d1016"
    target = "#050609" if day else white
    base = (mix(paper, white, .70) if day else
            mix(night, ink, max(.24, min(.78, luminance(night)*3.2 + .22))))
    if day and luminance(base) < .76:
        base = mix(base, white, .32)
    if not day and luminance(base) > .055:
        base = mix(base, ink, .5)
    rail = mix(base, mark, .086) if day else mix(base, "#020509", .29)
    edge = mix(base, night if day else paper, .24 if day else .23)
    selected = mix(base, mix(mark, night, .35) if day else shine, .19 if day else .22)
    if contrast(selected, base) < 1.32:
        selected = mix(selected, target, .105)

    def readable(color, surfaces, ratio=4.7):
        for i in range(101):
            tone = mix(color, target, i / 100)
            if all(contrast(tone, bg) >= ratio for bg in surfaces):
                return tone
        raise ValueError("Недостаточная контрастность палитры")

    surfaces = base, rail, selected
    accent = readable(mark if day else shine, surfaces)
    text = readable(mix(night if day else paper, target, .42 if day else .82), surfaces, 6.2)
    dim = readable(mix(text, base, .33), (base, rail))
    alert = readable("#a42032" if day else "#ff998c", surfaces)
    sky = (mix(high, paper, .38) if day else mix(high, ink, .28),
           mix(low, paper, .46 if day else .23), paper)
    sun = mix(disc, white, .15 if day else .37)
    horizon = mix(low, paper, .55 if day else .18)
    front = mix(night, ink, .05 if day else .58)
    hills = tuple(mix(horizon, front, f) for f in (0, .16, .34, .55, .78, 1))
    return Theme(base, rail, selected, accent, text, dim, edge, alert, sky, sun, hills)


def scene(cfg):
    return cfg["scene"] if cfg["theme"] == CLASSIC else cfg["theme"]
