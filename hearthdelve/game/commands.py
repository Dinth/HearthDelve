"""Player commands and world interactions — the verbs of the game.

These functions mutate GameState (move, work a tile, eat, equip, run, rest…)
and write to the message log; none of them touch the console. The UI screens
in screens.py call them, keeping presentation and simulation apart.
"""
from __future__ import annotations

import random

from .. import words
from ..engine import constants as C
from ..entities import items
from ..world import tile
from . import actions, combat, crafting, delve, farming, fishing, skills, turns
from .state import GameState


def _cheat_locations(state: GameState):
    """(label, target) teleport targets for the cheat menu. Targets are surface
    (x, y) coords, or a special string for the far places."""
    surf = state.surface
    locs = [("Home (the farm)", surf.spawn)]
    for name, c in getattr(surf, "village_centers", {}).items():
        locs.append((name, c))
    for b in surf.buildings:
        if b.get("kind") == "hut":
            locs.append(("The Wildwood hut", b["front"]))
    for (dx, dy) in surf.dungeons:
        locs.append((f"Enter dungeon — {surf.dungeon_kind.get((dx, dy), 'delve')}", (dx, dy)))
    locs.append(("The Westreach (volcano)", "west:volcano"))
    locs.append(("Khazgrim (the dwarf town)", "west:khazgrim"))
    return locs


def _cheat_go(state: GameState, target) -> None:
    """Teleport to a surface spot — or, if it's a dungeon entrance, drop right
    into the dungeon. String targets reach the Westreach and Khazgrim."""
    if state.world.is_dungeon:
        delve.leave_to_surface(state)          # back to the open air first
    if isinstance(target, str) and target.startswith("west:"):
        from ..world import westgen, tile as _t
        import numpy as _np
        if state.west is None:
            state.west = westgen.generate(state.seed)
        west = state.west
        if target == "west:volcano":
            lava = _np.argwhere(west.tiles == _t.LAVA)
            cx, cy = ((int(lava[:, 0].mean()), int(lava[:, 1].mean())) if len(lava)
                      else west.spawn)
            state.world = west
            state.player.x, state.player.y = _edge_landing(west, cx + 12, cy, step=1)
        else:                                  # Khazgrim: straight down the mine
            mouth = next((pos for pos, k in west.dungeon_kind.items()
                          if k == "dwarfhold"), west.spawn)
            state.world = west
            state.player.x, state.player.y = mouth
            delve.enter(state, "dwarfhold")
            from ..world import dwarftown
            while state.depth < dwarftown.TOWN_DEPTH:
                delve.descend(state)
        state.cam_focus = None
        return
    surf = state.surface
    state.world = surf                          # a surface target from anywhere
    state.player.x, state.player.y = target
    if target in surf.dungeons:                # a dungeon mouth — descend into it
        delve.enter(state, surf.dungeon_kind.get(target, "mine"))


# which wild-mushroom item each surface mushroom tile yields when foraged
_MUSHROOM_ITEM = {
    tile.BUTTON_MUSHROOM: items.BUTTON_MUSHROOM,
    tile.PARASOL_MUSHROOM: items.PARASOL_MUSHROOM,
    tile.BOLETE: items.BOLETE,
    tile.CHANTERELLE: items.CHANTERELLE,
}

# which herb item each wild-herb tile yields when foraged
_HERB_ITEM = {
    tile.HERB_CHAMOMILE: items.CHAMOMILE,
    tile.HERB_YARROW: items.YARROW,
    tile.HERB_COMFREY: items.COMFREY,
    tile.HERB_LAVENDER: items.LAVENDER,
    tile.HERB_SAGE: items.SAGE,
    tile.HERB_MANDRAKE: items.MANDRAKE,
}


def _npc_at(state: GameState, x: int, y: int):
    """Someone standing on (x, y), if any — a villager above ground, or one
    of the dwarves in Khazgrim (their town is a dungeon floor, and you could
    walk straight onto Thrunn at his forge)."""
    for n in state.world.npcs:
        if (n.x, n.y) == (x, y):
            return n
    return None


def _entity_at(state: GameState, x: int, y: int) -> bool:
    """Whether a creature, farm animal, or villager occupies (x, y) — a run
    should never barrel onto one."""
    if combat.mob_at(state, x, y) is not None:
        return True
    if _npc_at(state, x, y) is not None:
        return True
    if not state.world.is_dungeon:
        from . import husbandry
        if husbandry.animal_at(state, x, y) is not None:
            return True
    return False


def _scoop_gold(state: GameState) -> None:
    """Pick up a gold pile the player is standing on (dungeon vaults)."""
    p = state.player
    if state.world.tile_at(p.x, p.y).kind == "gold":
        # a gentler depth curve — vaults were a runaway daily gold pump
        amt = random.randint(15, 40) + state.world.depth * 4
        p.gold += amt
        state.world.tiles[p.x, p.y] = _floor_of(state.world)
        state.log.add(f"You scoop up {amt}g!", (244, 216, 110))


THREAT_RANGE = 6          # a menacing creature this close breaks your concentration


def _threats_near(state: GameState) -> list:
    """Every dangerous creature within THREAT_RANGE (an awake dungeon monster,
    or roused wildlife) — peaceful critters and villagers don't count."""
    p = state.player
    out = []
    for m in state.world.monsters:
        if not m.alive:
            continue
        if getattr(m, "kind", "monster") == "wildlife":
            if not m.hostile:
                continue                          # a grazing rabbit won't stop you
        elif not m.awake:
            continue                              # a sleeping mob is no threat yet
        if max(abs(m.x - p.x), abs(m.y - p.y)) <= THREAT_RANGE:
            out.append(m)
    return out


def _threat_near(state: GameState):
    """The first such creature, or None."""
    near = _threats_near(state)
    return near[0] if near else None


def new_threat(state: GameState, known: frozenset):
    """A threat that wasn't there (by ``known``, a set of ids) when a long task
    began — the one worth breaking off for. What you chose to work beside
    doesn't stop you; it just doesn't wait."""
    return next((m for m in _threats_near(state) if id(m) not in known), None)


def _felled(state: GameState, target, new_tile, tx: int, ty: int) -> None:
    """A tree coming down is recorded for the screen: it goes over away from you."""
    if target.kind == "tree" and new_tile is not None:
        p = state.player
        state.happen("fell", tx, ty, glyph=target.glyph, colour=tuple(int(c) for c in target.fg),
                     away=((tx > p.x) - (tx < p.x), (ty > p.y) - (ty < p.y)))


def work_strike(state: GameState, b: dict) -> None:
    """One beat of a long tool action, recorded for the screen: chips fly and
    the work's progress shows (see engine/effects.py)."""
    total = b.get("total") or 1
    state.happen("strike", b["tx"], b["ty"], tool=b["item"].name,
                 done=max(0.0, min(1.0, 1.0 - b["left"] / total)))


def _pick_rings(state: GameState, item, tx: int, ty: int) -> None:
    """Mining underground is loud: the pick's ring may wake something
    sleeping nearby (see combat.make_noise)."""
    if item is items.PICKAXE and state.world.is_dungeon:
        if combat.make_noise(state, tx, ty, combat.PICK_NOISE, combat.PICK_STIR):
            state.log.add("Your pick rings through the rock — something stirs.", (224, 170, 120))


def _finish_busy(state: GameState, b: dict) -> None:
    """Complete a long, animated tool action (chop/mine) once its time is up."""
    p = state.player
    _felled(state, b["target"], b["new_tile"], b["tx"], b["ty"])
    if b["new_tile"] is not None:
        state.world.tiles[b["tx"], b["ty"]] = b["new_tile"]
    p.energy = max(0, p.energy - b["stamina"])
    state.log.add(b["msg"])
    with state.noting_gains([(b["tx"], b["ty"])]):
        _gather_drop(state, b["item"], b["target"])
    _pick_rings(state, b["item"], b["tx"], b["ty"])
    if b.get("steal"):
        from . import land
        land.penalize(state, b["tx"], b["ty"], b["steal"])


# Ground soft enough to take a footprint: sand, always; open ground, when
# winter has laid snow over it.
_PRINTS_IN_WINTER = frozenset(("grass", "meadow", "tall_grass", "fog_grass", "dirt_path",
                               "path", "moor", "hill", "scree", "marsh", "sand",
                               "ruins_floor"))


def _leave_print(state: GameState) -> None:
    """A step on sand, or on snow-covered ground, leaves a print for the screen
    to show for a while (see engine/effects.py)."""
    w, p = state.world, state.player
    if w.is_dungeon:
        return
    name = w.tile_at(p.x, p.y).name
    if name == "sand" or (state.season == "Winter" and name in _PRINTS_IN_WINTER):
        state.happen("step", p.x, p.y)


def _apply_walk(state: GameState, on_road: bool) -> None:
    """Spend the time and stamina of one step, scaled by how laden you are.

    Time always advances (a heavy pack slows you everywhere, so monsters get
    their turns). Stamina is spent only above ground — roads and a Brisk meal
    still spare you the *base* footfall, but the weight of a real haul tells on
    you even on a good road (see game.encumbrance)."""
    from . import encumbrance as enc
    _leave_print(state)
    ratio = enc.load_ratio(state)
    base_time = C.ROAD_MOVE_SECONDS if on_road else C.MOVE_SECONDS
    turns.advance_time(state, max(1, round(base_time * enc.time_mult(ratio))))
    if state.world.is_dungeon:
        return
    brisk = skills.active_buff(state) == "brisk"
    base = 0.0 if (on_road or brisk) else float(C.WALK_STAMINA)
    load = enc.load_stamina(ratio) * (0.6 if on_road else 1.0)   # roads carry easier
    cost = int(round(base + load))
    if cost:
        state.player.energy = max(0, state.player.energy - cost)


