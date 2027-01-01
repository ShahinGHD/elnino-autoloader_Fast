#!/usr/bin/env python3
"""Embed extras into the installer and install them under /data at install time.

This version installs everything into Payload Manager's own library so that:
  * launching the tile shows a countdown (AUTOLOAD_DELAY seconds) that auto-runs
    nexHEN; abort the countdown and you stay in Payload Manager with every
    bundled payload listed and launchable.
  * any .elf/.bin you drop in payloads/extras/pm-payloads/ is added to the
    Payload Manager library too, so a new GitHub build makes it show up in PM.

Source files (payloads/extras/):
  nexHEN-PS5.elf        required - installed to PM library + auto-run by PM
  kstuff.elf            required - nexHEN services dir only (used by nexHEN; not shown in PM)
  pm-payloads/<*.elf>   optional - each added to the PM library

Nothing is written to /data/ps5_autoloader anymore; that path would make the
outer autoloader bypass Payload Manager. Each install overwrites the PM config
and autoload list with the defaults below, so edit AUTOLOAD_DELAY to taste.
"""

import os
import re
import sys
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRCDIR = os.path.join(ROOT, "payloads", "extras")
PM_PAYLOADS_SRC = os.path.join(SRCDIR, "pm-payloads")
HEADER = os.path.join(ROOT, "include", "embedded_extras.h")
SOURCE_C = os.path.join(ROOT, "include", "embedded_extras.c")

# Seconds the Payload Manager countdown waits before auto-running nexHEN. Abort
# the countdown on-screen to stay in Payload Manager instead. Range 0-3600.
AUTOLOAD_DELAY = 5

PM_LIB = "/data/pldmgr/payloads/local"               # Payload Manager local library
SERVICES = "/data/nexHEN/assets/services"            # where nexHEN loads kstuff from
NEXHEN_SRC = "nexHEN-PS5.elf"
KSTUFF_SRC = "kstuff.elf"

SUPPORTED = (".elf", ".bin")


def slot_name(filename):
    """A clean, unique folder name for a payload inside the PM library."""
    base = os.path.basename(filename)
    for ext in SUPPORTED:
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_.-")
    return base or "payload"


def meta_json(filename):
    return (
        "{\n"
        '  "schema": 2,\n'
        '  "kind": "local",\n'
        f'  "filename": "{filename}",\n'
        '  "installed_at": "2026-12-29"\n'
        "}\n"
    )


def pm_config():
    # Plain KEY=VALUE, one per line (Payload Manager fills defaults for any key
    # it does not find here). AUTOLOAD_ENABLED + AUTOLOAD_DELAY give the
    # abortable countdown; the rest are Payload Manager's own defaults.
    return (
        "AUTOLOAD_ENABLED=1\n"
        "LAST_REPOSITORY_UPDATE=0\n"
        "AUTO_BROWSER_OPEN=1\n"
        f"AUTOLOAD_DELAY={AUTOLOAD_DELAY}\n"
        "SCAN_USB_PAYLOADS=0\n"
        "AUTO_INSTALL_APP=1\n"
        "MULTI_SOURCES_ENABLED=0\n"
        "KILL_DISC_PLAYER_ON_STARTUP=1\n"
    )


def emit_array(out, name, data):
    out.write(f"static const unsigned char {name}[] = {{\n")
    for i in range(0, len(data), 16):
        chunk = ", ".join(f"0x{b:02x}" for b in data[i : i + 16])
        out.write(f"    {chunk},\n")
    out.write("};\n")


