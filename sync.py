#!/usr/bin/env python3
"""
Pulls Genshin showcase data from Enka.Network, merges all +20 artifacts
into a persistent local database, renders a compact HTML/JSON snapshot
for GitHub Pages, and auto-commits/pushes changes.
"""

import argparse
import hashlib
import html
import json
import os
import re
import subprocess
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

UID = "703458155"
MIN_LEVEL = 20
MIN_RARITY = 5
USER_AGENT = "genshin-local-vault-sync/1.1"
MULE_ONLY_NAMES: set[str] = set()

ROOT = Path(__file__).resolve().parent
CACHE_DIR = ROOT / ".cache"
LOG_PATH = CACHE_DIR / "sync.log"
DB_PATH = ROOT / "master_db.json"
DOCS_DIR = ROOT / "docs"
HTML_PATH = DOCS_DIR / "index.html"
JSON_PATH = DOCS_DIR / "artifacts.json"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ENKA_UID_URL = f"https://enka.network/api/uid/{UID}"
ENKA_LOC_URL = "https://raw.githubusercontent.com/EnkaNetwork/API-docs/master/store/loc.json"
ENKA_CHARS_URL = "https://raw.githubusercontent.com/EnkaNetwork/API-docs/master/store/characters.json"

SLOT_ORDER = ["Flower", "Plume", "Sands", "Goblet", "Circlet"]
SLOT_NAMES = {
    "EQUIP_BRACER": "Flower",
    "EQUIP_NECKLACE": "Plume",
    "EQUIP_SHOES": "Sands",
    "EQUIP_RING": "Goblet",
    "EQUIP_DRESS": "Circlet",
}
PROP_LABELS = {
    "FIGHT_PROP_HP": ("HP", False),
    "FIGHT_PROP_HP_PERCENT": ("HP%", True),
    "FIGHT_PROP_ATTACK": ("ATK", False),
    "FIGHT_PROP_ATTACK_PERCENT": ("ATK%", True),
    "FIGHT_PROP_DEFENSE": ("DEF", False),
    "FIGHT_PROP_DEFENSE_PERCENT": ("DEF%", True),
    "FIGHT_PROP_ELEMENT_MASTERY": ("EM", False),
    "FIGHT_PROP_CHARGE_EFFICIENCY": ("ER", True),
    "FIGHT_PROP_CRITICAL": ("CR", True),
    "FIGHT_PROP_CRITICAL_HURT": ("CD", True),
    "FIGHT_PROP_HEAL_ADD": ("HB%", True),
    "FIGHT_PROP_FIRE_ADD_HURT": ("Pyro%", True),
    "FIGHT_PROP_WATER_ADD_HURT": ("Hydro%", True),
    "FIGHT_PROP_ICE_ADD_HURT": ("Cryo%", True),
    "FIGHT_PROP_ELEC_ADD_HURT": ("Electro%", True),
    "FIGHT_PROP_WIND_ADD_HURT": ("Anemo%", True),
    "FIGHT_PROP_ROCK_ADD_HURT": ("Geo%", True),
    "FIGHT_PROP_GRASS_ADD_HURT": ("Dendro%", True),
    "FIGHT_PROP_PHYSICAL_ADD_HURT": ("Phys%", True),
}
CHAR_IDS = {
    "10000125": "Columbina",
    "10000148": "Alyosha",
    "10000149": "Anastasya",
}
SET_IDS = {
    "14004": "Maiden Beloved",
    "15001": "Gladiator's Finale",
    "15002": "Viridescent Venerer",
    "15003": "Wanderer's Troupe",
    "15017": "Tenacity of the Millelith",
    "15019": "Shimenawa's Reminiscence",
    "15020": "Emblem of Severed Fate",
    "15024": "Echoes of an Offering",
    "15025": "Deepwood Memories",
    "15026": "Gilded Dreams",
    "15031": "Marechaussee Hunter",
    "15032": "Golden Troupe",
    "15038": "Obsidian Codex",
    "15042": "Silken Moon's Serenade",
    "15043": "Aubade of Morningstar and Moon",
    "15044": "A Day Carved From Rising Winds",
    "15046": "Disenchantment in Deep Shadow",
}
WEAPON_ICONS = {
    "UI_EquipIcon_Pole_Narukami": "Engulfing Lightning",
    "UI_EquipIcon_Bow_Narukami": "Thundering Pulse",
    "UI_EquipIcon_Bow_Kirin": "Aqua Simulacra",
    "UI_EquipIcon_Sword_Regalis": "Splendor of Tranquil Waters",
    "UI_EquipIcon_Catalyst_Wheatley": "Cashflow Supervision",
    "UI_EquipIcon_Catalyst_Brisingamen": "Nocturne's Curtain Call",
    "UI_EquipIcon_Bow_Zephyrus": "Favonius Warbow",
    "UI_EquipIcon_Sword_Zephyrus": "Favonius Sword",
    "UI_EquipIcon_Pole_Zephyrus": "Favonius Lance",
    "UI_EquipIcon_Catalyst_Pulpfic": "Thrilling Tales",
    "UI_EquipIcon_Claymore_RadianceSword": "A Thousand Blazing Suns",
    "UI_EquipIcon_Claymore_Dvalin": "Skyward Pride",
    "UI_EquipIcon_Bow_Dvalin": "Skyward Harp",
    "UI_EquipIcon_Bow_Amos": "Amos' Bow",
    "UI_EquipIcon_Pole_Mori": "The Catch",
    "UI_EquipIcon_Sword_Fossil": "Sacrificial Sword",
    "UI_EquipIcon_Claymore_Maria": "Akuoumaru",
    "UI_EquipIcon_Claymore_MillenniaTuna": "Luxurious Sea-Lord",
    "UI_EquipIcon_Catalyst_SeeliesLute": "Etherlight Spindlelute",
}


