"""Heart scenes: the one-time moments a friendship pays out.

Every resident has two. Only eleven of the forty-two did, so most
friendships ran to ten hearts without a single scene — no child, innkeeper,
fisher, dwarf or woodcutter had one.

A scene is written for the dialogue window. A shopkeeper's used to arrive as
the greeting at the top of the counter, whose window is sixteen columns
narrower: every line broke in two above the price list.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest

import tcod.console

from tests.common import fresh_state, shared_state


def _everyone():
    from hearthdelve.data import content
    return ([n for folk in content.village_npcs().values() for n in folk]
            + content.dwarf_npcs() + content.camp_npcs() + content.solo_npcs())


def _raised(*works):
    """A stand-in state with these great works raised, in this order."""
    import types
    return types.SimpleNamespace(projects=[
        {"id": pid, "state": "done", "ready_at": day} for day, pid in enumerate(works, 1)])


def _tellings(scene):
    """Every way a scene can be told: its text — or, for one that turns on
    what the player has raised, its telling with nothing raised and with each
    great work the latest."""
    from hearthdelve.data import content
    if not callable(scene):
        return [scene]
    return [scene(_raised())] + [scene(_raised(pid)) for pid in content.PROJECTS]


def _scenes():
    for npc in _everyone():
        for hearts, scene in npc.heart_events:
            for text in _tellings(scene):
                yield npc, hearts, text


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


class TestEveryoneHasScenes(unittest.TestCase):
    def test_every_resident_has_two_scenes_in_rising_order(self):
        from hearthdelve.entities.npc import MAX_HEARTS
        folk = _everyone()
        self.assertEqual(len(folk), 42)
        for npc in folk:
            tiers = [h for h, _ in npc.heart_events]
            with self.subTest(npc=npc.name):
                self.assertEqual(len(tiers), 2)
                self.assertLess(tiers[0], tiers[1])
                self.assertTrue(all(1 <= h <= MAX_HEARTS for h in tiers))

    def test_names_are_unique_because_a_seen_scene_is_kept_by_name(self):
        names = [n.name for n in _everyone()]
        self.assertEqual(len(names), len(set(names)))

    def test_no_scene_is_told_twice(self):
        self.assertEqual(sum(len(n.heart_events) for n in _everyone()), 84)
        texts = [t for _n, _h, t in _scenes()]
        self.assertEqual(len(texts), len(set(texts)))

    def test_a_scene_reads_as_it_was_written(self):
        """No line re-broken by the window, so no word stranded on a line of
        its own; and short enough to sit in one window."""
        from hearthdelve.engine import ui
        for npc, hearts, text in _scenes():
            with self.subTest(npc=npc.name, hearts=hearts):
                self.assertEqual(ui.wrap_speech(text, 68), text.split("\n"))
                self.assertLessEqual(text.count("\n") + 1, 6)
                self.assertEqual(text.count('"') % 2, 0)       # speech opened is closed

    def test_the_dialogue_window_shows_every_word(self):
        from hearthdelve.engine import rendering
        st = shared_state(3)
        for npc, hearts, text in _scenes():
            con = tcod.console.Console(80, 50, order="F")
            rendering.render_dialogue(con, st, npc, text)
            rows = ["".join(chr(con.ch[x, y]) for x in range(80)) for y in range(50)]
            shown = " ".join(" ".join(rows).replace("│", " ").split())
            with self.subTest(npc=npc.name, hearts=hearts):
                self.assertIn(" ".join(text.split()), shown)


class TestScenesFire(unittest.TestCase):
    def _reloaded(self, st, forget=None):
        """The state saved and loaded again — optionally as an older save,
        written before the named field existed."""
        from hearthdelve.engine import save
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "save.json")
            save.save(st, path)
            if forget:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                del data[forget]
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
            return save.load(path)

    def _hear(self, st, npc, hearts):
        from hearthdelve.game import village
        npc.friendship = hearts * 100
        return village.converse(st, npc)

    def test_each_scene_plays_at_its_tier_and_only_once(self):
        st = fresh_state(3)
        for npc in _everyone():
            (h1, first), (h2, second) = npc.heart_events
            first, second = (s(st) if callable(s) else s for s in (first, second))
            with self.subTest(npc=npc.name):
                self.assertFalse(self._hear(st, npc, h1 - 1)[1])       # not yet
                self.assertEqual(self._hear(st, npc, h1), (first, True))
                self.assertFalse(self._hear(st, npc, h1)[1])           # only the once
                self.assertEqual(self._hear(st, npc, h2), (second, True))
                self.assertFalse(self._hear(st, npc, h2)[1])
                self.assertLessEqual({f"{npc.name}:{h1}", f"{npc.name}:{h2}"},
                                     st.seen_events)

    def test_a_scene_warms_the_friendship(self):
        st = fresh_state(3)
        gilda = next(n for n in st.surface.npcs if n.name == "Gilda")
        gilda.talked_today = True                 # the day's greeting already had
        before = st.player.karma
        self._hear(st, gilda, 4)
        self.assertEqual(gilda.friendship, 450)
        self.assertEqual(st.player.karma, before + 1)

    def test_an_old_friend_from_an_older_save_still_gets_both(self):
        """A save from before these scenes holds a friend at ten hearts and no
        record of a scene: they come one to a conversation, in order."""
        st = fresh_state(3)
        pell = next(n for n in st.surface.npcs if n.name == "Old Pell")
        pell.friendship = 1000
        st2 = self._reloaded(st, forget="seen_events")
        self.assertEqual(st2.seen_events, set())
        pell2 = next(n for n in st2.surface.npcs if n.name == "Old Pell")
        self.assertEqual(pell2.hearts, 10)
        self.assertEqual(self._hear(st2, pell2, 10), (pell2.heart_events[0][1], True))
        self.assertEqual(self._hear(st2, pell2, 10), (pell2.heart_events[1][1], True))
        self.assertFalse(self._hear(st2, pell2, 10)[1])

    def test_a_scene_seen_stays_seen_across_a_save(self):
        st = fresh_state(3)
        finn = next(n for n in st.surface.npcs if n.name == "Finn")
        self.assertTrue(self._hear(st, finn, 4)[1])
        st2 = self._reloaded(st)
        finn2 = next(n for n in st2.surface.npcs if n.name == "Finn")
        self.assertIn("Finn:4", st2.seen_events)
        self.assertFalse(self._hear(st2, finn2, 4)[1])


class TestKesksKeystoneIsOffWhatYouRaised(unittest.TestCase):
    """Kesk's second scene gives you the spare keystone of a great work. It
    said "off the Deep Forge" to a player who had raised nothing at all."""

    def _told(self, st):
        from hearthdelve.game import village
        kesk = next(n for n in st.surface.npcs if n.name == "Kesk")
        st.seen_events.add("Kesk:4")
        kesk.friendship = 700
        text, scene = village.converse(st, kesk)
        self.assertTrue(scene)
        return " ".join(text.split())

    def _raise(self, st, pid, day):
        from hearthdelve.game import projects
        proj = projects.get(st, pid)
        proj["state"], proj["ready_at"] = "done", day

    def test_with_nothing_raised_he_names_no_work(self):
        from hearthdelve.data import content
        told = self._told(fresh_state(3))
        self.assertIn("cut ahead", told)
        self.assertIn("Whatever you raise first", told)
        for d in content.PROJECTS.values():
            self.assertNotIn(d.name.removeprefix(d.village + " "), told)

    def test_a_work_only_funded_or_building_is_not_yet_a_wall(self):
        from hearthdelve.game import projects
        st = fresh_state(3)
        projects.get(st, "deep_forge")["state"] = "building"
        self.assertIn("cut ahead", self._told(st))

    def test_he_names_the_work_you_raised(self):
        st = fresh_state(3)
        self._raise(st, "lighthouse", 40)
        told = self._told(st)
        self.assertIn("This one's off the Lighthouse.", told)
        self.assertIn("Whatever you raise next", told)
        self.assertNotIn("Deep Forge", told)

    def test_of_several_he_names_the_latest(self):
        st = fresh_state(3)
        self._raise(st, "deep_forge", 30)
        self._raise(st, "shrine", 75)
        self._raise(st, "causeway", 52)
        self.assertIn("This one's off the Shrine of the Seasons.", self._told(st))

    def test_the_deep_forge_still_gets_its_keystone(self):
        st = fresh_state(3)
        self._raise(st, "deep_forge", 30)
        self.assertIn("This one's off the Deep Forge.", self._told(st))


if __name__ == "__main__":
    unittest.main()
