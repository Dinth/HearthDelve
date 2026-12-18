"""Farming verbs and the day cycle: plant, water, harvest, sleep.

Kept separate from the input/render layers so the loop in main.py just routes
key presses here.
"""
from __future__ import annotations

import random

import numpy as np

from .. import words
from ..data import content
from ..data.content import SEED_TO_CROP
from ..engine import constants as C
from ..entities import items
from ..entities.items import Item
from ..world import tile
from ..world.crops import CropPlot, Tree, advance_growth, advance_tree
from .state import GameState
from . import turns


# --- Weather -----------------------------------------------------------------
_WEATHER_BY_SEASON = {
    "Spring": [("Cloudy", 0.32), ("Rain", 0.35), ("Clear", 0.18), ("Fog", 0.15)],
    "Summer": [("Cloudy", 0.35), ("Clear", 0.25), ("Rain", 0.18), ("Storm", 0.12), ("Fog", 0.10)],
    "Fall":   [("Cloudy", 0.32), ("Rain", 0.30), ("Clear", 0.18), ("Fog", 0.20)],
    "Winter": [("Snow", 0.60), ("Cloudy", 0.18), ("Clear", 0.12), ("Fog", 0.10)],
}


def roll_weather(season: str, rng: random.Random) -> str:
    table = _WEATHER_BY_SEASON[season]
    r = rng.random()
    acc = 0.0
    for name, p in table:
        acc += p
        if r <= acc:
            return name
    return table[0][0]


def is_wet_weather(weather: str) -> bool:
    return weather in ("Rain", "Storm")


