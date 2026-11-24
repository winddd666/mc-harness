"""Curated Minecraft 1.21.11 + API mechanics dataset for small autonomous agents."""

from __future__ import annotations

from typing import Any

# Common colloquial/hallucinated item names mapped to canonical 1.21.11 registry IDs.
ITEM_ALIASES: dict[str, str] = {
    "wood_pickaxe": "wooden_pickaxe",
    "wood_axe": "wooden_axe",
    "wood_sword": "wooden_sword",
    "wood_shovel": "wooden_shovel",
    "wood_hoe": "wooden_hoe",
    "bed": "white_bed",
    "boat": "oak_boat",
    "planks": "oak_planks",
    "log": "oak_log",
    "steak": "cooked_beef",
    "pork": "cooked_porkchop",
    "cooked_pork": "cooked_porkchop",
    "mutton_cooked": "cooked_mutton",
    "chicken_cooked": "cooked_chicken",
    "iron": "iron_ingot",
    "gold": "gold_ingot",
    "coal_block": "coal",
    "cobble": "cobblestone",
    "flint_steel": "flint_and_steel",
    "lighter": "flint_and_steel",
    "water": "water_bucket",
    "seeds": "wheat_seeds",
    "seed": "wheat_seeds",
    "table": "crafting_table",
    "bench": "crafting_table",
    "pickaxe": "stone_pickaxe",
    "sign": "oak_sign",
    "stone_brick": "stone_bricks",
    "chiseled_stone_brick": "chiseled_stone_bricks",
    "glow_ink": "glow_ink_sac",
}

