from collections import Counter
from typing import Dict, Any
from BaseClasses import ItemClassification
from worlds.AutoWorld import World, WebWorld
from Options import OptionGroup
from .items import (
    item_table, CloneDroneItem, SPLIT_PARENTS, SPLIT_PARTS, UPGRADE_ITEMS, ITEM_COPIES, step_item_name,
    UPGRADE_GLOBAL_UNGROUPED, UPGRADE_PER_STEP_GROUPED, UPGRADE_PER_STEP_UNGROUPED,
    shop_discount_step_name, MAX_SKILLPOINT_PRICE, KEY_ITEM, key_count, roll_filler_name,
    SCRAP_PROGRESSION_ITEMS, SCRAP_ONLY_FILLERS, scrap_item_copies, SCRAP_FORCED_ITEMS, scrap_forced_copies,
    SMALL_SCRAP, SMALL_SCRAP_LOCATION_THRESHOLD, SMALL_SCRAP_WEIGHT, FILLER_CAPS, roll_trap_name,
)
from .locations import (
    location_table, GOAL_LEVELS, get_active_location_names, get_level_names_by_step, LOCATION_STEP, LOCATION_UPGRADE,
    GOAL_SCRAP_COLLECTOR, REQUIRED_SCRAP, scrap_names, scrap_thresholds, low_scrap_thresholds,
    SCRAP_SCALE_X10, scrap_goal,
)
from .upgrade_data import split_step_suffix, item_blocked_at, win_step_name, upgrade_location_id
from .regions import create_regions
from .rules import set_rules
from .options import (
    CloneDroneGoal, Steps, UpgradeMode, StepIsStepLocked, MultiStepKeys, StepKeyLocation, StepShopDiscountPerStep,
    ScrapAnywhere, HowMuchScrap, ScrapScale, LocationPerScrapPercent, ScrapEarlyChecks,
)
from .options import FillerArmorTrap, FillerSlowdownTrap
from .options import CloneDroneOptions, FillerComboTime, ScrapCoop, FillerFreeClone, FillerScrap, FillerNextUpgradeFree, FillerStartWithArmor, FillerInfiniteArmor, FillerEnergyBoost, FillerWeaponBoost, Normal, Inferno, Sprinter, Raptor, TotallyRandom, Armor, LevelUp, EasyMode, Undead, Doggos, Summoners, ConfusionInferno, ConfusionSprinter, ConfusionRaptor, ConfusionTotallyRandom, ConfusionArmor, ConfusionLevelUp, ConfusionEasyMode, ConfusionUndead, ConfusionDoggos, ConfusionSummoners
from .steps import plan_step_items, GLOBAL_PRIORITY
from .logic import stuck_prefills
from worlds.LauncherComponents import Component, components, Type, launch_subprocess
from .scenarios import *


# Part des items "(Step N)" qui peuvent atterrir dans le monde des autres joueurs (le reste est verrouillé ici).
# Seulement en multiworld : en solo il n'y a pas d'autre monde, tout doit rester dans les locations du step.
INTERWORLD_RATIO = 0.70

# Option "Randomize Starting Weapon" : 3 = Every Death (nouveau). 0/1/2 viennent de scenarios.py.
WEAPON_MODE_EVERY_DEATH = 3

# Option "Shop Discount Chance Generation" / "Step Shop Discount Per Step" (valeurs de options.py)
SHOP_GEN_RANDOM = 1
# Option "Step Key Location" (valeurs de options.py)
KEY_LOC_LOCAL, KEY_LOC_NOT_LEVEL_LOCAL, KEY_LOC_NOT_LEVEL_ANYWHERE, KEY_LOC_ANYWHERE = 0, 1, 2, 3
STEP_DISCOUNT_NEVER, STEP_DISCOUNT_BEFORE, STEP_DISCOUNT_AFTER, STEP_DISCOUNT_ALWAYS = 0, 1, 2, 3


# Places laissées libres en mode Per Step (en plus des items globaux) pour que les fillers aient de la place
FILLER_RESERVE = 14

# Où tombe la clé du step N parmi les niveaux de ce step : (début, fin) en fraction du step.
# (0.5, 1.0) = dans la seconde moitié, pour qu'elle ne soit pas trouvée dès le niveau 1.
KEY_RANGE = (0.5, 1.0)

# Probabilité que la clé d'un step soit posée sur un achat d'upgrade ("get upgrade") de ce step plutôt que sur un niveau.
# 0.0 = niveaux uniquement, 1.0 = achats uniquement (quand le step en a de libres).
KEY_UPGRADE_CHANCE = 0.5


def launch_client(*args):
    from .client import launch
    launch_subprocess(launch, name="CloneDroneClient", args=args)


