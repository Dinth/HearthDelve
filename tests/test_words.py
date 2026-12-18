"""The article a name takes in a message.

Messages put a fixed "a" before a substituted name, so a friend pressed "a
amethyst" into your hands, the fair gave you "a tulip seeds", Yew tucked "a
wood" into your pack, and looking at one boss read "a the bonelord".
"""
from __future__ import annotations

import random
import unittest

from tests.common import fresh_state


class TestTheArticle(unittest.TestCase):
    def test_the_word_a_name_takes(self):
        from hearthdelve import words
        for name, want in (
                ("parsnip", "a parsnip"), ("amethyst", "an amethyst"),
                ("iron bar", "an iron bar"), ("eel", "an eel"), ("antler", "an antler"),
                ("apple sapling", "an apple sapling"), ("ash wolf", "an ash wolf"),
                ("farm oven", "a farm oven"), ("oven", "an oven"),
                ("tulip seeds", "some tulip seeds"), ("cookies", "some cookies"),
                ("bacon & eggs", "some bacon & eggs"),
                ("wood", "some wood"), ("copper ore", "some copper ore"),
                ("peach wine", "some peach wine"), ("goat's milk", "some goat's milk"),
                ("cave bass", "a cave bass"), ("cut grass", "some cut grass"),
                ("mushroom stew", "a mushroom stew"), ("aged cheese", "an aged cheese"),
                ("the bonelord", "the bonelord"),
                ("unicorn", "a unicorn"), ("hourglass", "an hourglass")):
            with self.subTest(name=name):
                self.assertEqual(words.a(name), want)

    def test_the_names_own_case_is_kept_and_a_sentence_can_open_with_it(self):
        from hearthdelve import words
        self.assertEqual(words.a("Eel"), "an Eel")
        self.assertEqual(words.a("Trout (★★)"), "a Trout (★★)")
        self.assertEqual(words.a("ash wolf", cap=True), "An ash wolf")
        self.assertEqual(words.a("the bonelord", cap=True), "The bonelord")
        self.assertEqual(words.a(""), "")

    def test_it_agrees_with_every_name_in_the_game(self):
        """An 'an' goes before a vowel and only there; nothing is left bare."""
        from hearthdelve import words
        from hearthdelve.data import content
        from hearthdelve.entities import items
        names = {v.name for mod in (items, content) for v in vars(mod).values()
                 if isinstance(v, items.Item)}
        names |= {m.name for m in list(content.MONSTERS) + list(content.BOSSES)}
        names |= {w.name for w in list(content.WILDLIFE) + list(content.WEST_WILDLIFE)}
        names |= {m.name for m in content.MACHINES.values()}
        names |= {f"{t.name} tree" for t in content.TREES}
        self.assertGreater(len(names), 380)
        for name in sorted(names):
            said = words.a(name.lower())
            article, _, rest = said.partition(" ")
            with self.subTest(name=name):
                if name.lower().startswith("the "):
                    self.assertEqual(said, name.lower())
                    continue
                self.assertEqual(rest, name.lower())
                self.assertIn(article, ("a", "an", "some"))
                if article != "some":
                    self.assertEqual(article == "an", name[0].lower() in "aeiou")


class TestMessagesSayItRight(unittest.TestCase):
    def _keepsake(self, name, gift):
        """The line and the log when `name` gives their five-heart keepsake."""
        from hearthdelve.game import village
        st = fresh_state(3)
        npc = next(n for n in st.surface.npcs if n.name == name)
        npc.gifts = (gift,)
        npc.friendship = 500
        random.seed(1)
        return village._heart_reward(st, npc), st.log.messages[-1][0]

    def test_a_friends_keepsake(self):
        from hearthdelve.entities import items
        for gift, want in ((items.AMETHYST, "an amethyst"), (items.ANTLER, "an antler"),
                           (items.WOOD, "some wood"), (items.TULIP_SEEDS, "some tulip seeds"),
                           (items.TROUT, "a trout")):
            line, logged = self._keepsake("Sister Ivy", gift)
            with self.subTest(gift=gift.name):
                self.assertIn(f"Sister Ivy presses {want} into your hands.", line)
                self.assertEqual(logged, f"Sister Ivy gives you {want}.")

    def test_looking_at_a_boss_who_brings_his_own_article(self):
        from hearthdelve.data import content
        from hearthdelve.engine import rendering
        from hearthdelve.game import delve
        st = fresh_state(3)
        delve.enter(st, "barrow")
        boss = next(b for b in content.BOSSES if b.name.lower().startswith("the "))
        horror = next(b for b in content.BOSSES if b.name[0] in "AEIOU")
        import inspect
        src = inspect.getsource(rendering)
        self.assertNotIn('f"a {m.name.lower()}', src)          # no fixed article left
        from hearthdelve import words
        self.assertEqual(words.a(boss.name.lower()), boss.name.lower())
        self.assertTrue(words.a(horror.name.lower()).startswith("an "))

    def test_made_things_are_described_with_the_right_article(self):
        from hearthdelve.data import content
        from hearthdelve.entities import items
        descs = [v.desc for mod in (items, content) for v in vars(mod).values()
                 if isinstance(v, items.Item)] + [it.desc for it in content.AMMO]
        for desc in descs:
            for wrong in ("A iron", "A amethyst", "A emerald", "a amethyst", "a emerald",
                          "A adamantium"):
                self.assertNotIn(wrong, desc)
        iron_tip = next(it for it in content.AMMO if it.name == "Iron Arrow")
        self.assertTrue(iron_tip.desc.startswith("An iron-tipped arrow"))

    def test_no_message_keeps_a_fixed_article_before_a_name(self):
        """The tripwire: a new message written as "a {thing.name}" fails here."""
        import pathlib
        import re
        root = pathlib.Path(__file__).resolve().parent.parent / "hearthdelve"
        fixed = re.compile(r"""(?:^|[^A-Za-z{])[aA] \{[A-Za-z_.\[\]0-9()]*name\b""")
        found = [f"{p.relative_to(root)}:{i}: {line.strip()}"
                 for p in sorted(root.rglob("*.py"))
                 for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if fixed.search(line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