def log(msg: str) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if LOG_PATH.exists() and LOG_PATH.stat().st_size > 200_000:
        LOG_PATH.write_text("", encoding="utf-8")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {msg}\n")
    print(f"[{ts}] {msg}")


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_meta(force_refresh: bool = False) -> tuple[dict, dict]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    loc_file = CACHE_DIR / "loc.json"
    chars_file = CACHE_DIR / "characters.json"

    def stale(p: Path) -> bool:
        return force_refresh or not p.exists() or (time.time() - p.stat().st_mtime > 7 * 86400)

    if stale(loc_file):
        loc_file.write_text(json.dumps(fetch_json(ENKA_LOC_URL)), encoding="utf-8")
    if stale(chars_file):
        chars_file.write_text(json.dumps(fetch_json(ENKA_CHARS_URL)), encoding="utf-8")

    loc_en = json.loads(loc_file.read_text(encoding="utf-8")).get("en", {})
    chars = json.loads(chars_file.read_text(encoding="utf-8"))
    return loc_en, chars


def extract_set_id(icon: str) -> str:
    m = re.search(r"(\d{5})", icon or "")
    return m.group(1) if m else (icon or "unknown")


def fmt_stat(prop_id: str, val: float | int) -> tuple[str, str]:
    label, is_pct = PROP_LABELS.get(prop_id, (prop_id.replace("FIGHT_PROP_", ""), False))
    if is_pct:
        return label, f"{val:.1f}%"
    return label, f"{int(round(val))}"


def artifact_id(set_id: str, slot: str, level: int, main_prop: str, main_val: float, subs: list[dict], roll_ids: list[int]) -> str:
    payload = {
        "setId": set_id,
        "slot": slot,
        "lvl": level,
        "main": [main_prop, round(float(main_val), 1)],
        "subs": sorted((s["prop"], round(float(s["val"]), 1)) for s in subs),
        "rolls": roll_ids,
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:12]