RECIPES_1_21: dict[str, dict[str, Any]] = {
    "oak_planks": {
        "id": "oak_planks",
        "table_3x3": False,
        "yield_count": 4,
        "ingredients": {"oak_log": 1},
        "keywords": ["木板", "planks", "木材"],
        "notes": "2x2 合成，1 份橡木原木或同家族去皮木材可合出 4 块橡木木板。",
    },
    "stick": {
        "id": "stick",
        "table_3x3": False,
        "yield_count": 4,
        "ingredients": {"any_planks": 2},
        "keywords": ["木棍", "stick", "棍子"],
        "notes": "2x2 合成，2 块任意木板得 4 根木棍。",
    },
    "crafting_table": {
        "id": "crafting_table",
        "table_3x3": False,
        "yield_count": 1,
        "ingredients": {"any_planks": 4},
        "keywords": ["工作台", "crafting_table", "table"],
        "notes": "2x2 合成，摆放在地上后才能合成镐/斧/剑/盾牌/熔炉等 3x3 配方。",
    },
    "torch": {
        "id": "torch",
        "table_3x3": False,
        "yield_count": 4,
        "ingredients": {"coal_or_charcoal": 1, "stick": 1},
        "keywords": ["火把", "torch", "照明"],
        "notes": "无煤炭时可用 mc_skill_smelt 烧原木得木炭(charcoal)替代。",
    },
    "wooden_pickaxe": {
        "id": "wooden_pickaxe",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"any_planks": 3, "stick": 2},
        "keywords": ["木镐", "wooden_pickaxe"],
        "notes": (
            "仅用于挖掘最早的石头与煤矿，升级石镐后替换。"
            "从零备料共 9 块木板（工作台 4、木棍 2、镐头 3），仅有原木时至少需要 3 根。"
            "已有可用工作台或足量木棍时只补缺的部分。"
        ),
    },
    "stone_pickaxe": {
        "id": "stone_pickaxe",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"cobblestone": 3, "stick": 2},
        "keywords": ["石镐", "stone_pickaxe", "铁矿镐"],
        "notes": "需 cobblestone（圆石），可挖铁矿(iron_ore)、铜矿、青金石矿。",
    },
    "stone_axe": {
        "id": "stone_axe",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"cobblestone": 3, "stick": 2},
        "keywords": ["石斧", "stone_axe"],
        "notes": "高速砍树，近战单发高伤（需注意斧冷却约 1.25s）。",
    },
    "stone_sword": {
        "id": "stone_sword",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"cobblestone": 2, "stick": 1},
        "keywords": ["石剑", "stone_sword"],
        "notes": "性价比最高前期防身武器，攻击冷却 625ms。",
    },
    "stone_hoe": {
        "id": "stone_hoe",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"cobblestone": 2, "stick": 2},
        "keywords": ["石锄", "stone_hoe", "耕地", "种地"],
        "notes": "耕地需调用 mc_interact(x,y,z, item='stone_hoe') 对泥土/草方块交互。",
    },
    "furnace": {
        "id": "furnace",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"cobblestone": 8},
        "keywords": ["熔炉", "furnace", "烧铁", "烤肉", "木炭"],
        "notes": "8 个圆石 3x3 合成；推荐直接用 mc_skill_smelt 自动放置与烧制。",
    },
    "smoker": {
        "id": "smoker",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"furnace": 1, "any_log": 4},
        "keywords": ["烟熏炉", "smoker", "双倍烤肉"],
        "notes": "烤肉速度为普通熔炉 2 倍。",
    },
    "blast_furnace": {
        "id": "blast_furnace",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"furnace": 1, "iron_ingot": 5, "smooth_stone": 3},
        "keywords": ["高炉", "blast_furnace", "双倍烧矿"],
        "notes": "需先把圆石烧成 stone，再把 stone 二次烧成 smooth_stone（平滑石）。",
    },
    "campfire": {
        "id": "campfire",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"stick": 3, "any_log": 3, "coal_or_charcoal": 1},
        "keywords": ["营火", "campfire", "蜂蜜"],
        "notes": "无需燃料可烤 4 份食物；也能放在蜂巢下防激怒蜜蜂。",
    },
    "stonecutter": {
        "id": "stonecutter",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"stone": 3, "iron_ingot": 1},
        "keywords": ["切石机", "stonecutter"],
        "notes": "原料是烧制过的平滑石头 stone，而不是圆石 cobblestone。",
    },
    "chest": {
        "id": "chest",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"any_planks": 8},
        "keywords": ["箱子", "chest", "储物"],
        "notes": "8 块任意木板。",
    },
    "shield": {
        "id": "shield",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"any_planks": 6, "iron_ingot": 1},
        "keywords": ["盾牌", "shield", "格挡", "骷髅", "苦力怕"],
        "notes": "mc_skill_craft_gear 会自动装备到副手 off-hand；遇骷髅射箭配合 mc_posture(shield=True) 减免正面伤害。",
    },
    "iron_pickaxe": {
        "id": "iron_pickaxe",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 3, "stick": 2},
        "keywords": ["铁镐", "iron_pickaxe", "钻石矿", "金矿"],
        "notes": "可挖金矿、红石矿、钻石矿、绿宝石矿，并解锁 story/iron_tools。",
    },
    "iron_axe": {
        "id": "iron_axe",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 3, "stick": 2},
        "keywords": ["铁斧", "iron_axe"],
        "notes": "砍树及破盾极快。",
    },
    "iron_sword": {
        "id": "iron_sword",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 2, "stick": 1},
        "keywords": ["铁剑", "iron_sword"],
        "notes": "基础攻击力 6，高效夜战武器。",
    },
    "iron_helmet": {
        "id": "iron_helmet",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 5},
        "keywords": ["铁头盔", "iron_helmet", "铁甲", "护甲"],
        "notes": "5 铁锭即可做出，并直接解锁 story/obtain_armor（来点铁家伙）。",
    },
    "iron_chestplate": {
        "id": "iron_chestplate",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 8},
        "keywords": ["铁胸甲", "iron_chestplate", "护甲"],
        "notes": "8 铁锭，+6 护甲值。",
    },
    "iron_leggings": {
        "id": "iron_leggings",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 7},
        "keywords": ["铁护腿", "iron_leggings"],
        "notes": "7 铁锭，+5 护甲值。",
    },
    "iron_boots": {
        "id": "iron_boots",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 4},
        "keywords": ["铁靴子", "iron_boots", "护甲"],
        "notes": "仅需 4 铁锭即可解锁 story/obtain_armor。",
    },
    "bucket": {
        "id": "bucket",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 3},
        "keywords": ["铁桶", "bucket", "水桶", "岩浆"],
        "notes": "合成后对着水源坐标调用 mc_interact(x,y,z, item='bucket') 即可盛成 water_bucket（不可用 mc_use_item）。",
    },
    "shears": {
        "id": "shears",
        "table_3x3": False,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 2},
        "keywords": ["剪刀", "shears", "羊毛"],
        "notes": "2x2 即可合成，不杀羊可反复 mc_interact(entity_id, item='shears') 剪 1~3 块羊毛。",
    },
    "flint_and_steel": {
        "id": "flint_and_steel",
        "table_3x3": False,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 1, "flint": 1},
        "keywords": ["打火石", "flint_and_steel", "点火", "下界传送门"],
        "notes": "挖掘砾石(gravel)概率掉 flint；点火需用 mc_interact(x,y,z, item='flint_and_steel')。",
    },
    "white_bed": {
        "id": "white_bed",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"white_wool": 3, "any_planks": 3},
        "keywords": ["白床", "床", "bed", "white_bed", "重生点"],
        "notes": "不同颜色羊毛需合对应颜色床；放置后调 mc_skill_bind_bed(x,y,z) 绑定重生点，夜间可用 mc_interact 入睡。",
    },
    "oak_boat": {
        "id": "oak_boat",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"oak_planks": 5},
        "keywords": ["船", "oak_boat", "boat", "渡河"],
        "notes": "水面附近用 mc_use_item(item='oak_boat', x=..., y=..., z=...) 放船，mc_interact 上船；下船前先贴岸 <=1 格。",
    },
    "bow": {
        "id": "bow",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"stick": 3, "string": 3},
        "keywords": ["弓", "bow", "远程"],
        "notes": "击杀蜘蛛获取 string；远程用 mc_shoot。",
    },
    "arrow": {
        "id": "arrow",
        "table_3x3": True,
        "yield_count": 4,
        "ingredients": {"flint": 1, "stick": 1, "feather": 1},
        "keywords": ["箭", "arrow"],
        "notes": "鸡掉 feather，砾石掉 flint。",
    },
    "fishing_rod": {
        "id": "fishing_rod",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"stick": 3, "string": 2},
        "keywords": ["钓鱼竿", "fishing_rod", "钓鱼"],
        "notes": "建议对着天然水域用 mc_use_item(item='fishing_rod', x=..., y=..., z=...)。",
    },
    "bread": {
        "id": "bread",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"wheat": 3},
        "keywords": ["面包", "bread", "食物"],
        "notes": "收割成熟小麦(mature=True)获 wheat，3 小麦得 1 面包（回 5 饱食）。",
    },
    "diamond_pickaxe": {
        "id": "diamond_pickaxe",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"diamond": 3, "stick": 2},
        "keywords": ["钻石镐", "diamond_pickaxe", "黑曜石"],
        "notes": "唯一可采掘黑曜石(obsidian)与远古残骸的镐。",
    },
    "brush": {
        "id": "brush",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"feather": 1, "copper_ingot": 1, "stick": 1},
        "keywords": ["刷子", "brush", "犰狳"],
        "notes": "需铜锭、羽毛、木棍；对犰狳使用可得犰狳鳞甲。",
    },
    "smithing_table": {
        "id": "smithing_table",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 2, "any_planks": 4},
        "keywords": ["锻造台", "smithing_table"],
        "notes": "1.20+ 升级下界合金装备需额外锻造模板(netherite_upgrade_smithing_template)。",
    },
    "anvil": {
        "id": "anvil",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_block": 3, "iron_ingot": 4},
        "keywords": ["铁砧", "anvil"],
        "notes": "3 个铁块(27 铁) + 4 铁锭 = 共 31 铁锭。",
    },
    "enchanting_table": {
        "id": "enchanting_table",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"obsidian": 4, "diamond": 2, "book": 1},
        "keywords": ["附魔台", "enchanting_table", "附魔"],
        "notes": "4 黑曜石 + 2 钻石 + 1 书。",
    },
    "spyglass": {
        "id": "spyglass",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"amethyst_shard": 1, "copper_ingot": 2},
        "keywords": ["望远镜", "spyglass"],
        "notes": "需紫水晶碎片+2铜锭。",
    },
    "stone_bricks": {
        "id": "stone_bricks",
        "table_3x3": False,
        "yield_count": 4,
        "ingredients": {"stone": 4},
        "keywords": ["石砖", "stone_bricks", "錾制石砖"],
        "notes": "2x2 即可：圆石烧制得 stone 后，4 stone 合 4 个 stone_bricks。",
    },
    "stone_brick_slab": {
        "id": "stone_brick_slab",
        "table_3x3": True,
        "yield_count": 6,
        "ingredients": {"stone_bricks": 3},
        "keywords": ["石砖台阶", "stone_brick_slab", "slab"],
        "notes": "3 个 stone_bricks 横排合 6 个石砖台阶，可用于合成錾制石砖。",
    },
    "chiseled_stone_bricks": {
        "id": "chiseled_stone_bricks",
        "table_3x3": False,
        "yield_count": 1,
        "ingredients": {"stone_brick_slab": 2},
        "keywords": ["錾制石砖", "chiseled_stone_bricks", "磁石", "lodestone"],
        "notes": "2x2 即可：2 个石砖台阶竖排合 1 个錾制石砖（1.21.11 磁石核心材料）。",
    },
    "lodestone": {
        "id": "lodestone",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 1, "chiseled_stone_bricks": 8},
        "keywords": ["磁石", "lodestone", "use_lodestone", "天涯共此石", "指南针"],
        "notes": (
            "1.21.11 配方为 1 iron_ingot + 8 chiseled_stone_bricks。做磁石前先核对 stone 和已有石砖类材料。"
            "从头合成用 12 块 stone，库存达到 12 块就转做石砖。若熔炼只取回部分产物，先用 mc_window_view 查看原炉，"
            "用 mc_window_act 取出剩余成品，再查背包并按实际缺口补烧圆石。"
            "混合库存先从 8 块扣掉已有錾制石砖，每缺 1 块要 2 块台阶。扣掉已有台阶后，每缺一批最多 6 块台阶用 3 块石砖。"
            "现有石砖不足时，再按 4 块 stone 合 4 块石砖补足。已有 16 块台阶或 9 块石砖即可完成錾砖，无需烧圆石。"
            "放下磁石后持 compass 调 mc_interact(x,y,z,item='compass') 解锁 adventure/use_lodestone（15分）。"
        ),
    },
    "compass": {
        "id": "compass",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 4, "redstone": 1},
        "keywords": ["指南针", "compass", "lodestone", "use_lodestone"],
        "notes": "4 铁锭 + 1 红石，搭配 lodestone 解锁 adventure/use_lodestone(15分)。",
    },
    "dropper": {
        "id": "dropper",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"cobblestone": 7, "redstone": 1},
        "keywords": ["投掷器", "dropper", "crafter", "合成器"],
        "notes": "7 cobblestone + 1 redstone，是合成器(crafter)的前置材料。",
    },
    "crafter": {
        "id": "crafter",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"iron_ingot": 5, "crafting_table": 1, "redstone": 2, "dropper": 1},
        "keywords": ["合成器", "crafter", "crafters_crafting_crafters", "红石"],
        "notes": "摆在地上通红石信号合成另一个 crafter 即可解锁 adventure/crafters_crafting_crafters(15分)。",
    },
    "tripwire_hook": {
        "id": "tripwire_hook",
        "table_3x3": True,
        "yield_count": 2,
        "ingredients": {"iron_ingot": 1, "stick": 1, "any_planks": 1},
        "keywords": ["绊线钩", "tripwire_hook", "弩", "crossbow"],
        "notes": "1 iron_ingot + 1 stick + 1 any_planks 得 2 个，用于合成弩(crossbow)。",
    },
    "crossbow": {
        "id": "crossbow",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"stick": 3, "string": 2, "iron_ingot": 1, "tripwire_hook": 1},
        "keywords": ["弩", "crossbow", "ol_betsy", "谁才是掠夺者"],
        "notes": "合成后装填射出一发箭可解锁 adventure/ol_betsy(15分)。",
    },
    "oak_sign": {
        "id": "oak_sign",
        "table_3x3": True,
        "yield_count": 3,
        "ingredients": {"oak_planks": 6, "stick": 1},
        "keywords": ["告示牌", "oak_sign", "sign", "make_a_sign_glow", "眼前一亮"],
        "notes": "任意 *_planks 均可；放置后手持 glow_ink_sac 调 mc_interact(x,y,z,item='glow_ink_sac') 解锁 husbandry/make_a_sign_glow(30分)。",
    },
    "diamond_boots": {
        "id": "diamond_boots",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"diamond": 4},
        "keywords": ["钻石靴", "diamond_boots", "shiny_gear", "闪亮盔甲"],
        "notes": (
            "钻石靴用工作台和 4 颗钻石。采钻时每个时间片后查背包总量，包含开集已有和刚入包的钻石。"
            "总量达到 4 颗就暂停挖钻，即使本次 mine_dfs 的 goal_met 仍为 false。"
            "站位安全时调用 mc_skill_craft_gear(item='diamond_boots', equip_slot='feet')，核对合成和穿戴回执，完成 story/shiny_gear（60分）。"
        ),
    },
    "golden_apple": {
        "id": "golden_apple",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"gold_ingot": 8, "apple": 1},
        "keywords": ["金苹果", "golden_apple"],
        "notes": "8 金锭 + 1 苹果，高危回血或配合虚弱药水治愈僵尸村民。",
    },
    "brewing_stand": {
        "id": "brewing_stand",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"blaze_rod": 1, "cobblestone": 3},
        "keywords": ["酿造台", "brewing_stand", "brew_potion", "药水"],
        "notes": "1 烈焰棒 + 3 圆石，用于下界药水酿造链。",
    },
    "blaze_powder": {
        "id": "blaze_powder",
        "table_3x3": False,
        "yield_count": 2,
        "ingredients": {"blaze_rod": 1},
        "keywords": ["烈焰粉", "blaze_powder", "酿造燃料", "末影之眼"],
        "notes": "1 根烈焰棒研磨成 2 份烈焰粉；既是酿造台燃料，也是末影之眼材料。",
    },
    "ender_eye": {
        "id": "ender_eye",
        "table_3x3": False,
        "yield_count": 1,
        "ingredients": {"ender_pearl": 1, "blaze_powder": 1},
        "keywords": ["末影之眼", "ender_eye", "要塞", "follow_ender_eye", "enter_the_end"],
        "notes": "1 末影珍珠 + 1 烈焰粉；要塞传送门需 12 个，另需 1~2 个投掷寻路。",
    },
    "paper": {
        "id": "paper",
        "table_3x3": False,
        "yield_count": 3,
        "ingredients": {"sugar_cane": 3},
        "keywords": ["纸", "paper", "书", "book"],
        "notes": "3 甘蔗横排合 3 纸（2x2 即可）。",
    },
    "book": {
        "id": "book",
        "table_3x3": False,
        "yield_count": 1,
        "ingredients": {"paper": 3, "leather": 1},
        "keywords": ["书", "book", "附魔台", "书架"],
        "notes": "3 纸 + 1 皮革无序合成；附魔台需要 1 本书。",
    },
    "target": {
        "id": "target",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"hay_block": 1, "redstone": 4},
        "keywords": ["标靶", "target", "bullseye", "正中靶心"],
        "notes": "1 干草块居中 + 4 红石十字；30 格外射中红心解锁 adventure/bullseye。",
    },
    "note_block": {
        "id": "note_block",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"any_planks": 8, "redstone": 1},
        "keywords": ["音符盒", "note_block", "birthday_song", "悦灵"],
        "notes": "8 木板围 1 红石；悦灵把蛋糕丢在音符盒旁可解锁 husbandry/birthday_song。",
    },
    "cake": {
        "id": "cake",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"milk_bucket": 3, "sugar": 2, "egg": 1, "wheat": 3},
        "keywords": ["蛋糕", "cake", "birthday_song", "悦灵"],
        "notes": "3 牛奶桶 + 2 糖 + 1 蛋 + 3 小麦；放置后每个切片回 2 饱食。",
    },
    "lead": {
        "id": "lead",
        "table_3x3": False,
        "yield_count": 2,
        "ingredients": {"string": 4, "slime_ball": 1},
        "keywords": ["拴绳", "lead", "leash", "青蛙", "山羊"],
        "notes": "4 线 + 1 黏液球无序合成 2 根；拴青蛙/山羊/炽足兽用。",
    },
    "wolf_armor": {
        "id": "wolf_armor",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"armadillo_scute": 6},
        "keywords": ["狼铠", "wolf_armor", "犰狳鳞甲", "repair_wolf_armor"],
        "notes": "6 犰狳鳞甲 3x2 合成；对狼右键装备，对已装备狼用鳞甲右键修复。",
    },
    "beacon": {
        "id": "beacon",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"glass": 5, "obsidian": 3, "nether_star": 1},
        "keywords": ["信标", "beacon", "create_beacon", "下界之星"],
        "notes": "5 玻璃 + 3 黑曜石 + 1 下界之星；放下后需矿物块金字塔底座才能激活。",
    },
    "respawn_anchor": {
        "id": "respawn_anchor",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"crying_obsidian": 6, "glowstone": 3},
        "keywords": ["重生锚", "respawn_anchor", "charge_respawn_anchor", "萤石"],
        "notes": "6 哭泣黑曜石 + 3 萤石；下界重生用，最多用 4 个萤石充能。",
    },
    "comparator": {
        "id": "comparator",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"stone": 3, "redstone_torch": 3, "quartz": 1},
        "keywords": ["比较器", "comparator", "read_power_of_chiseled_bookshelf", "雕纹书架"],
        "notes": "3 石头 + 3 红石火把 + 1 下界石英；贴在雕纹书架侧面读取信号。",
    },
    "chiseled_bookshelf": {
        "id": "chiseled_bookshelf",
        "table_3x3": True,
        "yield_count": 1,
        "ingredients": {"any_planks": 6, "any_wooden_slab": 3},
        "keywords": ["雕纹书架", "chiseled_bookshelf", "the_power_of_books"],
        "notes": "6 木板 + 3 木台阶；可插 6 本书，比较器读取最后一本书的信号。",
    },
    "copper_bulb": {
        "id": "copper_bulb",
        "table_3x3": True,
        "yield_count": 4,
        "ingredients": {"copper_block": 3, "blaze_rod": 1, "redstone": 1},
        "keywords": ["铜灯", "copper_bulb", "lighten_up", "刮氧化"],
        "notes": "3 铜块 + 1 烈焰棒 + 1 红石得 4 个；斧右键氧化铜灯刮亮解锁 lighten_up。",
    },
}