def _herbarium_bonus(state: GameState, item, q: int) -> None:
    """Hall of Wonders perk: a completed Herbarium makes the Vale's green bounty
    come freely — a chance at a second specimen when foraging herbs & fungi."""
    from . import collection
    if collection.perk_earned(state, "Herbarium") and random.random() < 0.30:
        state.player.inventory.add(item, 1, quality=q)
        state.log.add("  The green comes freely to your hand — a second.", C.DIM)


_BLESSINGS = ("hearty", "tiller", "forager", "brisk", "warded")


def _days_draw(state: GameState, salt: int):
    """A random draw fixed for this world and this day (so reloading can't
    re-roll it), salted per use. The shrine and the Scriptorium used to take
    `day % n`, a fixed rotation you could set a calendar by."""
    import random
    return random.Random((state.seed * 1_000_003 + state.day * 7_919 + salt) & 0x7FFFFFFF)


def _pray(state: GameState) -> None:
    """Bow at an altar. Once the Shrine of the Seasons is raised, a prayer draws
    down a daily blessing (a random boon lasting the day); otherwise it's a quiet
    moment worth a little karma."""
    from . import projects, karma
    if not projects.done(state, "shrine"):
        state.log.add("You bow your head at the altar a while. It is quiet, and kind, here.", C.DIM)
        if state.stats.get("prayed_day") != state.day:
            state.stats["prayed_day"] = state.day
            karma.adjust(state, 1)
        return
    if state.stats.get("blessed_day") == state.day:
        state.log.add("The season's blessing is already upon you today.", C.DIM)
        return
    state.stats["blessed_day"] = state.day
    blessing = _days_draw(state, 31).choice(_BLESSINGS)    # the season's whim, fixed for the day
    # The season favours the kind: a good soul's blessing lingers longer, and the
    # devout are mended a little; the wicked get only a grudging, short boon.
    k = state.player.karma
    minutes = max(360, 720 + k * 3)                        # +100 karma ≈ 17h, -100 ≈ 7h
    skills.apply_buff(state, blessing, minutes=minutes)
    msg = f"You pray at the shrine — a blessing settles over your day: {skills.BUFFS[blessing]}."
    if k >= 25:                                            # kindly and above: a gentle mending
        mend = 6 + k // 12
        p = state.player
        p.hp = min(p.max_hp, p.hp + mend)
        p.gain_energy(mend)
        msg += " The season's grace mends you a little, too."
    state.log.add(msg, (232, 216, 150))
    karma.adjust(state, 1)


def _study(state: GameState) -> None:
    """Study at the Scriptorium's lectern: once a day, puzzle out a recipe you
    don't yet know (a cook dish or a herbal remedy) — practice's bookish cousin."""
    from . import projects
    from ..data import content
    if not projects.done(state, "scriptorium"):
        state.log.add("Crates of half-copied records. Fine reading, once it's restored.", C.DIM)
        return
    if state.stats.get("studied_day") == state.day:
        state.log.add("You've studied enough for one day — the letters swim.", C.DIM)
        return
    pool = [r.name for r in content.RECIPES
            if r.kind in ("cook", "remedy") and r.name not in state.known_recipes]
    if not pool:
        state.log.add("You've mastered every recipe in the library already.", C.DIM)
        return
    state.stats["studied_day"] = state.day
    name = _days_draw(state, 47).choice(sorted(pool))   # whatever falls open today
    state.known_recipes.add(name)
    state.log.add(f"You pore over the books and work out {name}!", (232, 216, 150))


def _bathe(state: GameState) -> None:
    """Soak in the Bathhouse basin: sweat off any sickness and restore a good
    deal of stamina, at the cost of a couple of hours (the time self-limits it)."""
    from . import projects
    p = state.player
    if not projects.done(state, "bathhouse"):
        state.log.add("An empty basin and cold flagstones. A proper bath would be a mercy.", C.DIM)
        return
    cured = "sick" in p.status
    p.status.pop("sick", None)
    p.gain_energy(120)
    msg = "You soak in the warm bath — the weariness melts away (+stamina)"
    if cured:
        msg += ", and the marsh-sickness sweats out of you"
    state.log.add(msg + ".", (180, 224, 224))
    turns.advance_time(state, 2 * 3600)         # a good long soak — two hours (advance_time is in seconds)


def try_move(state: GameState, dx: int, dy: int) -> None:
    p = state.player
    p.facing = (dx, dy)
    nx, ny = p.x + dx, p.y + dy
    # bump a farm animal to pet it or collect its produce (never a strike)
    if not state.world.is_dungeon:
        from . import husbandry
        a = husbandry.animal_at(state, nx, ny)
        if a is not None:
            with state.noting_gains([(a.x, a.y)]):
                husbandry.interact_animal(state, a)
            turns.advance_time(state, C.HARVEST_COST[1])
            return
    # bump-attack a creature instead of moving onto it (dungeon monster or
    # surface wildlife — striking a critter is a choice, not an accident)
    m = combat.mob_at(state, nx, ny)
    if m is not None:
        combat.player_attack(state, m)
        turns.advance_time(state, C.ATTACK_COST[1])   # a combat turn
        return
    # don't stand on top of a villager — nudge the player to talk/gift instead
    n = _npc_at(state, nx, ny)
    if n is not None:
        state.log.add(f"You greet {n.name}. (Shift+C to talk, f to give a gift)", C.DIM)
        return
    # bump a civic landmark's fitting to use it: pray at an altar, study at a
    # lectern, soak in a bathhouse basin (each grants its restored project's perk)
    if not state.world.is_dungeon:
        _fx = {"altar": _pray, "lectern": _study, "bath": _bathe}.get(
            state.world.tile_at(nx, ny).kind)
        if _fx is not None:
            _fx(state)
            return
    if state.world.walkable(nx, ny):
        p.x, p.y = nx, ny
        _scoop_gold(state)                                      # scoop up a gold pile
        on_road = _is_road(state, nx, ny)                       # roads/bridges/cobble: fast & easy
        _apply_walk(state, on_road)                             # time + stamina, scaled by load
        if state.world.is_dungeon:
            delve.update_fov(state)
            _dungeon_tile_fx(state)
        else:
            _surface_tile_fx(state)
    else:
        if not state.world.in_bounds(nx, ny):
            # Walking off the western edge crosses into the Westreach (and the
            # Westreach's eastern edge leads home) — the world is wider than
            # the map.
            if nx < 0 and state.world is state.surface:
                _cross_to_west(state)
            elif state.west is not None and state.world is state.west \
                    and nx >= state.world.width:
                _cross_to_surface(state)
            return
        t = state.world.tile_at(nx, ny)
        blocked = {
            "water": "The water is too deep to wade through.",
            "wall": "A wall blocks the way.",
            "fence": "A fence pens in the plot.",
            "ore": "An ore vein — you'll need a pickaxe.",
            "bin": "The shipping bin sits here.",
            "foliage": "Dense foliage blocks the way — clear it with a machete.",
            "shrub": "A shrub blocks the way — clear it with a machete.",
            "shrub_berry": "A berry shrub blocks the way — clear it with a machete.",
            "chest": "A sturdy chest — press g to open it.",
        }
        msg = blocked.get(t.kind)
        if msg:
            state.log.add(msg, C.DIM)


def _floor_of(w) -> int:
    """This dungeon's re-skinned floor tile (so a mined vein or sprung trap heals
    to the kind's palette, not a bright generic scar). Falls back to the default."""
    return getattr(w, "floor_tile", 0) or tile.DUNGEON_FLOOR


def _spring_trap(state: GameState) -> None:
    """Trigger the trap under the player and disarm the tile."""
    p, w = state.player, state.world
    w.tiles[p.x, p.y] = _floor_of(w)
    roll = random.random()
    if roll < 0.34:
        # Armour turns a dart as it turns a blow; it used to pass straight
        # through, and grows with the depth.
        raw = random.randint(2, 4) + w.depth
        dmg = combat.soak(raw, combat.player_pv(state))
        p.hp -= dmg
        spared = f" (your armour turns {raw - dmg} aside)" if dmg < raw else ""
        state.log.add(f"A dart trap fires — you take {dmg} damage!{spared}", (228, 120, 110))
    elif roll < 0.67:
        loss = random.randint(4, 8)
        p.energy = max(0, p.energy - loss)
        turns.advance_time(state, 60)
        state.log.add(f"A snare! You struggle free (−{loss} stamina).", (228, 186, 110))
    else:
        for m in w.monsters:
            m.awake = True
        state.log.add("An alarm trap clatters — the whole floor stirs!", (228, 208, 120))


MIASMA_CHANCE = 0.003       # per step of wet marsh; ~1 trip in 3 brings something home