def main():
    # Collect (dest_path, bytes) pairs, then emit them all as one table.
    items = []  # list of (dest_path, data_bytes)
    used_slots = set()
    missing = []

    def add_payload_to_library(src_path, src_name):
        slot = slot_name(src_name)
        candidate, n = slot, 2
        while candidate in used_slots:
            candidate, n = f"{slot}_{n}", n + 1
        used_slots.add(candidate)
        with open(src_path, "rb") as f:
            data = f.read()
        folder = f"{PM_LIB}/{candidate}"
        items.append((f"{folder}/{src_name}", data))
        items.append((f"{folder}/meta.json", meta_json(src_name).encode("utf-8")))
        return f"{folder}/{src_name}"

    # Required source files
    nexhen_path = os.path.join(SRCDIR, NEXHEN_SRC)
    kstuff_path = os.path.join(SRCDIR, KSTUFF_SRC)
    if not os.path.isfile(nexhen_path):
        missing.append(NEXHEN_SRC)
    if not os.path.isfile(kstuff_path):
        missing.append(KSTUFF_SRC)
    if missing:
        raise SystemExit(
            "gen_embedded_extras: missing required files in payloads/extras/: "
            + ", ".join(missing)
            + "\nAdd your nexHEN-PS5.elf and kstuff.elf (renamed from the p2k unified ELF) there."
        )

    # 1) kstuff.elf -> nexHEN services dir (this is the copy nexHEN actually loads)
    with open(kstuff_path, "rb") as f:
        kstuff_bytes = f.read()
    items.append((f"{SERVICES}/kstuff.elf", kstuff_bytes))

    # 2) nexHEN into the PM library (this path is what PM auto-runs)
    nexhen_launch_path = add_payload_to_library(nexhen_path, NEXHEN_SRC)

    # 3) any extra payloads dropped in payloads/extras/pm-payloads/
    if os.path.isdir(PM_PAYLOADS_SRC):
        for name in sorted(os.listdir(PM_PAYLOADS_SRC)):
            p = os.path.join(PM_PAYLOADS_SRC, name)
            if os.path.isfile(p) and name.lower().endswith(SUPPORTED):
                add_payload_to_library(p, name)

    # 4) Payload Manager config (enables the abortable autoload countdown)
    items.append(("/data/pldmgr/pldmgr_config.txt", pm_config().encode("utf-8")))

    # 5) Payload Manager autoload sequence: run nexHEN by absolute path
    items.append(("/data/pldmgr/autoload.txt", (nexhen_launch_path + "\n").encode("utf-8")))

    # Build the embedded table (raw-DEFLATE compress where it helps).
    entries = []
    for idx, (dest, data) in enumerate(items):
        co = zlib.compressobj(level=9, wbits=-15)
        packed = co.compress(data) + co.flush()
        compressed = len(packed) < len(data)
        stored = packed if compressed else data
        entries.append((idx, dest, data, stored, compressed))

    with open(HEADER, "w", encoding="utf-8") as out:
        out.write("/* Auto-generated by tools/gen_embedded_extras.py - do not edit. */\n")
        out.write("#ifndef EMBEDDED_EXTRAS_H\n#define EMBEDDED_EXTRAS_H\n\n")
        out.write("typedef struct {\n")
        out.write("    const unsigned char *data;\n")
        out.write("    unsigned int size;        /* stored (compressed or raw) size */\n")
        out.write("    unsigned int orig_size;   /* original size */\n")
        out.write("    int compressed;           /* 1 if raw-DEFLATE compressed */\n")
        out.write("    const char *path;         /* destination path under /data */\n")
        out.write("} embedded_extra_t;\n\n")
        out.write("extern const embedded_extra_t embedded_extras[];\n")
        out.write("extern const unsigned int embedded_extras_count;\n\n")
        out.write("#endif /* EMBEDDED_EXTRAS_H */\n")

    with open(SOURCE_C, "w", encoding="utf-8") as out:
        out.write("/* Auto-generated by tools/gen_embedded_extras.py - do not edit. */\n\n")
        out.write('#include "embedded_extras.h"\n\n')
        for idx, dest, data, stored, compressed in entries:
            emit_array(out, f"extra{idx}_data", stored)
            out.write("\n")
        out.write("const embedded_extra_t embedded_extras[] = {\n")
        for idx, dest, data, stored, compressed in entries:
            out.write(f'    {{ extra{idx}_data, {len(stored)}U, {len(data)}U, {1 if compressed else 0}, "{dest}" }},\n')
        out.write("};\n\n")
        out.write(f"const unsigned int embedded_extras_count = {len(entries)}U;\n")

    for idx, dest, data, stored, compressed in entries:
        print(f"Embedded -> {dest}: {len(data)} bytes ({len(stored)} stored, compressed={compressed})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