ORES_1_21: dict[str, dict[str, Any]] = {
    "coal_ore": {
        "id": "coal_ore",
        "y_range": "Y=0 ~ 320（高处山地和浅层石头中常见；深板岩 Y<0 基本不生成）",
        "peak_y": "Y=95（以及高山 Y=136+）",
        "min_pickaxe": "wooden_pickaxe",
        "drop": "coal",
        "keywords": ["煤矿", "煤", "coal", "fuel", "燃料"],
        "tip": "地表露头较少时，可直接用熔炉烧原木制木炭(charcoal)做火把与燃料。",
    },
    "copper_ore": {
        "id": "copper_ore",
        "y_range": "Y=-16 ~ 112（溶洞群落大幅增多）",
        "peak_y": "Y=48",
        "min_pickaxe": "stone_pickaxe",
        "drop": "raw_copper",
        "keywords": ["铜矿", "copper", "raw_copper", "避雷针"],
        "tip": "须用石镐及以上挖掘，熔炼得 copper_ingot。",
    },
    "iron_ore": {
        "id": "iron_ore",
        "y_range": "主分布双峰：地下 Y=-64 ~ 72 与 高山 Y=80 ~ 320",
        "peak_y": "地下峰值 Y=16（或 Y=232 高山峰）",
        "min_pickaxe": "stone_pickaxe",
        "drop": "raw_iron",
        "keywords": ["铁矿", "铁", "iron", "raw_iron", "deepslate_iron_ore"],
        "tip": (
            "mc_find_blocks 仅扫暴露矿块。若地表山崖没看到，可沿干燥洞道或分段挖阶梯下探至 Y=16–48。"
            "铁器开局缺铁且尚无铁镐时，到 Y=16 就停用向下阶梯，持石镐用 mc_skill_mine_dfs(target='iron', target_y=16) 水平找矿。"
            "若已低于 Y=16 且附近无可采铁矿，沿确认可走的路线返回该层再找。"
        ),
    },
    "lapis_ore": {
        "id": "lapis_ore",
        "y_range": "Y=-64 ~ 64",
        "peak_y": "Y=0",
        "min_pickaxe": "stone_pickaxe",
        "drop": "lapis_lazuli",
        "keywords": ["青金石", "lapis", "附魔"],
        "tip": "注意避免暴露在空气中衰减规则，贴水或封闭洞壁更多。",
    },
    "gold_ore": {
        "id": "gold_ore",
        "y_range": "Y=-64 ~ 32（恶地可高至 Y=256）",
        "peak_y": "Y=-16",
        "min_pickaxe": "iron_pickaxe",
        "drop": "raw_gold",
        "keywords": ["金矿", "gold", "raw_gold"],
        "tip": "须用铁镐及以上挖掘，下界金矿石可用木镐挖但只掉金粒。",
    },
    "redstone_ore": {
        "id": "redstone_ore",
        "y_range": "Y=-64 ~ 15",
        "peak_y": "Y=-59",
        "min_pickaxe": "iron_pickaxe",
        "drop": "redstone",
        "keywords": ["红石", "redstone"],
        "tip": "须用铁镐及以上挖掘，集中于深板岩层。",
    },
    "diamond_ore": {
        "id": "diamond_ore",
        "y_range": "Y=-64 ~ 16（1.20+ 深层显著加厚）",
        "peak_y": "Y=-59",
        "min_pickaxe": "iron_pickaxe",
        "drop": "diamond",
        "keywords": ["钻石", "diamond", "deepslate_diamond_ore"],
        "tip": "须用铁镐及以上挖掘，备水桶浇灭深层岩浆；在天然含水或大洞窟壁最易靠 find_blocks 直接扫到。",
    },
    "emerald_ore": {
        "id": "emerald_ore",
        "y_range": "Y=-16 ~ 320（仅限山地/风蚀丘陵群系）",
        "peak_y": "Y=236",
        "min_pickaxe": "iron_pickaxe",
        "drop": "emerald",
        "keywords": ["绿宝石", "emerald"],
        "tip": "也可通过村庄交易获得，比挖矿更稳。",
    },
    "ancient_debris": {
        "id": "ancient_debris",
        "y_range": "下界 Y=8 ~ 119",
        "peak_y": "Y=15",
        "min_pickaxe": "diamond_pickaxe",
        "drop": "ancient_debris",
        "keywords": ["远古残骸", "下界合金", "ancient_debris", "netherite"],
        "tip": "需钻石镐，绝不暴露于空气（下界 Y=15 水平矿道发掘）。",
    },
}

