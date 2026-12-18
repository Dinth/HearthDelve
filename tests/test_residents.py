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


if __name__ == "__main__":
    unittest.main()