components.append(Component(
    "Clone Drone Client",
    func=launch_client,
    component_type=Type.CLIENT,
    description="Archipelago Client for Clone Drone in the Danger Zone."
))


class CloneDroneWeb(WebWorld):
    # Chaque groupe devient un onglet (Options Creator du lanceur, page d'options du site).
    # Les options hors groupe restent dans "Game Options". Le YAML ne change pas.
    option_groups = [
        OptionGroup("Step (Reach Goal)", [
            Steps, UpgradeMode, StepIsStepLocked,
            MultiStepKeys, StepKeyLocation, StepShopDiscountPerStep,
        ]),
        OptionGroup("Scrap Collector", [ScrapAnywhere, HowMuchScrap, ScrapScale, LocationPerScrapPercent, ScrapEarlyChecks, ScrapCoop]),
        OptionGroup("Filler", [FillerFreeClone, FillerNextUpgradeFree, FillerStartWithArmor, FillerInfiniteArmor, FillerEnergyBoost, FillerWeaponBoost, FillerScrap, FillerComboTime, FillerArmorTrap, FillerSlowdownTrap]),
        OptionGroup("Scenario", [Normal, Inferno, Sprinter, Raptor, TotallyRandom, Armor, LevelUp, EasyMode, Undead, Doggos, Summoners]),
        OptionGroup("Confusion", [ConfusionInferno, ConfusionSprinter, ConfusionRaptor, ConfusionTotallyRandom, ConfusionArmor, ConfusionLevelUp, ConfusionEasyMode, ConfusionUndead, ConfusionDoggos, ConfusionSummoners]),
    ]


