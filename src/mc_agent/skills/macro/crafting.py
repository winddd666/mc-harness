"""MacroSkills mixin: crafting (split from legacy library.py)."""

from __future__ import annotations

from mc_agent.skills.macro._base import (
    copy,
    partial,
    inspect,
    math,
    re,
    time,
    SimpleNamespace,
    Any,
    Callable,
    httpx,
    BotSession,
    ApiError,
    AuthError,
    DeathLoopCooldownError,
    RECIPES_1_21,
    assess_world_target,
    normalize_dimension,
    resolve_item_alias,
    check_and_stabilize,
    material_shortage,
    explain_craft_error,
    MAX_LOCAL_RECOVERY_ATTEMPTS,
    LOG_TYPES,
    NETHER_STEM_TYPES,
    BED_BLOCK_TYPES,
    VILLAGE_LANDMARK_BLOCKS,
    VILLAGE_SURVEY_CLUTTER,
    SURFACE_SCOUT_DIRECTIONS,
    SURFACE_SCOUT_ENTITIES,
    SURFACE_SCOUT_LANDMARKS,
    NETHER_SCOUT_TARGET_BLOCKS,
    NETHER_SCOUT_TARGET_ENTITIES,
    NETHER_TUNNEL_UNSUPPORTED_FLOORS,
    SURFACE_SCOUT_PATH_ERRORS,
    rejected_find_block,
    AXE_PRIORITY,
    PICKAXE_TIERS,
    STAIR_FILLER_BLOCKS,
    BLOCK_MIN_PICKAXE_TIER,
    ORE_COUNTERPARTS,
    EXPECTED_BLOCK_DROPS,
    _expected_drops_for_blocks,
    TABLE_RECIPES,
    _WORKBENCH_OPEN_ERRORS,
    DEFAULT_EQUIP_SLOTS,
    _REUSABLE_CRAFT_ITEMS,
    TOOL_WOOD_NEEDS,
    _inventory_counts_from_raw,
    _inventory_snapshot_and_counts,
    _inventory_counts,
    _window_item_entries,
    _log_to_planks_name,
    _PLANK_LOG_SOURCES,
    _PLANK_SOURCE_LOGS,
    _canonical_plank_recipe,
    _total_planks,
    _plank_equivalent,
    _stick_craft_batches,
    _wood_budget_shortage,
    _best_pickaxe_in_inv,
    MELEE_WEAPONS_PRIORITY,
    SAFE_MELEE_MOBS,
    best_melee_weapon_in_inv,
    PASSABLE_SIGHT_BLOCKS,
    PASSABLE_WALK_BLOCKS,
    NON_WALL_SIGHT_SUFFIXES,
    is_passable_sight_block,
    SHAFT_SEAL_BLOCKS,
    cardinal_bearing,
    _cached_block_name,
    ray_wall_blocker,
    inspect_local_enclosure,
    assess_hostile_occlusion,
    _is_protected_err,
    _TRANSIENT_BLOCK_ERRORS,
    _positive_inv_delta,
    _TRASH_TIER1_ZERO_KEEP,
    _TRASH_TIER2_DECOR_STONES,
    _TRASH_TIER2_LOOSE_BLOCKS,
    _TRASH_TIER3_DIRT,
    _TRASH_TIER4_COBBLE,
    _TRASH_TIER_NETHER,
    _COMMON_GATHER_DROPS,
    _MINING_RETENTION_CAPS,
    _inventory_retention_plan,
    _UNSTACKABLE_ITEMS,
    _CRAFT_SLOT_INPUTS,
    craft_material_shortage,
    _reserved_craft_materials,
    explain_material_craft_error,
    _compute_empty_slots,
    _is_stackable_item,
    _can_fit_item_in_inventory,
    _yaw_toward,
    _CONTAINER_TYPES,
    SMELT_OUTPUTS,
    _validate_smelt_input,
    _merge_counts,
    _clean_block,
    _HIGH_VALUE_DROPS,
    _PICKUP_INTERRUPTION_CODES,
    _MID_VALUE_DROPS,
    _normalize_drop_name,
    _summarize_uncollected_drops,
    _StairDeadline,
    _StairSession,
    _SkillDeadline,
    _SkillBudgetSession,
)


_CRAFT_DEATH_CODES = ("death", "dead")
_CRAFT_INTERRUPTION_CODES = (*_CRAFT_DEATH_CODES, "hurt", "interrupted", "not_connected", "action_quarantined")