def _surface_tile_fx(state: GameState) -> None:
    """React to stepping onto a surface tile. The deep fen breathes a miasma:
    lingering in the wet marsh can breed a wasting sickness — a low, drifting
    chance, warded off by herbal tea and never while you're already ill. The
    illness costs DAYS now (see combat.STATUS), so catching it is rarer than it
    was when it passed in a handful of turns."""
    p, w = state.player, state.world
    if w.tiles[p.x, p.y] not in (tile.MARSH, tile.FOG_GRASS):
        return
    from . import skills, combat
    if "sick" in p.status or skills.active_buff(state) == "warded":
        return
    if random.random() < MIASMA_CHANCE:
        combat.apply_status(state, "sick")
        state.log.add("A foul miasma rises off the bog — it settles cold in your chest.",
                      combat.STATUS["sick"]["color"])


def _dungeon_tile_fx(state: GameState) -> bool:
    """React to the tile the player just stepped onto underground. Springs a
    trap, drags through rubble, and spots nearby hidden traps. Returns True if
    a trap went off (so a run stops)."""
    w = state.world
    if not w.is_dungeon:
        return False
    p = state.player
    sprang = False
    pos = (p.x, p.y)
    kind = w.tile_at(p.x, p.y).kind
    if pos in w.hidden_traps:              # an unspotted trap underfoot
        w.hidden_traps.discard(pos)
        _spring_trap(state)
        sprang = True
    elif kind == "trap":                   # an already-spotted trap, stepped on anyway
        _spring_trap(state)
        sprang = True
    elif kind == "rubble":
        turns.advance_time(state, C.MOVE_SECONDS)   # loose footing, slow going
    from . import attrs
    spot = min(0.9, 0.4 + 0.03 * attrs.mod(state, "Pe"))   # keen eyes spot the seams
    for ddx in (-1, 0, 1):                 # notice adjacent hidden traps
        for ddy in (-1, 0, 1):
            xy = (p.x + ddx, p.y + ddy)
            if xy in w.hidden_traps and random.random() < spot:
                w.hidden_traps.discard(xy)
                w.tiles[xy] = tile.TRAP
    return sprang


def use_tool(state: GameState) -> dict | None:
    """Use the active hotbar item on the tile the player is facing.

    Seeds plant; the watering can waters a crop if one is there; other tools
    fall through to the pure resolver.

    Returns None when the action resolved (or couldn't start), ``{"fishing":
    ctx}`` when a bite opens the reel minigame, or a busy-context dict when a
    long task (chop/mine) begins and should animate over frames — see
    screens.PlayScreen.
    """
    from ..data import content
    from . import actions

    p = state.player
    item = p.active_tool
    if item is None:
        state.log.add("Nothing selected (press 1-9).", C.DIM)
        return

    fx, fy = p.facing
    tx, ty = p.x + fx, p.y + fy
    if not state.world.in_bounds(tx, ty):
        state.log.add("There's nothing there to work on.", C.DIM)
        return

    # Seed pouch: plant the selected seed (crop) or sapling (tree).
    if item is items.SEED_POUCH:
        seed = p.active_seed
        if seed is None or p.inventory.count(seed) < 1:
            state.log.add("Seed pouch empty — buy seeds/saplings, or press 7 to cycle.", C.DIM)
            return
        if seed.kind == "sapling":
            farming.plant_tree(state, tx, ty, seed)
        else:
            farming.plant(state, tx, ty, seed)
        return

    # Fishing rod cast at water.
    if item is items.FISHING_ROD and state.world.tile_at(tx, ty).kind == "water":
        threat = _threat_near(state)
        if threat is not None:                    # your choice — it won't wait on the fish
            state.log.add(f"You cast with {words.a(threat.name.lower())} lurking near — "
                          "it will have its chance at you.", C.WARN_COLOR)
        ctx = fishing.begin(state, tx, ty)
        return {"fishing": ctx} if ctx else None

    # Watering can over a planted tile waters the crop directly.
    if item is items.WATERING_CAN and (tx, ty) in state.world.crops:
        if p.energy <= 0:
            state.log.add("You're too exhausted. Eat something, or sleep.", C.DIM)
            return None
        if farming.water_crop(state, tx, ty):
            state.happen("water", tx, ty, crop=True)
            tier = p.tool_tier.get(items.WATERING_CAN, 0)
            p.energy = max(0, p.energy - max(1, round(C.WATER_COST[0] * (1 - 0.12 * tier))))
            turns.advance_time(state, C.WATER_COST[1])
            return None

    target = state.world.tile_at(tx, ty)
    success, new_tile, msg = actions.resolve_tool(item, target, state.world)
    if not success:
        state.log.add(msg, C.DIM)
        return None

    # The deep rock outgrows a cheap pickaxe — but it never refuses you.
    # Under-tooled mining is slow, sweaty and wasteful (see _gather_drop), so
    # a stubborn delver can always chip at the deeps; the smithy just makes
    # the same rock cheap. Progression as efficiency, not permission.
    underpick = 0
    if (item is items.PICKAXE and state.world.is_dungeon
            and target.name in ("ore_vein", "gem_vein")):
        need = _pick_tier_for_depth(state.world.depth)
        have = p.tool_tier.get(items.PICKAXE, 0)
        underpick = max(0, need - have)
        if underpick:
            state.log.add(f"Your {C.TOOL_TIERS[have].lower()} pickaxe barely bites this "
                          f"rock — slow, wasteful work. ({C.TOOL_TIERS[need]} would serve.)",
                          C.DIM)

    # Whose land is this? Tilling/working another's land is refused; felling
    # their tree or clearing their brush is vandalism — allowed once confirmed,
    # but it costs karma and the owner's regard.
    from . import land
    steal = False
    if land.owned_by_other(state, tx, ty):
        # Breaking another's ground is the same trespass as felling their tree
        # (it used to be refused outright, while the tree was only frowned on).
        trespass = "ground" if (item is items.HOE or new_tile == tile.TILLED) else "growth"
        gate = land.check_take(state, tx, ty, trespass)
        if gate == "confirm":
            return None
        steal = trespass if gate == "steal" else False

    if p.energy <= 0:
        state.log.add("You're too exhausted. Eat something, or sleep.", C.DIM)
        return None

    if item.kind == "weapon":
        # a weapon doing a tool's job: slower and more tiring than the real tool
        cat = content.profile_of(item).category
        base = C.CHOP_COST if cat == "axe" else C.MACHETE_COST
        stamina, seconds = base[0] + 2, int(base[1] * 1.5)
    else:
        from . import jewelry
        stat = content.TOOL_STATS.get(item)
        tier = p.tool_tier.get(item, 0)          # 0 Wooden … 5 Mithril
        # Each tier eases the work by 12% — a Mithril tool costs 40% of the
        # wooden one's sweat, but never nothing: the tool ladder stretches the
        # day's stamina budget rather than deleting it.
        stamina = max(1, round(stat.stamina * (1 - 0.12 * tier))) if stat else 1
        if item in p.tool_affix:                 # an imbued tool works with less effort
            stamina = max(1, stamina - 1)
        # An amethyst — set in this tool or worn as jewellery — eases the effort.
        discount = round(jewelry.tool_gem_bonus(state, item, "energy")
                         + jewelry.cozy_bonus(state, "energy"))
        if discount:
            stamina = max(1, stamina - discount)
        # Finer tools also work FASTER — each tier shaves 10% off the action time,
        # so a full upgrade (Mithril) halves it. Time is the day's real currency,
        # so this is what makes the tool ladder worth the metal.
        base_secs = stat.seconds if stat else C.USE_SECONDS
        seconds = max(1, round(base_secs * (1 - 0.10 * tier)))
    # Fighting rock above your pick's band: half again the time and sweat per
    # band you're short — punishing, never impossible.
    if underpick:
        stamina = round(stamina * (1 + 0.5 * underpick))
        seconds = round(seconds * (1 + 0.5 * underpick))
    # The dark weighs on you: every floor down, work drains a little more —
    # so how deep a delve can run is bounded by stamina, and by the tools and
    # meals that spare it.
    if state.world.is_dungeon:
        stamina += state.world.depth // 3
    share = rain_toll(state)
    if share:
        stamina += rain_points(state, stamina)
        if state.stats.get("rain_told") != state.day:      # said once a day, not at every swing
            state.stats["rain_told"] = state.day
            cloaked = state.player.equipment.get("cloak") is not None
            state.log.add(f"Wet work: the {state.weather.lower()} costs you "
                          f"{round(share * 100)}% more stamina on tasks out of doors today."
                          + (" Your cloak takes the worst of it." if cloaked
                             else " A cloak would turn it."), C.DIM)
    if new_tile is not None and state.world.is_dungeon and new_tile == tile.GRASS:
        new_tile = _floor_of(state.world)     # mined rock/ore heals to the kind's floor

    # Long tasks (felling a tree, breaking rock) play out over a few seconds so
    # the world moves around you — and a menacing creature can break them off.
    if seconds >= LONG_ACTION_SECONDS:
        near = _threats_near(state)
        if near:                                  # your choice: it won't wait while you work
            state.log.add(f"You set to work with {words.a(near[0].name.lower())} close by — "
                          "it won't wait on you.", C.WARN_COLOR)
        else:
            state.log.add(f"You set to work with the {item.name.lower()}...", C.DIM)
        return {"left": seconds, "total": seconds, "item": item, "tx": tx, "ty": ty,
                "target": target, "new_tile": new_tile, "stamina": stamina, "msg": msg,
                "steal": steal, "ack": frozenset(id(m) for m in near)}

    # Short tasks resolve at once.
    _felled(state, target, new_tile, tx, ty)
    if item is items.WATERING_CAN and target.name == "tilled":
        state.happen("water", tx, ty)
    if new_tile == tile.TILLED:
        state.happen("till", tx, ty)
    if new_tile is not None:
        state.world.tiles[tx, ty] = new_tile
    p.energy = max(0, p.energy - stamina)
    turns.advance_time(state, seconds)
    state.log.add(msg)
    with state.noting_gains([(tx, ty)]):
        _gather_drop(state, item, target)
    _pick_rings(state, item, tx, ty)
    if steal:
        land.penalize(state, tx, ty, steal)
    elif new_tile == tile.TILLED:
        land.note_claim(state, [(tx, ty)])
    return None


