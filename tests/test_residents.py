"""Every resident is a whole person: a line in the relationships list and
something of their own to give a friend.

Rushel, Fenwick's peat-cutter, had neither. The relationships list showed
"Fenwick · " and nothing after it, and at five and eight hearts, where every
other friend presses a keepsake into your hands, Rushel gave nothing.
"""
from __future__ import annotations

import random
import unittest

from tests.common import fresh_state


def _everyone():
    from hearthdelve.data import content
    return ([n for folk in content.village_npcs().values() for n in folk]
            + content.dwarf_npcs() + content.camp_npcs() + content.solo_npcs())


class TestEveryResidentIsWhole(unittest.TestCase):
    def test_everyone_has_a_bio_and_something_to_give(self):
        for npc in _everyone():
            with self.subTest(npc=npc.name):
                self.assertTrue(npc.bio.strip())
                self.assertTrue(npc.gifts)
                self.assertTrue(npc.blurbs and npc.heart_blurbs and npc.loves)

    def test_rushel_gives_a_keepsake_at_five_hearts_and_at_eight(self):
        from hearthdelve.game import village
        st = fresh_state(3)
        rushel = next(n for n in st.surface.npcs if n.name == "Rushel")
        random.seed(0)
        self.assertIsNone(village._heart_reward(st, rushel))          # not close enough yet
        for hearts in (5, 8):
            rushel.friendship = hearts * 100
            before = sum(st.player.inventory.count(it) for it in rushel.gifts)
            self.assertIn("Rushel presses", village._heart_reward(st, rushel))
            self.assertEqual(sum(st.player.inventory.count(it) for it in rushel.gifts),
                             before + 1)
            self.assertIsNone(village._heart_reward(st, rushel))      # one to a milestone


class TestTheRelationshipsListShowsAllOfSomeone(unittest.TestCase):
    """The list cut each line under a name at the window's edge. Thirty-six of
    the thirty-seven bios were longer than that and lost their ends."""

    def _pages(self, st):
        """Every line of the list, scrolled top to bottom."""
        import tcod.console
        from hearthdelve.engine import rendering
        rows, scroll = [], 0
        while True:
            con = tcod.console.Console(80, 50, order="F")
            got = rendering.render_relationships(con, st, scroll)
            if got != scroll:                       # clamped: past the end
                break
            rows += ["".join(chr(con.ch[x, y]) for x in range(80)) for y in range(50)]
            scroll += 1
        return " ".join(" ".join(rows).replace("│", " ").split())

    def test_every_bio_and_every_loved_thing_is_shown_whole(self):
        st = fresh_state(3)
        folk = st.surface.npcs[:6] + [n for n in st.surface.npcs
                                      if n.name in ("Sedge", "Rushel", "Hollis")]
        for npc in folk:
            npc.met = True
        shown = self._pages(st)
        for npc in folk:
            with self.subTest(npc=npc.name):
                self.assertIn(" ".join(f"{npc.village} · {npc.bio}".split()), shown)
                loves = ", ".join(it.name for it in npc.loves)
                self.assertIn(" ".join(f"loves: {loves}".split()), shown)

    def test_no_line_reaches_the_window_frame(self):
        import tcod.console
        from hearthdelve.engine import rendering
        st = fresh_state(3)
        for npc in st.surface.npcs:
            npc.met = True
        con = tcod.console.Console(80, 50, order="F")
        rendering.render_relationships(con, st, 0)
        framed = [y for y in range(50) if any(chr(con.ch[x, y]) == "│" for x in range(80))]
        for y in framed:
            xs = [x for x in range(80) if chr(con.ch[x, y]) == "│"]
            inside = "".join(chr(con.ch[x, y]) for x in range(xs[0] + 1, xs[-1]))
            self.assertEqual(inside[-2:], "  ", inside)     # a margin kept at the right

    def test_an_empty_list_still_opens(self):
        import tcod.console
        from hearthdelve.engine import rendering
        st = fresh_state(3)
        for npc in st.surface.npcs:
            npc.met = False
        con = tcod.console.Console(80, 50, order="F")
        self.assertEqual(rendering.render_relationships(con, st, 0), 0)


if __name__ == "__main__":
    unittest.main()
