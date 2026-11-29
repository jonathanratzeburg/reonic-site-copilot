"""Thin async wrapper around the Gemini API (google-genai) returning parsed JSON.

Tests swap the backend with `set_backend(fake)` so the pipeline runs offline.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
from typing import Awaitable, Callable

from PIL import Image, ImageOps

log = logging.getLogger("copilot.gemini")

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
FAST_MODEL = os.getenv("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite")
CONCURRENCY = int(os.getenv("GEMINI_CONCURRENCY", "8"))
MAX_EDGE = int(os.getenv("IMAGE_MAX_EDGE", "1600"))
MAX_IMAGE_BYTES = int(os.getenv("IMAGE_MAX_BYTES", str(20 * 1024 * 1024)))   # per uploaded file
MAX_IMAGE_PIXELS = int(os.getenv("IMAGE_MAX_PIXELS", str(60_000_000)))       # 60 MP: bigger than any phone
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS  # Pillow's own decompression-bomb guard, same limit

_sem = asyncio.Semaphore(CONCURRENCY)
_client = None

# backend(model, system, parts) -> raw text ; parts: list[str | ("image", bytes)]
Backend = Callable[[str, str, list], Awaitable[str]]
_backend: Backend | None = None


def set_backend(fn: Backend | None) -> None:
    global _backend
    _backend = fn


def available() -> bool:
    return _backend is not None or bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))


def prepare_image(data: bytes, max_edge: int = MAX_EDGE) -> bytes:
    """Downscale + re-encode as JPEG (also strips EXIF/odd formats like HEIC-as-PNG).

    Size and pixel count are checked from the header before anything is decoded, so an
    oversized upload or a decompression bomb is rejected cheaply (ValueError)."""
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"image larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
    try:
        img = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as exc:
        raise ValueError("image has too many pixels") from exc
    w, h = img.size
    if w * h > MAX_IMAGE_PIXELS:
        raise ValueError(f"image has too many pixels ({w}x{h})")
    img.draft("RGB", (max_edge, max_edge))  # JPEG: decode at reduced size, much less memory
    img = ImageOps.exif_transpose(img)      # honor phone camera EXIF rotation before stripping metadata
    img = img.convert("RGB")
    img.thumbnail((max_edge, max_edge))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _get_client():
    global _client
    if _client is None:
        from google import genai
        key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        _client = genai.Client(api_key=key)
    return _client


async def _gemini_backend(model: str, system: str, parts: list, response_schema: dict | None = None) -> str:
    from google.genai import types
    contents = []
    for p in parts:
        if isinstance(p, tuple) and p[0] == "image":
            contents.append(types.Part.from_bytes(data=p[1], mime_type="image/jpeg"))
        else:
            contents.append(str(p))
    cfg_kwargs = {
        "system_instruction": system,
        "response_mime_type": "application/json",
        "temperature": 0.2,
    }
    if response_schema is not None:
        cfg_kwargs["response_json_schema"] = response_schema
    try:
        resp = await _get_client().aio.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(**cfg_kwargs),
        )
    except Exception as exc:
        # Safety fallback if an older/custom model rejects JSON schema constraints
        if response_schema is not None and "schema" in str(exc).lower():
            log.warning("Gemini rejected response_json_schema (%s); retrying plain JSON", exc)
            cfg_kwargs.pop("response_json_schema", None)
            resp = await _get_client().aio.models.generate_content(
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
        else:
            raise
    return resp.text or ""


def parse_json(text: str):
    text = (text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}|\[.*\]", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


async def ask_json(system: str, parts: list, model: str | None = None, retries: int = 2,
                   response_schema: dict | None = None):
    """Run one structured call. `parts` mixes text and ("image", jpeg_bytes)."""
    last = None
    async with _sem:
        for attempt in range(retries + 1):
            try:
                if _backend is not None:
                    raw = await _backend(model or MODEL, system, parts)
                else:
                    raw = await _gemini_backend(model or MODEL, system, parts, response_schema=response_schema)
                return parse_json(raw)
            except Exception as exc:  # network, quota, malformed JSON
                last = exc
                log.warning("gemini call failed (attempt %d): %s", attempt + 1, exc)
                await asyncio.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Gemini call failed: {last}")