def parse_enka(data: dict, loc_en: dict, chars_meta: dict) -> tuple[list[dict], list[dict], bool]:
    showcase = []
    artifacts = []
    missing_hash = False
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    for avatar in data.get("avatarInfoList") or []:
        aid = str(avatar.get("avatarId", ""))
        name_hash = str((chars_meta.get(aid) or {}).get("NameTextMapHash", ""))
        char_name = loc_en.get(name_hash) or CHAR_IDS.get(aid)
        if not char_name:
            char_name = f"ID:{aid}"
            missing_hash = True

        lvl = avatar.get("propMap", {}).get("4001", {}).get("val", "?")
        cons = len(avatar.get("talentIdList") or [])
        weapon_str = "?"
        equipped = []

        for eq in avatar.get("equipList") or []:
            flat = eq.get("flat") or {}
            itype = flat.get("itemType")

            if itype == "ITEM_WEAPON":
                w = eq.get("weapon") or {}
                w_hash = str(flat.get("nameTextMapHash") or flat.get("nameTextHashMap") or "")
                w_icon = flat.get("icon", "")
                w_name = loc_en.get(w_hash) or WEAPON_ICONS.get(w_icon) or w_icon or "?"
                ref = next(iter((w.get("affixMap") or {}).values()), 0) + 1
                weapon_str = f"{w_name} R{ref} (Lv.{w.get('level', '?')})"
                continue

            if itype != "ITEM_RELIQUARY":
                continue

            rel = eq.get("reliquary") or {}
            level = int(rel.get("level", 1)) - 1
            rarity = int(flat.get("rankLevel", 0))
            slot = SLOT_NAMES.get(flat.get("equipType", ""), flat.get("equipType", "?"))
            set_id = extract_set_id(flat.get("icon", ""))
            set_hash = str(flat.get("setNameTextMapHash") or flat.get("setNameTextHashMap") or "")
            set_name = loc_en.get(set_hash) or SET_IDS.get(set_id) or f"Set {set_id}"

            main_raw = flat.get("reliquaryMainstat") or {}
            m_prop = main_raw.get("mainPropId", "?")
            m_val = main_raw.get("statValue", 0)
            m_label, m_fmt = fmt_stat(m_prop, m_val)

            subs = []
            cr = 0.0
            cd = 0.0
            for s in flat.get("reliquarySubstats") or []:
                sp = s.get("appendPropId", "?")
                sv = float(s.get("statValue", 0))
                sl, sf = fmt_stat(sp, sv)
                subs.append({"prop": sp, "label": sl, "val": sv, "fmt": sf})
                if sp == "FIGHT_PROP_CRITICAL":
                    cr = sv
                elif sp == "FIGHT_PROP_CRITICAL_HURT":
                    cd = sv

            cv = round(2 * cr + cd, 1)
            roll_ids = rel.get("appendPropIdList") or []
            art_id = artifact_id(set_id, slot, level, m_prop, m_val, subs, roll_ids)

            art_obj = {
                "id": art_id,
                "setId": set_id,
                "set": set_name,
                "slot": slot,
                "rarity": rarity,
                "level": level,
                "main": f"{m_label} {m_fmt}",
                "mainKey": m_label,
                "subs": [f"{s['label']} {s['fmt']}" for s in subs],
                "subsRaw": {s["label"]: round(s["val"], 2) for s in subs},
                "cv": cv,
                "rolls": len(roll_ids),
                "holder": char_name,
                "lastSeen": now_iso,
            }
            equipped.append(art_obj)

            if rarity >= MIN_RARITY and level >= MIN_LEVEL:
                if not MULE_ONLY_NAMES or char_name in MULE_ONLY_NAMES:
                    artifacts.append(art_obj)

        showcase.append({
            "name": char_name,
            "level": lvl,
            "cons": cons,
            "weapon": weapon_str,
            "artifacts": sorted(equipped, key=lambda a: SLOT_ORDER.index(a["slot"]) if a["slot"] in SLOT_ORDER else 99),
        })

    return showcase, artifacts, missing_hash


def load_db() -> dict:
    if DB_PATH.exists():
        return json.loads(DB_PATH.read_text(encoding="utf-8"))
    return {"uid": UID, "artifacts": {}, "showcase": []}


