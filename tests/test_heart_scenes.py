"""Heart scenes: the one-time moments a friendship pays out.

A scene is written for the dialogue window. A shopkeeper's used to arrive as
the greeting at the top of the counter, whose window is sixteen columns
narrower: every line broke in two above the price list.
"""
from __future__ import annotations

import unittest

from tests.common import fresh_state


def _beside_player(st, name):
    """Stand the named villager on the tile the player faces."""
    npc = next(n for n in st.surface.npcs if n.name == name)
    p = st.player
    npc.x, npc.y = p.x + p.facing[0], p.y + p.facing[1]
    return npc


def _talk(st):
    from hearthdelve import screens
    ui = screens.UI(st, None)
    ui.top.handle(ui, "talk", ("talk",))
    return ui


class TestAKeepersSceneHasItsOwnWindow(unittest.TestCase):
    def test_a_scene_opens_as_dialogue_with_the_counter_behind_it(self):
        from hearthdelve import screens
        st = fresh_state(3)
        marda = _beside_player(st, "Marda")
        marda.friendship = 400
        ui = _talk(st)
        self.assertIsInstance(ui.top, screens.DialogueScreen)
        self.assertEqual(ui.top.line, marda.heart_events[0][1])
        self.assertIn("Marda:4", st.seen_events)
        ui.top.handle(ui, "cancel", ("cancel",))
        self.assertIsInstance(ui.top, screens.ShopScreen)      # then she trades
        self.assertEqual(ui.top.line, "")                      # the scene isn't said twice
        ui.top.handle(ui, "cancel", ("cancel",))
        self.assertIsInstance(ui.top, screens.PlayScreen)

    def test_an_everyday_greeting_still_comes_over_the_counter(self):
        from hearthdelve import screens
        st = fresh_state(3)
        _beside_player(st, "Marda")
        ui = _talk(st)
        self.assertIsInstance(ui.top, screens.ShopScreen)
        self.assertTrue(ui.top.line)

    def test_a_scene_seen_once_gives_way_to_the_counter_again(self):
        from hearthdelve import screens
        st = fresh_state(3)
        marda = _beside_player(st, "Marda")
        marda.friendship = 400
        _talk(st)
        ui = _talk(st)
        self.assertIsInstance(ui.top, screens.ShopScreen)

    def test_someone_without_a_shop_is_unchanged(self):
        from hearthdelve import screens
        st = fresh_state(3)
        wrenna = _beside_player(st, "Wrenna")
        wrenna.friendship = 400
        ui = _talk(st)
        self.assertIsInstance(ui.top, screens.DialogueScreen)
        self.assertEqual(ui.top.line, wrenna.heart_events[0][1])
        ui.top.handle(ui, "cancel", ("cancel",))
        self.assertIsInstance(ui.top, screens.PlayScreen)

    def test_converse_says_which_it_was(self):
        from hearthdelve.game import village
        st = fresh_state(3)
        marda = next(n for n in st.surface.npcs if n.name == "Marda")
        self.assertFalse(village.converse(st, marda)[1])
        marda.friendship = 400
        text, scene = village.converse(st, marda)
        self.assertTrue(scene)
        self.assertEqual(text, marda.heart_events[0][1])


if __name__ == "__main__":
    unittest.main()