def _pick_tier_for_depth(depth: int) -> int:
    """Minimum pickaxe tier to break veins at a depth — aligned with the ore
    bands (see content._ore_band): the band you can drop into is roughly the
    band your current pick was forged from."""
    if depth <= 1:
        return 0        # Wooden — copper & tin country
    if depth <= 3:
        return 1        # Bronze — the iron/silver band
    if depth <= 5:
        return 2        # Iron — gold & platinum
    if depth <= 7:
        return 3        # Steel — adamantite runs
    return 4            # Adamantium — the mithril deeps


def _gather_drop(state: GameState, item, target) -> None:
    """Chopping and mining yield raw materials, XP, and progress."""
    from . import skills
    from ..data import content
    inv = state.player.inventory
    if item.kind == "weapon":                          # a weapon used as a tool — poor yield
        cat = content.profile_of(item).category
        if cat == "axe" and target.kind == "tree":
            inv.add(items.WOOD, 1)
            state.bump("trees_chopped")
            skills.gain(state, "Foraging", 4)
            state.log.add("  (+1 Wood — a weapon makes clumsy work of it)", C.DIM)
        elif cat == "blade" and target.name == "tall_grass":
            inv.add(items.CUT_GRASS, 1)
            state.log.add("  (+1 Cut Grass)", C.DIM)
        elif cat == "blade" and target.kind in ("foliage", "shrub") and random.random() < 0.4:
            inv.add(items.FIBER, 1)
            state.log.add("  (+1 Fiber)", C.DIM)
        elif cat == "blade" and target.kind == "shrub_berry":
            fruit = content.SHRUB_FRUIT.get(target.name)
            if fruit:                                  # what the bush was carrying, bruised
                inv.add(fruit, 1)
                state.log.add(f"  (+1 {fruit.name} — a weapon wastes most of the bush)", C.DIM)
        return
    # An under-tiered pick mangles what it breaks: per band it falls short, a
    # rising chance the vein's riches come away as worthless rubble. The deeps
    # stay open to a stubborn wooden pick — they just pay it poorly.
    def _mangled() -> bool:
        if not state.world.is_dungeon or item is not items.PICKAXE:
            return False
        short = _pick_tier_for_depth(state.world.depth) - state.player.tool_tier.get(items.PICKAXE, 0)
        return short > 0 and random.random() < min(0.85, 0.3 * short)

    if item is items.AXE and target.kind == "tree":
        inv.add(items.WOOD, 2)
        state.bump("trees_chopped")
        skills.gain(state, "Foraging", 8)
        state.log.add("  (+2 Wood)", C.DIM)
    elif item is items.PICKAXE and target.name == "gem_vein":
        if _mangled():
            inv.add(items.STONE, 2)
            state.bump("ore_mined")
            skills.gain(state, "Mining", 4)
            state.log.add("  Your pick shatters the seam — just rubble. (+2 Stone)", C.DIM)
            return
        from ..data import content
        gem = content.gem_for_depth(state.world.depth, random)   # deeper veins, finer gems
        inv.add(gem, 1)
        state.bump("ore_mined")
        skills.gain(state, "Mining", 20)
        if random.random() < 0.3:
            inv.add(items.STONE, 1)
        state.log.add(f"  (+1 {gem.name})", C.DIM)
    elif item is items.PICKAXE and target.name == "ore_vein" and _mangled():
        inv.add(items.STONE, 2)
        if random.random() < 0.45:
            inv.add(items.COAL, 1)
        state.bump("ore_mined")
        skills.gain(state, "Mining", 4)
        state.log.add("  Your pick mangles the vein — mostly rubble. (+2 Stone)", C.DIM)
    elif item is items.PICKAXE and target.name == "ore_vein":
        # An ore vein mostly gives stone, often coal, sometimes ore — and now and
        # then a geode to crack open later (a little likelier the deeper you dig).
        got = []
        if random.random() < 0.80:
            inv.add(items.STONE, 1); got.append("Stone")
        if random.random() < 0.45:
            inv.add(items.COAL, 1); got.append("Coal")
        if random.random() < 0.30:
            from ..data import content
            ore = content.ore_for_depth(state.world.depth, random)
            inv.add(ore, 1); got.append(ore.name)
        if random.random() < 0.05 + 0.02 * state.world.depth:
            inv.add(items.GEODE, 1); got.append("Geode")
        if not got:                       # always yield something
            inv.add(items.STONE, 1); got.append("Stone")
        state.bump("ore_mined")
        skills.gain(state, "Mining", 16)
        state.log.add("  (+" + ", +".join(got) + ")", C.DIM)
    elif item is items.PICKAXE and target.name == "sulphur_deposit":
        n = 1 + (random.random() < 0.5)
        inv.add(items.SULPHUR, n)
        state.bump("ore_mined")
        skills.gain(state, "Mining", 10)
        state.log.add(f"  (+{n} Sulphur)", C.DIM)
    elif item is items.PICKAXE and target.name == "nitre_deposit":
        n = 1 + (random.random() < 0.5)
        inv.add(items.SALTPETER, n)
        state.bump("ore_mined")
        skills.gain(state, "Mining", 10)
        state.log.add(f"  (+{n} Saltpeter)", C.DIM)
    elif item is items.PICKAXE and actions.loose_rock(state.world, target):
        inv.add(items.STONE, 2)
        state.bump("ore_mined")
        skills.gain(state, "Mining", 10)
        state.log.add("  (+2 Stone)", C.DIM)
    elif item is items.MACHETE and target.name == "tall_grass":
        n = random.randint(1, 2)
        inv.add(items.CUT_GRASS, n)
        skills.gain(state, "Foraging", 4)
        state.log.add(f"  (+{n} Cut Grass — dry it into straw)", C.DIM)
    elif item is items.MACHETE and target.kind in ("foliage", "shrub"):
        skills.gain(state, "Foraging", 6)
        if random.random() < 0.55:
            inv.add(items.FIBER, 1)
            state.log.add("  (+1 Fiber)", C.DIM)
    elif item is items.MACHETE and target.kind == "shrub_berry":
        from ..data import content
        skills.gain(state, "Foraging", 8)
        parts = []
        fruit = content.SHRUB_FRUIT.get(target.name)
        if fruit:
            n = random.randint(1, 2)
            inv.add(fruit, n, quality=skills.roll_quality(state, "Foraging"))
            parts.append(f"+{n} {fruit.name}")
        if random.random() < 0.5:
            inv.add(items.FIBER, 1)
            parts.append("+1 Fiber")
        if parts:
            state.log.add("  (" + ", ".join(parts) + ")", C.DIM)

    # What a gather tool drops a bonus unit of, by the tile worked.
    def _bonus_drop():
        if item is items.AXE and target.kind == "tree":
            return items.WOOD
        if item is items.PICKAXE and (target.name == "ore_vein"
                                      or actions.loose_rock(state.world, target)):
            return items.STONE
        if item is items.MACHETE and target.name == "tall_grass":
            return items.CUT_GRASS                     # tall grass is plain terrain by kind
        if item is items.MACHETE and target.kind in ("foliage", "shrub", "shrub_berry"):
            return items.FIBER
        return None

    # An imbued gather tool now and then yields a little extra of its craft.
    affix = state.player.tool_affix.get(item)
    if affix and random.random() < 0.45:
        extra = _bonus_drop()
        if extra:
            inv.add(extra, 1)
            state.log.add(f"  ({affix}: +1 {extra.name})", (180, 220, 150))

    # An emerald (or diamond) set in the tool enriches the same yield.
    from . import jewelry
    gem_yield = jewelry.tool_gem_bonus(state, item, "yield")
    if gem_yield and random.random() < gem_yield * 4:      # ~0.08 -> ~32% for an extra
        extra = _bonus_drop()
        if extra:
            inv.add(extra, 1)
            state.log.add(f"  (gem: +1 {extra.name})", (150, 210, 170))


