"""English for the log: the article a name takes.

Messages used to put a fixed "a" in front of whatever name was substituted,
so the game said "a amethyst", "a tulip seeds", "a wood" and — looking at one
boss — "a the bonelord". `a()` picks the word the name wants.

Pure text, importing nothing, so `game/`, `engine/` and `data/` may all use it.
"""
from __future__ import annotations

# Stuff, not things: named by its last word, so "Iron Ore", "Peach Wine" and
# "Goat's Milk" follow without being listed. A dish that is served as a
# portion (a stew, a pie, a cheese, a ham) stays a thing.
_MASS = frozenset("""
    wood coal coke charcoal gunpowder sulphur saltpeter fertiliser bait ore
    honey jam mead wine cider perry vodka milk butter yogurt custard oil tea
    bread shortbread flour sugar salt rice pasta sashimi sushi coleslaw
    ketchup mayonnaise caviar mash marrow nectar beeswax fruit veg
    meat pork beef mutton venison bacon jerky
    kale corn barley sugarcane wheat cotton flax fiber straw grass
    chamomile comfrey lavender sage yarrow
    wool yarn thread cloth silk leather armour gel dust
""".split())

# Spelled with a vowel but said with a consonant, and the other way about.
_A_ANYWAY = ("uni", "use", "usu", "eu", "one ", "one-")
_AN_ANYWAY = ("hour", "honest", "heir")
_OWN_ARTICLE = ("the", "a", "an", "some")


def a(name: str, cap: bool = False) -> str:
    """`name` with the article it takes: "a parsnip", "an amethyst", "some
    wood", "some tulip seeds" — and a name that brings its own ("the
    bonelord") as it is. The name's own case is kept; `cap` capitalises the
    result to open a sentence."""
    out = _with_article(name)
    return out[:1].upper() + out[1:] if cap else out


def _with_article(name: str) -> str:
    parts = name.lower().split()
    if not parts or parts[0] in _OWN_ARTICLE:
        return name
    head = "".join(ch for ch in parts[-1] if ch.isalpha())     # "(★★)" and "!" aside
    if head in _MASS or (head.endswith("s") and not head.endswith(("ss", "us", "is"))):
        return f"some {name}"
    low = " ".join(parts)
    vowel = low.startswith(_AN_ANYWAY) or (low[0] in "aeiou" and not low.startswith(_A_ANYWAY))
    return f"{'an' if vowel else 'a'} {name}"