MOBS_AND_MECHANICS: dict[str, dict[str, Any]] = {
    "enderman": {
        "id": "enderman",
        "category": "mob",
        "keywords": ["末影人", "enderman", "末影珍珠"],
        "rule": "中立怪：只要不直视头部、不主动攻击就不会打人。切忌在无铁甲/水桶/2格顶棚安全位时招惹！",
    },
    "skeleton": {
        "id": "skeleton",
        "category": "mob",
        "keywords": ["骷髅", "skeleton", "弓箭", "箭", "骨头"],
        "rule": "夜间高频威胁，2~15 格连续射箭！无盾极易被风筝致死；有 shield 时立刻 mc_posture(shield=True) 举盾贴近或绕掩体避箭。",
    },
    "creeper": {
        "id": "creeper",
        "category": "mob",
        "keywords": ["苦力怕", "creeper", "火药"],
        "rule": "接近 3 格蓄力自爆（近战极危险）。看到先拉开 7 格以上，举盾或弓箭远程击杀，不贸然近身硬刚。",
    },
    "zombie": {
        "id": "zombie",
        "category": "mob",
        "keywords": ["僵尸", "zombie", "腐肉"],
        "rule": "纯粹近战且移动较慢，持石剑/铁剑配合盾牌很容易单杀并解锁 adventure/kill_a_mob。",
    },
    "cow_pig_sheep_chicken": {
        "id": "cow_pig_sheep_chicken",
        "category": "mob",
        "keywords": ["牛", "猪", "羊", "鸡", "动物", "羊毛", "肉", "cow", "sheep", "pig", "chicken"],
        "rule": "前期主要肉食与羊毛来源。两只同类动物靠近时可各喂小麦(牛羊)/胡萝卜(猪)/种子(鸡)触发繁殖解锁 husbandry/breed_an_animal。",
    },
    "move_to_omit_y": {
        "id": "move_to_omit_y",
        "category": "api_mechanic",
        "keywords": [
            "寻路", "move_to", "path_not_found", "跑图", "探索", "movement_not_confirmed", "stalled",
            "busy", "void_geofence_blocked", "implausible_distance", "绝对坐标", "原点",
        ],
        "rule": (
            "水平探索先读 mc_status 的 pos。mc_move_to 的 x、z 是绝对世界坐标，"
            "如向东走 30 格，传 x=pos[0]+30、z=pos[2]，省略 y。不要把 (0,0) 或 (50,50) 当成默认航点。"
            "遇 void_geofence_blocked，按回执的 center 与 safe_radius 选圈内可走的新航点。"
            "遇 path_not_found，先省略水平跑图的 y，再换附近的中间点分段走。stalled 无位移时先调 mc_skill_unstick。"
        ),
    },
    "move_to_precision": {
        "id": "move_to_precision",
        "category": "api_mechanic",
        "keywords": ["range", "微调", "movement_not_confirmed", "站位", "靠近", "0.1", "allow_partial", "already_within_range"],
        "rule": (
            "常规微调站位或靠近交互目标可用 range=0.8~1.2。用回执的实际 pos 校验与目标的距离，明确传了 y 就同时核对高度。"
            "使用 range=0 精确对位或 allow_partial=true 安全推进时，按实际坐标判断是否到位。"
            "收到 partial=true 时先确认到达的落脚点及后续交互距离，再继续移动或交互。"
            "前一动作仍 busy 时先等 status.busy=null 或 finish 当前技能。"
        ),
    },
    "craft_gear_recipes": {
        "id": "craft_gear_recipes",
        "category": "api_mechanic",
        "keywords": ["craft_gear", "no_recipe", "missing_ingredients", "合成", "配方", "wheat_seeds", "server_recipe_rejected"],
        "rule": "craft_gear 只适用于 RECIPES_1_21 里登记过的可合成物（工具/盾牌/石砖/床等）；wheat_seeds、皮革、线之类没有工作台配方，调用必然 no_recipe。缺料时看 error.missing/missing_ingredients 补对应原料（如石镐 3 圆石 + 2 木棍），不要同一配方连续重试超过 2 次。",
    },
    "enchanting_options": {
        "id": "enchanting_options",
        "category": "api_mechanic",
        "keywords": ["story/enchant_item", "enchanting_table", "mc_skill_enchant", "option_unavailable", "附魔", "经验"],
        "rule": (
            "用 mc_window_act 把待附魔物品和青金石分别放入 item、lapis 槽。"
            "用 mc_window_view 核对 options 的 available、level_required 和 lapis_cost。"
            "有可用选项时，在同一张台用 mc_window_act 按 index 执行 select，再从 item 槽 take，核对实际附魔。"
            "所有选项都不可用时，用 mc_status 读 xp_level 并核对槽内物品、青金石和等级要求。"
            "缺经验时可到安全可达的煤矿补经验，挖普通石和圆石不会增加经验。"
            "xp_level 缺失时记为未知。等经验、青金石或装备有变化再重试。"
        ),
    },
    "obsidian_cast": {
        "id": "obsidian_cast",
        "category": "api_mechanic",
        "keywords": ["obsidian", "黑曜石", "静止岩浆", "mc_skill_cast_obsidian", "mine_ready"],
        "rule": (
            "优先采已有的安全黑曜石露头，用钻石镐或下界合金镐核对实际入包。"
            "缺现成黑曜石时，在主世界从围栏内干燥、有支撑的侧边站位，确认有可见的下方静止岩浆源 level=0，眼睛距源表面至多 4 格。"
            "浇铸前用 mc_status 核对实际 XYZ。距离按眼位 (脚位X, 脚位Y+1.62, 脚位Z) 到源格 (x+0.5, y+1, z+0.5) 的三轴距离。"
            "mc_get_block 读到源格只确认方块类型和 level。站位要在源格的侧边方块列。若水平已接近但三轴距离超过 4 格，沿已确认的干燥通道接近，或换可达取料点。"
            "携水桶调用 mc_skill_cast_obsidian(x=..., y=..., z=...)，坐标填岩浆源格。"
            "浇铸回执 mine_ready=true 才采这一格。若为 false，先等残水退去、核实支撑并封住相邻岩浆，处理后再检查该格。"
            "黑曜石方块生成只记浇铸完成，补料按实包缺口，采后核对 gained.obsidian。"
        ),
    },
    "wood_family_planks": {
        "id": "wood_family_planks",
        "category": "game_mechanic",
        "keywords": ["去皮原木", "菌柄", "木板配方", "stripped", "stripped_spruce_planks", "wood planks"],
        "rule": (
            "普通和去皮的原木、木块、下界菌柄及 hyphae 都按木材家族合成，1 份原料出 4 块同家族木板，2x2 即可。"
            "成品 ID 只用家族名加 _planks。spruce_log 和 stripped_spruce_log 都合成 spruce_planks；"
            "crimson_stem 和 stripped_crimson_stem 都合成 crimson_planks；warped_stem 和 stripped_warped_stem 都合成 warped_planks。"
            "做工作台或木棍时，可直接计入已有的任何家族木板。"
        ),
    },
    "iron_block_unpacking": {
        "id": "iron_block_unpacking",
        "category": "game_mechanic",
        "keywords": ["铁块", "铁锭", "iron_block", "iron_ingot", "打火石", "flint_and_steel", "iron_pickaxe"],
        "rule": (
            "缺铁锭时先查背包。1 个 iron_block 在 2x2 背包合成可拆成 9 个 iron_ingot。"
            "例如持有铁块且缺 1~9 锭时，调用 mc_craft(item='iron_ingot', count=9)，再用 mc_inventory 核对实际入包。"
            "按剩余缺口补打火石或铁镐的原料。打火石还需 1 燧石，铁镐还需 2 木棍和工作台。"
            "现有铁锭与可拆铁块不足时，再查已有 raw_iron、燃料和熔炉，最后才找矿。"
        ),
    },
    "place_support_rules": {
        "id": "place_support_rules",
        "category": "api_mechanic",
        "keywords": ["place", "no_support", "blocked_by_self", "place_failed", "放置", "垫脚", "甘蔗"],
        "rule": (
            "mc_place 的 x、y、z 必须是实测目标格的绝对世界坐标。没有目标坐标时，先用 mc_status 确认当前位置，"
            "再查附近方块确定目标格；不要把 (0,0,0) 或相对偏移当占位参数。"
            "放置前确认目标格下方有实体支撑、目标格本身为空气且不与自身碰撞箱重叠；"
            "若目标格是 sugar_cane/草丛/雪层等可替换方块，先用 mc_skill_mine_blocks 清空再放；"
            "blocked_by_self 时先侧移 1 格。"
        ),
    },
    "attack_reach": {
        "id": "attack_reach",
        "category": "api_mechanic",
        "keywords": ["attack", "zero_hits", "空挥", "reach", "射程", "glow_squid", "打不到"],
        "rule": "近战有效距离约 <=3.5 格（不是 45m）；attack 连续 2 次 zero_hits 就是不可达：先 move_to(range>=0.8) 贴近，仍失败则放弃该目标（发光鱿鱼等水下目标改用弓箭/鱼竿或直接换目标），不要空挥 20s。",
    },
    "find_blocks_queries": {
        "id": "find_blocks_queries",
        "category": "api_mechanic",
        "keywords": ["find_blocks", "bad_args", "radius", "方块查询", "unknown block", "water", "10000"],
        "rule": "find_blocks 的 types 传规范方块 ID（如 oak_log、spruce_log），radius 通常用 16~48，水和岩浆优先查小半径。mc_find_blocks 与 mc_get_entities 的 radius 上限均为 64；附近两次搜空就沿安全可走的方向分段探索，每到新位置再扫。找床可先用 mc_get_entities(types=['animal'], radius=64) 找羊补羊毛。",
    },
    "mine_dfs_reset_semantics": {
        "id": "mine_dfs_reset_semantics",
        "category": "api_mechanic",
        "keywords": ["mine_dfs", "reset", "nothing_to_reset", "竖井", "回填"],
        "rule": "mine_dfs(action='reset') 只用于放弃已有竖井树并回填；返回 nothing_to_reset 表示当前没有可回填的井，属正常结果，不要再重复 reset，直接开新矿点或换目标。",
    },
    "villager_window_view": {
        "id": "villager_window_view",
        "category": "api_mechanic",
        "keywords": ["villager", "村民", "window_view", "交易", "stalled", "no_window", "mc_skill_trade"],
        "rule": "mc_window_view(entity_id) 要求身体与村民之间无实体碰撞/无方块遮挡：若返回 stalled 或 no_window，先侧移 1~2 格或 mc_move_to(range>=1.0) 重新贴近，再重开一次；同一村民连续 2 次 no_window 就换下一个村民（无业/睡觉的村民不会提供交易）。成交后立刻停手，不要在窗口里反复翻页。",
    },
    "staircase_terrain_boundaries": {        "id": "staircase_terrain_boundaries",
        "category": "api_mechanic",
        "keywords": ["staircase", "阶梯", "missing_step_support", "fluid_or_bedrock", "cave_or_drop_ahead", "换向", "垫脚"],
        "rule": "dig_staircase 的停止绝大多数是地形判定而非故障：missing_step_support 先在下一级下方放圆石/木板垫脚再继续；fluid_or_bedrock 直接换 90° 方向重开阶梯，不要原方向重试；cave_or_drop_ahead 先用 cobblestone 搭一格桥再下；movement_not_confirmed 说明站位未到，先把 range 调到 >=0.5 重新定位。同一方向连续失败 2 次就换方向，并记住该方向（本次运行内不要再选）。",
    },
    "interact_block_items": {
        "id": "interact_block_items",
        "category": "api_mechanic",
        "keywords": ["水桶", "锄头", "打火石", "种子", "need_block_target", "interact", "use_item", "种地", "out_of_reach_vertical", "装水", "舀岩浆"],
        "rule": "bucket、water_bucket、flint_and_steel、*_hoe、*_seeds、bone_meal 必须调用 mc_interact(x, y, z, item=...) 对着方块坐标使用，不能用 mc_use_item！交互距离约 <=4 格且必须能看到目标面：out_of_reach_vertical（y 差 6+）时先 mc_skill_tunnel/staircase 下到同层或 move_to 贴近目标 <=3 格再装水/舀岩浆，不要隔着 6~9 格垂直硬点。",
    },
    "negative_coord_floor": {
        "id": "negative_coord_floor",
        "category": "api_mechanic",
        "keywords": ["负坐标", "卡住", "碰撞箱", "floor", "unstick"],
        "rule": "Minecraft 方块索引采用 floor(x), floor(z) 向下取整：如 pos=(-3.3, 102, -5.3) 在 (-4, 102, -6) 而非 (-3, 102, -5)！身体宽 0.6 格，卡墙请直接调用 mc_skill_unstick。",
    },
    "water_and_oxygen": {
        "id": "water_and_oxygen",
        "category": "api_mechanic",
        "keywords": ["氧气", "oxygen", "水", "溺水", "in_water", "深海", "deep_ocean", "潜水"],
        "rule": "仅当 status.in_water=true 或 submerged=true 时才存在溺水风险（1.21 满氧气=20）；干燥地面上 oxygen 波动切勿误判成水坑！深潜前先确认上方 <=5 格有可呼吸气穴/岸边，氧气 <8 立即上浮或换气泡柱；离水后先补食物再继续。",
    },
    "nether_respawn_anchor": {
        "id": "nether_respawn_anchor",
        "category": "api_mechanic",
        "keywords": ["重生锚", "respawn_anchor", "下界重生", "死亡回场", "nether_death", "萤石"],
        "rule": "下界死亡默认被送回主世界出生点（背包全失），所以进下界前必须在安全落脚点放 respawn_anchor 并用 4 个萤石充能，再对其 mc_interact 激活；重生锚仅下界有效、主世界/末地放置会爆炸。无锚时优先保命回传送门，不要在岩浆海/堡垒平台死磕。",
    },
    "nether_structure_safety": {
        "id": "nether_structure_safety",
        "category": "api_mechanic",
        "keywords": ["堡垒", "要塞", "bastion", "fortress", "烈焰人", "blaze", "猪灵", "piglin", "岩浆"],
        "rule": "要塞/堡垒内部常跨岩浆海并有多层落差：垂直移动用 mc_skill_tunnel/staircase 逐格垫脚，不要直接 mc_move_to 带 y；遇到烈焰人刷怪笼先用弓箭/盾消耗，背包常备 8+ 黑曜石与打火石以便就地搭安全屋。",
    },
    "nether_mining_targets": {
        "id": "nether_mining_targets",
        "category": "api_mechanic",
        "keywords": ["下界挖矿", "mine_dfs", "ancient_debris", "远古残骸", "下界石英", "nether_quartz", "钻石", "diamond", "维度"],
        "rule": "下界可挖目标只有 netherrack / nether_quartz_ore / nether_gold_ore / gold_ore / blackstone / ancient_debris（Y8-22）；diamond_ore、deepslate_diamond_ore、铁/铜矿等只存在于主世界，在下界调用 mine_dfs(target='diamond') 必然空挖，禁止此操作。要下界合金就先挖 ancient_debris 再回主世界冶炼。",
    },
    "drowned_trident": {
        "id": "drowned_trident",
        "category": "mob",
        "keywords": ["溺尸", "drowned", "三叉戟", "trident", "throw_trident", "抖包袱"],
        "rule": "trident(三叉戟)无法合成！仅在河流/海洋中刷新的手持三叉戟溺尸(drowned)死亡时有极低概率掉落（无抢夺约 1.275%）。内陆或无三叉戟时切勿死磕 adventure/throw_trident。",
    },
    "glow_squid": {
        "id": "glow_squid",
        "category": "mob",
        "keywords": ["发光鱿鱼", "glow_squid", "发光墨囊", "glow_ink_sac", "make_a_sign_glow", "眼前一亮"],
        "rule": "刷新于地下黑暗水域(Y < 30)；击杀掉落 glow_ink_sac，对地上已放置的告示牌调用 mc_interact(x,y,z,item='glow_ink_sac') 即可解锁 husbandry/make_a_sign_glow(30分)。",
    },
}

