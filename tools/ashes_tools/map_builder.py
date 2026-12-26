#!/usr/bin/env python3
"""Binary map builder (.MAP / MAP1 format) for Ashes of Sector 7 (LamaOS v5.0)."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import List, Tuple

# Tile IDs matching ashes.tns
T_SAND = 0      # Пустошь / песок
T_CONCRETE = 1  # Бетонный пол бункера
T_WALL = 2      # Стена (непроходимая, блокирует LoS)
T_DOOR = 3      # Дверь (открываемая)
T_RAD = 4       # Радиоактивная лужа (проходимая, наносит рад)
T_ROAD = 5      # Потрескавшийся асфальт
T_TERM = 6      # Терминал / консоль
T_CRATE = 7     # Ящик / контейнер с лутом
T_EXIT = 8      # Зона перехода между локациями

# NPC entry: (id, x, y, faction, ai_type, hp, weapon_id, dlg_id, flags)
NpcSpawn = Tuple[int, int, int, int, int, int, int, int, int]
# Object entry: (x, y, kind, lock_diff, loot_tbl, state)
MapObject = Tuple[int, int, int, int, int, int]
# Trigger entry: (x, y, kind, target_loc, target_x, target_y, cond_gvar)
MapTrigger = Tuple[int, int, int, int, int, int, int]


def pack_map(
    w: int,
    h: int,
    ambient: int,
    tiles: List[int],
    decor: List[int],
    npcs: List[NpcSpawn],
    objects: List[MapObject],
    triggers: List[MapTrigger],
) -> bytes:
    """Pack a location into compact MAP1 binary format."""
    if len(tiles) != w * h or len(decor) != w * h:
        raise ValueError("Tile/decor length mismatch")
    header = struct.pack(
        "<4sBBBBBBH",
        b"MAP1",
        w,
        h,
        ambient & 0xFF,
        len(npcs),
        len(objects),
        len(triggers),
        0,
    )
    body = bytearray()
    body.extend(bytes(t & 0xFF for t in tiles))
    body.extend(bytes(d & 0xFF for d in decor))
    for npc in npcs:
        body.extend(struct.pack("<BBBBBBBBH", *npc[:8], npc[8] & 0xFFFF))
    for obj in objects:
        body.extend(struct.pack("<BBBBBB4x", *obj))
    for trig in triggers:
        body.extend(struct.pack("<BBBBBBB1x", *trig))
    return header + bytes(body)


def _blank_map(w: int, h: int, fill_tile: int) -> Tuple[List[int], List[int]]:
    return [fill_tile] * (w * h), [0] * (w * h)


def _set(tiles: List[int], w: int, x: int, y: int, t: int) -> None:
    tiles[y * w + x] = t


def _rect_border(tiles: List[int], w: int, x0: int, y0: int, x1: int, y1: int, t: int) -> None:
    for x in range(x0, x1 + 1):
        _set(tiles, w, x, y0, t)
        _set(tiles, w, x, y1, t)
    for y in range(y0, y1 + 1):
        _set(tiles, w, x0, y, t)
        _set(tiles, w, x1, y, t)


def build_loc00_bunker() -> bytes:
    """LOC00.MAP — Бункер «Сектор-7» (24x16)."""
    w, h = 24, 16
    tiles, decor = _blank_map(w, h, T_CONCRETE)
    _rect_border(tiles, w, 0, 0, w - 1, h - 1, T_WALL)

    # Внутренние перегородки
    for y in range(1, 10):
        _set(tiles, w, 9, y, T_WALL)
    _set(tiles, w, 9, 5, T_DOOR)

    for x in range(1, 9):
        _set(tiles, w, x, 9, T_WALL)
    _set(tiles, w, 4, 9, T_DOOR)

    # Генераторная / выход к пустоши на востоке
    for y in range(5, 11):
        _set(tiles, w, 17, y, T_WALL)
    _set(tiles, w, 17, 7, T_DOOR)

    # Терминалы, ящики и выход наружу
    _set(tiles, w, 2, 2, T_TERM)
    _set(tiles, w, 12, 2, T_TERM)
    _set(tiles, w, 2, 13, T_CRATE)
    _set(tiles, w, 3, 13, T_CRATE)
    _set(tiles, w, 14, 12, T_CRATE)

    # Полоса выхода к пустоши (локация 1)
    _set(tiles, w, 22, 7, T_EXIT)
    _set(tiles, w, 22, 8, T_EXIT)

    # Пара NPC: Инженер и Охранник
    npcs: List[NpcSpawn] = [
        (1, 6, 4, 1, 0, 24, 1, 0, 0),   # Смотритель
        (2, 14, 6, 1, 0, 32, 2, 1, 0),  # Охранник у шлюза
    ]
    objects: List[MapObject] = [
        (2, 2, 1, 0, 0, 0),     # Терминал реактора
        (2, 13, 2, 10, 1, 0),   # Ящик со стимулятором
    ]
    triggers: List[MapTrigger] = [
        (22, 7, 1, 1, 4, 8, 0),
        (22, 8, 1, 1, 4, 8, 0),
    ]
    return pack_map(w, h, 1, tiles, decor, npcs, objects, triggers)


def build_loc01_cordon() -> bytes:
    """LOC01.MAP — Аванпост «Кордон-Ноль» (24x16)."""
    w, h = 24, 16
    tiles, decor = _blank_map(w, h, T_SAND)
    _rect_border(tiles, w, 0, 0, w - 1, h - 1, T_WALL)

    # Разбитая дорога с запада на восток
    for x in range(1, w - 1):
        _set(tiles, w, x, 8, T_ROAD)
        _set(tiles, w, x, 9, T_ROAD)

    # Радиоактивные пятна
    for rx, ry in ((7, 3), (8, 3), (7, 4), (16, 12), (17, 12), (17, 13)):
        _set(tiles, w, rx, ry, T_RAD)

    # Руины блокпоста
    _rect_border(tiles, w, 10, 2, 15, 6, T_WALL)
    for y in range(3, 6):
        for x in range(11, 15):
            _set(tiles, w, x, y, T_CONCRETE)
    _set(tiles, w, 12, 6, T_DOOR)
    _set(tiles, w, 13, 3, T_CRATE)
    _set(tiles, w, 14, 3, T_TERM)

    # Обратный вход в бункер «Сектор-7» (запад) и проход к «Маяку» (восток)
    _set(tiles, w, 1, 8, T_EXIT)
    _set(tiles, w, 1, 9, T_EXIT)
    _set(tiles, w, 22, 8, T_EXIT)
    _set(tiles, w, 22, 9, T_EXIT)

    npcs: List[NpcSpawn] = [
        (3, 12, 4, 2, 0, 28, 1, 2, 0),   # Торговец Каравана
        (4, 19, 6, 3, 2, 22, 3, 3, 1),   # Рейдер (враждебный флаг=1)
        (5, 20, 11, 3, 2, 22, 3, 3, 1),  # Рейдер
    ]
    objects: List[MapObject] = [
        (13, 3, 2, 15, 2, 0),
        (14, 3, 1, 20, 0, 0),
    ]
    triggers: List[MapTrigger] = [
        (1, 8, 1, 0, 20, 7, 0),
        (1, 9, 1, 0, 20, 8, 0),
        (22, 8, 1, 2, 4, 8, 0),
        (22, 9, 1, 2, 4, 8, 0),
    ]
    return pack_map(w, h, 2, tiles, decor, npcs, objects, triggers)


def build_loc02_beacon() -> bytes:
    """LOC02.MAP — Подстанция «Маяк» (24x16): финальный ящик с модулем МФС."""
    w, h = 24, 16
    tiles, decor = _blank_map(w, h, T_SAND)
    _rect_border(tiles, w, 0, 0, w - 1, h - 1, T_WALL)

    for x in range(1, 14):
        _set(tiles, w, x, 8, T_ROAD)
        _set(tiles, w, x, 9, T_ROAD)

    # Здание подстанции
    _rect_border(tiles, w, 12, 3, 20, 12, T_WALL)
    for y in range(4, 12):
        for x in range(13, 20):
            _set(tiles, w, x, y, T_CONCRETE)
    _set(tiles, w, 12, 8, T_DOOR)
    _set(tiles, w, 18, 5, T_TERM)
    _set(tiles, w, 18, 7, T_CRATE)  # Ящик с модулем МФС!

    # Радиоактивный контур вокруг подстанции
    for rx, ry in ((9, 4), (10, 4), (9, 12), (10, 12), (11, 12)):
        _set(tiles, w, rx, ry, T_RAD)

    # Возврат на Кордон-Ноль
    _set(tiles, w, 1, 8, T_EXIT)
    _set(tiles, w, 1, 9, T_EXIT)

    npcs: List[NpcSpawn] = [
        (6, 15, 6, 3, 2, 26, 2, 3, 1),   # Страж Культа (враждебный)
        (7, 16, 10, 3, 2, 24, 2, 3, 1),  # Страж Культа (враждебный)
    ]
    objects: List[MapObject] = [
        (18, 7, 2, 0, 9, 0),  # loot_tbl=9 -> Модуль МФС!
        (18, 5, 1, 0, 0, 0),
    ]
    triggers: List[MapTrigger] = [
        (1, 8, 1, 1, 19, 8, 0),
        (1, 9, 1, 1, 19, 9, 0),
    ]
    return pack_map(w, h, 2, tiles, decor, npcs, objects, triggers)


def write_initial_maps(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "LOC00.MAP").write_bytes(build_loc00_bunker())
    (out_dir / "LOC01.MAP").write_bytes(build_loc01_cordon())
    (out_dir / "LOC02.MAP").write_bytes(build_loc02_beacon())


if __name__ == "__main__":
    write_initial_maps(Path("lama_os/disk_root/ASHES"))
