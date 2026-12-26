"""Unit tests for tools/mkfat12_image.py and tools/check_floppy_budget.py."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from tools import check_floppy_budget as budget_mod
from tools import mkfat12_image as fat12_mod
from tools.check_floppy_budget import check_floppy_budget
from tools.mkfat12_image import (
    ATTR_DIRECTORY,
    ATTR_LFN,
    BYTES_PER_SECTOR,
    DATA_CLUSTERS,
    DATA_START_LBA,
    DIR_ENTRY_SIZE,
    DOTDOT_RAW_NAME,
    DOT_RAW_NAME,
    FAT12Image,
    FAT12_EOF,
    FAT2_OFFSET,
    IMAGE_SIZE,
    MEDIA_DESCRIPTOR,
    NUM_FATS,
    NUM_HEADS,
    RESERVED_SECTORS,
    ROOT_ENTRIES,
    ROOT_OFFSET,
    SECTORS_PER_CLUSTER,
    SECTORS_PER_FAT,
    SECTORS_PER_TRACK,
    TOTAL_SECTORS,
    build_default_boot_sector,
    fsck_bytes,
    pack_dos_date,
    pack_dos_time,
    unpack_dos_date,
    unpack_dos_time,
    validate_and_encode_83_name,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_bpb_geometry_matches_boot_asm() -> None:
    """Fresh image geometry and BPB fields must match lama_os/bootloader/boot.asm 100%."""
    img = FAT12Image()
    raw = img.to_bytes()
    assert len(raw) == IMAGE_SIZE == 1_474_560
    assert DATA_START_LBA == 33
    assert DATA_CLUSTERS == 2847
    assert raw[510:512] == b"\x55\xAA"

    (
        bps,
        spc,
        res_sec,
        nfats,
        root_ent,
        tot_sec,
        media,
        spf,
        spt,
        nheads,
    ) = struct.unpack_from("<HBHBHHBHHH", raw, 11)
    assert (bps, spc, res_sec, nfats, root_ent, tot_sec, media, spf, spt, nheads) == (
        BYTES_PER_SECTOR,
        SECTORS_PER_CLUSTER,
        RESERVED_SECTORS,
        NUM_FATS,
        ROOT_ENTRIES,
        TOTAL_SECTORS,
        MEDIA_DESCRIPTOR,
        SECTORS_PER_FAT,
        SECTORS_PER_TRACK,
        NUM_HEADS,
    )
    assert raw[512:515] == b"\xF0\xFF\xFF"
    assert raw[FAT2_OFFSET : FAT2_OFFSET + 3] == b"\xF0\xFF\xFF"
    assert img.fsck().ok


def test_write_boot_sector_validation() -> None:
    """write_boot_sector writes 512B at LBA 0 and rejects wrong sizes or missing 0x55AA."""
    img = FAT12Image()
    boot = bytearray(build_default_boot_sector())
    boot[62:74] = b"LAMABOOTTEST"
    img.write_boot_sector(boot)
    assert img.to_bytes()[:512] == bytes(boot)
    assert img.fsck().ok

    with pytest.raises(ValueError, match="512 bytes"):
        img.write_boot_sector(b"\x00" * 511)

    bad_sig = bytearray(boot)
    bad_sig[510:512] = b"\x00\x00"
    with pytest.raises(ValueError, match="signature"):
        img.write_boot_sector(bad_sig)


def test_strict_83_name_conversion_and_validation() -> None:
    """Strict 8.3 short-name conversion uppercases valid names and rejects non-8.3 names."""
    assert validate_and_encode_83_name("kernel.bin") == b"KERNEL  BIN"
    assert validate_and_encode_83_name("settings.cfg") == b"SETTINGSCFG"
    assert validate_and_encode_83_name("bin") == b"BIN        "
    assert validate_and_encode_83_name("my_app-1.tns") == b"MY_APP-1TNS"

    invalid_names = [
        "",
        ".",
        "..",
        ".hidden",
        "trailing.",
        "verylongname.bin",
        "file.html",
        "two.dots.txt",
        "has space.txt",
        "bad*char.bin",
        "slash/in.bin",
    ]
    for bad in invalid_names:
        with pytest.raises(ValueError):
            validate_and_encode_83_name(bad)


def test_dos_datetime_roundtrip_and_determinism() -> None:
    """DOS date/time packers roundtrip cleanly and image builds are byte-for-byte deterministic."""
    d = pack_dos_date(2026, 11, 11)
    t = pack_dos_time(14, 35, 42)
    assert unpack_dos_date(d) == (2026, 11, 11)
    assert unpack_dos_time(t) == (14, 35, 42)

    img1 = FAT12Image()
    img1.mkdir("/BIN")
    img1.upsert_file("/BIN/SH.BIN", b"\x90\xC3")

    img2 = FAT12Image()
    img2.mkdir("/BIN")
    img2.upsert_file("/BIN/SH.BIN", b"\x90\xC3")

    assert img1.to_bytes() == img2.to_bytes()


def test_zero_byte_file_uses_zero_clusters() -> None:
    """0-byte files must set first_cluster == 0 and consume 0 FAT data clusters."""
    img = FAT12Image()
    img.upsert_file("/EMPTY.TXT", b"")

    assert img.exists("/EMPTY.TXT")
    assert img.read_file("/EMPTY.TXT") == b""
    info = img.stat("/EMPTY.TXT")
    assert info.size == 0
    assert info.first_cluster == 0
    assert info.cluster_count == 0
    assert img.used_clusters_count() == 0
    assert img.fsck().ok


def test_nested_subdirectories_abc_and_dot_dotdot_entries() -> None:
    """Nested directories (/A/B/C and standard LamaOS dirs) set canonical '.' and '..' clusters."""
    img = FAT12Image()
    for std_dir in ("/BIN", "/SYS", "/ETC", "/DOC", "/SRC", "/HOME", "/ETC/REPO"):
        img.mkdir(std_dir)

    clus_c = img.mkdir("/A/B/C")
    clus_a = img.stat("/A").first_cluster
    clus_b = img.stat("/A/B").first_cluster
    assert clus_a >= 2 and clus_b >= 2 and clus_c >= 2

    raw = img.to_bytes()
    for dir_clus, expected_parent in ((clus_a, 0), (clus_b, clus_a), (clus_c, clus_b)):
        off = (DATA_START_LBA + (dir_clus - 2)) * 512
        # Slot 0: '.'
        assert raw[off : off + 11] == DOT_RAW_NAME
        assert raw[off + 11] == ATTR_DIRECTORY
        assert struct.unpack_from("<HI", raw, off + 26) == (dir_clus, 0)
        # Slot 1: '..'
        off_dd = off + 32
        assert raw[off_dd : off_dd + 11] == DOTDOT_RAW_NAME
        assert raw[off_dd + 11] == ATTR_DIRECTORY
        assert struct.unpack_from("<HI", raw, off_dd + 26) == (expected_parent, 0)

    img.upsert_file("/A/B/C/DEEP.TXT", b"nested-ok")
    assert img.read_file("/a/b/c/deep.txt") == b"nested-ok"
    assert img.fsck().ok


def test_subdir_over_20_files_dynamic_cluster_chaining() -> None:
    """Adding >20 files to a subdirectory dynamically chains a second directory cluster."""
    img = FAT12Image()
    img.mkdir("/MANY")

    expected = {}
    for idx in range(25):
        gpath = f"/MANY/F{idx:03d}.TXT"
        payload = f"payload-number-{idx:03d}".encode("ascii")
        expected[gpath] = payload
        img.upsert_file(gpath, payload)

    sub_stat = img.stat("/MANY")
    # 25 files + '.' + '..' = 27 entries -> requires ceil(27 / 16) == 2 directory clusters
    assert sub_stat.is_dir
    assert sub_stat.cluster_count == 2

    listed_files = [e for e in img.list_tree("/MANY") if not e.is_dir]
    assert len(listed_files) == 25
    for gpath, payload in expected.items():
        assert img.exists(gpath)
        assert img.read_file(gpath) == payload

    assert img.fsck().ok


def test_large_60000_byte_file_roundtrip(tmp_path: Path) -> None:
    """60,000-byte file (118 clusters across even/odd 12-bit FAT pairs) roundtrips cleanly."""
    payload = bytes(((i * 73 + 19) & 0xFF) for i in range(60_000))
    img = FAT12Image()
    img.upsert_file("/SYS/BLOB60K.BIN", payload)

    out_file = tmp_path / "large60k.img"
    img.save(out_file)
    assert out_file.stat().st_size == IMAGE_SIZE

    reloaded = FAT12Image.from_file(out_file)
    info = reloaded.stat("/SYS/BLOB60K.BIN")
    assert info.size == 60_000
    assert info.cluster_count == 118
    assert reloaded.read_file("/SYS/BLOB60K.BIN") == payload
    assert reloaded.fsck().ok


def test_upsert_file_cluster_reclamation() -> None:
    """Replacing an existing file via upsert_file frees its previous FAT cluster chain."""
    img = FAT12Image()
    img.upsert_file("/WORK.BIN", b"A" * 10_000)  # 20 clusters
    assert img.used_clusters_count() == 20

    # Shrink to 2 clusters -> 18 clusters must be reclaimed
    img.upsert_file("/WORK.BIN", b"B" * 1_000)
    assert img.used_clusters_count() == 2
    assert img.read_file("/WORK.BIN") == b"B" * 1_000
    assert img.fsck().ok

    # Overwrite repeatedly -> cluster usage stays bounded without leaking orphans
    for round_idx in range(30):
        blob = bytes([round_idx & 0xFF]) * 8_192  # 16 clusters
        img.upsert_file("/WORK.BIN", blob)
    assert img.used_clusters_count() == 16
    assert img.read_file("/WORK.BIN") == bytes([29]) * 8_192

    # Shrink to 0-byte empty file -> 0 clusters used
    img.upsert_file("/WORK.BIN", b"")
    assert img.used_clusters_count() == 0
    assert img.stat("/WORK.BIN").first_cluster == 0
    assert img.fsck().ok


def test_delete_file_frees_clusters_and_reuses_dir_slot() -> None:
    """delete_file marks slot 0xE5, frees FAT chain, and allows clean slot reuse."""
    img = FAT12Image()
    img.upsert_file("/ONE.BIN", b"1" * 1500)
    img.upsert_file("/TWO.BIN", b"2" * 2500)
    img.upsert_file("/THREE.BIN", b"3" * 600)
    before_used = img.used_clusters_count()
    assert before_used == 3 + 5 + 2

    img.delete_file("/TWO.BIN")
    assert not img.exists("/TWO.BIN")
    with pytest.raises(FileNotFoundError):
        img.read_file("/TWO.BIN")
    assert img.used_clusters_count() == 3 + 2
    assert img.read_file("/ONE.BIN") == b"1" * 1500
    assert img.read_file("/THREE.BIN") == b"3" * 600

    img.upsert_file("/FOUR.BIN", b"4" * 512)
    assert img.exists("/FOUR.BIN")
    assert img.used_clusters_count() == 3 + 2 + 1
    assert img.fsck().ok


def test_extract_user_files_and_apply_overlay_sync() -> None:
    """extract_user_files and apply_overlay preserve user trees across OS image rebuilds."""
    old_img = FAT12Image()
    old_img.upsert_file("/KERNEL.BIN", b"OLD_KERNEL")
    old_img.upsert_file("/BIN/SHELL.BIN", b"OLD_SHELL")
    old_img.upsert_file("/HOMER.TXT", b"SHOULD_NOT_MATCH_HOME_PREFIX")
    old_img.upsert_file("/HOME/NOTES.TXT", b"my user notes")
    old_img.upsert_file("/SRC/HELLO.TNS", b"print(42)\n")
    old_img.upsert_file("/ETC/REPO/INDEX.CFG", b"pkg=demo\n")

    overlay = old_img.extract_user_files()
    assert set(overlay.keys()) == {
        "/HOME/NOTES.TXT",
        "/SRC/HELLO.TNS",
        "/ETC/REPO/INDEX.CFG",
    }

    new_img = FAT12Image()
    new_img.upsert_file("/KERNEL.BIN", b"NEW_KERNEL_V2")
    new_img.apply_overlay(overlay)

    assert new_img.read_file("/KERNEL.BIN") == b"NEW_KERNEL_V2"
    assert new_img.read_file("/HOME/NOTES.TXT") == b"my user notes"
    assert new_img.read_file("/SRC/HELLO.TNS") == b"print(42)\n"
    assert new_img.read_file("/ETC/REPO/INDEX.CFG") == b"pkg=demo\n"
    assert not new_img.exists("/HOMER.TXT")
    assert new_img.fsck().ok


def test_fsck_detects_bad_image_size() -> None:
    """fsck_bytes rejects images whose length is not 1,474,560 bytes."""
    res = fsck_bytes(b"\x00" * 8192)
    assert not res.ok
    assert any("size" in e.lower() for e in res.errors)


def test_fsck_detects_fat1_fat2_divergence() -> None:
    """fsck detects when FAT1 and FAT2 are out of sync."""
    img = FAT12Image()
    img.upsert_file("/TEST.BIN", b"hello world")
    raw = bytearray(img.to_bytes())
    raw[FAT2_OFFSET + 4] ^= 0xFF
    corrupted = FAT12Image.from_bytes(raw)
    res = corrupted.fsck()
    assert not res.ok
    assert any("FAT1 != FAT2" in e for e in res.errors)


def test_fsck_detects_orphan_allocated_cluster() -> None:
    """fsck detects allocated FAT clusters that are not referenced by any file or directory."""
    img = FAT12Image()
    img.upsert_file("/TEST.BIN", b"abc")
    img.set_fat_entry(500, FAT12_EOF)
    res = img.fsck()
    assert not res.ok
    assert any("Orphan allocated cluster 500" in e for e in res.errors)


def test_fsck_detects_cross_linked_clusters() -> None:
    """fsck detects two files claiming the same data cluster."""
    img = FAT12Image()
    img.upsert_file("/F1.BIN", b"first-file")
    img.upsert_file("/F2.BIN", b"second-file")
    c1 = img.stat("/F1.BIN").first_cluster

    raw = bytearray(img.to_bytes())
    # Root slot 1 belongs to F2.BIN -> overwrite its first_cluster to c1
    struct.pack_into("<H", raw, ROOT_OFFSET + DIR_ENTRY_SIZE + 26, c1)
    corrupted = FAT12Image.from_bytes(raw)
    res = corrupted.fsck()
    assert not res.ok
    assert any("Cross-linked cluster" in e for e in res.errors)


def test_fsck_detects_corrupt_dot_and_dotdot_entries() -> None:
    """fsck detects corrupted '.' or '..' directory entries in subdirectories."""
    img = FAT12Image()
    clus_b = img.mkdir("/A/B")
    raw = bytearray(img.to_bytes())

    # Corrupt '..' inside /A/B (slot 1) to point to 0 instead of /A's cluster
    off_b = (DATA_START_LBA + (clus_b - 2)) * 512
    struct.pack_into("<H", raw, off_b + 32 + 26, 0)
    res_dd = FAT12Image.from_bytes(raw).fsck()
    assert not res_dd.ok
    assert any("invalid '..' entry" in e for e in res_dd.errors)

    # Corrupt '.' inside /A/B (slot 0) to wrong cluster 999
    raw2 = bytearray(img.to_bytes())
    struct.pack_into("<H", raw2, off_b + 26, 999)
    res_dot = FAT12Image.from_bytes(raw2).fsck()
    assert not res_dot.ok
    assert any("invalid '.' entry" in e for e in res_dot.errors)


def test_fsck_detects_lfn_entry_unless_allow_lfn_enabled() -> None:
    """fsck rejects VFAT LFN (attr == 0x0F) by default, and accepts it when allow_lfn=True."""
    img = FAT12Image()
    img.upsert_file("/FILE.TXT", b"short")
    raw = bytearray(img.to_bytes())

    # Shift slot 0 to slot 1 and insert a synthetic VFAT LFN entry at slot 0
    raw[ROOT_OFFSET + 32 : ROOT_OFFSET + 64] = raw[ROOT_OFFSET : ROOT_OFFSET + 32]
    lfn_entry = bytearray(32)
    lfn_entry[0] = 0x41  # sequence 1, last LFN entry
    lfn_entry[11] = ATTR_LFN
    lfn_entry[28:32] = b"\xFF\xFF\xFF\xFF"  # UTF-16LE chars in bytes 28..31 (NOT file size!)
    raw[ROOT_OFFSET : ROOT_OFFSET + 32] = lfn_entry

    mod_img = FAT12Image.from_bytes(raw)
    strict_res = mod_img.fsck(allow_lfn=False)
    assert not strict_res.ok
    assert strict_res.lfn_entries == 1
    assert any("LFN" in e for e in strict_res.errors)

    relaxed_res = mod_img.fsck(allow_lfn=True)
    assert relaxed_res.ok
    assert relaxed_res.lfn_entries == 1
    assert mod_img.read_file("/FILE.TXT") == b"short"


def test_fsck_detects_size_cluster_chain_mismatch() -> None:
    """fsck detects when a file's byte size disagrees with its FAT cluster chain length."""
    img = FAT12Image()
    img.upsert_file("/SMALL.BIN", b"1234")
    raw = bytearray(img.to_bytes())
    # Claim 4096 bytes (8 clusters) while only 1 cluster is allocated
    struct.pack_into("<I", raw, ROOT_OFFSET + 28, 4096)
    res = FAT12Image.from_bytes(raw).fsck()
    assert not res.ok
    assert any("requires 8 clusters" in e for e in res.errors)


