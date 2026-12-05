"""MacroSkills mixin: merchant_brew (split from legacy library.py)."""

from __future__ import annotations

from mc_agent.skills.macro._base import (
    Any,
    ApiError,
    _inventory_counts,
    _plank_equivalent,
    _window_item_entries,
    math,
    normalize_dimension,
    resolve_item_alias,
    time,
)


class _MerchantBrewMixin:
    @staticmethod
    def _summarize_nearby_merchants(
        merchants: list[dict[str, Any]],
        *,
        exclude_ids: set[int] | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        excluded = exclude_ids or set()
        out: list[dict[str, Any]] = []
        for row in merchants:
            eid = row.get("id")
            if not isinstance(eid, int) or eid in excluded:
                continue
            entry: dict[str, Any] = {"entity_id": eid}
            dist = row.get("dist")
            if isinstance(dist, (int, float)) and math.isfinite(dist):
                entry["dist"] = round(float(dist), 1)
            pos = row.get("pos")
            if isinstance(pos, (list, tuple)) and len(pos) >= 3:
                entry["pos"] = [round(float(c), 1) for c in pos[:3]]
            out.append(entry)
            if len(out) >= limit:
                break
        return out

    def _observe_merchant_entity(
        self, entity_id: int, *, radius: int = 64,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        rows = self.bot.call("get_entities", {"radius": radius}, timeout_s=2.0).get("entities") or []
        target_ent: dict[str, Any] | None = None
        merchants: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("id") == entity_id:
                target_ent = row
            if self._is_merchant_entity(row):
                merchants.append(row)
        merchants.sort(key=lambda r: float(r.get("dist")) if isinstance(r.get("dist"), (int, float)) else 9999.0)
        return target_ent, merchants

    def _approach_merchant(
        self,
        entity_id: int,
        *,
        approach_limit: float = 48.0,
        max_attempts: int = 3,
        merchants_out: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        def position(value: Any) -> list[float]:
            if not isinstance(value, (list, tuple)) or len(value) < 3 or not all(
                isinstance(coord, (int, float)) and math.isfinite(coord) for coord in value[:3]
            ):
                raise ApiError("merchant_position_unverified", "未确认角色与村民的当前坐标，请重新观测。")
            return list(value[:3])

        def record(merchants: list[dict[str, Any]]) -> None:
            if merchants_out is not None:
                merchants_out[:] = merchants

        def verify(entity: dict[str, Any] | None, merchants: list[dict[str, Any]]) -> tuple[float, list[float]]:
            if entity is None:
                nearby = self._summarize_nearby_merchants(merchants, exclude_ids={entity_id})
                hint = (
                    f" 附近仍有其他村民：{nearby}，请改换其 entity_id。"
                    if nearby
                    else " 64m 内未观测到其他村民，请先移动换区或重新扫描。"
                )
                raise ApiError(
                    "target_not_visible",
                    f"村民(entity_id={entity_id})已不在 64m 可观察范围。{hint}",
                    context={"entity_id": entity_id, "nearby_villagers": nearby},
                )
            if not self._is_merchant_entity(entity):
                raise ApiError("not_a_merchant", "当前实体不是可交易的村民。")
            pos = position(entity.get("pos"))
            return math.dist(position(self.bot.status().get("pos")), pos), pos

        entity, merchants = self._observe_merchant_entity(entity_id)
        record(merchants)
        dist, pos = verify(entity, merchants)
        if dist <= 2.5:
            return merchants
        if approach_limit <= 0.0:
            raise ApiError(
                "out_of_reach",
                "请用 mc_move_to(entity_id=...) 追踪当前村民至 2.5 米内，不要使用旧坐标，再打开交易窗口。",
                context={"entity_id": entity_id, "dist": round(dist, 2), "pos": pos},
            )
        if dist > approach_limit:
            raise ApiError(
                "out_of_reach",
                f"村民(entity_id={entity_id})距当前 {dist:.1f}m，超出单次自动靠近上限({approach_limit:.0f}m)，"
                f"请先用 mc_move_to(x={int(round(pos[0]))}, z={int(round(pos[2]))}, allow_partial=True) 靠近后再交易。",
                context={"entity_id": entity_id, "dist": round(dist, 2), "pos": pos},
            )

        attempts = max(1, int(max_attempts))
        for attempt in range(attempts):
            blocked = self.geofence.check_point(pos[0], pos[2], action="mc_skill_trade") if self.geofence else None
            if blocked is not None:
                detail = blocked["error"]
                raise ApiError(detail["code"], detail["message"], context=detail)
            prev_dist = dist
            if attempt == 0:
                timeout_ms, timeout_s = (
                    (1800, 2.5) if dist <= 4.0 else ((4200, 5.0) if dist <= 12.0 else (9500, 10.5))
                )
            else:
                timeout_ms, timeout_s = (
                    (3500, 4.2) if dist <= 6.0 else ((5500, 6.5) if dist <= 16.0 else (9500, 10.5))
                )
            try:
                moved = self.bot.call(
                    "move_to",
                    {"entity_id": entity_id, "range": 1.5, "timeout": timeout_ms, "stop_on": ["hurt", "death"]},
                    timeout_s=timeout_s,
                )
            except ApiError as err:
                if err.code not in {"movement_not_confirmed", "path_not_found", "no_path", "timeout"}:
                    raise
            else:
                if moved.get("interrupted_by"):
                    raise ApiError("interrupted", "靠近村民时动作中断。")

            entity, merchants = self._observe_merchant_entity(entity_id)
            record(merchants)
            dist, pos = verify(entity, merchants)
            if dist <= 3.2:
                return merchants
            if dist > approach_limit:
                break
            if attempt >= 1 and dist >= prev_dist - 0.5 and dist > 4.5:
                break

        raise ApiError(
            "out_of_reach",
            "请用 mc_move_to(entity_id=...) 追踪当前村民至 2.5 米内，不要使用旧坐标，再打开交易窗口。",
            context={"entity_id": entity_id, "dist": round(dist, 2), "pos": pos},
        )

    def _analyze_unaffordable_options(
        self, options: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], dict[str, int], str]:
        craft_actions: list[dict[str, Any]] = []
        relevant_inv: dict[str, int] = {}
        tips: list[str] = []
        has_emerald_earning = any(
            isinstance(o.get("get"), dict) and resolve_item_alias(str(o["get"].get("name") or "")) == "emerald"
            for o in options
        )
        try:
            inv_now = _inventory_counts(self.bot)
        except Exception:
            inv_now = {}

        if inv_now:
            min_req: dict[str, int] = {}
            for opt in options:
                for g in (opt.get("give") or []):
                    if not isinstance(g, dict):
                        continue
                    name = resolve_item_alias(str(g.get("name") or ""))
                    req = int(g.get("count") or 1)
                    if name:
                        min_req[name] = min(min_req.get(name, req), req)
                        if inv_now.get(name, 0) > 0:
                            relevant_inv[name] = inv_now[name]

            unpack_recipes = (
                ("wheat", "hay_block", 9, "拆干草块成小麦"),
                ("coal", "coal_block", 9, "拆煤炭块成煤炭"),
                ("iron_ingot", "iron_block", 9, "拆铁块成铁锭"),
                ("gold_ingot", "gold_block", 9, "拆金块成金锭"),
                ("emerald", "emerald_block", 9, "拆绿宝石块成绿宝石"),
            )
            for target_item, block_item, ratio, desc in unpack_recipes:
                if target_item not in min_req:
                    continue
                blocks = inv_now.get(block_item, 0)
                if blocks > 0:
                    relevant_inv[block_item] = blocks
                have = inv_now.get(target_item, 0)
                need = max(0, min_req[target_item] - have)
                if need > 0 and blocks * ratio >= need:
                    craft_count = math.ceil(need / ratio) * ratio
                    craft_actions.append({"item": target_item, "count": craft_count, "source": block_item})
                    tips.append(
                        f"【立即可合】包内有 {block_item}×{blocks}({desc})，"
                        f"先调 mc_skill_craft_gear('{target_item}', count={craft_count}) 再 mc_skill_trade 成交！"
                    )

            if "stick" in min_req:
                have = inv_now.get("stick", 0)
                need = max(0, min_req["stick"] - have)
                plank_eq = _plank_equivalent(inv_now)
                if plank_eq > 0:
                    relevant_inv["plank_equivalent"] = plank_eq
                planks_needed = math.ceil(need / 4) * 2
                if need > 0 and plank_eq >= planks_needed:
                    craft_count = math.ceil(need / 4) * 4
                    craft_actions.append({"item": "stick", "count": craft_count, "source": "planks/logs"})
                    tips.append(
                        f"【立即可合】包内木料足够(等效木板 {plank_eq})，"
                        f"先调 mc_skill_craft_gear('stick', count={craft_count}) 再 mc_skill_trade 成交！"
                    )

            if "paper" in min_req:
                have = inv_now.get("paper", 0)
                need = max(0, min_req["paper"] - have)
                cane = inv_now.get("sugar_cane", 0)
                if cane > 0:
                    relevant_inv["sugar_cane"] = cane
                cane_needed = math.ceil(need / 3) * 3
                if need > 0 and cane >= cane_needed:
                    craft_actions.append({"item": "paper", "count": cane_needed, "source": "sugar_cane"})
                    tips.append(
                        f"【立即可合】包内甘蔗足够({cane})，"
                        f"先调 mc_skill_craft_gear('paper', count={cane_needed}) 再 mc_skill_trade 成交！"
                    )

        if not has_emerald_earning and inv_now.get("emerald", 0) == 0:
            tips.append("该村民无收购换绿宝石的选项且背包无绿宝石，请立即改换附近其他村民（如农民/制箭师/铁匠）。")

        return craft_actions, relevant_inv, (" " + " ".join(tips)) if tips else ""

    def _merchant_trade_single(
        self,
        entity_id: int,
        option_idx: int | None,
        needle: str | None,
        count: int,
        *,
        verify_range: bool,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        target = self._window_target(entity_id=entity_id)
        if target is None:
            return {"ok": False, "error": "bad_args", "message": "需要 entity_id。"}, []

        previous_offer = None
        retried = False
        merchants: list[dict[str, Any]] = []
        while True:
            if verify_range:
                try:
                    self._approach_merchant(entity_id, approach_limit=48.0, merchants_out=merchants)
                except ApiError as err:
                    return self._window_api_error(err), merchants
            try:
                view = self.bot.call("window/view", {"target": target})
            except ApiError as err:
                if err.code != "out_of_reach" or not verify_range or retried:
                    res = self._window_api_error(err)
                    if err.code == "no_window":
                        res["message"] = (
                            f"该村民(entity_id={entity_id})未打开交易窗（多为无业/傻子/幼年或正在睡觉），"
                            "严禁对同一 entity_id 重复重试，请立即改换附近另一名有职业村民，或在其旁放置 composter(农民收20小麦/3干草块) 或 fletching_table(制箭师收32木棍) 让其就职。"
                        )
                    return res, merchants
                retried = True
                continue

            options = [o for o in (view.get("options") or []) if isinstance(o, dict)]
            if option_idx is not None:
                chosen = next((o for o in options if int(o.get("index", -1)) == option_idx), None)
                if chosen is None and 0 <= option_idx < len(options):
                    chosen = options[option_idx]
            elif needle is not None:
                matches = [
                    o for o in options if isinstance(o.get("get"), dict)
                    and resolve_item_alias(str(o["get"].get("name") or "")) == needle
                ]
                available = [o for o in matches if o.get("available") is not False]
                chosen = (available or matches or [None])[0]
            else:
                available = [o for o in options if o.get("available") is True]
                if not available:
                    craft_actions, relevant_inv, extra_tip = self._analyze_unaffordable_options(options)
                    res_unaff: dict[str, Any] = {
                        "ok": False,
                        "error": "no_affordable_trade",
                        "entity_id": entity_id,
                        "message": (
                            "已靠近并查看村民交易表，当前背包材料尚不满足任何选项；"
                            "请看 options 凑齐所需物品（如 32 stick 换制箭师绿宝石、20 wheat/3 hay_block 换农民绿宝石、15 coal/4 iron_ingot 换铁匠绿宝石）后再交易，或换其他村民。"
                            + extra_tip
                        ),
                        "options": options,
                    }
                    if craft_actions:
                        res_unaff["craft_actions"] = craft_actions
                    if relevant_inv:
                        res_unaff["relevant_inventory"] = relevant_inv
                    return res_unaff, merchants
                chosen = available[0]
            if chosen is None:
                return {"ok": False, "error": "no_matching_trade", "message": "没有匹配的交易选项。", "options": options}, merchants
            offer = (chosen.get("give"), chosen.get("get"))
            if previous_offer is not None and offer != previous_offer:
                return {"ok": False, "error": "trade_changed", "message": "交易内容已变，请核对新选项。", "options": options}, merchants
            idx = int(chosen.get("index", 0))
            if verify_range:
                try:
                    merchants = self._approach_merchant(entity_id, approach_limit=0.0, max_attempts=1)
                except ApiError as err:
                    if err.code != "out_of_reach" or retried:
                        return self._window_api_error(err), merchants
                    previous_offer = offer
                    retried = True
                    continue
            try:
                result = self.bot.call("window/act", {
                    "target": target, "ops": [{"op": "select", "option": idx, "times": count}],
                })
            except ApiError as err:
                failed_to_open = err.code == "out_of_reach" and not err.context.get("done") and "failed_op" not in err.context
                if not failed_to_open or not verify_range or retried:
                    return self._window_api_error(err), merchants
                previous_offer = offer
                retried = True
                continue
            return {
                "ok": True,
                "entity_id": entity_id,
                "option": idx,
                "trade": chosen,
                "done": result.get("done"),
                "window": result.get("window"),
            }, merchants

    def _merchant_trade(
        self, entity_id: int, option: int | None, get_item: str | None, times: int, *, verify_range: bool,
    ) -> dict[str, Any]:
        if self._window_target(entity_id=entity_id) is None:
            return {"ok": False, "error": "bad_args", "message": "需要 entity_id。"}
        option_idx = None
        needle = None
        if option is not None:
            try:
                option_idx = int(option)
            except (TypeError, ValueError):
                return {"ok": False, "error": "bad_args", "message": "option 必须是整数。"}
        elif get_item:
            needle = resolve_item_alias(get_item)

        count = max(1, int(times))
        started = time.monotonic()
        res, merchants = self._merchant_trade_single(
            entity_id, option_idx, needle, count, verify_range=verify_range,
        )
        if res.get("ok") or not verify_range or option_idx is not None or needle is not None:
            return res

        fallback_errors = {"no_window", "no_affordable_trade", "out_of_reach", "target_not_visible"}
        if res.get("error") not in fallback_errors or res.get("done"):
            return res

        tried_ids: list[int] = [entity_id]
        tried_summaries: list[dict[str, Any]] = [
            {
                "entity_id": entity_id,
                "error": res.get("error"),
                **({"options": res["options"]} if res.get("options") else {}),
            }
        ]
        best_result = res

        # Automatically probe up to 2 nearby alternative merchants (<= 16m) when the
        # primary merchant is unemployed, unaffordable, or unreachable.
        for _ in range(2):
            if time.monotonic() - started >= 12.0:
                break
            candidates = [
                m for m in merchants
                if isinstance(m.get("id"), int)
                and m["id"] not in tried_ids
                and isinstance(m.get("dist"), (int, float))
                and float(m["dist"]) <= 16.0
            ]
            if not candidates:
                break
            next_id = int(candidates[0]["id"])
            tried_ids.append(next_id)
            alt_res, alt_merchants = self._merchant_trade_single(
                next_id, None, None, count, verify_range=True,
            )
            if alt_merchants:
                merchants = alt_merchants
            if alt_res.get("ok"):
                alt_res["switched_from_entity_id"] = entity_id
                alt_res["tried_entity_ids"] = tried_ids
                return alt_res
            tried_summaries.append(
                {
                    "entity_id": next_id,
                    "error": alt_res.get("error"),
                    **({"options": alt_res["options"]} if alt_res.get("options") else {}),
                }
            )
            if alt_res.get("error") == "no_affordable_trade" and (
                best_result.get("error") != "no_affordable_trade"
                or (alt_res.get("craft_actions") and not best_result.get("craft_actions"))
            ):
                best_result = alt_res
            if alt_res.get("error") not in fallback_errors or alt_res.get("done"):
                break

        nearby = self._summarize_nearby_merchants(merchants, exclude_ids=set(tried_ids))
        out = dict(best_result)
        if len(tried_summaries) > 1:
            out["tried_merchants"] = tried_summaries
        if nearby:
            out["nearby_villagers"] = nearby
        return out


    def brew_once(
        self,
        ingredient_item: str,
        *,
        bottles: Any = None,
        fuel_item: str | None = None,
        wait: bool = True,
        wait_timeout_s: float = 30.0,
        poll_interval_s: float = 2.0,
        block: str | None = "brewing_stand",
        x: int | None = None,
        y: int | None = None,
        z: int | None = None,
    ) -> dict[str, Any]:
        """Load a brewing stand (`bottles`/`ingredient`/`fuel`) and optionally poll `brew_time_left`."""
        target = self._window_target(block=block, x=x, y=y, z=z)
        if target is None:
            return {"ok": False, "error": "bad_args", "message": "需要 block 或 (x, y, z)。"}

        bottle_entries = _window_item_entries(bottles) if bottles else []
        ops: list[dict[str, Any]] = []
        for i, entry in enumerate(bottle_entries):
            op: dict[str, Any] = {
                "op": "put",
                "item": entry["item"],
                "count": entry["count"],
                "to": "bottles",
            }
            if "potion" in entry:
                op["potion"] = entry["potion"]
            if "slot" in entry:
                op["slot"] = entry["slot"]
            elif entry["count"] == 1 and len(bottle_entries) > 1:
                op["slot"] = i
            ops.append(op)
        ops.append(
            {"op": "put", "item": resolve_item_alias(ingredient_item), "count": 1, "to": "ingredient"}
        )
        if fuel_item:
            ops.append({"op": "put", "item": resolve_item_alias(fuel_item), "count": 1, "to": "fuel"})

        try:
            result = self.bot.call("window/act", {"target": target, "ops": ops})
        except ApiError as err:
            if err.code == "no_window" and x is not None and y is not None and z is not None and block:
                try:
                    got = self.bot.call("get_block", {"pos": [x, y, z]})
                    actual = str((got or {}).get("name") or "").removeprefix("minecraft:")
                except ApiError:
                    actual = ""
                if actual and actual != str(block).removeprefix("minecraft:"):
                    return {
                        "ok": False,
                        "error": "window_target_mismatch",
                        "target": [x, y, z],
                        "expected": block,
                        "actual": actual,
                        "message": (
                            f"目标 {[x, y, z]} 实际是 {actual}，不是 {block}；"
                            "请用 mc_find_blocks(types=['brewing_stand']) 重新定位，"
                            "或省略 x/y/z 让工具自动搜索附近酿造台。不要重复同一坐标。"
                        ),
                    }
            out = self._window_api_error(err)
            if err.code == "missing_item":
                try:
                    out.setdefault("inventory", _inventory_counts(self.bot))
                except ApiError:
                    pass
                out["message"] = (
                    f"{out.get('message') or err.message}；已附 inventory 计数，"
                    "请核对 ingredient/fuel 是否仍在背包，勿原参数重复。"
                )
            return out

        view: dict[str, Any] | None = None
        if wait:
            deadline = time.monotonic() + max(1.0, float(wait_timeout_s))
            delay = 1.0
            while time.monotonic() < deadline:
                time.sleep(delay)
                delay = max(0.5, float(poll_interval_s))
                try:
                    view = self.bot.call("window/view", {"target": target})
                except ApiError as err:
                    return self._window_api_error(err)
                info = view.get("info") or {}
                try:
                    left = float(info.get("brew_time_left") or 0.0)
                except (TypeError, ValueError):
                    left = 0.0
                if left <= 0:
                    break

        out: dict[str, Any] = {
            "ok": True,
            "ops": ops,
            "done": result.get("done"),
            "window": (view or {}).get("window", result.get("window")),
            "sections": (view or {}).get("sections"),
            "info": (view or {}).get("info"),
        }
        return out


    def anvil_operate(
        self,
        left_item: str | dict[str, Any],
        *,
        right_item: str | dict[str, Any] | None = None,
        left_enchanted: bool | None = None,
        right_enchanted: bool | None = None,
        text: str | None = None,
        take: bool = True,
        block: str | None = "anvil",
        x: int | None = None,
        y: int | None = None,
        z: int | None = None,
    ) -> dict[str, Any]:
        """Single `/window/act` anvil combo: put left/right, optional rename text, take output."""
        target = self._window_target(block=block, x=x, y=y, z=z)
        if target is None:
            return {"ok": False, "error": "bad_args", "message": "需要 block 或 (x, y, z)。"}

        def _build_anvil_put(spec: str | dict[str, Any], slot_name: str, ench_flag: bool | None) -> dict[str, Any]:
            if isinstance(spec, dict):
                op_d: dict[str, Any] = {
                    "op": "put",
                    "item": resolve_item_alias(str(spec.get("item") or spec.get("name") or "")),
                    "to": slot_name,
                }
                for fk in ("enchanted", "custom_name", "slot"):
                    if fk in spec and spec[fk] is not None:
                        op_d[fk] = spec[fk]
                if ench_flag is not None and "enchanted" not in op_d:
                    op_d["enchanted"] = bool(ench_flag)
                return op_d
            op_s: dict[str, Any] = {"op": "put", "item": resolve_item_alias(str(spec)), "to": slot_name}
            if ench_flag is not None:
                op_s["enchanted"] = bool(ench_flag)
            return op_s

        ops: list[dict[str, Any]] = [_build_anvil_put(left_item, "left", left_enchanted)]
        if right_item is not None:
            ops.append(_build_anvil_put(right_item, "right", right_enchanted))
        if text is not None:
            ops.append({"op": "text", "value": str(text)})
        if take:
            ops.append({"op": "take", "from": "output"})
        try:
            result = self.bot.call("window/act", {"target": target, "ops": ops})
        except ApiError as err:
            err_payload = self._window_api_error(err)
            if err.code == "no_output":
                win = err_payload.get("window") if isinstance(err_payload.get("window"), dict) else {}
                secs = win.get("sections") if isinstance(win.get("sections"), dict) else {}
                left_rows = secs.get("left") or []
                right_rows = secs.get("right") or []
                l0 = left_rows[0] if left_rows and isinstance(left_rows[0], dict) else {}
                r0 = right_rows[0] if right_rows and isinstance(right_rows[0], dict) else {}
                rcost = int((win.get("info") or {}).get("repair_cost") or 0) if isinstance(win.get("info"), dict) else 0
                if l0 and r0 and not l0.get("durability_used") and not r0.get("enchantments"):
                    err_payload["hint"] = (
                        "铁砧无产物(no_output)：左槽物品为满耐久且右槽无附魔可叠加；"
                        "若要修耐久请将受损装备放 left，若要合附魔请用 left_enchanted=True / right_enchanted=True 指定附魔件。"
                    )
                elif l0.get("enchantments") and r0.get("enchantments"):
                    err_payload["hint"] = (
                        "铁砧无产物(no_output)：左右槽附魔可能互斥（如锋利/亡灵杀手/节肢克星互斥）或已达等级上限，或当前经验等级不足。"
                    )
                elif rcost > 0:
                    err_payload["hint"] = f"铁砧无产物或无法取出：所需经验等级 repair_cost={rcost}，请确认当前 XP 等级足够。"
            return err_payload
        return {"ok": True, "ops": ops, "done": result.get("done"), "window": result.get("window")}


    def smithing_apply(
        self,
        template_item: str,
        base_item: str,
        addition_item: str,
        *,
        take: bool = True,
        block: str | None = "smithing_table",
        x: int | None = None,
        y: int | None = None,
        z: int | None = None,
    ) -> dict[str, Any]:
        """Single `/window/act` smithing combo: template + base + addition -> take output."""
        target = self._window_target(block=block, x=x, y=y, z=z)
        if target is None:
            return {"ok": False, "error": "bad_args", "message": "需要 block 或 (x, y, z)。"}
        ops: list[dict[str, Any]] = [
            {"op": "put", "item": resolve_item_alias(template_item), "to": "template"},
            {"op": "put", "item": resolve_item_alias(base_item), "to": "base"},
            {"op": "put", "item": resolve_item_alias(addition_item), "to": "addition"},
        ]
        if take:
            ops.append({"op": "take", "from": "output"})
        try:
            result = self.bot.call("window/act", {"target": target, "ops": ops})
        except ApiError as err:
            return self._window_api_error(err)
        return {"ok": True, "ops": ops, "done": result.get("done"), "window": result.get("window")}


    def stonecutter_cut(
        self,
        input_item: str,
        option: int,
        *,
        count: int | None = None,
        take: bool = True,
        block: str | None = "stonecutter",
        x: int | None = None,
        y: int | None = None,
        z: int | None = None,
    ) -> dict[str, Any]:
        """Single `/window/act` stonecutter combo: put input -> select option -> take output."""
        target = self._window_target(block=block, x=x, y=y, z=z)
        if target is None:
            return {"ok": False, "error": "bad_args", "message": "需要 block 或 (x, y, z)。"}
        try:
            opt = int(option)
        except (TypeError, ValueError):
            return {"ok": False, "error": "bad_args", "message": "option 必须是整数。"}
        put_op: dict[str, Any] = {"op": "put", "item": resolve_item_alias(input_item), "to": "input"}
        if count is not None:
            put_op["count"] = max(1, int(count))
        ops: list[dict[str, Any]] = [put_op, {"op": "select", "option": opt}]
        if take:
            ops.append({"op": "take", "from": "output"})
        try:
            result = self.bot.call("window/act", {"target": target, "ops": ops})
        except ApiError as err:
            return self._window_api_error(err)
        return {"ok": True, "option": opt, "ops": ops, "done": result.get("done"), "window": result.get("window")}


    def bind_bed_spawn(self, x: int, y: int, z: int) -> dict[str, Any]:
        """Move near a bed and interact reliably day or night to set respawn point."""
        self.bot.call("move_to", {"x": x, "y": y, "z": z, "range": 2.5})
        st = self.bot.status()
        payload: dict[str, Any] = {"pos": [x, y, z]}
        if st.get("is_day"):
            counts = _inventory_counts(self.bot)
            for hand_item in ("stick", "wooden_pickaxe", "stone_pickaxe", "iron_pickaxe", "stone_sword", "iron_sword", "bone"):
                if counts.get(hand_item, 0) > 0:
                    payload["item"] = hand_item
                    break
        res = self.bot.call("interact", payload)
        occupied = bool(res.get("slept")) or bool(((res.get("after") or {}).get("properties") or {}).get("occupied"))
        is_day = bool(st.get("is_day"))
        woke_up = False
        if occupied and not is_day:
            # In multiplayer, other players may not be sleeping so the bot stays in bed indefinitely
            # (which causes subsequent craft/window actions to time out on updateSlot:0).
            # Sleep briefly so the server grants `adventure/sleep_in_bed`, then immediately wake up.
            time.sleep(1.0)
            for wake_ep, wake_body in (
                ("wake", {}),
                ("dismount", {}),
                ("control", {"sneak": True, "jump": True, "ms": 200}),
            ):
                try:
                    w_res = self.bot.call(wake_ep, wake_body, timeout_s=3.0)
                    if isinstance(w_res, dict) and w_res.get("ok") is not False:
                        woke_up = True
                        if wake_ep == "wake":
                            break
                except Exception:
                    continue
        if self.world_memory is not None:
            try:
                self.world_memory.record_bed_spawn([x, y, z], dim=normalize_dimension(st.get("dimension")))
            except Exception:
                pass
        note = None
        if not occupied:
            note = (
                "白天仅绑定了重生点，未触发睡觉成就；入夜后再次点床即可睡觉拿分"
                if is_day
                else "当前未成功入睡（可能附近有敌怪或床位受阻），请清理周边敌怪或靠近床头重试"
            )
        out = {**res, "ok": True, "bed_pos": [x, y, z], "is_day": is_day, "slept": occupied, "woke_up": woke_up}
        if note is not None:
            out["note"] = note
        return out