def _equip(state: GameState, item, quality: int | None = None) -> None:
    """Equip a carried weapon (into the held hotbar weapon slot) or armour piece
    (into its paperdoll slot); whatever was there returns to the pack. For
    jewellery `quality` names the copy picked (its stars); None wears the best."""
    from ..data import content
    p = state.player
    if item.kind == "weapon":
        idx = next((i for i, h in enumerate(p.hotbar) if h.kind == "weapon"), None)
        old = p.hotbar[idx] if idx is not None else None
        if not p.inventory.remove(item, 1):
            return
        if idx is None:
            p.hotbar.append(item)
        else:
            p.hotbar[idx] = item
        if old:
            p.inventory.add(old)
        p.weapon = item
        state.log.add(f"You ready the {item.name.lower()}.", (200, 220, 160))
    elif item.kind == "armor":
        slot = content.ARMOR_SLOT.get(item)
        if slot is None:
            return
        if not p.inventory.remove(item, 1):
            return
        old = p.equipment.get(slot)
        p.equipment[slot] = item
        if old:
            p.inventory.add(old)
        state.log.add(f"You don the {item.name.lower()}.", (200, 220, 160))
    elif item.kind == "jewelry":
        # A ring or amulet. Amulets fill the neck slot; rings fill the first free
        # ring slot (else replace ring1). Star quality rides with the piece into
        # its slot (equip_quality), so a fine jeweller's work stays fine when worn.
        want = content.jewel_slot(item)
        if want == "neck":
            slot = "neck"
        else:
            slot = "ring1" if p.equipment.get("ring1") is None else (
                "ring2" if p.equipment.get("ring2") is None else "ring1")
        held = [ql for it, _n, ql in p.inventory.slots if it is item]
        if not held:
            return
        q = quality if quality in held else max(held)    # the copy picked, else the finest
        p.inventory.remove(item, 1, quality=q)
        old, oldq = p.equipment.get(slot), p.equip_quality.get(slot, 0)
        p.equipment[slot] = item
        p.equip_quality[slot] = int(round(q))
        if old:
            p.inventory.add(old, 1, quality=oldq)
        state.log.add(f"You put on the {item.name.lower()}.", (200, 220, 160))
    elif item.kind in ("ranged", "ammo", "bomb"):
        # ranged launchers go in the ranged slot; arrows/stones/bombs in the ammo
        # slot. Ammo is a stackable type, so the panel just marks which you'll
        # loose — the count stays in your pack; the old item isn't pulled out.
        slot = "ranged" if item.kind == "ranged" else "ammo"
        old = p.equipment.get(slot)
        if slot == "ranged":
            if not p.inventory.remove(item, 1):
                return
            if old:
                p.inventory.add(old)
        p.equipment[slot] = item
        verb = "take up" if slot == "ranged" else "ready"
        state.log.add(f"You {verb} the {item.name.lower()}.", (200, 220, 160))


def _unequip(state: GameState, slot: str) -> None:
    """Take off a worn piece, returning it to the pack. Ammo just clears its
    ready-marker (the stack lives in the pack); other slots hand the item back."""
    p = state.player
    it = p.equipment.get(slot)
    if it is None:
        state.log.add("Nothing worn in that slot.", C.DIM)
        return
    p.equipment[slot] = None
    if slot == "ammo":                      # ammo was only marked, never pulled out
        state.log.add(f"You unready the {it.name.lower()}.", (200, 200, 180))
    else:
        q = p.equip_quality.pop(slot, 0)    # hand jewellery back at its stored stars
        p.inventory.add(it, 1, quality=q)
        state.log.add(f"You take off the {it.name.lower()}.", (200, 200, 180))


def _beside_sea(state: GameState, x: int, y: int) -> bool:
    """Whether (x, y) borders open water — a genuine sea beach, not inland sand."""
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        if state.world.in_bounds(x + dx, y + dy) and state.world.tile_at(x + dx, y + dy).kind == "water":
            return True
    return False


def do_grab(state: GameState) -> None:
    """Harvest a crop or interact with a machine — faced tile, then underfoot.
    Whatever comes away shows hopping into your pack."""
    p = state.player
    where = [(p.x + p.facing[0], p.y + p.facing[1])]
    with state.noting_gains(where):
        return _grab(state, where)


def _grab(state: GameState, where: list):
    from . import land
    p = state.player
    for gx, gy in ((p.x + p.facing[0], p.y + p.facing[1]), (p.x, p.y)):
        if not state.world.in_bounds(gx, gy):
            continue
        where[0] = (gx, gy)
        tk = state.world.tile_at(gx, gy).kind

        # Taking crops/fruit/berries/fungus off another's land is theft: warn
        # once, then it's allowed at the cost of karma and the owner's regard.
        stealing = False
        if tk in ("mushroom", "glowcap", "shrub_berry", "herb") or (gx, gy) in state.world.crops \
                or (gx, gy) in state.world.trees:
            if land.owned_by_other(state, gx, gy):
                gate = land.check_take(state, gx, gy, "harvest")
                if gate == "confirm":
                    return None
                stealing = gate == "steal"

        if tk == "chest":
            _open_chest(state, gx, gy)
            return
        if tk == "well":
            _draw_water(state)
            return
        if tk in ("bed", "wall"):                            # furnish the farmhouse
            from . import home
            if home.furnish(state, gx, gy):
                return
        if tk == "exhibit":                                  # a Hall of Wonders display case
            return {"donate": True}
        if tk == "hive":
            _rob_hive(state, gx, gy)
            return
        if tk in ("mushroom", "glowcap"):
            if tk == "glowcap":
                item, floor, col = items.GLOWCAP, tile.GLOW_MOSS, (150, 236, 222)
            elif state.world.is_dungeon:
                item, floor, col = items.CAVE_MUSHROOM, _floor_of(state.world), (206, 160, 190)
            else:                                        # a named wild species
                item = _MUSHROOM_ITEM.get(state.world.tiles[gx, gy], items.BUTTON_MUSHROOM)
                floor = next((b for (mx, my, _sp, b) in state.world.mushroom_spots
                              if (mx, my) == (gx, gy)), tile.GRASS)   # the ground it grew from
                col = (206, 176, 130)
            state.world.tiles[gx, gy] = floor
            from . import skills
            q = skills.roll_quality(state, "Foraging")
            p.inventory.add(item, 1, quality=q)
            _herbarium_bonus(state, item, q)
            skills.gain(state, "Foraging", 12 if tk == "glowcap" else 8)
            star = (" " + skills.stars(q)) if q else ""
            state.log.add(f"You gather {words.a(item.name.lower())}{star}.", col)
            turns.advance_time(state, C.HARVEST_COST[1])
            if stealing:
                land.penalize(state, gx, gy, "harvest")
            return
        if tk == "herb":                                 # forage a wild herb (Herbalism)
            item = _HERB_ITEM.get(state.world.tiles[gx, gy], items.SAGE)
            base = next((b for (hx, hy, sp, b) in state.world.herb_spots
                         if (hx, hy) == (gx, gy)), tile.GRASS)
            state.world.tiles[gx, gy] = base
            from . import skills
            q = skills.roll_quality(state, "Herbalism")
            p.inventory.add(item, 1, quality=q)
            _herbarium_bonus(state, item, q)
            skills.gain(state, "Herbalism", 10)
            from . import requests
            requests.check_level_recipes(state)          # a new remedy may come to you
            star = (" " + skills.stars(q)) if q else ""
            state.log.add(f"You gather {item.name.lower()}{star}.", (150, 196, 140))
            turns.advance_time(state, C.HARVEST_COST[1])
            if stealing:
                land.penalize(state, gx, gy, "harvest")
            return
        if tk == "shrub_berry":                          # pick berries; the bush stays
            _pick_berries(state, gx, gy)
            if stealing:
                land.penalize(state, gx, gy, "harvest")
            return
        if state.world.tile_at(gx, gy).name == "sand" and _beside_sea(state, gx, gy):  # scrape sea salt off the strand
            from . import skills
            if random.random() < 0.55:
                p.inventory.add(items.SALT_LUMP, 1)
                skills.gain(state, "Foraging", 6)
                state.log.add("You scrape a lump of sea salt from the strand.", (206, 216, 224))
            else:
                state.log.add("Only damp sand here — try again.", C.DIM)
            turns.advance_time(state, C.HARVEST_COST[1])
            return
        if (gx, gy) in state.world.crops:
            plot = state.world.crops[(gx, gy)]
            # A growing crop takes fertiliser (g with some in the pack): the
            # nitre-fed soil grows a finer harvest (+1 star at picking).
            if (not plot.mature and not plot.dead and not plot.fertilized
                    and p.inventory.count(items.FERTILISER) > 0
                    and not land.owned_by_other(state, gx, gy)):
                p.inventory.remove(items.FERTILISER, 1)
                plot.fertilized = True
                # beyond this harvest, the dressing enriches the ground for good
                state.world.soil[(gx, gy)] = min(4, state.world.soil.get((gx, gy), 0) + 1)
                turns.advance_time(state, C.HARVEST_COST[1])
                state.log.add(f"You work fertiliser into the soil around the "
                              f"{plot.crop.name.lower()}.", (200, 220, 160))
                return
            if farming.harvest(state, gx, gy):
                if stealing:
                    land.penalize(state, gx, gy, "harvest")
                return
        if (gx, gy) in state.world.trees:
            if farming.pick_tree(state, gx, gy):
                if stealing:
                    land.penalize(state, gx, gy, "harvest")
                return
        if (gx, gy) in state.world.machines:
            res = crafting.interact_machine(state, gx, gy)
            if isinstance(res, dict):        # machine wants a "what to load?" choice
                return res
            if res:
                return None
    state.log.add("Nothing here to gather.", C.DIM)
    return None