# First stone pickaxe lesson for the bare endurance scene.
BARE_STONE_BOOTSTRAP_TASK = (
    "先用 mc_inventory 核对圆石、木棍、木板和已有镐，用 mc_status 核对当前站位。"
    "首把石镐只要 3 圆石、2 木棍与可用工作台。材料已齐就直接 mc_skill_craft_gear(item='stone_pickaxe', count=1, equip_slot='hand')。"
    "已有可用木镐时直接用它采缺的圆石。只有缺圆石且没有可用镐才制作 wooden_pickaxe。"
    "从零做木镐且同时缺工作台、木棍时，先凑齐 9 块木板，只有原木就准备至少 3 根。已有台或木棍时只补实际缺口。"
    "水中先找干地上岸。人在地下缺镐又缺木时，已有安全原井路线则先用 mc_skill_mine_dfs(action='return_collar') 沿原路回撤取木。"
    "无镐时优先走已确认的通路。到地表只补首镐缺的木板、木棍或工作台。"
    "回到安全地表后，旧工作台若有高差或已寻路失败，优先用现有木板或就近采一个可达原木，"
    "凑齐 4 块木板就地做工作台。确认能使用工作台后再重试合成镐。"
    "缺圆石时扫描 16 格内可达的露出 stone、cobblestone。"
    "有可采露石时用 mc_skill_mine_blocks(block_types=['stone','cobblestone'], count=<圆石缺口>, radius=16) 采入。"
    "砍木或采石若报 no_drops_collected，而 nearby_drops 确认 6 格内有安全可达的目标，"
    "用 mc_skill_collect_drops(radius=6, item_types=['cobblestone']) 拾圆石，原木则按回执中的实际物品 ID 过滤。"
    "核对实包，未入包时换可达作业面。"
    "仍缺圆石且 16 格内无可达露石时，在干燥且有支撑的落脚点运行 mc_skill_staircase(vertical='down', steps=6, stop_on_ore=False)，"
    "穿过表土后停在露石处采圆石。先核对阶梯回执；缺支撑时用有支撑面的垫块或换一个安全方向，"
    "见水、岩浆或落差时换方向。保留可回走的阶梯。"
    "首镐进包并装备后即完成石器准备。已有余料才就地补第二把石镐或熔炉，余下准备可在铁器课继续。"
)


