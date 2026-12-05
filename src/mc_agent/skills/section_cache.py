"""Client-side 16x16x16 `/get_section` RLE cache with transparent fallback for pre-v1.3.26 servers.

Matches `mc-agent-api >= v1.3.26` (`POST /get_section`):
- `order: "yzx"` -> `index = (dy << 8) | (dz << 4) | dx` (`dx, dy, dz in 0..15`)
- `encoding: "rle"` -> `data: [[palette_idx, run_len], ...]`
- Buried 6-side-opaque blocks are returned as `"occluded"` (anti-X-ray).
"""

from __future__ import annotations

import time
from typing import Any

_SECTION_SIZE = 4096
_CACHE_ATTR = "_mc_section_cache"


def decode_section_blocks(result: dict[str, Any]) -> tuple[str, ...] | None:
    """Decode a `/get_section` result dict (rle or flat) into a 4096-tuple of normalized block names."""
    palette_raw = result.get("palette")
    data = result.get("data")
    if not isinstance(palette_raw, list) or not isinstance(data, list):
        return None
    palette = [str(name or "air").removeprefix("minecraft:").strip().lower() for name in palette_raw]
    if not palette:
        return None
    encoding = str(result.get("encoding") or "rle").lower()
    out: list[str] = []
    if encoding == "flat":
        if len(data) != _SECTION_SIZE:
            return None
        for idx in data:
            if not isinstance(idx, int) or idx < 0 or idx >= len(palette):
                return None
            out.append(palette[idx])
        return tuple(out)
    # Default: RLE [[paletteIdx, runLen], ...]
    for pair in data:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            return None
        idx, run = pair[0], pair[1]
        if not isinstance(idx, int) or not isinstance(run, int) or run < 0 or idx < 0 or idx >= len(palette):
            return None
        out.extend([palette[idx]] * run)
        if len(out) > _SECTION_SIZE:
            return None
    if len(out) != _SECTION_SIZE:
        return None
    return tuple(out)


class SectionCache:
    """Short-TTL 16x16x16 exposed-voxel cache backed by `POST /get_section`."""

    def __init__(self, bot: Any, *, ttl_s: float = 1.5, max_sections: int = 32) -> None:
        self.bot = bot
        self.ttl_s = float(ttl_s)
        self.max_sections = int(max_sections)
        self._sections: dict[tuple[int, int, int], tuple[tuple[str, ...], float]] = {}
        self._unsupported: bool = False

    def invalidate(self, x: int | None = None, y: int | None = None, z: int | None = None) -> None:
        if x is None or y is None or z is None:
            self._sections.clear()
            return
        self._sections.pop((int(x) >> 4, int(y) >> 4, int(z) >> 4), None)

    def _fetch_section(self, cx: int, cy: int, cz: int, *, timeout_s: float = 0.5) -> tuple[str, ...] | None:
        if self._unsupported or not hasattr(self.bot, "call"):
            return None
        raw = getattr(self.bot, "raw_bot", self.bot)
        if not (getattr(raw, "base_url", None) or getattr(raw, "supports_get_section", False)):
            self._unsupported = True
            return None
        try:
            res = self.bot.call(
                "get_section",
                {"cx": cx, "cy": cy, "cz": cz, "encoding": "rle"},
                timeout_s=timeout_s,
                allow_reauth=False,
            )
        except Exception as exc:
            code = str(getattr(exc, "code", "") or "").lower()
            status = getattr(exc, "status_code", None)
            msg = str(exc).lower()
            if status == 404 or code in {"not_found", "unknown_endpoint", "unknown_api"} or "404" in msg or "unknown_api" in msg or "cannot post /api/v1/get_section" in msg:
                self._unsupported = True
            return None
        if not isinstance(res, dict):
            return None
        if res.get("ok") is False:
            err = res.get("error")
            code = str((err.get("code") if isinstance(err, dict) else err) or "").lower()
            if code in {"not_found", "unknown_endpoint", "unknown_api"}:
                self._unsupported = True
            return None
        payload = res.get("result") if isinstance(res.get("result"), dict) else res
        blocks = decode_section_blocks(payload)
        if blocks is None:
            return None
        now = time.monotonic()
        if len(self._sections) >= self.max_sections:
            oldest = min(self._sections.items(), key=lambda kv: kv[1][1])[0]
            self._sections.pop(oldest, None)
        self._sections[(cx, cy, cz)] = (blocks, now)
        return blocks

    def get_block_name(
        self,
        x: int,
        y: int,
        z: int,
        *,
        timeout_s: float = 0.45,
        occluded_as: str | None = "stone",
    ) -> str | None:
        """Return cached block name at (x, y, z), or None to signal caller should fall back to `get_block`."""
        if self._unsupported:
            return None
        ix, iy, iz = int(x), int(y), int(z)
        sec_key = (ix >> 4, iy >> 4, iz >> 4)
        now = time.monotonic()
        entry = self._sections.get(sec_key)
        if entry is not None and (now - entry[1]) <= self.ttl_s:
            blocks = entry[0]
        else:
            blocks = self._fetch_section(sec_key[0], sec_key[1], sec_key[2], timeout_s=timeout_s)
            if blocks is None:
                return None
        idx = ((iy & 15) << 8) | ((iz & 15) << 4) | (ix & 15)
        name = blocks[idx]
        if name == "occluded":
            return occluded_as
        return name


def get_section_cache(bot: Any, *, ttl_s: float = 1.5) -> SectionCache:
    """Return a shared `SectionCache` instance attached to `bot` (or session)."""
    cache = getattr(bot, _CACHE_ATTR, None)
    if isinstance(cache, SectionCache):
        return cache
    cache = SectionCache(bot, ttl_s=ttl_s)
    try:
        setattr(bot, _CACHE_ATTR, cache)
    except Exception:
        pass
    return cache