class CloneDroneWorld(World):
    game = "Clone Drone in the Danger Zone"
    web = CloneDroneWeb()
    topology_present = False

    options_dataclass = CloneDroneOptions
    options: CloneDroneOptions

    item_name_to_id = {name: data.code for name, data in item_table.items()}
    location_name_to_id = {name: data.code for name, data in location_table.items()}

    def generate_early(self) -> None:
        self.prefill = []   # [(location, item)] posés dans pre_fill

        o = self.options

        # "Small Scrap" ne part jamais dans un autre monde : il reste dans le monde qui l'a généré
        o.local_items.value.add(SMALL_SCRAP)

        # Mode Scrap Collector : pas de steps (donc ni clés ni objets par step), upgrades Global Ungrouped.
        # À faire AVANT tout le reste : scènes, armes, checks sautés... lisent tous "steps" et "upgrade_mode".
        self.scrap_collector = int(o.goal.value) == GOAL_SCRAP_COLLECTOR
        if self.scrap_collector:
            o.steps.value = 1
            o.upgrade_mode.value = UPGRADE_GLOBAL_UNGROUPED
            o.multi_step_keys.value = 0
            o.step_is_step_locked.value = 0
            o.step_shop_discount_per_step.value = STEP_DISCOUNT_NEVER
            # L'arme de départ passe par la Scene (X:Y), qui n'existe plus dans ce mode : seul "Every Death" (tiré par le jeu) reste
            if int(o.randomize_starting_weapon.value) in (WEAPON_MODE_SAME, WEAPON_MODE_RANDOM):
                o.randomize_starting_weapon.value = WEAPON_MODE_NONE

        # Système de scrap : toujours en Scrap Collector, optionnel (Scrap Anywhere) en mode Step
        self.scrap_enabled = self.scrap_collector or bool(o.scrap_anywhere.value)
        # required_scrap = le scrap requis AVANT l'échelle : nombre de checks et d'exemplaires d'items n'en dépendent que de lui.
        # scrap_goal = le but réel (required_scrap x échelle), seuil max des checks = scrap_goal - un pas.
        self.required_scrap = REQUIRED_SCRAP[int(o.required_scrap.value)]
        self.scrap_scale = int(o.scrap_scale.value)                       # 0 = 1.0x, 1 = 2.5x, 2 = 5.0x
        scale_x10 = SCRAP_SCALE_X10[self.scrap_scale]
        self.scrap_goal = scrap_goal(self.required_scrap, scale_x10)
        self.scrap_thresholds = (scrap_thresholds(self.required_scrap, int(o.scrap_locations.value), self.random, scale_x10)
                                 if self.scrap_enabled else [])   # triés ; chaque seuil = une location "Scrap Check - 107,000"
        # Scrap Collector seulement : X "Early Checks" en plus (multiples de 10, 100 à 9990), placés en priorité.
        # Ils ne reprennent jamais un seuil déjà pris par un check normal (2 500 / 7 500 en 2.5x : même nom de location).
        low = (low_scrap_thresholds(int(o.scrap_early_checks.value), self.random, exclude=set(self.scrap_thresholds))
               if self.scrap_collector else [])
        self.low_scrap_names = set(scrap_names(low))
        self.scrap_thresholds = sorted(self.scrap_thresholds + low)
        self.scrap_count = len(self.scrap_thresholds)

        self.step_locked = (
            bool(o.step_is_step_locked.value)
            and int(o.upgrade_mode.value) in (UPGRADE_PER_STEP_GROUPED, UPGRADE_PER_STEP_UNGROUPED)
        )
        flags = (o.normal, o.inferno, o.jetpack, o.raptor, o.random, o.armor, o.levelup, o.easymode, o.undead)
        if not any(f.value for f in flags):
            o.normal.value = 1

        scenarios = []
        if o.normal.value:   scenarios.append(SCENARIO_NORMAL)
        if o.inferno.value:  scenarios.append(SCENARIO_INFERNO)
        if o.jetpack.value:  scenarios.append(SCENARIO_SPRINTER)
        if o.raptor.value:   scenarios.append(SCENARIO_RAPTOR)
        if o.random.value:   scenarios.append(SCENARIO_RANDOM)
        if o.armor.value:    scenarios.append(SCENARIO_ARMOR)
        if o.levelup.value:  scenarios.append(SCENARIO_LEVELUP)
        if o.easymode.value: scenarios.append(SCENARIO_EASYMODE)
        if o.undead.value:   scenarios.append(SCENARIO_UNDEAD)
        if o.doggos.value: scenarios.append(SCENARIO_DOGGOS)
        if o.summoners.value: scenarios.append(SCENARIO_SUMMONERS)

        scenario_values = generate_scene(scenarios, o.steps.value, self.random)
        self.weapons = self._draw_weapons()
        self.scene = format_scene(scenario_values, self.weapons)   # "X:Y;X:Y;..."
        if self.scrap_collector:
            # Scrap Collector : pas de step, la scène est juste la liste des scénarios activés ("0:1:2:3").
            # Le jeu en tire un au hasard à chaque niveau.
            self.scene = ":".join(str(sc) for sc in scenarios)
        # Pas de check d'achat pour l'arme de départ de chaque step (déjà possédée) : épée, arc, marteau niv. I, lance
        # Every Death : l'arme n'est que prêtée à chaque vie, donc TOUS les checks d'unlock existent
        if int(o.randomize_starting_weapon.value) == WEAPON_MODE_EVERY_DEATH:
            self.skipped_checks = set()
        else:
            self.skipped_checks = {
                upgrade_location_id(k, *START_WEAPON_CHECK[self.weapons[k - 1]])
                for k in range(1, o.steps.value + 1)
            }

        # Multi-Step Keys
        self.keys_mode = int(o.multi_step_keys.value)
        self.key_location_mode = int(o.step_key_location.value)
        # Les clés qui passent par le fill ne doivent pas tomber dans les checks niveaux (modes 1 et 2)
        self.keys_avoid_levels = self.key_location_mode in (KEY_LOC_NOT_LEVEL_LOCAL, KEY_LOC_NOT_LEVEL_ANYWHERE)
        self.key_total = key_count(o.steps.value, self.keys_mode)
        self.key_steps_placed = set()        # steps dont la clé est posée dans le step lui-même
        self.missing_keys = self.key_total   # clés qui n'ont pas pu être posées dans leur step (retombent dans le pool)
        self.win_step_locations = {win_step_name(r) for r in range(1, o.steps.value)}

    def _draw_weapons(self) -> list:
        """Tirage des armes de départ ; sans Bow, on retire jusqu'à obtenir un tirage sans arc (distribution conservée)."""
        o = self.options
        mode = int(o.randomize_starting_weapon.value)
        steps = o.steps.value
        if mode == WEAPON_MODE_EVERY_DEATH:
            # Tirage fait par le jeu à chaque reset : la seed ne fixe aucune arme (valeur neutre = épée)
            return [WEAPON_SWORD] * steps
        weapons = generate_weapons(mode, steps, self.random)
        if mode == WEAPON_MODE_NONE or o.include_bow_in_weapon_randomization.value:
            return weapons

        bow = {w for w in WEAPON_ITEMS if WEAPON_ITEMS[w] == "BowUnlock"}
        for _attempt in range(200):
            if not bow & set(weapons):
                return weapons
            weapons = generate_weapons(mode, steps, self.random)
        # Filet de sécurité : remplace les arcs restants par une autre arme tirée au hasard
        others = [w for w in WEAPON_ITEMS if w not in bow]
        return [self.random.choice(others) if w in bow else w for w in weapons]

    # --- Shop Discount : nombre et répartition ---
    def _shop_discount_count(self) -> int:
        price = int(self.options.skillpoint_price.value)
        return price if self.options.additional_shop_discount.value else max(0, price - 1)

    def create_item(self, name: str) -> CloneDroneItem:
        data = item_table[name]
        return CloneDroneItem(name, data.classification, data.code, self.player)

    def create_regions(self) -> None:
        create_regions(self)

    # ------------------------------------------------------------------
    # Interdits de placement : un item ne peut pas se trouver dans le check de sa propre upgrade,
    # ni d'une upgrade qui en dépend (il faudrait déjà l'avoir pour l'acheter).
    # Une copie "(Step N)" n'est concernée que dans les checks du step N.
    # ------------------------------------------------------------------
    @staticmethod
    def _blocked(item_name: str, location_step: int, upgrade: str) -> bool:
        if item_name == KEY_ITEM:
            return False
        base, item_step = split_step_suffix(item_name)
        if item_step is not None and item_step != location_step:
            return False
        return item_blocked_at(base, upgrade)

    def _forbidden(self, item_name: str, location_name: str) -> bool:
        if self.step_locked:
            _base, item_step = split_step_suffix(item_name)
            if item_step is not None and item_step != LOCATION_STEP[location_name]:
                return True
        upgrade = LOCATION_UPGRADE.get(location_name)
        if upgrade is None:
            return False
        return self._blocked(item_name, LOCATION_STEP[location_name], upgrade)

    def set_rules(self) -> None:
        set_rules(self)

        player = self.player
        for location in self.multiworld.get_locations(player):
            upgrade = LOCATION_UPGRADE.get(location.name)
            step = LOCATION_STEP.get(location.name)
            if step is None:
                continue
            previous = location.item_rule

            def rule(item, previous=previous, step=step, upgrade=upgrade, name=location.name):
                if not previous(item):
                    return False
                if item.player != player:
                    return True
                # Une clé dans un "Win Step" = deadlock (ne concerne que les clés retombées dans le pool)
                if item.name == KEY_ITEM and name in self.win_step_locations:
                    return False
                # Modes "Not in level checks" : une clé du pool ne peut pas être sur un check niveau (= ni achat, ni Win Step)
                if item.name == KEY_ITEM and self.keys_avoid_levels and upgrade is None:
                    return False
                # Une copie "(Step N)" de ce monde ne peut pas être dans un step > N (elle serait inutilisable)
                _base, item_step = split_step_suffix(item.name)
                if item_step is not None and step > item_step:
                    return False
                return upgrade is None or not self._blocked(item.name, step, upgrade)

            location.item_rule = rule

    def create_items(self) -> None:
        total_locations = len(self.multiworld.get_unfilled_locations(self.player))
        self.total_locations = total_locations   # lu par _filler_weights (Small Scrap au-delà de SMALL_SCRAP_LOCATION_THRESHOLD)
        mode = int(self.options.upgrade_mode.value)
        ungroup = mode in (UPGRADE_GLOBAL_UNGROUPED, UPGRADE_PER_STEP_UNGROUPED)
        per_step = mode in (UPGRADE_PER_STEP_GROUPED, UPGRADE_PER_STEP_UNGROUPED)
        weapon_mode = int(self.options.randomize_starting_weapon.value)
        step_count = int(self.options.steps.value)

        def start_item(step: int) -> str:
            base = WEAPON_ITEMS[self.weapons[step - 1]]
            return step_item_name(base, step) if per_step else base

        # Arme connue dès le début (none / same_per_step) : son unlock est un item initial (sphère 0).
        # Arme tirée à chaque step : seule celle du step 1 est connue ; celle du step suivant
        # est donnée par le check "Win Step" du step en cours (le joueur ne l'apprend qu'à ce moment-là).
        precollected = []
        win_locks = []
        if weapon_mode == WEAPON_MODE_SAME:
            precollected = [start_item(k) for k in (range(1, step_count + 1) if per_step else [1])]
        elif weapon_mode == WEAPON_MODE_RANDOM:
            precollected = [start_item(1)]
            win_locks = [(win_step_name(k), start_item(k + 1)) for k in range(1, step_count)]

        for name in precollected:
            self.multiworld.push_precollected(self.create_item(name))

        shop_locks = self._plan_shop_discounts(per_step, step_count, {loc for loc, _ in win_locks})
        key_locks = self._plan_keys({loc for loc, _ in win_locks} | {loc for loc, _ in shop_locks})
        self.missing_keys = self.key_total - len(key_locks)
        self.prefill = list(win_locks) + shop_locks + key_locks
        consumed = precollected + [item for _location, item in win_locks] + [item for _location, item in shop_locks]   # un exemplaire retiré du pool pour chacun

        if per_step:
            self._create_per_step_items(total_locations, ungroup, consumed, {loc for loc, _ in self.prefill})
        else:
            self._create_global_items(total_locations, ungroup, consumed)


    # Filler -> option qui donne son poids (0 à 10 ; 0 = jamais généré). "Free Clone" va de 1 à 10 : le pool n'est jamais vide.
    FILLER_WEIGHT_OPTIONS = {
        "Free Clone":               "filler_free_clone",
        "Next Upgrade Free":        "filler_next_upgrade_free",
        "3 Start With Armor":       "filler_start_with_armor",
        "60s of Infinite Armor":    "filler_infinite_armor",
        "Progressive Energy Boost": "filler_energy_boost",
        "Progressive Weapon Boost": "filler_weapon_boost",
        "Scrap":                    "filler_scrap",
        "Combo Time":               "filler_combo_time",
    }

    def _filler_weights(self) -> Dict[str, int]:
        """{filler: poids} des fillers qui peuvent être générés."""
        weights = {}
        for name, attr in self.FILLER_WEIGHT_OPTIONS.items():
            weight = int(getattr(self.options, attr).value)
            if name in SCRAP_ONLY_FILLERS and not self.scrap_enabled:
                weight = 0   # goal Reach sans scrap : ces fillers ne servent à rien
            if weight > 0:
                weights[name] = weight
        # Beaucoup de locations : on ajoute "Small Scrap" (quasi rien) aux fillers, pour ne pas noyer le joueur sous les gros items
        if getattr(self, "total_locations", 0) > SMALL_SCRAP_LOCATION_THRESHOLD:
            weights[SMALL_SCRAP] = SMALL_SCRAP_WEIGHT
        return weights

    def _filler_names(self, count: int) -> list:
        count = max(0, count)
        weights = self._filler_weights()
        pool = list(weights)
        names = self.random.choices(pool, weights=[weights[n] for n in pool], k=count)
        # Variantes : 33 % des "3 Start With Armor" / "60s of Infinite Armor" deviennent leur version x2,
        # 20 % des "Scrap" deviennent "Big Scrap". Elles n'ont pas d'option : elles n'existent que si leur filler de base est actif.
        # Plafond par filler (Free Clone, Weapon Boost, Energy Boost : 100 chacun) : au-delà, le tirage devient un "Small Scrap"
        # Traps : après le plafond, chaque filler a X % de chance d'être remplacé par un Armor / Slowdown Trap
        # (2X % pour un Small Scrap, cf. roll_trap_name). Ce sont des pourcentages, pas des poids.
        armor_pct = int(self.options.filler_armor_trap.value)
        slowdown_pct = int(self.options.filler_slowdown_trap.value)
        made = Counter()
        result = []
        for n in names:
            cap = FILLER_CAPS.get(n)
            if cap is not None:
                if made[n] >= cap:
                    n = SMALL_SCRAP
                else:
                    made[n] += 1
            n = roll_filler_name(n, self.random) if n != SMALL_SCRAP else n
            result.append(roll_trap_name(n, armor_pct, slowdown_pct, self.random))
        return result

    def _scrap_item_counts(self) -> Dict[str, int]:
        """{item: exemplaires} des items forcés du système de scrap ({} si le système est inactif)."""
        if not self.scrap_enabled:
            return {}
        return scrap_forced_copies(self.required_scrap, self.scrap_scale)

    def _create_global_items(self, total_locations: int, ungroup: bool, consumed: list) -> None:
        weapon_mode = int(self.options.randomize_starting_weapon.value)
        excluded = set(SPLIT_PARENTS if ungroup else SPLIT_PARTS)

        # L'épée devient un item à trouver si on ne démarre pas (toujours) avec elle
        need_sword = (weapon_mode in (WEAPON_MODE_RANDOM, WEAPON_MODE_EVERY_DEATH)
                      or (weapon_mode == WEAPON_MODE_SAME and self.weapons[0] != WEAPON_SWORD))
        if not need_sword:
            excluded.add("SwordUnlock")
        if not self.scrap_enabled:
            excluded.update(SCRAP_FORCED_ITEMS)   # Combo Strength / More Scrap / Plain Scrap Gain / boosts Min-Max : seulement avec le système de scrap
        excluded.add("Clone (All Steps)") 
        excluded.add(KEY_ITEM)   # posées par _plan_keys (les éventuelles absentes sont rajoutées plus bas)
        # Seuls les ShopDiscount_1..count entrent dans le pool (les autres n'existent pas pour cette seed)
        discounts = self._shop_discount_count()
        excluded.update(f"ShopDiscount_{i}" for i in range(discounts + 1, MAX_SKILLPOINT_PRICE + 1))

        counts = {
            n: ITEM_COPIES.get(n, 1)
            for n in item_table
            if n not in excluded and split_step_suffix(n)[1] is None
        }
        # Combo Strength / More Scrap : 1 (100k), 3 (1000k) ou 6 (10000k) ; Plain Scrap Gain : 1, 3 ou 10 (selon le scrap AVANT échelle).
        # Boosts Min/Max : selon l'échelle (voir SCRAP_BOOST_COPIES) ; 0 exemplaire = absent de cette seed (ex. les "Small" en 1.0x).
        forced = self._scrap_item_counts()
        for n in SCRAP_FORCED_ITEMS:
            if n in counts:
                counts[n] = forced.get(n, 0)

        for name in consumed:
            if counts.get(name, 0) > 0:
                counts[name] -= 1

        def expand(classification):
            names = []
            for n, c in counts.items():
                if item_table[n].classification == classification:
                    names.extend([n] * c)
            return names

        progression = expand(ItemClassification.progression)
        useful = expand(ItemClassification.useful)

        # Pas de logique d'accès : si trop peu de locations, on tronque au hasard au lieu de planter
        self.random.shuffle(progression)
        self.random.shuffle(useful)
        progression = [KEY_ITEM] * self.missing_keys + progression   # jamais tronquées

        remaining = total_locations - len(self.prefill)
        names = (progression + useful)[:remaining]
        names += self._filler_names(remaining - len(names))   # les places vides = fillers

        self.multiworld.itempool.extend(self.create_item(n) for n in names)


    def _create_per_step_items(self, total_locations: int, ungroup: bool, consumed: list, locked: set) -> None:
        goal = int(self.options.goal.value)
        step_count = int(self.options.steps.value)
        weapon_mode = int(self.options.randomize_starting_weapon.value)

        step_locs = {k: [] for k in range(1, step_count + 1)}
        for name in get_active_location_names(goal, step_count, self.skipped_checks, self.scrap_thresholds):
            if name not in locked:
                step_locs[LOCATION_STEP[name]].append(name)

        excluded = set(SPLIT_PARENTS if ungroup else SPLIT_PARTS)
        excluded.add("SwordUnlock")
        base_names = []
        for n in UPGRADE_ITEMS:
            if n not in excluded:
                base_names.extend([n] * ITEM_COPIES.get(n, 1))

        candidates = {}
        for k in range(1, step_count + 1):
            names = list(base_names)
            if weapon_mode == WEAPON_MODE_EVERY_DEATH or (
                    weapon_mode != WEAPON_MODE_NONE and self.weapons[k - 1] != WEAPON_SWORD):
                names.append("SwordUnlock")
            candidates[k] = [step_item_name(n, k) for n in names]

        total = Counter(n for names in candidates.values() for n in names)   # tous les items "(Step N)" de la seed

        for name in consumed:
            _base, step = split_step_suffix(name)
            if step in candidates and name in candidates[step]:
                candidates[step].remove(name)

        priority = [f"ShopDiscount_{i}" for i in range(1, self._shop_discount_count() + 1)]
        if step_count > 1:
            priority.insert(0, "Clone (All Steps)")
        if self.scrap_enabled:
            priority.extend(n for n, c in self._scrap_item_counts().items() for _ in range(c))   # items globaux, pas par step
        for name in consumed:
            if name in priority:
                priority.remove(name)
        total_free = sum(len(v) for v in step_locs.values())
        reserve = min(len(priority) + FILLER_RESERVE, total_free // 5)
        interworld = INTERWORLD_RATIO if self.multiworld.players > 1 else 0.0
        reserve = max(reserve, int(total_free * interworld))

        # Le planner place sans passer par le fill : on vérifie ici qu'aucun item ne se retrouve enfermé dans un achat
        # qui exige (directement ou par un cycle) un item lui-même enfermé. Si c'est le cas, on interdit ces placements
        # et on retire au sort. Les items non pré-remplis sont posés ensuite par le fill, qui respecte les règles (rules.py).
        universe = total + Counter(priority)
        base_prefill = list(self.prefill)
        banned = set()
        forbidden = lambda item, location: (item, location) in banned or self._forbidden(item, location)
        for _attempt in range(80):
            placed = plan_step_items(candidates, step_locs, self.random, forbidden=forbidden, reserve=reserve)
            free = total - Counter(item for _loc, item in base_prefill) - Counter(item for _loc, item in placed)
            free.update(priority)
            free[KEY_ITEM] += self.missing_keys
            stuck = stuck_prefills(self, base_prefill + placed, free, universe)
            if not stuck:
                break
            banned.update((item, loc) for loc, item in stuck)
        self.prefill += placed

        leftovers = []
        if interworld > 0:
            every = [n for names in candidates.values() for n in names]
            leftovers = list((Counter(every) - Counter(item for _loc, item in placed)).elements())
            self.random.shuffle(leftovers)
            leftovers.sort(key=lambda n: item_table[n].classification != ItemClassification.progression)

        # Le reste du pool : items globaux (ShopDiscount, Next Upgrade Free...)
        remaining = total_locations - len(self.prefill)
        names = ([KEY_ITEM] * self.missing_keys + priority + leftovers)[:remaining]
        names += self._filler_names(remaining - len(names))   # les places vides = fillers

        self.multiworld.itempool.extend(self.create_item(n) for n in names)

    # ------------------------------------------------------------------
    # ShopDiscount : répartis proportionnellement (25 %, 50 %, 75 % des niveaux), au lieu de tomber au hasard
    # (ce qui les entassait dans le dernier step). Les "Shop Discount (Step N)" sont posés de la même façon,
    # mais uniquement dans les niveaux du step N.
    # ------------------------------------------------------------------
    SHOP_FRACTIONS = (0.25, 0.50, 0.75)

    @classmethod
    def _pick_proportional(cls, names: list, taken: set, fractions=None) -> list:
        """Choisit une location libre au plus près de chaque fraction de `names`."""
        n = len(names)
        picks = []
        for fraction in (fractions or cls.SHOP_FRACTIONS):
            target = min(n - 1, max(0, round(n * fraction) - 1))
            for dist in range(n):
                found = next((names[i] for i in (target + dist, target - dist)
                              if 0 <= i < n and names[i] not in taken), None)
                if found:
                    taken.add(found)
                    picks.append(found)
                    break
        return picks

    def _plan_shop_discounts(self, per_step: bool, step_count: int, taken: set) -> list:
        by_step = get_level_names_by_step(int(self.options.goal.value), step_count)
        flat = [n for k in range(1, step_count + 1) for n in by_step[k]]   # progression globale de la run
        if self.scrap_collector:
            # Pas de niveaux : la progression de la run, ce sont les paliers de scrap
            flat = scrap_names(self.scrap_thresholds)
            if len(flat) < self._shop_discount_count():   # trop peu de paliers : on répartit sur tous les checks
                flat = [n for n in get_active_location_names(int(self.options.goal.value), step_count,
                                                             self.skipped_checks, self.scrap_thresholds)]

        count = self._shop_discount_count()
        names = [f"ShopDiscount_{i}" for i in range(1, count + 1)]
        picks = []
        if count:
            if int(self.options.shop_discount_generation.value) == SHOP_GEN_RANDOM:
                # Tous les emplacements actifs (niveaux, achats d'upgrade...), pas seulement les niveaux.
                # Seuls les "Win Step" sont exclus (ils portent l'arme du step suivant / la logique des steps).
                every = get_active_location_names(int(self.options.goal.value), step_count, self.skipped_checks,
                                                  self.scrap_thresholds)
                free = [n for n in every if n not in taken and n not in self.win_step_locations]
                picks = self.random.sample(free, min(count, len(free)))
                taken.update(picks)
            else:
                # Un ShopDiscount réparti à i/(count+1) de la run (3 -> 25 %, 50 %, 75 % comme avant)
                fractions = [i / (count + 1) for i in range(1, count + 1)]
                picks = self._pick_proportional(flat, taken, fractions)
            # ShopDiscount_1 = le premier rencontré dans la run (ordre par step, puis niveaux avant achats)
            picks.sort(key=lambda n: (LOCATION_STEP[n], flat.index(n) if n in flat else len(flat)))
        result = list(zip(picks, names))

        mode = int(self.options.step_shop_discount_per_step.value)
        if per_step and step_count > 1 and mode != STEP_DISCOUNT_NEVER:
            # Step S : celui où l'on trouve le (50 % arrondi au supérieur)-ième Shop Discount
            half = -(-len(result) // 2)
            pivot = LOCATION_STEP[result[half - 1][0]] if half >= 1 else 1
            if mode == STEP_DISCOUNT_BEFORE:
                steps = range(1, pivot)                # steps 1..S-1 : S exclu, on s'arrête avant
            elif mode == STEP_DISCOUNT_AFTER:
                steps = range(1, pivot + 1)            # steps 1..S : S inclus, on s'arrête après
            else:
                steps = range(1, step_count + 1)
            for k in steps:
                picks = self._pick_proportional(by_step[k], taken, (0.50,))   # un seul, au milieu du step
                result.extend((loc, shop_discount_step_name(k)) for loc in picks)
        return result

    # ------------------------------------------------------------------
    # Progressive Keys : la clé N est posée dans un niveau du step N (jamais dans un "Win Step").
    # Les steps forment ainsi une sphère chacun : la sphère N contient la clé N, qui ouvre le step N+1.
    # ------------------------------------------------------------------
    def _plan_keys(self, taken: set) -> list:
        if not self.key_total:
            return []
        if self.key_location_mode in (KEY_LOC_NOT_LEVEL_ANYWHERE, KEY_LOC_ANYWHERE):
            return []   # toutes les clés vont dans le pool : le fill les place (autres mondes compris)
        goal = int(self.options.goal.value)
        steps = int(self.options.steps.value)
        by_step = get_level_names_by_step(goal, steps)

        # Achats d'upgrade encore actifs de chaque step (l'arme de départ, déjà possédée, n'a pas de check)
        purchases = {k: [] for k in range(1, steps + 1)}
        for name in get_active_location_names(goal, steps, self.skipped_checks, self.scrap_thresholds):
            if name in LOCATION_UPGRADE:
                purchases[LOCATION_STEP[name]].append(name)

        result = []
        for n in range(1, self.key_total + 1):
            levels = by_step[n]
            start = int(len(levels) * KEY_RANGE[0])
            end = max(start + 1, int(len(levels) * KEY_RANGE[1]))
            level_pool = [l for l in levels[start:end] if l not in taken] or [l for l in levels if l not in taken]
            buy_pool = [l for l in purchases[n] if l not in taken]

            if self.key_location_mode == KEY_LOC_NOT_LEVEL_LOCAL:
                candidates = buy_pool   # vide -> la clé retombe dans le pool (règle : jamais sur un check niveau)
            elif buy_pool and (not level_pool or self.random.random() < KEY_UPGRADE_CHANCE):
                candidates = buy_pool
            else:
                candidates = level_pool
            if not candidates:
                continue   # plus de place dans ce step : la clé ira dans le pool (placée par le fill, règles d'accès respectées)

            location = self.random.choice(candidates)
            taken.add(location)
            self.key_steps_placed.add(n)
            result.append((location, KEY_ITEM))
        return result

    def pre_fill(self) -> None:
        for location_name, item_name in self.prefill:
            location = self.multiworld.get_location(location_name, self.player)
            location.place_locked_item(self.create_item(item_name))

    def fill_slot_data(self) -> Dict[str, Any]:
        return {
            "goal": int(self.options.goal.value),
            "scrap_collector": int(self.scrap_collector),
            "scrap_enabled": int(self.scrap_enabled),
            "scrap_coop": int(self.options.scrap_coop.value) if self.scrap_enabled else 0,   # 0 = off, 1..5 = 20..100 %
            "required_scrap": self.required_scrap,   # AVANT l'échelle (le client en déduit le palier envoyé au jeu)
            "scrap_scale": self.scrap_scale,         # 0 = 1.0x, 1 = 2.5x, 2 = 5.0x
            "scrap_goal": self.scrap_goal,           # but réel (required_scrap x échelle) : victoire du Scrap Collector
            "scrap_thresholds": self.scrap_thresholds,
            "multi_step_keys": self.keys_mode,
            "step_key_location": self.key_location_mode,
            "death_link": self.options.death_link.value,
            "scene": self.scene,
            "steps": int(self.options.steps.value),
            "upgrade_mode": int(self.options.upgrade_mode.value),
            "skillpoint_price": self.options.skillpoint_price.value,
            "shop_discount_count": self._shop_discount_count(),
            "overpriced_shop": int(self.options.overpriced_shop.value),
            "randomize_starting_weapon": int(self.options.randomize_starting_weapon.value),
            "include_bow": int(self.options.include_bow_in_weapon_randomization.value),
            "randomize_voices": int(self.options.randomize_voices.value),
            "normal": int(self.options.normal.value),
            "inferno": int(self.options.inferno.value),
            "sprinter": int(self.options.jetpack.value),
            "raptor": int(self.options.raptor.value),
            "random": int(self.options.random.value),
            "armor": int(self.options.armor.value),
            "levelup": int(self.options.levelup.value),
            "easymode": int(self.options.easymode.value),
            "undead": int(self.options.undead.value),
            "doggos": int(self.options.doggos.value),
            "summoners": int(self.options.summoners.value),
            "confusion_inferno": int(self.options.confusion_inferno.value),
            "confusion_sprinter": int(self.options.confusion_jetpack.value),
            "confusion_raptor": int(self.options.confusion_raptor.value),
            "confusion_random": int(self.options.confusion_random.value),
            "confusion_armor": int(self.options.confusion_armor.value),
            "confusion_levelup": int(self.options.confusion_levelup.value),
            "confusion_easymode": int(self.options.confusion_easymode.value),
            "confusion_undead": int(self.options.confusion_undead.value),
            "confusion_doggos": int(self.options.confusion_doggos.value),
            "confusion_summoners": int(self.options.confusion_summoners.value),
        }