# First iron pickaxe lesson for the bare endurance scene.
BARE_IRON_BOOTSTRAP_TASK = (
    "先用 mc_inventory 盘点实包。已有 3 铁锭、2 木棍和可用工作台时，"
    "在安全位直接调用 mc_skill_craft_gear(item='iron_pickaxe', equip_slot='hand')，核对铁镐在主手。"
    "铁锭已够就只补实际缺的木棍或工作台，跳过找炉、采铁和熔炼。"
    "在安全地表遇到旧工作台不可达时，优先就近补足 4 块木板做台，不反复走同一路线。"
    "第 1 晚留在 Y=16 铁层安全发育，夜里无甲时先留在井下。"
    "准备下探前，再用 mc_inventory 核对随身工作台或留给台子的 4 块木板、便携熔炉或 8 圆石，以及足以烧三份粗铁的燃料。"
    "一块煤或木炭足以烧三份粗铁。只用木板烧时，先留出台料和两根木棍，再准备至少两块同种余板。"
    "台炉放下或用过后重新盘点，地表已放置的台炉不能算随身。先留给铁镐两根木棍，再找燃料。"
    "开长井时准备可用的备用石镐，并保留沿原井步行回撤的通路。"
    "从安全地表开长井或预计井下要续造石镐时，离开木源前再留两根备用木棍。"
    "四根木棍里两根给首把铁镐，两根给一次石镐续造。也可把备用两根留作两块可制棍的木板，另备台料和燃料。"
    "已有足够铁料时就地处理并优先制首镐，跳过井下续镐备料。"
    "确实缺木棍、炉台或燃料才在可达处补最小缺口，已有木板可直接用。"
    "石器课若只做了第一把石镐，先在已露出的石层补第二把，需要炉子时留 8 圆石。"
    "有 HUD 或记忆证实的近处储物箱，才去取备用铁镐、铁锭。"
    "先核对实包的 iron_ingot、raw_iron、iron_block 和燃料。首把铁镐只需 3 铁锭、2 木棍和工作台。"
    "铁锭仍不足且备料刚熔炼过但未给炉坐标时，用 mc_find_blocks(types=['furnace'], radius=8) 查一次近处可安全接近的炉。"
    "有实际坐标的近处可用熔炉时，用 mc_window_view(x=..., y=..., z=...) 读产物和进度。"
    "铁锭就绪后对同一炉调用 mc_window_act(x=..., y=..., z=..., ops=[{'op':'take','from':'output'}])，"
    "核对实包，炉里同批原料若仍在烧，优先在安全处等它烧完，不另开井。"
    "需要补锭且包里有铁块时，先调用 mc_craft(item='iron_ingot', count=9) 拆一块并核对入包。"
    "仅铁锭加粗铁仍不足 3 时才继续采铁。就近优先采暴露铁矿，铁器课开新井要用 DFS，"
    "铁料已齐但当前无安全炉台时，已有井口路线就先用 mc_skill_mine_dfs(action='return_collar') 沿原井回台炉；"
    "缺镐时也优先走已确认的通路。需要下井或找矿时调用 "
    "mc_skill_mine_dfs(action='explore', target='iron', target_y=16, max_duration_s=90)，"
    "goal_count 只填 3 减去当前铁锭和粗铁后的正数缺口。每片结束重查实包，"
    "即使 ok=false 或 movement_not_confirmed 也核对 gained.raw_iron。"
    "续造石镐前先看剩余木棍和镐耐久。若续造会耗尽首把铁镐的两根木棍，先用留存木板合成一批木棍；"
    "确实缺料且仍需续镐时，从已确认安全的通道回可达木源补缺。"
    "采铁若报 no_drops_collected，而 nearby_drops 确认 6 格内有沿已有安全通道可达的粗铁，"
    "用 mc_skill_collect_drops(radius=6, item_types=['raw_iron']) 拾取并核对实包。未入包就换作业面。"
    "铁原料齐后为取货和制镐留足本集时间。铁锭还不足时，先找安全站位并核对燃料。"
    "附近未找到现炉时，随身有熔炉，或有可用工作台与 8 圆石，就在干燥稳固、有安全侧龛的位置调用 mc_skill_smelt，按首镐缺锭数处理。"
    "核对实际放炉和取货。回执若确认侧龛或放炉不安全，保留铁料，沿已确认原井返回可使用的炉。"
    "背包已满时，在安全处先查空槽。有已知安全箱就存明确多余的物品；否则可用 mc_drop 处理无需留用的普通杂料。"
    "保留镐、炉台、铁料、木料和燃料，核实已腾出整槽再继续熔炼与合成。"
    "DFS 后点炉前重读实包，留足制铁镐的 2 根木棍。木料兼作燃料时，先补缺的木棍并留足做台的木板，再用余料烧铁。"
    "缺燃料先补燃料，再调用 mc_skill_smelt，input_item 填 raw_iron，count 填所缺铁锭数。"
    "剩余时间和铁料充足时，就地用余铁做盾与铁甲。站位不安全或剩余时间不足时保留已有材料，下集优先制镐。"
)


BARE_IRON_STICK_RESERVE_HINT = (
    "可用石级镐仍在包，首把铁镐的铁料已齐。保留两根木棍，够三锭就合铁镐。"
    "还缺铁锭时先查原炉取货、拆铁块或按缺口熔炼。"
    "需要备镐时先用木板补木棍，或沿安全通道补木。"
)


