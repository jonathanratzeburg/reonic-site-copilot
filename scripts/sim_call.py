"""Rehearse a live call in text mode: the real prompt, tools and engine, with the
voice and camera left out. A scripted installer answers whatever item the agent
is on (some answers vague, one item impossible, then an early "I'm done").

    uv run python scripts/sim_call.py            # Spanish
    uv run python scripts/sim_call.py --lang en  # English

Uses the same LLM as the voice agent (LLM_* / GEMINI_API_KEY from .env).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import pathlib
import sys

import httpx

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
# The scripted replies below match our sample checklist; --reonic runs on Reonic's (the installer
# then only has generic answers, which still shows the follow-ups and the wrap-up).
if "--reonic" not in sys.argv:
    os.environ.setdefault("CHECKLIST_SCHEMA", str(ROOT / "data" / "schema.sample.json"))
os.environ.setdefault("VISITS_DB", ":memory:")

import main  # noqa: E402  (loads .env and maps the LLM settings)

logging.getLogger().setLevel(logging.WARNING)

# Installer replies per checklist item, used in order: the first answer to some
# items is vague or a refusal, to see whether the agent follows up.
REPLIES = {
    "es": {
        "interested_products": ["Quiere paneles solares, nada más."],
        "customer_priorities": ["Quiere ahorrar en la factura de la luz y que esté listo antes del verano."],
        "existing_systems": ["No, no tiene nada instalado todavía."],
        "electric_car": ["Mmm, a lo mejor, no sé.", "Dice que quiere comprar uno el año que viene."],
        "access_issues": ["No, el acceso está bien, las puertas son anchas."],
        "photo_access_path": ["Eso no lo puedo fotografiar ahora.",
                              "Porque el pasillo está lleno de cajas, el cliente se está mudando."],
        "roof_type": ["Es un tejado a dos aguas."],
        "roof_tile_type": ["Teja plana."],
        "roof_condition": ["Más o menos.", "Está bien, no veo daños ni tejas rotas."],
    },
    "en": {
        "interested_products": ["They only want solar panels."],
        "customer_priorities": ["They want a lower electricity bill and it done before summer."],
        "existing_systems": ["No, nothing installed yet."],
        "electric_car": ["Hmm, maybe, I don't know.", "He says he wants to buy one next year."],
        "access_issues": ["No, access is fine, the doors are wide."],
        "photo_access_path": ["I can't take that photo right now.",
                              "The hallway is full of boxes, the customer is moving out."],
        "roof_type": ["It's a gable roof."],
        "roof_tile_type": ["Flat tiles."],
        "roof_condition": ["More or less.", "It's fine, no damage or broken tiles."],
    },
}
DONE = {"es": "Bueno, ya terminé, me tengo que ir.", "en": "Okay, I'm done, I have to go."}
AFTER_DONE = {"es": "Vale, el resto lo revisa mi compañero mañana, hoy no hay tiempo.",
              "en": "Fine, my colleague checks the rest tomorrow, no time today."}
LANG_LINE = {"es": "Speak Spanish. Stay in Spanish unless the user clearly switches to another language.",
             "en": "Speak English. Stay in English unless the user clearly switches to another language."}


class Handle:
    def __init__(self, name, args):
        self.name, self.args, self.out = name, args, None

    async def send_json(self, data):
        self.out = data

    async def send_error(self, msg):
        self.out = {"error": msg}


async def chat(client, messages, tools):
    r = await client.post(
        os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"},
        json={"model": os.environ["LLM_MODEL"], "messages": messages, "tools": tools})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]


async def agent_turn(client, live, messages, tools, log):
    """Run the model until it says something (executing its tool calls)."""
    for _ in range(12):
        msg = await chat(client, messages, tools)
        calls = msg.get("tool_calls") or []
        messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
        if not calls:
            return msg.get("content") or ""
        for c in calls:
            args = json.loads(c["function"].get("arguments") or "{}")
            h = Handle(c["function"]["name"], args)
            await main._on_tool(live, h)
            log.append((h.name, args, h.out))
            short = {k: args[k] for k in args if k in ("item_id", "item_ids", "value", "reason", "after_item_id", "quote")}
            ok = "" if not isinstance(h.out, dict) else (
                " -> NOT recorded" if h.out.get("recorded") is False else " -> ok" if h.out.get("recorded") else "")
            print(f"      [tool] {h.name} {json.dumps(short, ensure_ascii=False)}{ok}")
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(h.out, ensure_ascii=False)})
    return ""


async def run(lang: str, max_turns: int) -> None:
    v = main._new_visit()
    first = main.engine.next_item(v)
    live = main.Live(sid="sim", visit=v, focus=first["item_id"] if first else None, lang=lang)
    v.language = lang
    tools = [{"type": "function", "function": {"name": n, "description": d, "parameters": p}}
             for n, d, p in main.TOOL_SPECS]
    messages = [{"role": "system", "content": main._prompt(live) + "\n" + LANG_LINE[lang]},
                {"role": "user", "content": "(call connected)"}]
    replies = {k: list(vs) for k, vs in REPLIES[lang].items()}
    log: list = []
    said_done = False
    async with httpx.AsyncClient(timeout=60) as client:
        for turn in range(max_turns):
            text = await agent_turn(client, live, messages, tools, log)
            print(f"AGENT: {text.strip()}")
            if said_done and not engine_open(v):
                break
            if turn == max_turns - 3 and not said_done:
                line, said_done = DONE[lang], True
            elif said_done:
                line = AFTER_DONE[lang]
            else:
                queue = replies.get(live.focus or "", [])
                line = queue.pop(0) if queue else DONE[lang]
                said_done = not queue and live.focus not in replies
            print(f"\nINSTALLER ({live.focus}): {line}")
            v.segments.append({"idx": len(v.segments), "speaker": "On site", "text": line, "source": "live", "lang": lang})
            messages.append({"role": "user", "content": line})

    c = main.engine.status_counts(v)
    print("\n=== checklist", json.dumps(c))
    for iid, r in v.result["items"].items():
        if r["status"] != "missing":
            ev = next((e for e in r["evidence"] if e.get("type") == "transcript"), {})
            print(f"  {iid}: {r['status']} = {main.engine._fmt(r['value'])!r}"
                  f"{'  | ' + r['note'] if r.get('note') else ''}"
                  f"{'  | quote: ' + ev['quote'] + ' -> ' + ev.get('translation', '') if ev else ''}")
    names = [n for n, _, _ in log]
    print("\n=== tools used:", {n: names.count(n) for n in dict.fromkeys(names)})


def engine_open(v) -> list:
    return main.engine.remaining(v)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default="es", choices=["en", "es"])
    ap.add_argument("--turns", type=int, default=14)
    ap.add_argument("--reonic", action="store_true", help="use Reonic's example checklist")
    a = ap.parse_args()
    asyncio.run(run(a.lang, a.turns))