def _draw_water(state: GameState) -> None:
    """At a well: fill every empty skin you carry. Each takes its own while to
    draw and stopper."""
    from ..data import content
    inv = state.player.inventory
    filled = 0
    for full, empty in content.DRINK_VESSELS.items():
        n = inv.count(empty)
        if n:
            inv.remove(empty, n)
            inv.add(full, n)
            filled += n
    if not filled:
        state.log.add("Cold, clear well water. With a waterskin you could carry some off.", C.DIM)
        return
    state.log.add(f"You draw water and fill {'your waterskin' if filled == 1 else f'{filled} waterskins'}.",
                  (170, 210, 230))
    turns.advance_time(state, C.USE_SECONDS * filled)


def _pick_berries(state: GameState, x: int, y: int) -> None:
    """Forage a berry shrub without destroying it — it's stripped to a plain bush
    and re-berries a few days later (see farming._regrow_berries)."""
    from ..data import content
    from . import skills
    p = state.player
    btile = int(state.world.tiles[x, y])
    fruit = content.SHRUB_FRUIT.get(state.world.tile_at(x, y).name)
    q = skills.roll_quality(state, "Foraging")
    n = random.randint(1, 2)
    if fruit:
        p.inventory.add(fruit, n, quality=q)
    if random.random() < 0.4:
        p.inventory.add(items.FIBER, 1)
    state.world.tiles[x, y] = tile.SHRUB                 # picked bare; it will regrow
    farming.schedule_berry_regrow(state, x, y, btile)
    skills.gain(state, "Foraging", 8)
    star = (" " + skills.stars(q)) if q else ""
    fn = fruit.name.lower() if fruit else "berries"
    state.log.add(f"You pick {n} {fn}{star}; the bush will bear again in a few days.",
                  (200, 170, 120))
    turns.advance_time(state, C.HARVEST_COST[1])


def _rob_hive(state: GameState, x: int, y: int) -> None:
    """Rob a wild bee hive: honey and wax, a mild sting, and rarely a queen."""
    p = state.player
    honey = random.randint(1, 3)
    wax = random.randint(1, 2)
    p.inventory.add(items.HONEY, honey, quality=skills.roll_quality(state, "Foraging"))
    p.inventory.add(items.BEESWAX, wax)
    got = f"{honey} honey and {wax} beeswax"
    from . import events
    if random.random() < events.hive_queen_chance(state):   # rare — short odds on a swarm day
        p.inventory.add(items.BEE_QUEEN, 1)
        got += ", and a BEE QUEEN"
    state.world.tiles[x, y] = tile.GRASS
    state.bump("hives_robbed")
    state.log.add(f"You raid the wild hive — {got}!", (232, 200, 120))
    if random.random() < 0.5:                        # the bees object
        sting = random.randint(1, 3)
        p.hp = max(1, p.hp - sting)
        state.log.add(f"  The bees sting you (−{sting} HP)!", (224, 140, 120))
    skills.gain(state, "Foraging", 14)
    turns.advance_time(state, C.HARVEST_COST[1])


def _at_postbox(state: GameState) -> bool:
    return _facing_tile_kind(state, "postbox")


def _at_board(state: GameState) -> bool:
    return _facing_tile_kind(state, "board")


def _edge_landing(gm, x0: int, y0: int, step: int):
    """A walkable arrival tile near (x0, y0), scanning inward (by `step` in x)
    and outward in y — so a crossing never strands you in rock or lava."""
    for dx in range(0, 12):
        for dy in [0] + [s * d for d in range(1, 9) for s in (1, -1)]:
            x, y = x0 + dx * step, y0 + dy
            if gm.in_bounds(x, y) and gm.walkable(x, y):
                return (x, y)
    return gm.spawn or (x0, y0)


def _cross_to_west(state: GameState) -> None:
    from ..world import westgen
    first = state.west is None
    if first:
        state.west = westgen.generate(state.seed)
    west = state.west
    wy = int(state.player.y / state.surface.height * west.height)
    state.player.x, state.player.y = _edge_landing(west, west.width - 2, wy, step=-1)
    state.world = west
    state.cam_focus = None
    if first:
        state.log.add("You crest the pass into the Westreach — hill country, ash "
                      "on the wind, and eyes in the rocks.", (232, 200, 120))
        state.log.add("The beasts out here don't wait to be provoked. Walk east to "
                      "come home.", C.DIM)
    else:
        state.log.add("You cross the pass into the Westreach.", (210, 200, 190))


def _cross_to_surface(state: GameState) -> None:
    surf = state.surface
    sy = int(state.player.y / state.world.height * surf.height)
    state.player.x, state.player.y = _edge_landing(surf, 1, sy, step=1)
    state.world = surf
    state.cam_focus = None
    state.log.add("You come down out of the hills, back into the Vale.", (210, 200, 190))


def _facing_tile_kind(state: GameState, kind: str) -> bool:
    p = state.player
    for gx, gy in ((p.x + p.facing[0], p.y + p.facing[1]), (p.x, p.y)):
        if state.world.in_bounds(gx, gy) and state.world.tile_at(gx, gy).kind == kind:
            return True
    return False


def _board_village(state: GameState) -> str:
    """Which village's notice board the player is standing at (nearest square)."""
    p = state.player
    centers = getattr(state.surface, "village_centers", {}) if state.surface else {}
    best, best_d = "", 10**9
    for name, (vx, vy) in centers.items():
        d = max(abs(p.x - vx), abs(p.y - vy))
        if d < best_d:
            best, best_d = name, d
    return best if best_d <= 45 else ""


def collect_letter(state: GameState, letter) -> None:
    """Take a letter's contents into the pack and read it out. A tax notice
    settles the land tax instead of holding items."""
    from . import skills
    p = state.player
    if letter.get("tax"):
        from . import land
        land.settle_tax(state)
        return
    got = []
    for name, qty, ql in letter.get("items", ()):
        it = items.by_name(name) if isinstance(name, str) else name
        if it:
            p.inventory.add(it, qty, ql)
            got.append(it.name + ((" " + skills.stars(ql)) if ql else ""))
    state.log.add(f"Letter from {letter['sender']}:", (230, 200, 130))
    for line in letter["body"].split("\n"):
        state.log.add("  " + line, C.WHITE)
    if got:
        state.log.add("  Enclosed: " + ", ".join(got) + ".", (180, 230, 160))


# Wound statuses the brimstone salve draws out — a disease ("sick") is not one
# of them, so it takes a charcoal tincture or a panacea instead.
_WOUND_STATUS = ("poison", "bleed", "burn")


def _cure_status(state: GameState, spec: str) -> list:
    """Purge the affliction(s) a remedy targets. ``spec`` is a status kind,
    "all" (the wound statuses — not disease), or "everything". Returns the kinds
    actually cleared."""
    st = state.player.status
    if not spec or not st:
        return []
    if spec == "everything":
        cured = list(st.keys())
        st.clear()
        return cured
    if spec == "all":
        cured = [k for k in _WOUND_STATUS if k in st]
        for k in cured:
            del st[k]
        return cured
    return [spec] if st.pop(spec, None) is not None else []


# Eating cost 45 seconds, which turns.advance_time converts to two monster turns —
# against maybe 5 HP of incoming damage, while the weakest remedy restores 30 and
# the best 100. Every heal netted +24 to +95, so a fight was unloseable as long as
# the pack held anything: attack, eat, repeat. Under fire it takes real time to
# get a stopper out and drink it, so charge the full turn budget instead. Out of
# combat nothing changes — the clock has ample slack for a meal.
# Four monster turns. Six (the full _MAX_STEPS) turned out to be too harsh: against
# a depth-15 elite it made even the 360g Greater Healing Potion a net loss, so no
# heal was ever worth drinking and the only play was to disengage. Four keeps cheap
# remedies useless in a real fight while leaving a proper potion the emergency
# button it is priced to be.
EAT_COMBAT_SECONDS = 120
_EAT_THREAT_RADIUS = 6


def _under_threat(state: GameState) -> bool:
    """Whether something awake and hostile is close enough to make a swig cost."""
    p = state.player
    for m in state.world.monsters:
        if not m.alive:
            continue
        # A beast hunting you is a threat whether or not it was ever "woken":
        # predators turn hostile on sight and never get the dungeon's flag.
        if getattr(m, "kind", "monster") == "wildlife":
            if not getattr(m, "hostile", False):
                continue
        elif not getattr(m, "awake", False):
            continue
        if max(abs(m.x - p.x), abs(m.y - p.y)) <= _EAT_THREAT_RADIUS:
            return True
    return False


# Working in the wet tires you: a quarter more stamina on a tool task out of
# doors, rain or storm. A cloak keeps the rain off altogether and half a
# storm; a batwing cloak, waterproof membrane, keeps off both.
# (It was a flat point in rain and two in a storm, which on a 3-stamina hoe
# stroke came to a third more, and two thirds more in a storm.)
RAIN_TOLL = 0.25
_WET = ("Rain", "Storm")
_ROOFED = ("house_floor", "bed")


def rain_toll(state: GameState) -> float:
    """The share of a tool task's stamina the weather adds right now: none
    below ground, under a roof or glass, or on a dry day."""
    w, p = state.world, state.player
    if state.weather not in _WET or w.is_dungeon:
        return 0.0
    if w.tile_at(p.x, p.y).name in _ROOFED or farming.in_greenhouse(w, p.x, p.y):
        return 0.0
    cloak = p.equipment.get("cloak")
    if cloak is None:
        return RAIN_TOLL
    if getattr(cloak, "material", "") == "batwing" or state.weather == "Rain":
        return 0.0
    return RAIN_TOLL / 2