# Exact, minimum-cost execution playbooks keyed by canonical advancement ID.
ADVANCEMENT_PLAYBOOKS: dict[str, dict[str, Any]] = {
    "minecraft:story/root": {
        "difficulty": "easy",
        "how_to": "获得crafting_table（工作台）即触发，无需打开。",
    },
    "minecraft:story/mine_stone": {
        "difficulty": "easy",
        "how_to": "木镐挖stone得cobblestone入包即触发。",
    },
    "minecraft:story/upgrade_tools": {
        "difficulty": "easy",
        "how_to": "在工作台旁调用 mc_skill_craft_gear('stone_pickaxe')。",
    },
    "minecraft:story/smelt_iron": {
        "difficulty": "easy",
        "how_to": (
            "将 iron_ingot 收入背包后查进度。优先把已有 iron_block 用 mc_craft(item='iron_ingot', count=9) 拆成 9 铁锭，"
            "或在熔炉烧已有 raw_iron 并取出。两种来源都缺时，用石镐采 iron_ore 获得粗铁。"
        ),
    },
    "minecraft:story/iron_tools": {
        "difficulty": "easy",
        "how_to": (
            "铁镐要 3 铁锭、2 木棍和工作台。缺锭时优先把已有 iron_block 拆成 9 铁锭；只有粗铁时，"
            "用 mc_skill_smelt(input_item='raw_iron', count=3) 按缺口熔炼，核对铁锭已从炉里取出。"
            "材料齐后调用 mc_skill_craft_gear(item='iron_pickaxe', equip_slot='hand')，并查看手持物确认已装备。"
        ),
    },
    "minecraft:story/obtain_armor": {
        "difficulty": "easy",
        "how_to": "4铁锭合iron_boots或5铁锭合iron_helmet并穿戴。",
    },
    "minecraft:story/lava_bucket": {
        "difficulty": "medium",
        "how_to": "持bucket对静止岩浆源右键装成lava_bucket。",
    },
    "minecraft:story/deflect_arrow": {
        "difficulty": "medium",
        "how_to": "副手shield，面向骷髅举盾格挡一发箭。",
    },
    "minecraft:story/form_obsidian": {
        "difficulty": "medium",
        "how_to": MOBS_AND_MECHANICS["obsidian_cast"]["rule"],
    },
    "minecraft:story/shiny_gear": {
        "difficulty": "medium",
        "how_to": RECIPES_1_21["diamond_boots"]["notes"],
    },
    "minecraft:story/enchant_item": {
        "difficulty": "hard",
        "how_to": MOBS_AND_MECHANICS["enchanting_options"]["rule"],
    },
    "minecraft:story/enter_the_nether": {
        "difficulty": "hard",
        "how_to": "黑曜石门框用flint_and_steel点燃后走入。",
    },
    "minecraft:husbandry/root": {
        "difficulty": "easy",
        "how_to": "吃下任意食物（蛋糕除外）即触发。",
    },
    "minecraft:husbandry/plant_seed": {
        "difficulty": "easy",
        "how_to": "锄头锄地成farmland，再持wheat_seeds右键播种。",
    },
    "minecraft:husbandry/breed_an_animal": {
        "difficulty": "easy",
        "how_to": "两只同种动物各喂一次：牛/羊用wheat，鸡用wheat_seeds。",
    },
    "minecraft:husbandry/fishy_business": {
        "difficulty": "medium",
        "how_to": "持fishing_rod对开阔水域使用，钓上1条鱼。",
    },
    "minecraft:husbandry/tame_an_animal": {
        "difficulty": "medium",
        "how_to": "用 bone 喂野生狼或用生鱼喂野生猫，直到驯服成功。",
    },
    "minecraft:husbandry/obtain_netherite_hoe": {
        "difficulty": "hard",
        "how_to": "需钻石锄 + 下界合金锭 + 锻造模板在锻造台升级。",
    },
    "minecraft:adventure/root": {
        "difficulty": "easy",
        "how_to": "击杀任意生物或受到攻击后再击中生物即可触发。",
    },
    "minecraft:adventure/sleep_in_bed": {
        "difficulty": "easy",
        "how_to": "放置任意床并用 mc_skill_bind_bed(x,y,z) 右键绑定重生点，夜间即入睡并解锁。",
    },
    "minecraft:adventure/kill_a_mob": {
        "difficulty": "easy",
        "how_to": "持剑+副手盾，击杀单只僵尸/蜘蛛等敌对生物。",
    },
    "minecraft:adventure/shoot_arrow": {
        "difficulty": "medium",
        "how_to": "持bow+arrow，用mc_shoot命中任意生物。",
    },
    "minecraft:adventure/trade": {
        "difficulty": "medium",
        "how_to": "与村民/流浪商人完成一次绿宝石交易。",
    },
    "minecraft:adventure/craft_a_decorated_pot": {
        "difficulty": "medium",
        "how_to": "烧黏土得 4 个 brick，3x3 合成饰纹陶罐(decorated_pot)。",
    },
    "minecraft:adventure/brush_armadillo": {
        "difficulty": "medium",
        "how_to": "持brush对犰狳右键，刷下armadillo_scute。",
    },
    "minecraft:adventure/throw_trident": {
        "difficulty": "hard",
        "how_to": "击杀手持三叉戟的溺尸获trident，再用mc_shoot命中生物。",
    },
    "minecraft:adventure/arbalistic": {
        "difficulty": "hard",
        "how_to": "穿透IV弩一箭贯穿击杀5个生物。",
    },
    "minecraft:story/cure_zombie_villager": {
        "difficulty": "hard",
        "how_to": "水瓶+发酵蛛眼酿弱化药水，喷僵尸村民后喂金苹果，等3-5分钟。",
    },
    "minecraft:story/enter_the_end": {
        "difficulty": "hard",
        "how_to": "集12个末影之眼嵌入要塞传送门框，跳入传送门。",
    },
    "minecraft:story/follow_ender_eye": {
        "difficulty": "hard",
        "how_to": "投出末影之眼并跟随其飞行方向，找到要塞即触发。",
    },
    "minecraft:story/mine_diamond": {
        "difficulty": "medium",
        "how_to": "铁镐及以上挖diamond_ore/deepslate_diamond_ore，钻石入包即解锁。",
    },
    "minecraft:nether/all_effects": {
        "difficulty": "hard",
        "how_to": "同一时刻叠满全部状态效果（含1.21新效果），需药水/信标/生物配合。",
    },
    "minecraft:nether/all_potions": {
        "difficulty": "hard",
        "how_to": "同一时刻拥有全部药水效果；1.21含蛀蚀/渗浆/织网/风爆。",
    },
    "minecraft:nether/create_full_beacon": {
        "difficulty": "hard",
        "how_to": "4层矿物块金字塔(164块)上放信标，先击杀凋灵取nether_star。",
    },
    "minecraft:nether/netherite_armor": {
        "difficulty": "hard",
        "how_to": "锻造台用下界合金升级模板+下界合金锭升级4件钻石甲并穿戴。",
    },
    "minecraft:nether/summon_wither": {
        "difficulty": "hard",
        "how_to": "灵魂沙摆T形4块，上方放3个凋灵骷髅头召唤凋灵。",
    },
    "minecraft:nether/uneasy_alliance": {
        "difficulty": "hard",
        "how_to": "用栓绳/钓鱼竿把恶魂引过下界传送门到主世界后击杀。",
    },
    "minecraft:nether/create_beacon": {
        "difficulty": "hard",
        "how_to": "5玻璃+3黑曜石+nether_star合beacon，放在矿物块底座上激活。",
    },
    "minecraft:nether/get_wither_skull": {
        "difficulty": "hard",
        "how_to": "在下界要塞击杀凋灵骷髅，拾取wither_skeleton_skull。",
    },
    "minecraft:nether/obtain_ancient_debris": {
        "difficulty": "hard",
        "how_to": (
            "在下界确认脚下有支撑，持钻石镐或下界合金镐，调用 "
            "mc_skill_mine_dfs(action='explore', target='ancient_debris', target_y=15, goal_count=1, max_duration_s=90)。"
            "场景入场的短效火抗只保护开局。长程下探按常态岩浆风险规划，留出有支撑的干燥退路。"
            "沿同一可用井续挖，遇流体、落差或井耗尽时按回执走已有安全回路，换已确认干燥的入口。"
            "出岩浆后若仍着火或低血，先停采，沿已确认的安全通路退到实体掩护下。状态恢复后再续挖。"
            "上梯可用于撤离，短横向通道只用于脱险或清障。每片核对实际入包 ancient_debris 和官方进度。"
        ),
    },
    "minecraft:nether/ride_strider_in_overworld_lava": {
        "difficulty": "hard",
        "how_to": "给炽足兽装鞍，在主世界≥50格岩浆湖上骑乘行走。",
    },
    "minecraft:nether/charge_respawn_anchor": {
        "difficulty": "medium",
        "how_to": "放下respawn_anchor后连续用4个萤石右键充能至满。",
    },
    "minecraft:nether/explore_nether": {
        "difficulty": "medium",
        "how_to": "走访下界5种群系：荒地/灵魂沙峡谷/绯红森林/诡异森林/玄武岩三角洲。",
    },
    "minecraft:nether/find_bastion": {
        "difficulty": "medium",
        "how_to": "在下界探索找到bastion_remnant（堡垒遗迹）即触发。",
    },
    "minecraft:nether/find_fortress": {
        "difficulty": "medium",
        "how_to": "在下界探索找到nether_fortress（下界要塞）即触发。",
    },
    "minecraft:nether/loot_bastion": {
        "difficulty": "medium",
        "how_to": "在堡垒遗迹打开任意战利品箱（金块区/疣猪兽棚等）。",
    },
    "minecraft:nether/obtain_blaze_rod": {
        "difficulty": "medium",
        "how_to": "在下界要塞击杀烈焰人，拾取blaze_rod。",
    },
    "minecraft:nether/ride_strider": {
        "difficulty": "medium",
        "how_to": "给炽足兽装鞍后骑上，在岩浆表面行走一段距离。",
    },
    "minecraft:nether/brew_potion": {
        "difficulty": "medium",
        "how_to": (
            "用 mc_interact(item='glass_bottle', x=..., y=..., z=...) 对 level=0 水源装水，"
            "确认 glass_bottle 消耗和 potion 入包。用 mc_skill_brew(bottles=[{'item':'potion','potion':'water','count':1}], "
            "ingredient_item='nether_wart', fuel_item='blaze_powder', wait=True) 配制粗制药水。"
            "brew_time_left=0 后用 mc_window_act(block='brewing_stand', ops=[{'op':'take','from':'bottles','count':1}]) 取回药水触发成就。"
        ),
    },
    "minecraft:nether/obtain_crying_obsidian": {
        "difficulty": "medium",
        "how_to": "用钻石镐挖crying_obsidian（堡垒遗迹/废弃传送门常见）。",
    },
    "minecraft:nether/distract_piglin": {
        "difficulty": "easy",
        "how_to": "把金锭或金装备丢给猪灵，使其分心去拾取。",
    },
    "minecraft:end/elytra": {
        "difficulty": "hard",
        "how_to": "经末地折跃门到末地船，取物品框里的elytra并穿上滑翔。",
    },
    "minecraft:end/find_end_city": {
        "difficulty": "hard",
        "how_to": "用末影珍珠穿过末地折跃门到外岛，找到end_city。",
    },
    "minecraft:end/levitate": {
        "difficulty": "hard",
        "how_to": "被潜影贝子弹命中，获得漂浮(levitation)效果即触发。",
    },
    "minecraft:end/enter_end_gateway": {
        "difficulty": "medium",
        "how_to": "把末影珍珠投入末地折跃门，传送至外岛。",
    },
    "minecraft:adventure/hero_of_the_village": {
        "difficulty": "hard",
        "how_to": "带不祥之兆进村触发袭击，杀光劫掠者守住村庄。",
    },
    "minecraft:adventure/revaulting": {
        "difficulty": "hard",
        "how_to": "试炼密室用不祥之瓶触发不祥试炼，以不祥试炼钥匙开不祥宝库。",
    },
    "minecraft:adventure/totem_of_undying": {
        "difficulty": "hard",
        "how_to": "副手持totem_of_undying，受致命伤时图腾触发复活。",
    },
    "minecraft:adventure/trade_at_world_height": {
        "difficulty": "hard",
        "how_to": "把村民运到Y≥320的世界最高处，完成一次交易。",
    },
    "minecraft:adventure/two_birds_one_arrow": {
        "difficulty": "hard",
        "how_to": "用带穿透附魔的弩一箭射杀两只幻翼。",
    },
    "minecraft:adventure/craft_decorated_pot_using_only_sherds": {
        "difficulty": "medium",
        "how_to": "只用4个陶片（不放红砖）在工作台合成decorated_pot。",
    },
    "minecraft:adventure/heart_transplanter": {
        "difficulty": "medium",
        "how_to": "在两段pale_oak_log之间按正确朝向放置creaking_heart。",
    },
    "minecraft:adventure/kill_mob_near_sculk_catalyst": {
        "difficulty": "medium",
        "how_to": "在sculk_catalyst周围8格内击杀一只生物。",
    },
    "minecraft:adventure/play_jukebox_in_meadows": {
        "difficulty": "medium",
        "how_to": "在草甸(meadow)群系放置jukebox并放入唱片播放。",
    },
    "minecraft:adventure/sniper_duel": {
        "difficulty": "medium",
        "how_to": "用弓在至少50格外射杀一只骷髅（水平距离）。",
    },
    "minecraft:adventure/summon_iron_golem": {
        "difficulty": "medium",
        "how_to": "4个铁块摆T形，顶部放carved_pumpkin召唤iron_golem。",
    },
    "minecraft:adventure/trim_with_any_armor_pattern": {
        "difficulty": "medium",
        "how_to": "锻造台用任意盔甲纹饰模板+材料给盔甲打上纹饰。",
    },
    "minecraft:adventure/under_lock_and_key": {
        "difficulty": "medium",
        "how_to": "在试炼密室用trial_key开启普通vault（宝库）。",
    },
    "minecraft:adventure/voluntary_exile": {
        "difficulty": "medium",
        "how_to": "击杀头顶灾厄旗帜的pillager captain（袭击队长）。",
    },
    "minecraft:adventure/who_needs_rockets": {
        "difficulty": "medium",
        "how_to": "用wind_charge炸自己，向上弹射至少8格。",
    },
    "minecraft:adventure/avoid_vibration": {
        "difficulty": "medium",
        "how_to": "潜行靠近sculk_sensor且不触发它（Sneak 100）。",
    },
    "minecraft:adventure/bullseye": {
        "difficulty": "medium",
        "how_to": "在至少30格外用箭命中target方块红心。",
    },
    "minecraft:adventure/crafters_crafting_crafters": {
        "difficulty": "medium",
        "how_to": "给已放好的crafter红石信号，让它合成另一个crafter。",
    },
    "minecraft:adventure/lighten_up": {
        "difficulty": "medium",
        "how_to": "用斧右键氧化铜灯(copper_bulb)，刮除氧化使其变亮。",
    },
    "minecraft:adventure/minecraft_trials_edition": {
        "difficulty": "medium",
        "how_to": "进入trial_chamber（试炼密室）即触发。",
    },
    "minecraft:adventure/ol_betsy": {
        "difficulty": "medium",
        "how_to": "用crossbow射出至少一支箭。",
    },
    "minecraft:adventure/read_power_of_chiseled_bookshelf": {
        "difficulty": "medium",
        "how_to": "把comparator贴在chiseled_bookshelf侧面读取信号。",
    },
    "minecraft:adventure/salvage_sherd": {
        "difficulty": "medium",
        "how_to": "用brush刷可疑沙/砾石，获得任意pottery_sherd。",
    },
    "minecraft:adventure/spyglass_at_ghast": {
        "difficulty": "medium",
        "how_to": "手持spyglass对准恶魂(ghast)观察。",
    },
    "minecraft:adventure/spyglass_at_parrot": {
        "difficulty": "medium",
        "how_to": "手持spyglass对准鹦鹉(parrot)观察。",
    },
    "minecraft:adventure/use_lodestone": {
        "difficulty": "medium",
        "how_to": "放置lodestone后，持compass对其右键绑定。",
    },
    "minecraft:adventure/walk_on_powder_snow_with_leather_boots": {
        "difficulty": "medium",
        "how_to": "穿leather_boots在powder_snow上行走而不陷入。",
    },
    "minecraft:adventure/whos_the_pillager_now": {
        "difficulty": "medium",
        "how_to": "用crossbow射杀一名pillager。",
    },
    "minecraft:husbandry/feed_snifflet": {
        "difficulty": "hard",
        "how_to": "手持torchflower_seeds右键喂幼年嗅探兽(snifflet)。",
    },
    "minecraft:husbandry/froglights": {
        "difficulty": "hard",
        "how_to": "背包同时持有ochre/verdant/pearlescent三种froglight。",
    },
    "minecraft:husbandry/leash_all_frog_variants": {
        "difficulty": "hard",
        "how_to": "分别用lead拴过温/冷/暖三种青蛙（不需同时）。",
    },
    "minecraft:husbandry/allay_deliver_cake_to_note_block": {
        "difficulty": "medium",
        "how_to": "给allay蛋糕，再在note_block旁让它把蛋糕丢下。",
    },
    "minecraft:husbandry/allay_deliver_item_to_player": {
        "difficulty": "medium",
        "how_to": "给allay物品，让它把拾到的同类物品丢回给你。",
    },
    "minecraft:husbandry/axolotl_in_a_bucket": {
        "difficulty": "medium",
        "how_to": "用水桶右键美西螈，得到bucket_of_axolotl。",
    },
    "minecraft:husbandry/kill_axolotl_target": {
        "difficulty": "medium",
        "how_to": "与美西螈一起攻击并击杀一只敌对生物。",
    },
    "minecraft:husbandry/make_a_sign_glow": {
        "difficulty": "medium",
        "how_to": "放置告示牌后持glow_ink_sac右键使其发光。",
    },
    "minecraft:husbandry/obtain_sniffer_egg": {
        "difficulty": "medium",
        "how_to": "在暖水海底废墟刷suspicious_sand，刷出sniffer_egg。",
    },
    "minecraft:husbandry/plant_any_sniffer_seed": {
        "difficulty": "medium",
        "how_to": "在耕地上种下torchflower_seeds或pitcher_pod。",
    },
    "minecraft:husbandry/remove_wolf_armor": {
        "difficulty": "medium",
        "how_to": "对穿着wolf_armor的狼用shears取下护甲。",
    },
    "minecraft:husbandry/repair_wolf_armor": {
        "difficulty": "medium",
        "how_to": "对穿受损wolf_armor的狼连续用armadillo_scute右键至满。",
    },
    "minecraft:husbandry/ride_a_boat_with_a_goat": {
        "difficulty": "medium",
        "how_to": "把山羊引入船中，然后坐进同一条船。",
    },
    "minecraft:husbandry/silk_touch_nest": {
        "difficulty": "medium",
        "how_to": "用精准采集镐挖下含3只蜜蜂的bee_nest/beehive。",
    },
    "minecraft:husbandry/tadpole_in_a_bucket": {
        "difficulty": "medium",
        "how_to": "用水桶右键蝌蚪，得到bucket_of_tadpole。",
    },
    "minecraft:husbandry/place_dried_ghast_in_water": {
        "difficulty": "medium",
        "how_to": "把dried_ghast方块放入或浸入水中。",
    },
    "minecraft:husbandry/safely_harvest_honey": {
        "difficulty": "medium",
        "how_to": "蜂巢下点campfire，再用glass_bottle右键取蜂蜜。",
    },
    "minecraft:husbandry/tactical_fishing": {
        "difficulty": "medium",
        "how_to": "用水桶右键任意鱼，直接装进桶里。",
    },
    "minecraft:husbandry/wax_on": {
        "difficulty": "medium",
        "how_to": "手持honeycomb右键铜块上蜡。",
    },
    "minecraft:husbandry/wax_off": {
        "difficulty": "easy",
        "how_to": "用斧右键已上蜡的铜块，刮掉蜡层。",
    },
}