def test_cli_create_inject_and_list_roundtrip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI --create, --inject, and --list work end-to-end without external mtools."""
    boot_path = tmp_path / "boot.bin"
    boot_path.write_bytes(build_default_boot_sector())

    kernel_path = tmp_path / "kernel.bin"
    kernel_path.write_bytes(b"\xEA\x00\x00\x00\x10" * 40)

    host_bin_dir = tmp_path / "host_bin"
    host_bin_dir.mkdir()
    (host_bin_dir / "sh.bin").write_bytes(b"SHELL_BYTES")
    (host_bin_dir / "ls.bin").write_bytes(b"LS_BYTES")

    out_img = tmp_path / "built.img"
    rc_create = fat12_mod.main(
        [
            "--create",
            str(out_img),
            "--boot",
            str(boot_path),
            "--mkdir",
            "/ETC",
            "/HOME",
            "--add",
            f"/KERNEL.BIN={kernel_path}",
            "--add-dir",
            f"/BIN={host_bin_dir}",
        ]
    )
    assert rc_create == 0
    assert out_img.stat().st_size == IMAGE_SIZE

    extra_cfg = tmp_path / "sys.cfg"
    extra_cfg.write_bytes(b"3,7,1")
    rc_inject = fat12_mod.main(
        ["--inject", str(out_img), f"/ETC/SYS.CFG={extra_cfg}"]
    )
    assert rc_inject == 0

    capsys.readouterr()
    rc_list = fat12_mod.main(["--list", str(out_img)])
    assert rc_list == 0
    listed_out = capsys.readouterr().out
    assert "/KERNEL.BIN" in listed_out
    assert "/BIN/SH.BIN" in listed_out
    assert "/ETC/SYS.CFG" in listed_out

    loaded = FAT12Image.from_file(out_img)
    assert loaded.read_file("/ETC/SYS.CFG") == b"3,7,1"
    assert loaded.fsck().ok


def test_check_floppy_budget_fresh_image_and_limits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """check_floppy_budget passes clean images and enforces cluster, kernel, and app limits."""
    img = FAT12Image()
    img.upsert_file("/KERNEL.BIN", b"K" * 4096)
    img.upsert_file("/BIN/CALC.BIN", b"C" * 2048)
    img.upsert_file("/ETC/SYS.CFG", b"3,7,1")
    img_path = tmp_path / "clean.img"
    img.save(img_path)

    capsys.readouterr()
    rc_ok = budget_mod.main([str(img_path)])
    out_ok = capsys.readouterr().out
    assert rc_ok == 0
    assert "/ 2847" in out_ok
    assert "Directory breakdown:" in out_ok
    assert "Top 10 largest files:" in out_ok
    assert "BUDGET GATE: PASS" in out_ok

    # Enforce tight kernel limit -> must fail
    rc_kern_fail = budget_mod.main([str(img_path), "--max-kernel-bytes", "1024"])
    assert rc_kern_fail == 1

    # Enforce tight app limit -> must fail
    rc_app_fail = budget_mod.main([str(img_path), "--max-app-bytes", "1024"])
    assert rc_app_fail == 1

    # Enforce tiny cluster percentage -> must fail
    rc_pct_fail = budget_mod.main([str(img_path), "--max-used-percent", "0.1"])
    assert rc_pct_fail == 1


def test_check_floppy_budget_on_repo_os_image(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """check_floppy_budget validates the existing os-image.img with --allow-lfn --max-used-percent 95."""
    os_img_path = REPO_ROOT / "os-image.img"
    if not os_img_path.is_file():
        pytest.skip("os-image.img not present in workspace root")

    report = check_floppy_budget(
        os_img_path,
        allow_lfn=True,
        max_used_percent=95.0,
    )
    assert report.fsck.ok, f"os-image.img fsck failed: {report.fsck.errors}"
    assert report.ok, f"os-image.img budget gate failed: {report.budget_violations}"
    assert 0 < report.used_clusters < DATA_CLUSTERS

    capsys.readouterr()
    rc = budget_mod.main(
        [str(os_img_path), "--allow-lfn", "--max-used-percent", "95"]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert f"{report.used_clusters} / 2847" in out
    assert "BUDGET GATE: PASS" in out

    parsed = FAT12Image.from_file(os_img_path)
    assert parsed.exists("/KERNEL.BIN")
    assert len(parsed.read_file("/KERNEL.BIN")) > 0