def rain_points(state: GameState, stamina: int) -> int:
    """Whole points of stamina the weather adds to a task costing ``stamina``.
    Stamina is counted in whole points and most tasks cost two or three, so a
    quarter of one is carried forward (``rain_carry``) until it makes a point:
    over a morning's work the wet costs a quarter more, not a third or nothing."""
    share = rain_toll(state)
    if not share:
        return 0
    owed = float(state.stats.get("rain_carry", 0.0)) + stamina * share
    whole = int(owed + 1e-9)
    state.stats["rain_carry"] = round(owed - whole, 4)
    return whole


def drinks_left(state: GameState) -> int:
    """How many more drinks of water will do you any good today."""
    from ..data import content
    had = state.stats.get("drinks", 0) if state.stats.get("drinks_day") == state.day else 0
    return max(0, content.DRINKS_PER_DAY - had)


def _eat_seconds(state: GameState) -> int:
    return EAT_COMBAT_SECONDS if _under_threat(state) else C.USE_SECONDS


def _eat(state: GameState, item, quality: int) -> None:
    from . import skills
    p = state.player
    if p.inventory.count(item, quality) <= 0:
        return
    p.inventory.remove(item, 1, quality=quality)
    if item.heal and not item.energy:                    # a remedy, not a meal
        heal = int(round(item.heal * (1 + 0.10 * quality)))   # potency rises with quality
        p.hp = min(p.max_hp, p.hp + heal)
        cured = _cure_status(state, getattr(item, "cures", ""))
        msg = f"You dose yourself with the {item.name.lower()}. (+{heal} HP)"
        if cured:
            _adj = {"poison": "poison drains away", "bleed": "bleeding stops",
                    "burn": "burns cool", "sick": "sickness lifts"}
            msg += (" Every affliction clears." if len(cured) > 1
                    else f" The {_adj.get(cured[0], cured[0])}.")
        state.log.add(msg, (180, 230, 160))
        turns.advance_time(state, _eat_seconds(state))
        return
    if getattr(item, "attr", ""):                        # a legendary attribute treat
        from . import attrs as A
        got = A.raise_attr(state, item.attr)
        if not got:                                      # already at the ceiling — don't waste it
            p.inventory.add(item, 1, quality=quality)
            state.log.add(f"Your {A.NAMES[item.attr]} can climb no higher — you keep the "
                          f"{item.name.lower()} for another day.", C.DIM)
            return
        state.log.add(f"You eat the {item.name.lower()}. Something shifts deep within — "
                      f"your {A.NAMES[item.attr]} rises for good!", (240, 224, 150))
        turns.advance_time(state, _eat_seconds(state))
        return
    from ..data import content
    empty = content.DRINK_VESSELS.get(item)
    if empty is not None:                                # a drink, not a meal: the vessel is kept
        p.inventory.add(empty, 1)
        thirsty = drinks_left(state) > 0
        if state.stats.get("drinks_day") != state.day:   # a new day, a new thirst
            state.stats["drinks_day"], state.stats["drinks"] = state.day, 0
        state.stats["drinks"] += 1
        if not thirsty:
            state.log.add(f"You drink the {empty.name.lower()} dry — but you weren't thirsty; "
                          "it does nothing more for you today.", C.DIM)
        else:
            p.gain_energy(item.energy)
            state.happen("refresh", p.x, p.y, amount=item.energy, drink=True)
            left = drinks_left(state)
            state.log.add(f"You drink the {empty.name.lower()} dry. (+{item.energy} stamina"
                          + (")" if left else "; that's your thirst slaked for today)"),
                          (170, 210, 230))
        turns.advance_time(state, _eat_seconds(state))
        return
    gain = round(item.energy * (1 + 0.12 * quality))     # tastier food goes further
    heal = max(1, gain // 6) + item.heal
    p.gain_energy(gain)
    state.happen("refresh", p.x, p.y, amount=gain)
    p.hp = min(p.max_hp, p.hp + heal)
    state.bump("meals_eaten")
    star = (" " + skills.stars(quality)) if quality else ""
    state.log.add(f"You eat the {item.name.lower()}{star}. (+{gain} stamina, +{heal} HP)", (180, 230, 160))
    if item.buff:
        skills.apply_buff(state, item.buff)
        state.log.add(f"  You feel {skills.BUFFS.get(item.buff, item.buff)}!", (200, 220, 250))
    turns.advance_time(state, _eat_seconds(state))


def _open_chest(state: GameState, x: int, y: int) -> None:
    from ..data import content
    p = state.player
    state.world.tiles[x, y] = _floor_of(state.world)
    gold, loot = content.chest_loot(state.world.depth, random)
    p.gold += gold
    got = [f"{gold}g"]
    for it in loot:
        p.inventory.add(it, 1)
        got.append(p.display_name(it) if hasattr(p, "display_name") else it.name)
    state.bump("chests_opened")
    state.log.add("You pry open the chest! " + ", ".join(got) + ".", (244, 216, 120))
    _maybe_imbue_tool(state)
    turns.advance_time(state, C.USE_SECONDS)


def _maybe_imbue_tool(state: GameState) -> None:
    """A rare chest holds an old charm that imbues one of your plain tools with a
    themed affix (a lasting bonus in that tool's craft)."""
    from ..data import content
    p = state.player
    if random.random() >= 0.12:
        return
    plain = [t for t in content.TOOL_AFFIX_NAMES if t in p.tool_tier and t not in p.tool_affix]
    if not plain:
        return
    tool = random.choice(plain)
    affix = content.TOOL_AFFIX_NAMES[tool]
    p.tool_affix[tool] = affix
    state.log.add(f"An old charm lies within — your {tool.name} is now a "
                  f"{tool.name} {affix}!", (200, 230, 160))


def near_bin(state: GameState) -> bool:
    b = state.world.bin
    if b is None:
        return False
    return abs(state.player.x - b[0]) <= 1 and abs(state.player.y - b[1]) <= 1


RUN_MAX_TILES = 50
REST_MAX_SECONDS = 3600          # rest up to an in-game hour
LONG_ACTION_SECONDS = 120        # tasks at/above this animate over frames (chop, mine)


_NOTABLE_TILE = {"stairs": "a stairway down", "stairs_up": "a stairway up",
                 "bin": "the shipping bin"}
# (berry shrubs used to stop a run here, but they're common and renewable now —
#  halting at every bush beside the road was just noise; forage them with g.)


def _is_friendly(state: GameState, m) -> bool:
    """A surface critter that isn't out to get you — worth noticing once, but not
    worth halting a run at every step while it grazes beside the road."""
    return (not state.world.is_dungeon and m.kind == "wildlife" and not m.hostile)


def _notice_range(state: GameState) -> int:
    """How far off you notice creatures & features. Fog closes it right in — a
    beast is on top of you before you spot it, out on the frontier."""
    return 3 if (not state.world.is_dungeon and state.weather == "Fog") else 6


def _nearby_friendlies(state: GameState) -> set:
    """Identities of friendly creatures already within notice range — the ones a
    run should run *past* rather than stop dead beside every single tile."""
    p = state.player
    rng = _notice_range(state)
    ack = set()
    for npc in state.world.npcs:
        if max(abs(npc.x - p.x), abs(npc.y - p.y)) <= rng:
            ack.add(id(npc))
    for m in state.world.monsters:
        if _is_friendly(state, m) and m.alive and max(abs(m.x - p.x), abs(m.y - p.y)) <= rng:
            ack.add(id(m))
    return ack


def _notable_nearby(state: GameState, ignore: frozenset = frozenset(),
                    tiles: bool = True) -> str:
    """A reason a run/rest should stop — someone close by or an interesting tile
    underfoot — or '' if nothing of note (so it stays usable as a boolean).
    Friendly creatures whose id is in `ignore` are passed over: they were already
    beside us when the run (or rest) began, so we don't want to halt at them each
    step. ``tiles=False`` skips the "you reach the bin/stairs" check, which only
    means something when you're moving."""
    p = state.player
    rng = _notice_range(state)
    seen = state.world.visible                         # the dark's field of view; None above
    for npc in state.world.npcs:
        if id(npc) in ignore:
            continue                                   # already acknowledged
        if seen is not None and not seen[npc.x, npc.y]:
            continue
        if max(abs(npc.x - p.x), abs(npc.y - p.y)) <= rng:
            return f"{npc.name} is nearby"
    for m in state.world.monsters:
        if m.seasons and state.season not in m.seasons:
            continue                                   # hibernating — not around
        if not (m.alive and max(abs(m.x - p.x), abs(m.y - p.y)) <= rng):
            continue
        if seen is not None and not seen[m.x, m.y]:
            continue                                   # behind rock: you can't know it's there
        if _is_friendly(state, m) and id(m) in ignore:
            continue                                   # a grazing beast we ran past
        return f"{words.a(m.name.lower())} is nearby"
    if not tiles:
        return ""
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            x, y = p.x + dx, p.y + dy
            if state.world.in_bounds(x, y):
                kind = state.world.tile_at(x, y).kind
                if kind in _NOTABLE_TILE:
                    return f"you reach {_NOTABLE_TILE[kind]}"
    return ""


def start_rest(state: GameState) -> frozenset:
    """Begin resting: note who's already about, so only a newcomer (or anything
    unfriendly) breaks the rest. Rest used to stop after its first half-minute
    beside the bin, the stairs or any villager — it checked them as if arriving."""
    return frozenset(_nearby_friendlies(state))


def _blocker_name(state: GameState, x: int, y: int) -> str:
    """Name of whoever/whatever is standing on (x, y) — for run-stop messages."""
    m = combat.mob_at(state, x, y)
    if m is not None:
        return words.a(m.name.lower())
    if not state.world.is_dungeon:
        from . import husbandry
        a = husbandry.animal_at(state, x, y)
        if a is not None:
            return a.name
        n = _npc_at(state, x, y)
        if n is not None:
            return n.name
    return "something"


_ROAD_KINDS = ("road", "bridge", "cobble")


def _is_road(state: GameState, x: int, y: int) -> bool:
    return state.world.in_bounds(x, y) and state.world.tile_at(x, y).kind in _ROAD_KINDS


_CARD4 = ((1, 0), (-1, 0), (0, 1), (0, -1))


def _route_groups(state: GameState, x: int, y: int, exclude: tuple) -> list:
    """Group the road exits from (x, y) into distinct routes, ignoring the way
    we came from (`exclude`). Two perpendicular exits belong to the SAME route
    when the diagonal cell between them is also road — that's a widened corner
    or a blob of paving, not a spot where the road truly splits. So a fat corner
    or a 2-wide patch collapses to one route (the run flows through it), while a
    real T or crossroads stays two-or-more (the run stops to let you choose)."""
    dirs = [d for d in _CARD4 if d != exclude and _is_road(state, x + d[0], y + d[1])]
    parent = {d: d for d in dirs}

    def find(a):
        while parent[a] != a:
            a = parent[a]
        return a

    for i, d in enumerate(dirs):
        for e in dirs[i + 1:]:
            if d[0] * e[0] + d[1] * e[1] == 0 and _is_road(  # perpendicular pair
                    state, x + d[0] + e[0], y + d[1] + e[1]):
                parent[find(d)] = find(e)
    groups: dict = {}
    for d in dirs:
        groups.setdefault(find(d), []).append(d)
    return list(groups.values())


def start_run(state: GameState, dx: int, dy: int) -> dict | None:
    """Begin a run; returns its context, or None if blocked immediately."""
    p = state.player
    on_road = _is_road(state, p.x, p.y)
    if not on_road and not state.world.walkable(p.x + dx, p.y + dy):
        return None
    tunnel = state.world.is_dungeon and not (
        state.world.walkable(p.x - dy, p.y + dx) or state.world.walkable(p.x + dy, p.y - dx))
    return {"d": (dx, dy), "steps": 0, "on_road": on_road, "tunnel": tunnel,
            "ack": frozenset(_nearby_friendlies(state))}


def run_step(state: GameState, ctx: dict) -> bool:
    """Advance one tile of a run. Returns True to keep running."""
    p = state.player
    dx, dy = ctx["d"]

    # Road runs FOLLOW the road: keep straight if we can, otherwise take the
    # single bend; stop where the road genuinely forks, dead-ends, or ends. A
    # widened corner or a 2-wide patch is one route (see _route_groups), so we
    # flow through it instead of halting on open road.
    if ctx["on_road"]:
        back = (-dx, -dy)
        groups = _route_groups(state, p.x, p.y, back)
        if not groups:
            ctx["stop"] = "The road ends."
            return False
        if any((dx, dy) in g for g in groups):
            ndir = (dx, dy)                            # carry straight on
        elif len(groups) == 1:                         # one route — follow the bend
            ndir = min(groups[0], key=lambda d: (d[0] - dx) ** 2 + (d[1] - dy) ** 2)
        else:
            ctx["stop"] = "The road forks."
            return False
        nx, ny = p.x + ndir[0], p.y + ndir[1]
        if _entity_at(state, nx, ny):
            ctx["stop"] = f"You stop — {_blocker_name(state, nx, ny)} is in the way."
            return False
        p.x, p.y = nx, ny
        ctx["d"] = ndir
        _apply_walk(state, True)
        _surface_tile_fx(state)                        # a road through the fen is still the fen
        ctx["steps"] += 1
        note = _notable_nearby(state, ctx["ack"])
        if ctx["steps"] >= RUN_MAX_TILES:
            ctx["stop"] = "You pause to catch your breath."
            return False
        if note:
            ctx["stop"] = f"You stop — {note}."
            return False
        if len(_route_groups(state, p.x, p.y, (-ndir[0], -ndir[1]))) > 1:
            ctx["stop"] = "You reach a junction."     # a real split — you choose
            return False
        return True

    # Off-road (wilderness / dungeon): straight-line run.
    nx, ny = p.x + dx, p.y + dy
    if not state.world.walkable(nx, ny):
        ctx["stop"] = "The way ahead is blocked."
        return False
    if _entity_at(state, nx, ny):
        ctx["stop"] = f"You stop — {_blocker_name(state, nx, ny)} is in the way."
        return False
    p.x, p.y = nx, ny
    _apply_walk(state, False)
    if state.world.is_dungeon:
        delve.update_fov(state)
        _scoop_gold(state)                             # grab gold we ran over
        if _dungeon_tile_fx(state):
            return False                               # a trap sprang — it logs its own message
    else:
        _surface_tile_fx(state)                        # running the marsh breathes its miasma too
    ctx["steps"] += 1

    note = _notable_nearby(state, ctx["ack"])
    if ctx["steps"] >= RUN_MAX_TILES:
        ctx["stop"] = "You pause to catch your breath."
        return False
    if note:
        ctx["stop"] = f"You stop — {note}."
        return False
    if ctx["tunnel"]:
        if state.world.walkable(p.x - dy, p.y + dx) or state.world.walkable(p.x + dy, p.y - dx):
            ctx["stop"] = "The passage opens up."
            return False
    return True


def _check_warnings(state: GameState) -> None:
    """Nudge the player before a bad end: the late hour, and low HP/stamina.
    Each fires once until the condition clears (or the morning resets it)."""
    p, w = state.player, state.warned
    tm = state.time_minutes
    if tm >= C.MIDNIGHT_MIN and not w.get("midnight"):
        w["midnight"] = True
        state.log.add("Past midnight! Get to bed, or you'll drop where you stand at 2am.",
                      C.DANGER_COLOR)
    elif C.LATE_WARN_MIN <= tm < C.MIDNIGHT_MIN and not w.get("late"):
        w["late"] = True
        state.log.add("The evening draws on — best head to bed before long.", C.WARN_COLOR)

    if p.hp <= p.max_hp * C.LOW_HP_FRAC and not w.get("hp"):
        w["hp"] = True
        state.log.add("You're badly hurt — eat something or rest.", C.DANGER_COLOR)
    elif p.hp > p.max_hp * C.LOW_HP_FRAC:
        w["hp"] = False                              # re-arm once you recover

    if p.energy <= p.max_energy * C.LOW_ENERGY_FRAC and not w.get("energy"):
        w["energy"] = True
        state.log.add("You're worn out — rest soon or you'll collapse.", C.WARN_COLOR)
    elif p.energy > p.max_energy * C.LOW_ENERGY_FRAC:
        w["energy"] = False


def check_faint(state: GameState) -> None:
    """Collapse if slain, out of energy, or up past the small hours."""
    if state.player.hp <= 0:
        state.player.hp = 1
        farming.collapse(state, "You are struck down and black out...")
    elif state.player.energy <= 0:
        farming.collapse(state, "You collapse from exhaustion...")
    elif state.time_minutes >= C.DAY_END_MIN:
        farming.collapse(state, "You can't keep your eyes open and pass out...")
    else:
        _check_warnings(state)                       # not fainting yet — just warn


def select_slot(state: GameState, n: int) -> None:
    p = state.player
    if not (0 <= n < len(p.hotbar)):
        return
    # Re-pressing the seed-pouch slot cycles through carried seeds & saplings.
    if p.active_slot == n and p.hotbar[n] is items.SEED_POUCH:
        cycle_seed(state)
        return
    p.active_slot = n
    it = p.hotbar[n]
    if it is items.SEED_POUCH:
        seed = p.active_seed.name if p.active_seed else "empty"
        state.log.add(f"Seed pouch: {seed} (press {n + 1} again to cycle).", C.DIM)
    else:
        state.log.add(f"Selected {p.display_name(it)}.", C.DIM)


def cycle_seed(state: GameState) -> None:
    p = state.player
    plantables = [it for it, *_ in p.inventory.slots if it.kind in ("seed", "sapling")]
    if not plantables:
        state.log.add("You have no seeds or saplings to plant.", C.DIM)
        return
    i = (plantables.index(p.active_seed) + 1) % len(plantables) if p.active_seed in plantables else 0
    p.active_seed = plantables[i]
    state.log.add(f"Seed pouch: {p.active_seed.name} ({p.inventory.count(p.active_seed)}).",
                  (200, 220, 160))


def clamp_look(state: GameState, x: int, y: int) -> list[int]:
    """Keep the look cursor anywhere within the world; the camera follows it (so
    you can inspect tiles past the edge of where you stand)."""
    x = max(0, min(x, state.world.width - 1))
    y = max(0, min(y, state.world.height - 1))
    return [x, y]