def forecast(state: GameState) -> str:
    """Tomorrow's weather — deterministic from the seed (it mirrors what new_day
    will roll), so a weatherwise villager, a weathervane, or the low-flying birds
    can all foretell it without any magic."""
    d = state.day + 1
    season = C.SEASONS[(d // C.SEASON_LEN) % len(C.SEASONS)]
    w = roll_weather(season, random.Random(state.seed * 100003 + d))
    fest = content.festival_on(season, d % C.SEASON_LEN + 1)
    if fest is not None and len(fest) > 4:
        w = fest[4]
    return w


_WEATHER_SAYING = {
    "Clear": "Clear skies tomorrow — fine drying weather.",
    "Rain": "Rain by morning, mark me — see how low the swallows fly.",
    "Storm": "There's thunder brewing; it'll storm tomorrow. Mind your beasts.",
    "Fog": "Grey and close tomorrow — fog'll come up off the low ground.",
    "Snow": "Snow tomorrow, sure as the ache in my knees.",
}


def weather_saying(w: str) -> str:
    return _WEATHER_SAYING.get(w, f"Tomorrow looks to turn {w.lower()}.")


def init_weather(state: GameState) -> None:
    """Set the opening day's weather."""
    state.weather = roll_weather(state.season, random.Random(state.seed * 100003 + state.day))


# --- Planting / watering / harvest ------------------------------------------
def in_greenhouse(world, x: int, y: int) -> bool:
    """Whether (x, y) sits inside a raised greenhouse — crops there grow
    year-round and ignore the season."""
    for b in getattr(world, "buildings", ()):
        if (b.get("kind") == "greenhouse"
                and b["x"] <= x < b["x"] + b["w"] and b["y"] <= y < b["y"] + b["h"]):
            return True
    return False


def plant(state: GameState, x: int, y: int, seed: Item) -> None:
    world = state.world
    if world is not state.surface:
        state.log.add("Nothing sown out here would survive untended — plant at home.", C.DIM)
        return
    if world.tile_at(x, y).name != "tilled":
        state.log.add("You can only plant on tilled soil.", C.DIM)
        return
    if (x, y) in world.crops:
        state.log.add("Something is already growing there.", C.DIM)
        return
    crop = SEED_TO_CROP.get(seed)
    if crop is None:
        state.log.add("You can't plant that.", C.DIM)
        return
    if crop.season != state.season and not in_greenhouse(world, x, y):
        state.log.add(f"{crop.name} is a {crop.season} crop — it won't sprout now "
                      "(a greenhouse grows any crop year-round).", C.DIM)
        return
    if state.player.inventory.count(seed) <= 0:
        state.log.add(f"You're out of {seed.name}.", C.DIM)
        return

    state.player.inventory.remove(seed, 1)
    plot = world.crops[(x, y)] = CropPlot(crop=crop)
    # Rain and sprinklers soak the plots at dawn; a seed sown into today's rain
    # or within a sprinkler's spray is watered too, rather than facing tomorrow
    # dry and losing a day (or withering) through no fault of the sower.
    from . import crafting
    if ((is_wet_weather(state.weather) and not in_greenhouse(world, x, y))
            or crafting.sprinkler_reaches(world, x, y)):
        plot.watered = True
    turns.advance_time(state, C.PLANT_COST[1])
    state.player.energy = max(0, state.player.energy - C.PLANT_COST[0])
    state.happen("sow", x, y)
    state.log.add(f"You plant {crop.name.lower()} seeds.")


def plant_tree(state: GameState, x: int, y: int, sapling: Item) -> None:
    world = state.world
    if world.is_dungeon:
        state.log.add("No room to plant a tree down here.", C.DIM)
        return
    if world is not state.surface:
        # Only the Vale's orchards are tended (and kept in the save): a sapling
        # set in the Westreach never grew, and vanished on the next load.
        state.log.add("A sapling wouldn't take out here, untended — plant it at home.", C.DIM)
        return
    if world.tile_at(x, y).name not in ("grass", "meadow", "tall_grass", "tilled", "path"):
        state.log.add("Plant saplings on open ground.", C.DIM)
        return
    if (x, y) in world.trees or (x, y) in world.crops or (x, y) in world.machines:
        state.log.add("Something is already growing there.", C.DIM)
        return
    tdef = content.SAPLING_TO_TREE.get(sapling)
    if tdef is None or state.player.inventory.count(sapling) <= 0:
        state.log.add("You have no such sapling.", C.DIM)
        return
    state.player.inventory.remove(sapling, 1)
    world.trees[(x, y)] = Tree(tdef.name, tdef.fruit, tdef.fruit_color, tdef.season, tdef.days_to_mature)
    state.bump("trees_planted")
    turns.advance_time(state, C.PLANT_COST[1])
    state.player.energy = max(0, state.player.energy - C.PLANT_COST[0])
    state.log.add(f"You plant {words.a(tdef.name.lower() + ' sapling')}. It will take days to grow.")


def pick_tree(state: GameState, x: int, y: int) -> bool:
    tree = state.world.trees.get((x, y))
    if tree is None:
        return False
    if not tree.has_fruit:
        state.log.add(f"The {tree.name.lower()} tree has no ripe fruit right now.", C.DIM)
        return False
    from . import skills
    q = skills.roll_quality(state, "Farming")
    state.player.inventory.add(tree.fruit, 1, quality=q)
    state.happen("harvest", x, y, quality=q)
    tree.has_fruit = False
    tree.refruit_in = random.randint(4, 6)          # bears again in a few days (jittered)
    skills.gain(state, "Foraging", 10)
    state.log.add(f"You pick {words.a(tree.fruit.name.lower())}.", (180, 230, 160))
    state.player.energy = max(0, state.player.energy - C.HARVEST_COST[0])
    turns.advance_time(state, C.HARVEST_COST[1])
    return True


def water_crop(state: GameState, x: int, y: int) -> bool:
    """Water a planted tile. Returns True if there was a crop to water."""
    plot = state.world.crops.get((x, y))
    if plot is None or plot.dead:
        return False
    plot.watered = True
    state.log.add(f"You water the {plot.crop.name.lower()}.")
    return True


def harvest(state: GameState, x: int, y: int) -> bool:
    """Harvest a mature crop on (x, y). Returns True if something was harvested."""
    plot = state.world.crops.get((x, y))
    if plot is None:
        return False
    if plot.dead:
        del state.world.crops[(x, y)]
        if plot.season_ended:
            # its season ran out — the natural end of a regrower's year, or a crop
            # still standing when the weather turned: no neglect, no lost loam
            state.log.add("You clear away the spent plant — its season is over.", C.DIM)
        else:
            # neglect leaches the ground: a plant left to wither costs enrichment
            soil = state.world.soil
            if soil.get((x, y), 0) > 0:
                soil[(x, y)] -= 1
            state.log.add("You clear away the withered plant.", C.DIM)
        turns.advance_time(state, C.HARVEST_COST[1])
        return True
    if not plot.mature:
        state.log.add(f"The {plot.crop.name.lower()} isn't ready yet.", C.DIM)
        return False

    crop = plot.crop
    from . import skills
    q = skills.roll_quality(state, "Farming")
    if plot.fertilized:
        q = min(5, q + 1)                     # nitre-fed soil bears finer
    soil_lvl = state.world.soil.get((x, y), 0)
    q = min(5, q + soil_lvl // 2)             # rich, long-worked loam bears finer still
    measures = random.randint(*content.harvest_measures(crop))
    state.player.inventory.add(crop.produce, measures, quality=q)
    state.happen("harvest", x, y, quality=q)
    if q >= 5:
        state.bump("five_star_harvests")      # for the Gold Standard goal
    _save_seed(state, plot)
    # every harvest works the ground a little richer (care compounds)
    state.world.soil[(x, y)] = min(4, soil_lvl + 1)
    state.bump("crops_harvested")
    skills.gain(state, "Farming", 8)     # ~150 harvests to master, not one weekend
    if random.random() < skills.extra_yield_chance(state, "Farming"):
        state.player.inventory.add(crop.produce, 1, quality=q)
        state.log.add("  Your farming skill yields an extra one!", C.DIM)
    if crop.regrows:
        plot.days_grown = max(0, crop.days_to_mature - crop.regrow_days)
        # A dressing feeds one harvest. It used to stay on a regrower for
        # good — one dose, a star on every pick for the plant's whole life
        # (for ever, in a greenhouse). The ground keeps what it gained.
        plot.fertilized = False
        # Keep any water the plot has already had today. Clearing it here threw
        # away the player's own watering can — and since the dawn rain/sprinkler
        # passes skip ripe plots, the plant then entered the next dawn bone dry
        # and _WITHER_DAYS["Clear"] == 1 killed it outright.
        # And when it has had none: a ripe plant never asks for water (it
        # doesn't thirst, the ledger doesn't count it dry), so nobody waters
        # the one they are about to pick — and the pick turns it back into a
        # growing plant on the spot. Give it one dawn's grace, so the first
        # dry morning after a harvest only leaves it thirsty.
        if not plot.watered:
            plot.thirst = -1
        state.log.add(f"You harvest {words.a(crop.produce.name.lower())}. It will fruit again.", (180, 230, 160))
    else:
        del state.world.crops[(x, y)]
        state.log.add(f"You cut {measures} measures of {crop.produce.name.lower()}!"
                      if measures > 1 else
                      f"You harvest {words.a(crop.produce.name.lower())}!", (180, 230, 160))
    state.player.energy = max(0, state.player.energy - C.HARVEST_COST[0])
    turns.advance_time(state, C.HARVEST_COST[1])
    return True


# --- The day cycle -----------------------------------------------------------
def can_sleep(state: GameState) -> bool:
    """True if the player is on or next to their bed."""
    bed = state.world.bed
    if bed is None:
        return False
    return abs(state.player.x - bed[0]) <= 1 and abs(state.player.y - bed[1]) <= 1


# Hay meadow: plain grass around the homestead grows tall over the growing
# seasons (you scythe it for cut grass, then dry it into straw).
_HAY_RADIUS = 45
_HAY_CAP = 240                  # don't let the whole meadow go to tall grass


def _grow_tall_grass(state: GameState, season: str) -> None:
    if season == "Winter":
        return                  # grass lies dormant under the frost
    surf = state.surface
    cx, cy = surf.spawn
    x0, x1 = max(1, cx - _HAY_RADIUS), min(surf.width - 1, cx + _HAY_RADIUS)
    y0, y1 = max(1, cy - _HAY_RADIUS), min(surf.height - 1, cy + _HAY_RADIUS)
    if int((surf.tiles[x0:x1, y0:y1] == tile.TALL_GRASS).sum()) >= _HAY_CAP:
        return
    rng = random.Random(state.seed * 3313 + state.day)
    want = rng.randint(4, 8) * (2 if season == "Fall" else 1)   # autumn's flush
    tries = 0
    while want > 0 and tries < want * 6:
        tries += 1
        gx, gy = rng.randint(x0, x1 - 1), rng.randint(y0, y1 - 1)
        if surf.tiles[gx, gy] == tile.GRASS:
            surf.tiles[gx, gy] = tile.TALL_GRASS
            want -= 1


def _dry_cut_grass(state: GameState) -> None:
    """A fair day turns cut grass into straw; rain and snow ruin the drying."""
    if state.weather not in ("Clear", "Fog"):
        return
    inv = state.player.inventory
    n = inv.count(items.CUT_GRASS)
    if n:
        inv.remove(items.CUT_GRASS, n)
        inv.add(items.STRAW, n)
        state.log.add(f"Your cut grass dried into {n} straw.", (220, 210, 150))


# How many consecutive unwatered days a crop endures before it withers, by the
# weather that dried it. Clear sun bakes it out in a day; cloud is gentle. Rain
# and storm water it, so they never dry a crop (999 = never).
_WITHER_DAYS = {"Clear": 1, "Cloudy": 3, "Fog": 3, "Snow": 3}


def new_day(state: GameState, rested: bool = True, rest: float | None = None) -> None:
    """Advance to the next morning: sell shipment, grow crops, roll weather.
    ``rested`` is a night in your own bed (full) or a collapse (half);
    ``rest`` names the share of a full night's rest got somewhere else — an
    inn's bed, the bare ground — which is never topped up by the comforts of
    home."""
    from . import crafting
    crafting.sell_shipment(state)
    from . import waystation
    waystation.deliver(state)                # the deep couriers' loads reach the chest
    state.ledger_due = True                  # a new morning: the ledger's waiting
    prev_weather = state.weather        # the day now ending — it's what dried the crops

    # A fair day (that's now ending) dries any cut grass into straw; snow/rain
    # ruins the drying, so hay is a fine-weather job — stock up before winter.
    _dry_cut_grass(state)

    old_season = state.season
    state.day += 1
    state.clock = 0
    state.warned.clear()            # a fresh morning re-arms the day's warnings
    season = state.season
    if season != old_season:
        _seasonal_flora(state, old_season, season)
    _tick_flora(state, season)

    state.weather = roll_weather(season, random.Random(state.seed * 100003 + state.day))
    fest = content.festival_on(season, state.day_of_season)
    if fest is not None and len(fest) > 4:          # festivals script their own weather
        state.weather = fest[4]
    raining = is_wet_weather(state.weather)

    # A rare world event may colour the day (caravan, shoal run, starfall, ...)
    from . import events
    events.new_day(state)

    # Growth tick FIRST — crops advance on the care they were given *yesterday*
    # (manual watering, or yesterday's rain/sprinklers). Consuming and clearing
    # the watered flag here, before today's weather is applied below, is what
    # lets a rainy day water crops for *tonight's* growth instead of the rain
    # being swallowed by this same dawn's tick (which cost diligent players a
    # day). Greenhouse crops always count as in-season (never wither, keep
    # growing) — they use their own season instead of the calendar's.
    wither_days = _WITHER_DAYS.get(prev_weather, 999)   # dry crops wither by yesterday's sun
    withered = 0
    for (cx, cy), plot in state.world.crops.items():
        if plot.dead:
            continue
        gh = in_greenhouse(state.world, cx, cy)          # under glass: sheltered, never withers
        grow_season = plot.crop.season if gh else season
        growing = not plot.mature and plot.crop.season == grow_season
        advance_growth(plot, grow_season, 999 if gh else wither_days)
        if growing and plot.dead:
            withered += 1
    if withered:
        state.log.add(f"{withered} crop{'s' if withered != 1 else ''} withered for want of water — "
                      "water them (2), catch the rain, or set a sprinkler.", (216, 170, 110))
    _cross_pollinate(state)
    for tree in state.world.trees.values():
        advance_tree(tree, season)

    # Watering for the day now beginning: rain soaks every plot; sprinklers water
    # their neighbours. Rain doesn't reach crops under a greenhouse's glass —
    # those you tend yourself. This watered state is consumed by tomorrow's tick.
    if raining:
        for (cx, cy), plot in state.world.crops.items():
            # Ripe plots get the rain too: a regrowing crop picked later today
            # stops being mature the moment it's harvested, and without this it
            # would face tomorrow's dawn dry through no fault of the player.
            if not plot.dead and not in_greenhouse(state.world, cx, cy):
                plot.watered = True
    crafting.run_sprinklers(state)

    # The meadow around the homestead grows tall through the growing seasons
    # (twice as fast in autumn) — scythe it for hay.
    _grow_tall_grass(state, season)

    # Village farmhouse fields tend themselves: empty/out-of-season rows are
    # replanted with a fresh in-season crop, so they recover after a raid and
    # change over with the seasons (bare and fallow through winter).
    _tend_village_fields(state, season)

    # Living-world drift: picked berry shrubs re-berry, the odd new tree/shrub
    # takes root by an old one, and fresh wildlife wanders in.
    _regrow_berries(state)
    wilds = random.Random(state.seed * 5171 + state.day)
    _propagate(state, wilds)
    from . import wildlife
    wildlife.respawn(state, wilds)

    # farm animals grow, settle their mood, and leave the morning's produce;
    # any carpenter outbuilding whose time is up is finished off
    from . import husbandry
    husbandry.new_day(state)

    # residents are open to a fresh chat and gift each day — dwarves included
    for npc in list(state.world.npcs) + list(state.dwarves or []):
        npc.gifted_today = False
        npc.talked_today = False

    _deliver_mail(state)

    # New favours drift onto the notice boards; the market's craving shifts.
    from . import requests
    requests.new_day(state)

    # A funded restoration project that couldn't find ground looks again.
    from . import projects
    projects.new_day(state)

    # The Westreach restocks its beasts once it's been discovered.
    wildlife.respawn_west(state, random)

    # The crown's weekly land tax on claimed wilderness (karma-only if unpaid).
    from . import land
    land.weekly_tax(state)

    p = state.player
    p.energy = p.max_energy if rested else p.max_energy // 2
    p.hp = p.max_hp if rested else max(1, p.max_hp // 2)
    if rest is not None:                # an inn's bed, or the ground
        p.energy = round(p.max_energy * rest)
        p.hp = max(1, round(p.max_hp * rest))
    elif rested:                        # a quilt on the bed, a tapestry on the wall
        from . import home
        p.energy += home.comfort(state)
    p.stamina = p.max_stamina

    # The night sweats out wounds; an illness has to run its course, and takes
    # its toll off the rest you just had (see combat.morning_status).
    from . import combat
    combat.morning_status(state)

    # The dawn's tally — and the fair: yesterday's stalls struck, today's raised,
    # the year's fireworks paid out. Those change the world, so they come before
    # the autosave below; after it, a reload lost the stalls and the fireworks'
    # karma and friendship for good.
    _announce_morning(state)

    # auto-save each morning — when this is the game, or a save path was named
    # (see save.may_write): a script letting a day pass is not the player.
    from ..engine import save
    try:
        if save.may_write():
            save.save(state)
    except Exception as e:  # noqa: BLE001 - never let a save error break the day…
        # …but never hide it either: a full disk shouldn't mean silent loss.
        state.log.add(f"⚠ The morning auto-save FAILED ({e}) — your progress isn't "
                      "being kept! Check disk space.", (240, 140, 120))


# Seasonal, drifting flora (mushrooms & wildflowers). Each is a pool of spots
# on natural ground; while in season a rough fraction is "standing" and the set
# drifts day to day (some wither, a random scattering sprouts elsewhere).
# Ground a drifting flower/mushroom may sprout onto. Deliberately excludes
# TALL_GRASS: sprouting there would delete a grown hay tuft and then "wither" back
# to plain grass, quietly eroding the hay meadow — flora and hay share no tile.
_NATURAL_GROUND = {tile.GRASS, tile.MEADOW, tile.FOG_GRASS, tile.MOOR}
#            spots attr        seasons                 active  wither  rng salt
_FLORA = {
    "mushroom_spots": (("Summer", "Fall"),           0.5,    0.16,   7919),
    "flower_spots":   (("Spring", "Summer"),         0.55,   0.12,   6271),
    "herb_spots":     (("Spring", "Summer", "Fall"), 0.5,    0.14,   5417),
}


def _drift_flora(state: GameState, attr: str, frac: float, wither: float, salt: int) -> None:
    """Drift one flora pool one day: wither some standing tiles, then sprout a
    fresh random scattering of empty spots toward the target population."""
    surf = state.surface
    spots = getattr(surf, attr, None)
    if not spots:
        return
    rng = random.Random(state.seed * salt + state.day)
    standing, empty = [], []
    for s in spots:
        x, y, species, base = s
        if surf.tiles[x, y] == species:
            standing.append(s)
        elif surf.tiles[x, y] in _NATURAL_GROUND:
            empty.append(s)
    survivors = 0
    for x, y, species, base in standing:
        if rng.random() < wither:
            surf.tiles[x, y] = base
        else:
            survivors += 1
    target = int((len(standing) + len(empty)) * frac)
    need = target - survivors
    if need > 0 and empty:
        rng.shuffle(empty)
        for x, y, species, base in empty[:need]:
            surf.tiles[x, y] = species


def _clear_flora(state: GameState, attr: str) -> None:
    surf = state.surface
    for x, y, species, base in getattr(surf, attr, ()) or ():
        if surf.tiles[x, y] == species:
            surf.tiles[x, y] = base


def _seasonal_flora(state: GameState, old: str, new: str) -> None:
    """On a season change, clear any pool whose season has just ended (winter
    snow, autumn foliage). Growth *within* season is handled daily."""
    for attr, (seasons, _f, _w, _s) in _FLORA.items():
        if old in seasons and new not in seasons:
            _clear_flora(state, attr)


def _tick_flora(state: GameState, season: str) -> None:
    """Daily drift for whichever pools are in season."""
    for attr, (seasons, frac, wither, salt) in _FLORA.items():
        if season in seasons:
            _drift_flora(state, attr, frac, wither, salt)


def prime_seasonal_flora(state: GameState) -> None:
    """Populate in-season pools to their target at once (used at game start so a
    spring meadow already has flowers rather than filling in over days)."""
    surf = state.surface
    for attr, (seasons, frac, wither, salt) in _FLORA.items():
        spots = getattr(surf, attr, None)
        if not spots or state.season not in seasons:
            continue
        _clear_flora(state, attr)
        viable = [s for s in spots if surf.tiles[s[0], s[1]] in _NATURAL_GROUND]
        rng = random.Random(state.seed * salt + state.day + 1)
        rng.shuffle(viable)
        for x, y, species, base in viable[:int(len(viable) * frac)]:
            surf.tiles[x, y] = species


def _deliver_mail(state: GameState) -> None:
    """The morning post: festival invitations (a day ahead) and the occasional
    gift from a friend, dropped in the post box by the farmhouse door."""
    from . import skills
    surf = state.surface
    npcs = surf.npcs if surf else []
    arrived = 0

    # Letters only good until a day (an invitation, once its festival is past)
    # are cleared away with the old news; anything with a gift in it stays
    # until it's taken. Unread invitations used to pile up a year at a time.
    state.mail = [m for m in state.mail
                  if m.get("items") or m.get("until") is None or m["until"] >= state.day]

    # Festival invitation, delivered the day before.
    fest = content.festival_on(state.season, state.day_of_season + 1)
    if fest is not None and npcs:
        host = next((n for n in npcs if n.role == "innkeeper"), npcs[0])
        state.mail.append({
            "sender": host.name,
            "body": (f"You're invited! Tomorrow the village keeps {fest[1]}\n"
                     f"in the square — {fest[2]}.\n"
                     "Come and join us. There'll be more than enough to go round!"),
            "items": [],
            "until": state.day + 1,                   # the festival's own day
        })
        arrived += 1

    # A friend occasionally sends a little something. Posted keepsakes are
    # modest — the treasures in a friend's pool stay for heart milestones, so
    # the post never becomes a passive diamond faucet.
    friends = [n for n in npcs if n.hearts >= 4 and n.gifts]
    if friends and random.random() < 0.18:
        n = random.choice(friends)
        trinkets = [g for g in n.gifts if g.value <= 150] or [min(n.gifts, key=lambda g: g.value)]
        gift = random.choice(trinkets)
        state.mail.append({
            "sender": n.name,
            "body": ("Was thinking of you, and thought you might like this.\n"
                     "No occasion — just from a friend."),
            "items": [(gift, 1, skills.roll_quality(state, "Foraging") if skills.has_quality(gift) else 0)],
        })
        arrived += 1

    if arrived and surf and surf.post_box:
        state.log.add(f"The post has come — {arrived} letter(s) in your box.", (230, 200, 130))


# Living-world drift for trees & shrubs (gentler than the mushroom/flower pools:
# they don't wither or move, they just occasionally seed a neighbour).
TREE_SPREAD_CHANCE = 0.04       # per day, one mature tree may seed a sapling nearby
SHRUB_SPREAD_CHANCE = 0.06      # per day, one berry shrub may spread to a neighbour
_SPREAD_GROUND = {tile.GRASS, tile.MEADOW, tile.TALL_GRASS}
_BERRY_IDS = (tile.SHRUB_RASPBERRY, tile.SHRUB_GOOSEBERRY, tile.SHRUB_CURRANT)


BERRY_REGROW_DAYS = 3           # a stripped berry shrub bears again after ~this many days


def schedule_berry_regrow(state: GameState, x: int, y: int, btile: int) -> None:
    """Mark a just-stripped berry shrub to re-berry in a few days — whether it was
    picked by the player or eaten by wildlife, so both drain and renewal use the
    same clock (see _regrow_berries)."""
    state.world.berry_regrow[(x, y)] = [btile, state.day + BERRY_REGROW_DAYS + random.randint(0, 1)]


def _regrow_berries(state: GameState) -> None:
    """Re-berry any picked shrubs whose regrow day has come (unless the bush was
    since cleared away)."""
    surf = state.surface
    for pos, (btile, ready) in list(surf.berry_regrow.items()):
        if state.day >= ready:
            if surf.tiles[pos] == tile.SHRUB:
                surf.tiles[pos] = btile
            del surf.berry_regrow[pos]


def _empty_adjacent(surf, x: int, y: int, rng: random.Random):
    """An open, unclaimed ground tile beside (x, y), or None."""
    dirs = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
    rng.shuffle(dirs)
    for dx, dy in dirs:
        nx, ny = x + dx, y + dy
        if (surf.in_bounds(nx, ny) and surf.tiles[nx, ny] in _SPREAD_GROUND
                and (nx, ny) not in surf.crops and (nx, ny) not in surf.trees
                and (nx, ny) not in surf.machines):
            return (nx, ny)
    return None


def _propagate(state: GameState, rng: random.Random) -> None:
    """Now and then a mature tree drops a sapling, or a berry shrub spreads, onto
    open ground beside it — a slow spread (a few a season), never a takeover."""
    surf = state.surface
    if rng.random() < TREE_SPREAD_CHANCE and surf.trees:
        mature = [(pos, t) for pos, t in surf.trees.items() if t.mature]
        if mature:
            (tx, ty), parent = mature[rng.randrange(len(mature))]
            spot = _empty_adjacent(surf, tx, ty, rng)
            if spot is not None:                      # a fresh sapling — years to bear
                surf.trees[spot] = Tree(parent.name, parent.fruit, parent.fruit_color,
                                        parent.season, parent.days_to_mature, age=0)
    if rng.random() < SHRUB_SPREAD_CHANCE:
        coords = np.argwhere(np.isin(surf.tiles, _BERRY_IDS))
        if len(coords):
            i = rng.randrange(len(coords))
            sx, sy = int(coords[i][0]), int(coords[i][1])
            spot = _empty_adjacent(surf, sx, sy, rng)
            if spot is not None:
                surf.tiles[spot] = int(surf.tiles[sx, sy])


def _tend_village_fields(state: GameState, season: str) -> None:
    surf = state.surface
    fields = getattr(surf, "village_fields", None)
    if not fields:
        return
    in_season = content.crops_in_season(season)
    rng = random.Random(state.seed * 977 + state.day)
    for (x, y) in fields:
        if surf.tile_at(x, y).name != "tilled":
            continue                                   # tile was changed; leave it
        plot = surf.crops.get((x, y))
        keep = (plot is not None and not plot.dead and plot.crop.season == season)
        if keep:
            plot.watered = True            # villagers tend their own fields daily, rain or shine
            continue
        if not in_season:
            surf.crops.pop((x, y), None)               # nothing grows now — fallow
            continue
        if rng.random() < 0.85:
            crop = rng.choice(in_season)
            surf.crops[(x, y)] = CropPlot(crop=crop,
                                          days_grown=rng.randint(0, crop.days_to_mature),
                                          watered=True)


def sleep(state: GameState) -> None:
    state.log.add("You sleep soundly. A new day dawns.", (180, 200, 240))
    new_day(state, rested=True)
    state.happen("dawn", state.player.x, state.player.y)   # the morning comes up on screen


ROUGH_REST = 0.7        # the share of a night's rest the bare ground gives
INN_ROOM_PRICE = 60     # a bed for the night at any inn


def can_sleep_rough(state: GameState) -> bool:
    """Whether you could bed down right here. Anywhere under the Vale's open
    sky will do; the dark below and the Westreach are no place to close your
    eyes (the night's reckoning is kept on the Vale's map)."""
    return state.world is state.surface and state.surface is not None


def sleep_rough(state: GameState) -> None:
    """A night on the ground where you stand: you keep your purse and your
    pack, and wake stiff, with most of a night's rest."""
    state.log.add("You bed down where you are, and sleep as well as the ground allows.",
                  (180, 200, 240))
    new_day(state, rest=ROUGH_REST)
    state.log.add(f"You wake stiff and damp — about {round(ROUGH_REST * 100)}% rested.",
                  (200, 190, 160))
    state.happen("dawn", state.player.x, state.player.y)


def sleep_at_inn(state: GameState) -> None:
    """A paid bed: a full night's rest, wherever the day ended."""
    state.log.add("You take a room for the night. Clean sheets; a new day dawns.",
                  (180, 200, 240))
    new_day(state, rest=1.0)
    state.happen("dawn", state.player.x, state.player.y)


def collapse(state: GameState, reason: str) -> None:
    state.log.add(reason, (220, 140, 120))
    p = state.player
    # The deeper you fall, the rougher the rescue — depth scales the toll.
    gold_lost = min(p.gold, p.gold // 10 + state.depth * 15)
    p.gold -= gold_lost
    dropped = 0
    if state.depth > 0:                     # drop the loose loot carried in the dark
        for it, q, ql in list(p.inventory.slots):
            if it in content.FAINT_KEEPS:       # but never your remedies, potions and treats
                continue
            if it.kind in ("crop", "material", "artisan", "food", "fish", "animal", "gem"):
                p.inventory.remove(it, q, quality=ql)
                dropped += q
        from . import delve
        delve.leave_to_surface(state)       # dragged up to the farm
    if gold_lost or dropped:
        loss = f"You lose {gold_lost}g"
        loss += f" and {dropped} loose items." if dropped else "."
        state.log.add(loss, (200, 160, 140))
    # you're carried to bed and wake there the next morning — whichever map you
    # dropped on (a Westreach collapse is a long, humbling carry home)
    if state.world is not state.surface:
        state.world = state.surface
    if state.surface and state.surface.bed:
        state.player.x, state.player.y = state.surface.bed
    new_day(state, rested=False)
    state.happen("faint", state.player.x, state.player.y)  # you come round, slowly


_NOT_HOMESTEAD_MACHINES = ("coop_small", "coop_big", "barn", "pen", "site")


CROSS_CHANCE = 0.08         # each dawn two related crops stand side by side in flower
HYBRID_SEED_BACK = 0.3      # a hybrid's own harvest saves a seed of it, now and then


def _in_flower(plot) -> bool:
    """Half-grown or more: flowering, and able to cross."""
    return not plot.dead and plot.days_grown * 2 >= plot.crop.days_to_mature


def _cross_pollinate(state: GameState) -> None:
    """At dawn, two related crops side by side on your land, both in flower,
    may cross: the bees carry pollen between them, and one of the pair now
    carries the hybrid in its seed (see content.HYBRIDS). Seeded by the world
    and the day, so a reload never re-rolls it. The villages' own fields and
    cottage gardens aren't yours to cross."""
    surf = state.surface
    if surf is None:
        return
    crops = surf.crops
    theirs = set(map(tuple, getattr(surf, "village_fields", ()))) | set(
        map(tuple, getattr(surf, "village_gardens", ())))
    rng = random.Random(state.seed * 7717 + state.day)
    crossed = []
    for pos in sorted(crops):
        plot = crops[pos]
        if pos in theirs or not _in_flower(plot):
            continue
        for dx, dy in ((1, 0), (0, 1)):                # each neighbouring pair once
            npos = (pos[0] + dx, pos[1] + dy)
            other = crops.get(npos)
            if other is None or npos in theirs or not _in_flower(other):
                continue
            hybrid = content.HYBRID_OF.get(frozenset((plot.crop.name, other.crop.name)))
            if hybrid is None or (plot.cross and other.cross):
                continue
            if rng.random() < CROSS_CHANCE:
                carrier = plot if not plot.cross and (other.cross or rng.random() < 0.5) else other
                carrier.cross = hybrid.name
                crossed.append((plot.crop.name.lower(), other.crop.name.lower()))
    if len(crossed) == 1:
        state.log.add(f"Bees have worked your {crossed[0][0]} and {crossed[0][1]} — one has "
                      "crossed. Save its seed at harvest.", (190, 220, 150))
    elif crossed:
        state.log.add(f"Bees have worked your fields — {len(crossed)} crops have crossed. "
                      "Save their seed at harvest.", (190, 220, 150))


def _save_seed(state: GameState, plot) -> None:
    """At harvest: a crossed plant gives up the hybrid's seed, and a hybrid
    now and then breeds true and gives up its own."""
    hybrid = content.CROP_BY_NAME.get(plot.cross) if plot.cross else None
    if hybrid is not None:
        n = 1 + (random.random() < 0.5)
        state.player.inventory.add(hybrid.seed, n)
        state.bump("hybrids_found")
        state.hybrids_bred.add(hybrid.name)
        state.log.add(f"  The {plot.crop.name.lower()} had crossed — you save {n} "
                      f"{hybrid.seed.name.lower()}!", (190, 220, 150))
        plot.cross = ""
    elif plot.crop in content.HYBRIDS and random.random() < HYBRID_SEED_BACK:
        state.player.inventory.add(plot.crop.seed, 1)
        state.log.add(f"  It bred true — you save {words.a(plot.crop.seed.name.lower()[:-1])}.",
                      (190, 220, 150))


def farm_report(state: GameState) -> dict:
    """What's ready, working and growing around the homestead: the journal's
    Homestead page and the dawn ledger both read it. The villages' own fields
    and cottage gardens share the crop map but aren't yours, so they don't
    count."""
    rep = {"ready": [], "working": 0, "idle": 0, "soonest": None, "ripe": 0, "growing": 0,
           "dry": 0, "dead": 0, "trees": 0, "fruiting": 0, "animals": 0, "waiting": 0, "ill": 0}
    surf = state.surface
    if surf is None:
        return rep
    now = state.abs_minutes
    for m in surf.machines.values():
        mdef = content.MACHINES.get(m.kind)
        if mdef is None or m.kind in _NOT_HOMESTEAD_MACHINES:
            continue
        status = m.status(now)
        if status == "done":
            rep["ready"].append((mdef.name, m.loaded_output.name if m.loaded_output else "?"))
        elif status == "working":
            rep["working"] += 1
            if rep["soonest"] is None or m.ready_at < rep["soonest"][0]:
                rep["soonest"] = (m.ready_at, mdef.name,
                                  m.loaded_output.name if m.loaded_output else "?")
        else:
            rep["idle"] += 1
    theirs = set(map(tuple, getattr(surf, "village_fields", ()))) | set(
        map(tuple, getattr(surf, "village_gardens", ())))
    for pos, plot in surf.crops.items():
        if pos in theirs:
            continue
        if plot.dead:
            rep["dead"] += 1
        elif plot.mature:
            rep["ripe"] += 1
        else:
            rep["growing"] += 1
            if not plot.watered and not plot.crop.paddy:
                rep["dry"] += 1
    rep["trees"] = len(surf.trees)
    rep["fruiting"] = sum(1 for tr in surf.trees.values() if tr.has_fruit)
    from .husbandry import _is_adult
    rep["animals"] = len(surf.animals)
    rep["waiting"] = sum(1 for a in surf.animals if a.produce_ready and _is_adult(a))
    rep["ill"] = sum(1 for a in surf.animals if a.sick)
    return rep


def ledger_has_news(state: GameState) -> bool:
    """Whether the dawn ledger has anything to tell: a sale last night, or
    something ready this morning."""
    rep = farm_report(state)
    return bool(state.shipped.get("lines") or rep["ready"] or rep["waiting"]
                or rep["ripe"] or rep["fruiting"])


def _announce_morning(state: GameState) -> None:
    """The morning's news, and the fair's comings and goings. Called at the end
    of new_day, before the autosave (it raises and strikes stalls)."""
    state.log.add(f"{state.date_str()} — {state.weather}.", (236, 226, 180))
    from . import quests
    if state.day > 0 and state.day % C.YEAR_LEN == 0 and quests.new_this_year(state):
        state.log.add(f"Year {state.year} begins in the Vale — new goals are written in your "
                      "journal (j).", (240, 220, 120))
    # A one-line dawn tally of what's ready, so a farm that sprawls across the
    # map doesn't need a manual patrol to find finished goods and produce.
    surf = state.surface
    if surf is not None:
        now = state.abs_minutes
        done = sum(1 for mm in surf.machines.values()
                   if mm.loaded_output is not None and now >= mm.ready_at)
        from .husbandry import _is_adult
        produce = sum(1 for a in surf.animals if a.produce_ready and _is_adult(a))
        bits = []
        if done:
            bits.append(f"{done} machine{'s' if done != 1 else ''} finished")
        if produce:
            bits.append(f"{produce} animal{'s' if produce != 1 else ''} with produce")
        if bits:
            state.log.add("Ready around the farm: " + ", ".join(bits) + ".", (200, 220, 160))
    from .village import clear_fair_stalls, fair_stalls
    clear_fair_stalls(state)                 # yesterday's fair is struck at dawn
    fest = content.festival_on(state.season, state.day_of_season)
    if fest is not None:
        fair_stalls(state)                   # stalls go up on every square
        state.log.add(f"Today is {fest[1]}! The village gathers in the square — "
                      "there'll be stalls and games.", (244, 210, 130))
        # The year's closing night: if you filled the fireworks order, the sky
        # over the square is yours — and the whole Vale remembers who lit it.
        from .requests import _year_finale
        season, fday, _name = _year_finale()
        if ((state.season, state.day_of_season) == (season, fday)
                and state.stats.get(f"fireworks_{state.year}") == 1):
            state.stats[f"fireworks_{state.year}"] = 2      # the show is spent
            from . import karma
            karma.adjust(state, 2)
            from . import village
            for n in state.surface.npcs:
                village.befriend(state, n, 40)
            state.log.add("Tonight your firecrackers light the sky over the square — "
                          "the whole Vale cheers!", (250, 220, 110))
    from .village import birthdays_today
    for npc in birthdays_today(state):
        if npc.met:                          # folk you know: word gets round
            state.log.add(f"It's {npc.name}'s birthday today, over in {npc.village}.",
                          (240, 190, 210))