def _smelt_recipe_guidance(item: str, count: int, inventory: dict[str, int]) -> dict[str, Any] | None:
    inputs = [raw for raw, output in SMELT_OUTPUTS.items() if output == item]
    if not inputs:
        return None
    source = max(inputs, key=lambda raw: inventory.get(raw, 0))
    return {
        "ok": False, "error": "no_recipe", "requires_replan": True,
        "item": item, "smelt_inputs": inputs,
        "next_actions": [{"name": "mc_skill_smelt", "arguments": {"input_item": source, "count": count}}],
        "message": (
            f"可以用熔炉将 {source} 烧制为 {item}："
            f"准备原料和燃料后调 mc_skill_smelt(input_item='{source}', count={count})。"
        ),
    }


class _CraftingMixin:
    @staticmethod
    def _shortage_action_hint(missing_keys: set[str]) -> str:
        if "iron_ingot" in missing_keys:
            return "缺铁锭：包内有粗铁请先 mc_skill_smelt('raw_iron')，无粗铁请调 mc_skill_mine_dfs(action='explore', target='iron', target_y=16) 下井采铁；"
        if "diamond" in missing_keys:
            return "缺钻石：请调 mc_skill_mine_dfs(action='explore', target='diamond', target_y=-54) 深潜采钻；"
        if missing_keys & {"cobblestone", "stone"}:
            return "缺石料：请先用 mc_skill_mine_blocks(['stone', 'cobblestone']) 补石；"
        return "缺木料/基础料：请先用 mc_skill_harvest_logs 补木或采集对应原料；"

    def craft_gear(
        self,
        item: str,
        count: int = 1,
        equip_slot: str | None = None,
        *,
        max_duration_s: float | None = None,
    ) -> dict[str, Any]:
        """Auto-craft intermediate planks/sticks, ensure crafting_table when needed, craft item, and optionally equip."""
        scoped = self
        owns_budget = max_duration_s is not None
        if max_duration_s is not None:
            scoped = copy(self)
            scoped.bot = _SkillBudgetSession(self.bot, max_duration_s)
        session = scoped.bot if isinstance(scoped.bot, _SkillBudgetSession) else None
        deadline = session.deadline if session else None
        temporary_tables: list[list[int]] = []
        storage: dict[str, Any] = {}
        try:
            result = scoped._craft_gear(item, count, temporary_tables, storage)
        except (_SkillDeadline, httpx.TimeoutException):
            if not owns_budget:
                raise
            result = {
                "ok": False,
                "error": "time_budget",
                "stop_reason": "time_budget",
                "requires_replan": True,
                "message": "合成预算已用尽。请核对背包中的产物和中间材料，再决定是否重试。",
            }
        finally:
            if session is not None:
                session.deadline = deadline

        if storage:
            result["inventory_cleanup"] = {**storage, **(result.get("inventory_cleanup") or {})}
            if storage.get("stored"):
                result["inventory_cleaned"] = storage["stored"]
        requested_item = resolve_item_alias(item)
        requested_slot = {"chest": "torso", "mainhand": "hand", "main_hand": "hand", "offhand": "off-hand", "off_hand": "off-hand"}.get(equip_slot, equip_slot)
        equip_owned_armor = (
            requested_slot in ("head", "torso", "legs", "feet")
            and DEFAULT_EQUIP_SLOTS.get(requested_item) == requested_slot
        )
        inventory = result.get("inventory")
        if (
            result.get("error") == "missing_ingredients"
            and (requested_item in _REUSABLE_CRAFT_ITEMS or equip_owned_armor)
            and isinstance(inventory, dict)
        ):
            owned = int(inventory.get(requested_item, 0))
            if owned >= max(1, min(64, count)):
                result = {
                    "ok": True, "already_owned": True, "item": requested_item, "owned_count": owned,
                    "gained": 0, "inventory": inventory, "message": f"已持有 {requested_item}×{owned}，本次合成增加 0 件。",
                }
                if not equip_slot:
                    try:
                        snapshot = scoped.bot.inventory()
                    except (ApiError, _SkillDeadline, httpx.HTTPError):
                        snapshot = {}
                    rows = [*(snapshot.get("items") or []), *(snapshot.get("armor") or {}).values(), snapshot.get("offhand")]
                    owned_items = [row for row in rows if isinstance(row, dict) and _clean_block(row.get("name")) == requested_item]
                    if owned_items:
                        result["owned_items"] = owned_items

        craft_timed_out = session is not None and session.timed_out
        if session is not None and owns_budget and craft_timed_out:
            pending = session.pending_action
            released = session.stop_pending()
            if temporary_tables and (not pending or released):
                session.timed_out = False
        interruption = result.get("error")
        if result.get("interrupted_by") in _CRAFT_DEATH_CODES:
            interruption = result["interrupted_by"]
        if interruption not in _CRAFT_INTERRUPTION_CODES:
            interruption = None
        cleanup = []
        if temporary_tables:
            blocked = interruption
            if session is not None and session.timed_out:
                blocked = blocked or "cleanup_deadline_or_pending"
            if blocked:
                cleanup = [{"pos": pos, "removed": False, "recovered": 0, "error": blocked} for pos in temporary_tables]
            else:
                cleanup = scoped._recover_crafting_tables(temporary_tables)
            result["crafting_table_cleanup"] = cleanup

        if result.get("ok"):
            equip_item = resolve_item_alias(str(result.get("crafted") or item))
            already_owned = result.get("already_owned") is True
            slot = requested_slot
            if not slot and (not already_owned or equip_item == "golden_boots"):
                slot = DEFAULT_EQUIP_SLOTS.get(equip_item)
            result["equipped_slot"] = None
            interruption = next(
                (row["error"] for row in cleanup if row.get("error") in _CRAFT_INTERRUPTION_CODES), interruption,
            )
            if slot:
                if interruption:
                    result["equip_error"] = {"code": interruption, "message": "装备请求因动作中断而未执行。"}
                else:
                    result.update(scoped._equip_crafted_gear(equip_item, slot, already_owned=already_owned))
                if already_owned and result.get("equip_error"):
                    result.update(ok=False, requires_replan=True)
            equip_error = (result.get("equip_error") or {}).get("code")
            if interruption in _CRAFT_DEATH_CODES or equip_error in _CRAFT_DEATH_CODES:
                if "inventory" in result:
                    result["inventory_before_interrupt"] = result.pop("inventory")
                result.update(
                    ok=False, error="life_changed", stop_reason="life_changed", requires_replan=True,
                    craft_completed=not already_owned,
                    message="动作因死亡中断。请在复活就绪后重查背包，再决定下一步。",
                )
        if session is not None and owns_budget:
            if session.timed_out:
                session.stop_pending()
            if (craft_timed_out or session.timed_out) and result.get("stop_reason") != "time_budget":
                result["deadline_hit"] = True
        return result


    def _equip_crafted_gear(self, item: str, slot: str, *, already_owned: bool) -> dict[str, Any]:
        slot = {"chest": "torso", "offhand": "off-hand"}.get(slot, slot)

        def equipped_item() -> dict[str, Any]:
            inv = self.bot.inventory()
            if slot in {"hand", "off-hand"}:
                row = inv.get("held" if slot == "hand" else "offhand")
            else:
                armor = inv.get("armor") or {}
                row = (armor.get("chest") or armor.get("torso")) if slot == "torso" else armor.get(slot)
            return row if isinstance(row, dict) else {"name": row} if isinstance(row, str) else {}

        try:
            observed = equipped_item() if already_owned else {}
            if _clean_block(observed.get("name")) != item:
                equipped = self.bot.call("equip", {"item": item, "slot": slot})
                if equipped.get("interrupted_by") in _CRAFT_DEATH_CODES:
                    return {"equip_error": {"code": equipped["interrupted_by"], "message": "装备因死亡中断。"}}
                observed = equipped_item()
        except (ApiError, _SkillDeadline, httpx.HTTPError) as err:
            code = "time_budget" if isinstance(err, (_SkillDeadline, httpx.TimeoutException)) else getattr(err, "code", type(err).__name__)
            return {"equip_error": {"code": code, "message": f"无法确认 {item} 已装备到 {slot}。"}}
        if _clean_block(observed.get("name")) != item:
            return {"equip_error": {"code": "equip_unconfirmed", "message": f"复查 {slot} 时未见 {item}。"}}
        durability = observed.get("durability")
        if isinstance(durability, (list, tuple)) and len(durability) >= 2:
            remaining, maximum = durability[:2]
        else:
            remaining, maximum = observed.get("durability_remaining"), observed.get("max_durability")
        worn = isinstance(remaining, (int, float)) and isinstance(maximum, (int, float)) and remaining < maximum
        used = (observed.get("durability_used"), observed.get("damage"))
        if not already_owned and (worn or any(isinstance(value, (int, float)) and value > 0 for value in used)):
            return {
                "equipped_item": observed,
                "equip_error": {"code": "equip_unconfirmed", "message": f"{slot} 仍是已磨损的 {item}，请核对新制品。"},
            }
        return {"equipped_slot": slot, "equipped_item": observed}


    def _recover_crafting_tables(self, positions: list[list[int]]) -> list[dict[str, Any]]:
        cleanup: list[dict[str, Any]] = []
        for pos in positions:
            row: dict[str, Any] = {"pos": pos, "removed": False, "recovered": 0}
            cleanup.append(row)
            try:
                cell = tuple(pos)
                if getattr(self.bot, "_mining_deadline", None) is not None and cell in self._pending_mining_workbenches:
                    row.update(self._recover_mining_workbench(cell))
                    if self._dfs_workbench_reports is not None:
                        self._dfs_workbench_reports[cell] = row
                    if row.get("error") in _CRAFT_INTERRUPTION_CODES:
                        break
                    continue
                pending = self._workbench_placements()
                tracked = [
                    stance for stance, attempt in pending.items()
                    if attempt.pos == tuple(pos) and attempt.observed_block == "crafting_table"
                ]
                block = self.bot.call("get_block", {"pos": pos})
                name = _clean_block(block.get("name") or block.get("block"))
                if name != "crafting_table":
                    row["observed_block"] = name
                    continue
                before = _inventory_counts(self.bot).get("crafting_table", 0) if tracked else 0
                dug = self.bot.call("dig", {"pos": pos, "collect": True, "stop_on": ["death"]})
                row["removed"] = _clean_block(dug.get("dug")) == "crafting_table"
                if dug.get("interrupted_by") in _CRAFT_DEATH_CODES:
                    row["error"] = dug["interrupted_by"]
                    break
                if tracked:
                    row["recovered"] = max(0, _inventory_counts(self.bot).get("crafting_table", 0) - before)
                    if row["recovered"] > 0:
                        for stance in tracked:
                            pending.pop(stance, None)
                else:
                    row["recovered"] = int((dug.get("gained") or {}).get("crafting_table", 0))
            except ApiError as err:
                row["error"] = err.code
                if err.code in _CRAFT_INTERRUPTION_CODES:
                    break
            except (_SkillDeadline, httpx.HTTPError):
                row["error"] = "cleanup_unconfirmed"
                break
        return cleanup


    def _classify_craft_no_result(
        self, item: str, count: int, prepared: dict[str, int], message: str,
    ) -> dict[str, Any]:
        try:
            counts = _inventory_counts(self.bot)
        except ApiError:
            counts = prepared
        plan = craft_material_shortage(item, count, counts)
        return {
            "ok": False, "requires_replan": True,
            "error": "missing_ingredients" if plan and plan["missing_materials"] else "server_recipe_rejected",
            "message": message, "inventory": counts,
            **(plan or {}),
        }


    def _recover_nether_craft(
        self, item: str, count: int, table: dict[str, Any], error: ApiError,
        temporary_tables: list[list[int]], reserved_planks: int,
    ) -> dict[str, Any]:
        if any(error.context.get(key) for key in ("done", "gained", "crafted")):
            raise error
        if self._step_to_workbench(table.get("pos") or error.context.get("table"), dimension="the_nether"):
            try:
                return self._safe_craft(item, count)
            except ApiError as err:
                if err.code not in _WORKBENCH_OPEN_ERRORS or any(err.context.get(key) for key in ("done", "gained", "crafted")):
                    raise
                error = err
        if not table.get("reused"):
            raise error
        replacement = self.ensure_crafting_table(
            force_recarve=True, target_item=item, temporary_tables=temporary_tables, reserved_planks=reserved_planks,
        )
        return self._safe_craft(item, count) if replacement.get("ok") else replacement


    def _craft_with_overworld_workbench_recovery(
        self, item: str, count: int, selected: dict[str, Any] | None,
    ) -> dict[str, Any]:
        try:
            return self._safe_craft(item, count)
        except ApiError as error:
            reported = error.context.get("table")
            if (
                selected is None or normalize_dimension(selected.get("dimension")) != "overworld"
                or error.code != "no_window" or not isinstance(reported, (list, tuple))
                or len(reported) != 3 or not all(type(value) is int for value in reported)
            ):
                raise

            if any(error.context.get(key) for key in ("done", "gained", "crafted")):
                return {**error.context, "ok": False, "error": error.code, "message": error.message, "requires_replan": True}
            if not self._step_to_workbench(reported, dimension="overworld"):
                return {
                    **error.context, "ok": False, "error": error.code, "requires_replan": True,
                    "message": "当前无法确认安全接近服务端选中的工作台。请核对该台和可落脚的邻位，再合成。",
                }
            try:
                return {**self._safe_craft(item, count), "workbench_approached": list(reported)}
            except ApiError as retry_error:
                if retry_error.code not in _WORKBENCH_OPEN_ERRORS:
                    raise
                return {
                    **retry_error.context, "ok": False, "error": retry_error.code, "requires_replan": True,
                    "message": retry_error.message, "workbench_approached": list(reported),
                }


    def _stash_for_crafting(self, inv: dict[str, Any], materials: dict[str, int]) -> dict[str, Any]:
        if not self._placed_storage or getattr(self.bot, "_mining_deadline", None) is not None:
            return {}
        counts = _inventory_counts_from_raw(inv)
        if _compute_empty_slots(inv) >= 5 and not any(counts.get(item, 0) > cap for item, cap in _MINING_RETENTION_CAPS.items()):
            return {}
        budget = 6.0
        bot = self.bot
        while isinstance(bot, _SkillBudgetSession):
            budget = min(budget, bot.deadline - time.monotonic() - 1.0)
            bot = bot.bot
        if budget <= 0:
            return {}
        session = _SkillBudgetSession(bot, budget, single_attempt=True)
        scoped = copy(self)
        scoped.bot = session
        try:
            status = session.status()
            if status.get("alive") is False or status.get("ready") is False:
                return {"method": "no_safe_storage", "error": "storage_life_changed"}
            if not status.get("dimension") or status.get("on_ground") is not True or status.get("busy"):
                return {}
            stored, receipt = scoped._stash_mining_clutter(
                session.inventory(), 5, status=status, station_materials=materials,
            )
            return {**receipt, "stored": stored}
        except (_SkillDeadline, httpx.TimeoutException):
            if session.pending_action and not session.stop_pending():
                return {"method": "no_safe_storage", "error": "storage_action_unconfirmed"}
            return {"method": "cleanup_time_budget"}
        except (ApiError, httpx.HTTPError) as error:
            return {"method": "cleanup_failed", "error": getattr(error, "code", type(error).__name__)}


    def _ensure_wooden_slabs_for_barrel(self, count: int) -> None:
        needed_slabs = 2 * count
        slabs = {p.replace("_planks", "_slab") for p in _PLANK_LOG_SOURCES}
        counts = _inventory_counts(self.bot)
        if sum(counts.get(s, 0) for s in slabs) >= needed_slabs:
            return
        counts = self._ensure_planks_and_sticks(max(3, 9 * count), 0)
        best_plank = max(_PLANK_LOG_SOURCES, key=lambda p: counts.get(p, 0), default="")
        if best_plank and counts.get(best_plank, 0) >= 3:
            self._safe_craft(best_plank.replace("_planks", "_slab"), 6)


    def _craft_gear(
        self, item: str, count: int, temporary_tables: list[list[int]], storage: dict[str, Any],
    ) -> dict[str, Any]:
        item = _canonical_plank_recipe(resolve_item_alias(item))
        count = max(1, min(64, count))
        if item.startswith("cooked_") or item == "baked_potato":
            if guidance := _smelt_recipe_guidance(item, count, {}):
                return guidance
        inv_raw, initial = _inventory_snapshot_and_counts(self.bot)
        if item == "golden_boots" and count == 1 and initial.get(item, 0) > 0:
            return {"ok": True, "already_owned": True, "item": item, "owned_count": initial[item], "gained": 0}
        if item in {"planks", "any_planks"} or (
            item == "oak_planks" and not any(initial.get(log, 0) > 0 for log in _PLANK_LOG_SOURCES[item])
        ):
            for k_log, v_log in initial.items():
                if v_log > 0 and k_log.endswith(("_log", "_stem")):
                    item = _log_to_planks_name(k_log)
                    break
        plan = craft_material_shortage(item, count, initial)
        if plan and plan["missing_materials"]:
            # Only non-consumable / true singleton utility items should short-circuit as already_owned;
            # durability tools (*_pickaxe, *_sword) and buckets must report missing_ingredients when
            # crafting a replacement (e.g., after mine_dfs returns pickaxe_low).
            _ALREADY_OWNED_GEAR = frozenset({
                "flint_and_steel", "shield", "shears", "compass",
                "lodestone", "enchanting_table", "anvil", "brewing_stand", "crafting_table",
            })
            if item in _ALREADY_OWNED_GEAR and int(initial.get(item, 0)) >= count:
                return {
                    "ok": True,
                    "already_owned": True,
                    "crafted": item,
                    "gained": 0,
                    "owned_count": int(initial.get(item, 0)),
                    "inventory": initial,
                    "message": f"背包中已有 {item}×{int(initial.get(item, 0))}，无需重复合成；请直接继续下一步。",
                }
            if item == "crafting_table":
                shortage = _wood_budget_shortage(item, initial, plan["required_materials"]["any_planks"])
                if shortage is not None:
                    return {**plan, **shortage}
            # Logs/planks and sticks can be prepared automatically, but
            # absent stone/ingots/wool cannot be repaired by rebuilding a table.
            non_wood_missing = {k: v for k, v in plan["missing_materials"].items() if k not in {"stick", "any_planks"}}
            if non_wood_missing:
                missing_desc = "、".join(
                    f"{name} 需 {int(plan['required_materials'].get(name, amt))}"
                    f"（现有 {int(plan['available_materials'].get(name, 0))}，缺 {amt}）"
                    for name, amt in plan["missing_materials"].items()
                )
                action_hint = self._shortage_action_hint(set(plan["missing_materials"].keys()))
                return self._attach_shortage_memory_hint(
                    {
                        "ok": False,
                        "error": "missing_ingredients",
                        "requires_replan": True,
                        "inventory": initial,
                        **plan,
                        "message": (
                            f"合成 {item} x{count} 缺少材料：{missing_desc}。"
                            f"{action_hint}不要原参数重复调用。"
                        ),
                    },
                    non_wood_missing.keys(),
                )
        planks_per, sticks_per = TOOL_WOOD_NEEDS.get(item, (0, 0))
        planks_needed = math.ceil(count / 4) * 2 if item == "stick" else planks_per * count
        sticks_needed = math.ceil(count / 4) if item == "torch" else sticks_per * count
        table_res = None
        if item == "wooden_pickaxe":
            reserved_planks = planks_needed + 2 * _stick_craft_batches(sticks_needed, initial.get("stick", 0))
            wood_shortage = _wood_budget_shortage(item, initial, reserved_planks)
            if wood_shortage is not None:
                return wood_shortage
            table_res = self.ensure_crafting_table(
                target_item=item, temporary_tables=temporary_tables, reserved_planks=reserved_planks,
            )
            if not table_res.get("ok"):
                return table_res
            inv_raw = None  # Preparing a table can change the inventory.

        station_materials = _reserved_craft_materials(item, count)
        inv_raw = inv_raw if inv_raw is not None else self.bot.inventory()
        materials_to_keep = _merge_counts(station_materials.copy(), self._smelt_inventory_reserve)
        storage.update(self._stash_for_crafting(inv_raw, materials_to_keep))
        storage_error = storage.get("error")
        if storage_error in (*_CRAFT_INTERRUPTION_CODES, "storage_life_changed", "storage_action_unconfirmed"):
            return {"ok": False, "error": storage_error, "requires_replan": True}
        if storage:
            inv_raw = self.bot.inventory()
        inv_raw, pre_dropped = self._ensure_free_slots(
            min_free=5, inv_snapshot=inv_raw, station_materials=station_materials, trim_excess=False,
        )
        # Only pre-craft sticks/planks up front if we might need them; let server check exact 3x3 items.
        try:
            prepared = self._ensure_planks_and_sticks(planks_needed, sticks_needed)
        except ApiError as err:
            return {
                "ok": False,
                "error": err.code,
                "requires_replan": True,
                "message": err.message,
                **err.context,
            }
        if item == "stick" and _total_planks(prepared) < planks_needed:
            return {
                "ok": False,
                "error": "missing_ingredients",
                "requires_replan": True,
                "inventory": prepared,
                "missing_materials": {"planks_or_log": planks_needed - _total_planks(prepared)},
                "message": (
                    f"合成 {count} 个 stick 需要至少 {planks_needed} 块木板（可用原木自动合成），"
                    f"当前可用木板仅 {_total_planks(prepared)}。"
                ),
            }
        plan = craft_material_shortage(item, count, prepared)
        if plan and plan["missing_materials"]:
            missing = plan["missing_materials"]
            shortage_desc = "、".join(
                f"{name} 需 {int(plan['required_materials'].get(name, amt))}（现有 {int(plan['available_materials'].get(name, 0))}，缺 {amt}）"
                for name, amt in missing.items()
            )
            action_hint = self._shortage_action_hint(set(missing.keys()))
            return self._attach_shortage_memory_hint(
                {
                    "ok": False,
                    "error": "missing_ingredients",
                    "requires_replan": True,
                    "inventory": prepared,
                    **plan,
                    "message": (
                        f"合成 {item} x{count} 缺少材料：{shortage_desc}。"
                        f"{action_hint}不要原参数重复调用。"
                    ),
                },
                plan["missing_materials"].keys(),
            )

        if item in TABLE_RECIPES and table_res is None:
            table_res = self.ensure_crafting_table(target_item=item, temporary_tables=temporary_tables)
            if not table_res.get("ok"):
                return table_res
            if item == "barrel":
                try:
                    self._ensure_wooden_slabs_for_barrel(count)
                except ApiError as err:
                    return {
                        "ok": False,
                        "error": err.code,
                        "requires_replan": True,
                        "message": err.message,
                        **err.context,
                    }
            # Re-ensure planks if crafting table or slabs consumed some
            if planks_per > 0:
                try:
                    self._ensure_planks_and_sticks(planks_per * count, sticks_needed)
                except ApiError as err:
                    return {
                        "ok": False,
                        "error": err.code,
                        "requires_replan": True,
                        "message": err.message,
                        **err.context,
                    }

        try:
            craft_res = self._craft_with_overworld_workbench_recovery(item, count, table_res)
        except ApiError as err:
            if err.code == "no_recipe" and (guidance := _smelt_recipe_guidance(item, count, prepared)):
                return guidance
            if err.code == "missing_ingredients" and "server placed no result" in err.message:
                bed_ok = False
                if item.endswith("_bed"):
                    try:
                        now_counts = _inventory_counts(self.bot)
                        if now_counts.get("oak_planks", 0) < 3 * count and now_counts.get("oak_log", 0) >= 1:
                            self._safe_craft("oak_planks", 4)
                            craft_res = self._safe_craft(item, count)
                            bed_ok = True
                    except ApiError:
                        pass
                if not bed_ok:
                    return self._classify_craft_no_result(item, count, prepared, err.message)
            elif err.code == "inventory_full":
                return {
                    "ok": False,
                    "error": err.code,
                    "requires_replan": True,
                    "message": err.message,
                    **err.context,
                }
            elif table_res and table_res.get("verified_temporary") and err.code in _WORKBENCH_OPEN_ERRORS:
                return {
                    **err.context, "ok": False, "error": err.code, "requires_replan": True,
                    "message": "已确认临时工作台方块，但无法打开。请换到可接触台面的安全站位再合成。",
                }
            elif item in TABLE_RECIPES and (
                "windowOpen" in err.message
                or "server placed no result" in err.message
                or err.code in _WORKBENCH_OPEN_ERRORS
            ):
                try:
                    if "server placed no result" in err.message:
                        self._ensure_free_slots(min_free=6, station_materials=station_materials, trim_excess=False)
                    reserve = planks_needed if item == "wooden_pickaxe" else 0
                    if table_res and table_res.get("dimension") == "the_nether" and err.code in _WORKBENCH_OPEN_ERRORS:
                        craft_res = self._recover_nether_craft(item, count, table_res, err, temporary_tables, reserve)
                        if craft_res.get("ok") is False:
                            return craft_res
                    else:
                        if table_res and table_res.get("reused"):
                            new_table = self.ensure_crafting_table(
                                force_recarve=True, target_item=item, temporary_tables=temporary_tables, reserved_planks=reserve,
                            )
                            if not new_table.get("ok"):
                                return new_table
                        craft_res = self._safe_craft(item, count)
                except ApiError as retry_err:
                    if retry_err.code == "no_recipe" and (guidance := _smelt_recipe_guidance(item, count, prepared)):
                        return guidance
                    if retry_err.code == "missing_ingredients" and "server placed no result" in retry_err.message:
                        return self._classify_craft_no_result(item, count, prepared, retry_err.message)
                    nether_workbench = table_res and table_res.get("dimension") == "the_nether"
                    return {
                        "ok": False,
                        "error": retry_err.code,
                        "requires_replan": retry_err.code == "inventory_full" or bool(nether_workbench),
                        "message": retry_err.message,
                        **retry_err.context,
                    }
            else:
                return {
                    "ok": False,
                    "error": err.code,
                    "message": err.message,
                    **{k: v for k, v in explain_craft_error(item, count, {"code": err.code, **err.context}).items() if k != "code"},
                }

        out_craft: dict[str, Any] = {"ok": True, **craft_res}
        nested_drops = out_craft.pop("auto_dropped", None)
        attempts = pre_dropped + (nested_drops if isinstance(nested_drops, list) else [])
        if attempts:
            before_drops = initial.copy()
            for row in storage.get("stored", []):
                before_drops[row["item"]] = max(0, before_drops.get(row["item"], 0) - row["count"])
            self._reconcile_craft_drops(out_craft, attempts, before_drops, station_materials)
        return out_craft

    def _reconcile_craft_drops(
        self, result: dict[str, Any], attempts: list[dict[str, Any]],
        initial: dict[str, int], materials: dict[str, int],
    ) -> None:
        receipt: dict[str, Any] = {"drop_attempts": attempts}
        if result.get("interrupted_by") in _CRAFT_INTERRUPTION_CODES:
            result["inventory_cleanup"] = {**receipt, "error": "cleanup_unconfirmed"}
            return
        try:
            raw = self.bot.inventory()
        except (ApiError, _SkillDeadline, httpx.HTTPError):
            raw = {}
        if not isinstance(raw.get("items"), list):
            result["inventory_cleanup"] = {**receipt, "error": "cleanup_unconfirmed"}
            return

        current = _inventory_counts_from_raw(raw)
        result["inventory"] = current
        verified: list[dict[str, Any]] = []
        unconfirmed = dict.fromkeys((row["item"] for row in attempts), 0)
        # A recipe can consume the same block as a drop. Reserve that possible
        # consumption so it never inflates the inventory cleanup count.
        remaining = {
            item: max(0, initial.get(item, 0) - current.get(item, 0) - materials.get(item, 0))
            for item in unconfirmed
        }
        for row in attempts:
            item, count = row["item"], row["count"]
            kept_out = min(count, remaining[item])
            if kept_out:
                verified.append({"item": item, "count": kept_out})
                remaining[item] -= kept_out
            unconfirmed[item] += count - kept_out
        if verified:
            result["auto_dropped"] = verified
        if any(unconfirmed.values()):
            result["inventory_cleanup"] = {
                **receipt,
                "unconfirmed": [{"item": item, "count": count} for item, count in unconfirmed.items() if count],
            }


    def mine_blocks(
        self,
        block_types: list[str],
        count: int = 3,
        radius: int = 32,
        *,
        max_duration_s: float = 45.0,
        skip_unmineable: bool = False,
        cleanup_inventory: bool = True,
    ) -> dict[str, Any]:
        """Validate pickaxe tier and gather blocks within a shared skill budget."""
        finish_at = time.monotonic() + min(45.0, float(max_duration_s))
        result = self._gather_with_budget(
            finish_at - time.monotonic(),
            lambda skills: skills._mine_blocks(block_types, count, radius, skip_unmineable=skip_unmineable),
        )
        remaining = finish_at - time.monotonic()
        if (
            cleanup_inventory and remaining > 0 and result.get("dug_count", 0) > 0
            and result.get("stop_reason") not in {"time_budget", "pickup_interrupted", "approach_interrupted", "in_water"}
            and result.get("error") != "in_water"
        ):
            cleaned, receipt = self.clean_mining_inventory(remaining, report_inventory=True, require_slot_pressure=True)
            if cleaned:
                result["inventory_cleaned"] = cleaned
            if receipt is not None:
                result["inventory_cleanup"] = receipt
                if receipt.get("pos_after") is not None:
                    result["pos_after"] = receipt["pos_after"]
                if receipt["method"] == "cleanup_time_budget":
                    result["cleanup_deadline_hit"] = True
        return result

