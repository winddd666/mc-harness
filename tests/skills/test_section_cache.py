"""Unit tests for 16x16x16 `/get_section` RLE cache and graceful pre-v1.3.26 fallback."""

from __future__ import annotations

from typing import Any

from mc_agent.skills.section_cache import SectionCache, decode_section_blocks, get_section_cache


class _FakeSectionBot:
    supports_get_section = True

    def __init__(self, *, unsupported: bool = False) -> None:
        self.unsupported = unsupported
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call(self, endpoint: str, body: dict[str, Any], **_: Any) -> dict[str, Any]:
        self.calls.append((endpoint, body))
        if self.unsupported:
            raise RuntimeError("HTTP 404: Cannot POST /api/v1/get_section")
        # y=0 layer (dy=0, 256 blocks) = occluded, y=1 (dy=1, 256 blocks) = lava, rest (3584) = air
        return {
            "ok": True,
            "result": {
                "section": [body["cx"], body["cy"], body["cz"]],
                "origin": [body["cx"] * 16, body["cy"] * 16, body["cz"] * 16],
                "size": [16, 16, 16],
                "order": "yzx",
                "encoding": "rle",
                "palette": ["occluded", "minecraft:lava", "air"],
                "data": [[0, 256], [1, 256], [2, 3584]],
            },
        }


def test_decode_and_yzx_lookup_caches_single_rpc() -> None:
    bot = _FakeSectionBot()
    cache = get_section_cache(bot, ttl_s=5.0)
    # 3 queries inside the same 16x16x16 section -> only 1 /get_section RPC!
    assert cache.get_block_name(16, 0, 16, occluded_as="stone") == "stone"
    assert cache.get_block_name(17, 1, 18) == "lava"
    assert cache.get_block_name(31, 15, 31) == "air"
    assert len(bot.calls) == 1
    assert bot.calls[0][0] == "get_section"


def test_404_unsupported_disables_section_cache_cleanly() -> None:
    bot = _FakeSectionBot(unsupported=True)
    cache = SectionCache(bot)
    assert cache.get_block_name(0, 64, 0) is None
    assert cache.get_block_name(1, 64, 1) is None
    # Only probed once before marking unsupported
    assert len(bot.calls) == 1


def test_decode_rejects_malformed_rle() -> None:
    assert decode_section_blocks({"palette": ["air"], "encoding": "rle", "data": [[0, 100]]}) is None
