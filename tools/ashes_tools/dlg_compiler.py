#!/usr/bin/env python3
"""Dialogue bytecode compiler (.DLG / DLG1 format, CP866 strings) for Ashes of Sector 7."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Dict, List

DEFAULT_DIALOGUES: List[Dict] = [
    {
        "id": 0,
        "speaker": "Смотритель",
        "text": "Стабилизатор Сектора-7 сдаёт. Принеси МФС с Маяка.",
        "options": [
            {"text": "Я найду модуль. Где искать?", "cond": (0, 0, 0), "act": (7, 0, 1), "next": 1},
            {"text": "Дай снаряжение на дорогу.", "cond": (3, 7, 35), "act": (2, 5, 1), "next": 1},
            {"text": "До встречи.", "cond": (0, 0, 0), "act": (0, 0, 0), "next": 0xFFFF},
        ],
    },
    {
        "id": 1,
        "speaker": "Смотритель",
        "text": "Иди на восток к Кордон-Ноль. Держи шлюз открытым.",
        "options": [
            {"text": "Принято.", "cond": (0, 0, 0), "act": (1, 0, 1), "next": 0xFFFF},
        ],
    },
    {
        "id": 2,
        "speaker": "Торговец",
        "text": "Вода и патроны нынче дороги, путник.",
        "options": [
            {"text": "Открыть обмен.", "cond": (0, 0, 0), "act": (6, 0, 0), "next": 0xFFFF},
            {"text": "Просто прохожу мимо.", "cond": (0, 0, 0), "act": (0, 0, 0), "next": 0xFFFF},
        ],
    },
    {
        "id": 3,
        "speaker": "Рейдер",
        "text": "Стоять! Выкладывай хабар!",
        "options": [
            {"text": "Попробуй забери!", "cond": (0, 0, 0), "act": (5, 0, 0), "next": 0xFFFF},
        ],
    },
]


def compile_dialogues(nodes: List[Dict]) -> bytes:
    """Compile dialogue node list into compact DLG1 binary with CP866 string pool."""
    strings: List[bytes] = []
    str_map: Dict[str, int] = {}

    def intern(s: str) -> int:
        if s not in str_map:
            str_map[s] = len(strings)
            strings.append(s.encode("cp866", errors="replace") + b"\x00")
        return str_map[s]

    node_recs = bytearray()
    opt_recs = bytearray()
    cur_opt = 0
    for node in nodes:
        spk_id = intern(node["speaker"])
        txt_id = intern(node["text"])
        opts = node.get("options", [])
        node_recs.extend(struct.pack("<HHHHH", node["id"], spk_id, txt_id, cur_opt, len(opts)))
        for opt in opts:
            otxt = intern(opt["text"])
            ct, ca, cv = opt.get("cond", (0, 0, 0))
            at, aa, av = opt.get("act", (0, 0, 0))
            nxt = opt.get("next", 0xFFFF)
            opt_recs.extend(struct.pack("<HBBBBBBH", otxt, ct, ca, cv, at, aa, av, nxt))
            cur_opt += 1

    # String offsets relative to start of string pool
    offsets = bytearray()
    pool = bytearray()
    for raw in strings:
        offsets.extend(struct.pack("<H", len(pool)))
        pool.extend(raw)

    hdr_size = 12
    node_off = hdr_size
    opt_off = node_off + len(node_recs)
    str_off = opt_off + len(opt_recs)

    header = struct.pack(
        "<4sHHHH",
        b"DLG1",
        len(nodes),
        cur_opt,
        str_off,
        len(strings),
    )
    return header + bytes(node_recs) + bytes(opt_recs) + bytes(offsets) + bytes(pool)


def write_initial_dialogues(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "DLG00.DLG").write_bytes(compile_dialogues(DEFAULT_DIALOGUES))


if __name__ == "__main__":
    write_initial_dialogues(Path("lama_os/disk_root/ASHES"))
