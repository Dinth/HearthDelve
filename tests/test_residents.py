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


class TestWhatTheySayFitsItsWindow(unittest.TestCase):
    """Speech is written for the dialogue window. The counter's is sixteen
    columns narrower, and wrapping a greeting there one line at a time left a
    stub under every line too long for it: thirty of the fifty greetings the
    twelve keepers have."""

    def _keepers(self):
        from hearthdelve.game import village
        st = fresh_state(3)
        for npc in _everyone():
            shop = village.npc_shop(st, npc)
            if shop:
                yield npc, (68 if shop == "carpenter" else 56) - 4

    def test_lines_that_fit_keep_their_own_breaks(self):
        from hearthdelve.engine import ui
        said = 'Marda presses a jam into your hands.\n"For a good friend. I mean it — take it."'
        self.assertEqual(ui.wrap_prose(said, 52), said.split("\n"))

    def test_a_greeting_too_wide_is_wrapped_afresh_not_line_by_line(self):
        from hearthdelve.engine import ui
        marda = next(n for n in _everyone() if n.name == "Marda")
        lines = ui.wrap_prose(marda.blurbs[0], 52)
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(ui.wrap_speech(marda.blurbs[0], 52)), 3)    # as it was: a stub line
        self.assertEqual(" ".join(lines).split(), marda.blurbs[0].split())
        self.assertTrue(all(len(ln) <= 52 for ln in lines))

    def test_no_keepers_greeting_takes_more_lines_than_it_needs(self):
        from hearthdelve.engine import ui
        from hearthdelve.game import village
        for npc, room in self._keepers():
            said = (list(npc.blurbs) + [t for _h, t in npc.heart_blurbs]
                    + list(village._BIRTHDAY_LINES))
            for text in said:
                lines = ui.wrap_prose(text, room)
                with self.subTest(npc=npc.name, text=text[:30]):
                    self.assertLessEqual(len(lines), len(ui.wrap(text, room)))
                    self.assertTrue(all(len(ln) <= room for ln in lines))
                    self.assertEqual(" ".join(lines).split(), text.split())
                    if len(lines) > 1:               # no word left alone at the end
                        self.assertGreater(len(lines[-1]), room // 3)

    def test_the_counter_shows_the_greeting_that_way(self):
        import tcod.console
        from hearthdelve.engine import rendering, ui
        st = fresh_state(3)
        marda = next(n for n in st.surface.npcs if n.name == "Marda")
        con = tcod.console.Console(80, 50, order="F")
        rendering.render_shop(con, st, marda, 0, marda.blurbs[0])
        rows = ["".join(chr(con.ch[x, y]) for x in range(80)) for y in range(50)]
        inside = [r[r.index("│") + 1:r.rindex("│")].strip() for r in rows if r.count("│") == 2]
        want = ui.wrap_prose(marda.blurbs[0], 52)
        at = inside.index(want[0])
        self.assertEqual(inside[at:at + len(want)], want)
        self.assertIn("Parsnip Seeds", inside[at + len(want)])       # then the stock

    def test_every_everyday_line_reads_as_written_in_the_dialogue_window(self):
        from hearthdelve.engine import ui
        for npc in _everyone():
            for text in list(npc.blurbs) + [t for _h, t in npc.heart_blurbs]:
                with self.subTest(npc=npc.name, text=text[:30]):
                    self.assertEqual(ui.wrap_speech(text, 68), text.split("\n"))


if __name__ == "__main__":
    unittest.main()