def merge_db(db: dict, showcase: list[dict], new_arts: list[dict]) -> int:
    live_chars = {c["name"] for c in showcase}
    live_ids = {a["id"] for a in new_arts}
    for art in db["artifacts"].values():
        if art.get("holder") in live_chars and art["id"] not in live_ids:
            art["holder"] = ""

    added = 0
    for art in new_arts:
        if art["id"] not in db["artifacts"]:
            art["firstSeen"] = art["lastSeen"]
            db["artifacts"][art["id"]] = art
            added += 1
        else:
            existing = db["artifacts"][art["id"]]
            existing["set"] = art["set"]
            existing["setId"] = art["setId"]
            existing["holder"] = art["holder"]
            existing["lastSeen"] = art["lastSeen"]

    db["showcase"] = showcase
    db["updatedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return added


def render_outputs(db: dict) -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    JSON_PATH.write_text(json.dumps(db, indent=2, ensure_ascii=False), encoding="utf-8")

    arts = list(db["artifacts"].values())
    by_set: dict[str, list[dict]] = defaultdict(list)
    for a in arts:
        by_set[a["set"]].append(a)

    lines = [
        "<!doctype html>",
        "<html lang='en'><head><meta charset='utf-8'>",
        f"<title>Genshin Artifact Vault ({html.escape(UID)})</title>",
        "<style>",
        "body{font-family:ui-monospace,Consolas,monospace;background:#111;color:#eee;padding:16px;font-size:13px;line-height:1.45}",
        "h1,h2,h3{color:#7dd3fc;margin:14px 0 6px} pre{white-space:pre-wrap;margin:0}",
        "</style></head><body>",
        f"<h1>Genshin Artifact Vault - UID {html.escape(UID)}</h1>",
        f"<p>Updated: {html.escape(db.get('updatedAt', '?'))} | Total archived +20 artifacts: {len(arts)}</p>",
        "<h2>Current Showcase</h2><pre>",
    ]

    for c in db.get("showcase", []):
        lines.append(f"\n[{html.escape(c['name'])}] Lv.{c['level']} C{c['cons']} | {html.escape(c['weapon'])}")
        for a in c["artifacts"]:
            subs = " / ".join(a["subs"])
            lines.append(f"  {a['slot']:7} | {html.escape(a['set'])} | {a['main']:12} | {a['cv']:4.1f} CV ({a['rolls']}r) | {subs}")

    lines.append("</pre><h2>Artifact Vault (By Set, Sorted by CV)</h2><pre>")
    for set_name in sorted(by_set):
        items = sorted(
            by_set[set_name],
            key=lambda a: (SLOT_ORDER.index(a["slot"]) if a["slot"] in SLOT_ORDER else 99, -a["cv"]),
        )
        lines.append(f"\n=== {html.escape(set_name)} ({len(items)}) ===")
        for a in items:
            subs = " / ".join(a["subs"])
            holder = f" @{a['holder']}" if a.get("holder") else ""
            lines.append(f"  {a['slot']:7} | {a['main']:12} | {a['cv']:4.1f} CV ({a['rolls']}r) | {subs}{html.escape(holder)} | #{a['id']}")

    lines.append("</pre></body></html>")
    HTML_PATH.write_text("\n".join(lines), encoding="utf-8")


def run_git(*args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=NO_WINDOW,
    )


def git_push() -> bool:
    add = run_git("add", "master_db.json", "docs/index.html", "docs/artifacts.json")
    if add.returncode != 0:
        log(f"git add failed: {add.stderr.strip()}")
        return False
    if run_git("diff", "--staged", "--quiet").returncode == 0:
        log("No changes to push.")
        return False
    msg = f"vault sync {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
    commit = run_git("commit", "-m", msg)
    if commit.returncode != 0:
        log(f"git commit failed: {commit.stderr.strip()}")
        return False
    push = run_git("push")
    if push.returncode != 0:
        log(f"git push failed: {push.stderr.strip()}")
        return False
    log("Pushed update to GitHub.")
    return True


def sync_once(push: bool) -> int:
    loc_en, chars_meta = load_meta()
    data = fetch_json(ENKA_UID_URL)
    showcase, new_arts, missing_hash = parse_enka(data, loc_en, chars_meta)

    if missing_hash:
        loc_en, chars_meta = load_meta(force_refresh=True)
        showcase, new_arts, _ = parse_enka(data, loc_en, chars_meta)

    db = load_db()
    added = merge_db(db, showcase, new_arts)
    render_outputs(db)
    DB_PATH.write_text(json.dumps(db, indent=2, ensure_ascii=False), encoding="utf-8")

    ttl = int(data.get("ttl", 60))
    log(f"Showcase: {len(showcase)} chars | New +20: {added} | Total vaulted: {len(db['artifacts'])} | ttl: {ttl}s")

    if push:
        git_push()
    return ttl


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-push", action="store_true")
    parser.add_argument("--watch", type=int, default=0)
    args = parser.parse_args()

    if args.watch <= 0:
        try:
            sync_once(push=not args.no_push)
        except Exception as e:
            log(f"Sync error: {e}")
        return

    interval = max(args.watch, 300)
    log(f"Watching UID {UID} every {interval}s")
    while True:
        try:
            ttl = sync_once(push=not args.no_push)
            time.sleep(max(interval, ttl))
        except Exception as e:
            log(f"Error: {e}; retrying in {interval}s")
            time.sleep(interval)


if __name__ == "__main__":
    main()
