#!/usr/bin/env python3
"""Holt die Bin-Dateien aus den GitHub-Releases der Projekte in firmware-config.json,
legt sie unter webflash/<Ordner>/<Ordner>_V<Version>/ ab, schreibt die manifest.json
und erzeugt firmware.json fuer das Auswahlmenue in flash.html."""

import json
import os
import re
import sys
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CONFIG = os.path.join(ROOT, "firmware-config.json")
OUTPUT = os.path.join(ROOT, "firmware.json")

# Offsets je Chip (bootloader, partitions, firmware)
OFFSETS = {
    "ESP32":    {"bootloader.bin": 0x1000, "partitions.bin": 0x8000, "firmware.bin": 0x10000},
    "ESP32-S2": {"bootloader.bin": 0x1000, "partitions.bin": 0x8000, "firmware.bin": 0x10000},
    "ESP32-C3": {"bootloader.bin": 0x0,    "partitions.bin": 0x8000, "firmware.bin": 0x10000},
    "ESP32-S3": {"bootloader.bin": 0x0,    "partitions.bin": 0x8000, "firmware.bin": 0x10000},
    "ESP32-C6": {"bootloader.bin": 0x0,    "partitions.bin": 0x8000, "firmware.bin": 0x10000},
}

TOKEN = os.environ.get("GITHUB_TOKEN", "")


def api_get(url):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    if TOKEN:
        req.add_header("Authorization", "Bearer " + TOKEN)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def download(url, path):
    # Oeffentliche Repos: browser_download_url ohne Token (Token wuerde beim Umleiten stoeren)
    with urllib.request.urlopen(url, timeout=120) as r, open(path, "wb") as f:
        f.write(r.read())


def version_key(v):
    return [int(x) for x in re.findall(r"\d+", v or "")]


def fetch_releases(repo):
    return api_get(f"https://api.github.com/repos/{repo}/releases?per_page=100")


def pick_parts(assets, offsets, prefix=""):
    """Sucht firmware/bootloader/partitions (optional mit Varianten-Vorsilbe).
    bootloader.bin und partitions.bin duerfen ohne Vorsilbe fuer alle Varianten gelten."""
    names = {}
    for n in ("firmware.bin", "bootloader.bin", "partitions.bin"):
        if prefix + n in assets:
            names[n] = prefix + n
        elif n != "firmware.bin" and n in assets:
            names[n] = n
    if len(names) == 3:
        return [(names[n], offsets[n]) for n in ("firmware.bin", "bootloader.bin", "partitions.bin")]
    merged = [n for n in assets if n.lower().endswith(".bin") and "merged" in n.lower()
              and n.startswith(prefix)]
    if merged:
        return [(merged[0], 0)]
    return None


def process_project(p, releases):
    """Gibt die Menue-Eintraege fuer ein Projekt zurueck und laedt fehlende Dateien."""
    entries = []
    chip = p.get("chip", "ESP32")
    offsets = OFFSETS[chip]
    variants = p.get("variants") or [{"name": "", "prefix": ""}]
    for rel in releases:
        if rel.get("draft"):
            continue
        if rel.get("prerelease") and not p.get("prereleases", False):
            continue
        tag = rel["tag_name"]
        ver = re.sub(r"^[vV]", "", tag)
        assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}

        for var in variants:
            parts = pick_parts(assets, offsets, var.get("prefix", ""))
            vname = var.get("name", "")
            if not parts:
                print(f"  ! {p['repo']} {tag} {vname}: keine passenden Bin-Dateien, uebersprungen")
                continue
            suffix = ("_" + re.sub(r"[^A-Za-z0-9]+", "_", vname)) if vname else ""
            folder_rel = f"webflash/{p['folder']}/{p['folder']}_V{ver.replace('.', '_')}{suffix}"
            folder = os.path.join(ROOT, folder_rel)
            manifest_path = os.path.join(folder, "manifest.json")
            label = f"{p['label']} V{ver}" + (f" {vname}" if vname else "")
            if not os.path.exists(manifest_path):
                os.makedirs(folder, exist_ok=True)
                for name, _ in parts:
                    print(f"  + lade {p['repo']} {tag}/{name}")
                    download(assets[name], os.path.join(folder, name))
                manifest = {
                    "name": label,
                    "version": ver,
                    "new_install_prompt_erase": True,
                    "builds": [{"chipFamily": chip,
                                "parts": [{"path": n, "offset": o} for n, o in parts]}],
                }
                with open(manifest_path, "w", encoding="utf-8") as f:
                    json.dump(manifest, f, indent=2, ensure_ascii=False)
                    f.write("\n")
            entries.append({"group": p["label"], "label": label,
                            "version": ver, "manifest": folder_rel + "/manifest.json"})
    return entries


def build_menu(manual, project_entries, project_order):
    by_manifest = {}
    order = []
    for e in manual + project_entries:
        if e["manifest"] not in by_manifest:
            order.append(e["manifest"])
        by_manifest[e["manifest"]] = e  # Release-Eintrag gewinnt bei gleichem Ordner
    groups = {}
    group_order = []
    for m in order:
        e = by_manifest[m]
        if e["group"] not in groups:
            groups[e["group"]] = []
            group_order.append(e["group"])
        groups[e["group"]].append(e)
    for g in project_order:
        if g not in group_order:
            group_order.append(g)
    result = []
    for g in group_order:
        items = groups.get(g, [])
        if not items:
            continue
        if all(i.get("version") for i in items):
            items = sorted(items, key=lambda i: version_key(i["version"]), reverse=True)  # stabil: Varianten bleiben in Reihenfolge
        result.append({"name": g, "items": [{"label": i["label"], "manifest": i["manifest"]}
                                            for i in items]})
    return result


def main():
    with open(CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)
    project_entries = []
    for p in cfg.get("projects", []):
        print(f"Projekt {p['repo']}")
        try:
            project_entries += process_project(p, fetch_releases(p["repo"]))
        except Exception as ex:  # ein kaputtes Projekt soll die anderen nicht blockieren
            print(f"  ! Fehler: {ex}")
    menu = build_menu(cfg.get("manual", []), project_entries,
                      [p["label"] for p in cfg.get("projects", [])])
    out = {"groups": menu}
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"firmware.json: {sum(len(g['items']) for g in menu)} Eintraege")


if __name__ == "__main__":
    sys.exit(main())
