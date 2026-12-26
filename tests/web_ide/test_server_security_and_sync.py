"""Security, subprocess REPL, differential FAT12 sync, HTTP repo, and frontend module tests for Web IDE."""

from __future__ import annotations

import base64
import os
import shutil
import threading
import pytest

from tools.mkfat12_image import FAT12Image
import web_ide.server as server
from web_ide.services.auth import AUTH_HEADER, get_session_token
from web_ide.services.fat12_sync import (
    clear_cached_overlay,
    upsert_binary_into_image,
)
from web_ide.services.pkg_repo import LPK_MAGIC, crc16_ccitt, parse_lpk_package


@pytest.fixture()
def web_client(tmp_path, monkeypatch):
    """Configured Flask test client with real auth enforcement and isolated temp floppy image."""
    clear_cached_overlay()
    tmp_img = tmp_path / "os-image.img"
    FAT12Image().save(tmp_img)

    monkeypatch.setattr(server, "OS_IMAGE", str(tmp_img))
    monkeypatch.setitem(server.app.config, "TL_OS_IMAGE_PATH", str(tmp_img))
    monkeypatch.setitem(server.app.config, "TESTING_DISABLE_AUTH", False)

    with server.app.test_client() as client:
        yield client, tmp_img

    clear_cached_overlay()


def _auth_headers(extra: dict | None = None) -> dict:
    hdrs = {AUTH_HEADER: get_session_token(server.app)}
    if extra:
        hdrs.update(extra)
    return hdrs


@pytest.mark.web_ide
def test_default_bind_host_and_port_config():
    assert server.DEFAULT_WEB_HOST == "127.0.0.1"
    assert server.DEFAULT_WEB_PORT == 3000
    assert server.resolve_bind_config([], {}) == ("127.0.0.1", 3000)
    assert server.resolve_bind_config(
        [], {"TL_WEB_HOST": "127.0.0.1", "TL_WEB_PORT": "4123"}
    ) == ("127.0.0.1", 4123)
    assert server.resolve_bind_config(["--host", "127.0.0.2", "--port", "8088"], {}) == (
        "127.0.0.2",
        8088,
    )


@pytest.mark.web_ide
def test_index_html_bootstraps_token_and_modular_scripts(web_client):
    client, _ = web_client
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    token = get_session_token(server.app)

    assert "window.__TL_AUTH_TOKEN__" in html
    assert token in html
    assert "X-TL-Auth-Token" in html
    assert "/static/js/debugger_v86.js" in html
    assert "/static/js/serial_console.js" in html
    assert "/static/js/markdown_viewer.js" in html
    assert 'id="ptab-serial"' in html
    assert 'id="pview-serial"' in html


@pytest.mark.web_ide
def test_static_js_modules_served_and_contain_required_features(web_client):
    client, _ = web_client

    dbg_resp = client.get("/static/js/debugger_v86.js")
    assert dbg_resp.status_code == 200
    dbg_js = dbg_resp.get_data(as_text=True)
    for reg in ("AX", "BX", "CX", "DX", "SI", "DI", "BP", "SP", "IP", "CS", "DS", "ES", "SS"):
        assert reg in dbg_js
    for flag in ("CF", "ZF", "SF", "OF", "IF", "DF"):
        assert flag in dbg_js
    assert "0x08000" in dbg_js and "0x19800" in dbg_js
    assert "0x3000" in dbg_js and "0x9000" in dbg_js
    assert "singleStep" in dbg_js

    ser_resp = client.get("/static/js/serial_console.js")
    assert ser_resp.status_code == 200
    ser_js = ser_resp.get_data(as_text=True)
    assert "serial0-output-char" in ser_js
    assert "serial0_send" in ser_js

    md_resp = client.get("/static/js/markdown_viewer.js")
    assert md_resp.status_code == 200
    md_js = md_resp.get_data(as_text=True)
    assert "javascript:" in md_js
    assert "Preview" in md_js and "Source" in md_js


@pytest.mark.web_ide
@pytest.mark.parametrize(
    "endpoint,payload",
    [
        ("/api/save", {"path": "build/unauth.txt", "content": "x", "auto_update": False}),
        ("/api/file", {"path": "build/unauth.txt", "content": "x", "auto_update": False}),
        ("/api/terminal", {"command": "echo hi"}),
        ("/api/repl", {"code": "1 + 1"}),
        ("/api/build", {"program": "calc"}),
        ("/api/qemu/build", {"program": "calc"}),
        ("/api/compile", {"code": "x = 1\n"}),
        ("/api/folder", {"path": "build/unauth_dir"}),
        ("/api/file/rename", {"old_path": "a.txt", "new_name": "b.txt"}),
        ("/api/file/delete", {"path": "build/unauth.txt"}),
        ("/api/floppy/sync", {"files": {"/HOME/A.TXT": "hi"}}),
    ],
)
def test_unauthenticated_post_mutating_endpoints_rejected(web_client, endpoint, payload):
    client, _ = web_client
    resp = client.post(endpoint, json=payload)
    assert resp.status_code in (401, 403)
    body = resp.get_json()
    assert body is not None and body.get("ok") is False


@pytest.mark.web_ide
def test_invalid_auth_token_returns_403(web_client):
    client, _ = web_client
    bad_headers = {AUTH_HEADER: "forged-invalid-session-token"}
    for ep, data in (
        ("/api/save", {"path": "build/x.txt", "content": "1", "auto_update": False}),
        ("/api/terminal", {"command": "echo nope"}),
        ("/api/repl", {"code": "2 + 2"}),
        ("/api/build", {"program": "calc"}),
    ):
        resp = client.post(ep, json=data, headers=bad_headers)
        assert resp.status_code == 403


@pytest.mark.web_ide
@pytest.mark.parametrize("bad_origin", ["http://evil.example", "https://attacker.tld", "null"])
def test_cross_origin_spoofed_origin_rejected_even_with_valid_token(web_client, bad_origin):
    client, _ = web_client
    headers = _auth_headers({"Origin": bad_origin})

    post_resp = client.post(
        "/api/repl",
        json={"code": "40 + 2"},
        headers=headers,
    )
    assert post_resp.status_code == 403

    get_resp = client.get("/api/files", headers={"Origin": bad_origin})
    assert get_resp.status_code == 403


@pytest.mark.web_ide
def test_same_origin_header_with_valid_token_succeeds(web_client):
    client, _ = web_client
    resp = client.post(
        "/api/repl",
        json={"code": "6 * 7", "reset": True},
        headers=_auth_headers({"Origin": "http://localhost"}),
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert "42" in data["output"]


@pytest.mark.web_ide
def test_testing_disable_auth_opt_in_only(web_client, monkeypatch):
    client, _ = web_client
    assert server.app.config["TESTING_DISABLE_AUTH"] is False

    # Opt-in explicitly for testing mode
    monkeypatch.setitem(server.app.config, "TESTING_DISABLE_AUTH", True)
    ok_resp = client.post("/api/repl", json={"code": "10 + 5"})
    assert ok_resp.status_code == 200
    assert "15" in ok_resp.get_json()["output"]

    # Spoofed Origin MUST still be blocked even when TESTING_DISABLE_AUTH is True
    evil_resp = client.post(
        "/api/repl",
        json={"code": "10 + 5"},
        headers={"Origin": "http://evil.example"},
    )
    assert evil_resp.status_code == 403


@pytest.mark.web_ide
@pytest.mark.parametrize(
    "malicious_path",
    [
        "../../Windows/win.ini",
        "..\\..\\Windows\\win.ini",
        "../../../etc/passwd",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "lama_os/../../outside.txt",
        "bad\x00null.txt",
    ],
)
def test_path_traversal_jail_blocks_dotdot_and_drive_escapes(web_client, malicious_path):
    client, _ = web_client
    hdrs = _auth_headers()

    r_get = client.get("/api/file", query_string={"path": malicious_path}, headers=hdrs)
    assert r_get.status_code in (400, 403)

    r_save = client.post(
        "/api/save",
        json={"path": malicious_path, "content": "pwn", "auto_update": False},
        headers=hdrs,
    )
    assert r_save.status_code in (400, 403)

    r_del = client.post("/api/file/delete", json={"path": malicious_path}, headers=hdrs)
    assert r_del.status_code in (400, 403)

    r_dir = client.post("/api/folder", json={"path": malicious_path}, headers=hdrs)
    assert r_dir.status_code in (400, 403)


@pytest.mark.web_ide
def test_authenticated_save_read_and_delete_inside_workspace_jail(web_client):
    client, _ = web_client
    hdrs = _auth_headers()
    rel_dir = "build/tmp_web_ide_jail_test"
    rel_file = f"{rel_dir}/hello_test.txt"
    abs_dir = os.path.join(server.ROOT_DIR, "build", "tmp_web_ide_jail_test")

    try:
        save_resp = client.post(
            "/api/save",
            json={"path": rel_file, "content": "safe workspace content", "auto_update": False},
            headers=hdrs,
        )
        assert save_resp.status_code == 200
        assert save_resp.get_json()["ok"] is True

        read_resp = client.get("/api/file", query_string={"path": rel_file}, headers=hdrs)
        assert read_resp.status_code == 200
        assert read_resp.get_json()["content"] == "safe workspace content"

        del_resp = client.post("/api/file/delete", json={"path": rel_file}, headers=hdrs)
        assert del_resp.status_code == 200
        assert not os.path.exists(os.path.join(server.ROOT_DIR, rel_file))
    finally:
        if os.path.isdir(abs_dir):
            shutil.rmtree(abs_dir, ignore_errors=True)


@pytest.mark.web_ide
def test_repl_sys_exit_returns_cleanly_without_killing_flask(web_client):
    client, _ = web_client
    hdrs = _auth_headers()

    resp = client.post(
        "/api/repl",
        json={"code": 'import sys\nprint("before-exit")\nsys.exit(42)', "reset": True},
        headers=hdrs,
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["exited"] is True
    assert data["exit_code"] == 42
    assert "before-exit" in data["output"]

    # Flask process must still be alive and responsive
    follow_up = client.post(
        "/api/repl",
        json={"code": "21 * 2"},
        headers=hdrs,
    )
    assert follow_up.status_code == 200
    assert "42" in follow_up.get_json()["output"]


@pytest.mark.web_ide
def test_repl_quit_os_exit_and_session_persistence(web_client):
    client, _ = web_client
    hdrs = _auth_headers()

    r1 = client.post("/api/repl", json={"code": "session_val = 120", "reset": True}, headers=hdrs)
    assert r1.status_code == 200 and r1.get_json()["ok"] is True

    r2 = client.post("/api/repl", json={"code": "session_val + 3"}, headers=hdrs)
    assert r2.status_code == 200
    assert "123" in r2.get_json()["output"]

    r_quit = client.post("/api/repl", json={"code": "quit()"}, headers=hdrs)
    assert r_quit.status_code == 200
    assert r_quit.get_json()["exited"] is True

    r_osexit = client.post("/api/repl", json={"code": "import os; os._exit(7)"}, headers=hdrs)
    assert r_osexit.status_code == 200
    assert r_osexit.get_json()["exit_code"] == 7


@pytest.mark.web_ide
def test_repl_infinite_loop_enforces_subprocess_timeout(web_client):
    client, _ = web_client
    resp = client.post(
        "/api/repl",
        json={"code": "while True:\n    pass", "timeout": 0.3},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is False
    assert body["timed_out"] is True


@pytest.mark.web_ide
def test_terminal_repl_mode_isolates_system_exit(web_client):
    client, _ = web_client
    resp = client.post(
        "/api/terminal",
        json={"command": "import sys; sys.exit(9)", "repl_mode": True},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["repl_mode"] is False
    assert body["exit_code"] == 9


@pytest.mark.web_ide
def test_differential_fat12_sync_preserves_guest_notes_across_bin_injection(web_client):
    client, tmp_img = web_client
    hdrs = _auth_headers()

    # 1. Simulate v86 guest floppy where user saved /HOME/NOTES.DAT and /ETC/NET.CFG
    guest_img = FAT12Image()
    guest_img.upsert_file("/KERNEL.BIN", b"\xEA\x00\x00\x00\x10")
    guest_img.upsert_file("/HOME/NOTES.DAT", b"Guest user notes preserved across rebuild!")
    guest_img.upsert_file("/ETC/NET.CFG", b"ip=10.0.2.15\n")
    guest_b64 = base64.b64encode(guest_img.to_bytes()).decode("ascii")

    # 2. Sync guest floppy before reload
    sync_resp = client.post(
        "/api/floppy/sync",
        json={"image_base64": guest_b64},
        headers=hdrs,
    )
    assert sync_resp.status_code == 200
    sync_json = sync_resp.get_json()
    assert sync_json["ok"] is True
    assert "/HOME/NOTES.DAT" in sync_json["synced_files"]
    assert "/ETC/NET.CFG" in sync_json["synced_files"]
    assert sync_json["fsck_ok"] is True

    # 3. Simulate fresh OS rebuild wiping tmp_img, followed by .BIN injection via FAT12Image.upsert_file
    fresh_host = FAT12Image()
    fresh_host.upsert_file("/KERNEL.BIN", b"\x31\xC0\xCF")
    fresh_host.save(tmp_img)

    new_calc_bin = b"\xB8\x2A\x00\xCB"
    ok_inj, dest = upsert_binary_into_image(str(tmp_img), "::CALC.BIN", new_calc_bin)
    assert ok_inj is True
    assert dest == "/CALC.BIN"

    # 4. Verify both new CALC.BIN AND guest /HOME/NOTES.DAT + /ETC/NET.CFG are intact and FAT12 fsck passes
    verified_img = FAT12Image.from_file(tmp_img)
    assert verified_img.fsck().ok is True
    assert verified_img.read_file("/CALC.BIN") == new_calc_bin
    assert verified_img.read_file("/HOME/NOTES.DAT") == b"Guest user notes preserved across rebuild!"
    assert verified_img.read_file("/ETC/NET.CFG") == b"ip=10.0.2.15\n"


@pytest.mark.web_ide
def test_transitive_dependency_inference_for_kernel_drivers_api_sysui_sysnet():
    assert server.infer_program_target("lama_os/kernel/kmemory.tns") == ("kernel", "kernel")
    assert server.infer_program_target("lama_os/kernel/fs/fat12_dir.tns") == ("kernel", "kernel")
    assert server.infer_program_target("lama_os/drivers/drv_serial.tns") == ("kernel", "kernel")
    assert server.infer_program_target("lama_os/api/ui_api.tns") == ("api", "ui_api")

    sysui_kind, sysui_target = server.infer_program_target("lama_os/sysui/compositor.tns")
    assert sysui_kind in ("sysui", "program") and sysui_target is not None

    sysnet_kind, sysnet_target = server.infer_program_target("lama_os/sysnet/http_client.tns")
    assert sysnet_kind in ("sysnet", "program") and sysnet_target is not None


@pytest.mark.web_ide
def test_debug_map_endpoint_maps_asm_offsets_to_tns_lines(web_client):
    client, _ = web_client
    resp = client.get("/api/debug-map/calc")
    assert resp.status_code == 200
    dmap = resp.get_json()
    assert dmap["ok"] is True
    assert dmap["app"] == "calc"
    assert dmap["source_file"].endswith("calc.tns")
    assert len(dmap["entries"]) > 0
    assert len(dmap["offset_to_line"]) > 0
    first_entry = dmap["entries"][0]
    assert "offset" in first_entry and "line" in first_entry and first_entry["line"] >= 1

    trav_resp = client.get("/api/debug-map/..%2F..%2Fetc")
    assert trav_resp.status_code in (400, 403, 404)


@pytest.mark.web_ide
def test_local_http_repo_serves_index_lpk_with_crc16_and_tml(web_client):
    client, _ = web_client

    idx_resp = client.get("/repo/REPO.IDX")
    assert idx_resp.status_code == 200
    idx_text = idx_resp.get_data(as_text=True)
    assert "LPK1" in idx_text
    assert "CALC|" in idx_text and "/repo/CALC.LPK" in idx_text

    lpk_resp = client.get("/repo/CALC.LPK")
    assert lpk_resp.status_code == 200
    lpk_bytes = lpk_resp.get_data()
    assert lpk_bytes[:4] == LPK_MAGIC
    parsed = parse_lpk_package(lpk_bytes)
    assert parsed["magic"] == "LPK1"
    assert parsed["target_name"] == "CALC.BIN"
    assert parsed["crc16"] == crc16_ccitt(parsed["payload"])

    # Corrupting 1 payload byte must fail CRC16 verification
    tampered = bytearray(lpk_bytes)
    tampered[-1] ^= 0xFF
    with pytest.raises(ValueError, match="CRC16"):
        parse_lpk_package(bytes(tampered))

    tml_resp = client.get("/repo/index.tml")
    assert tml_resp.status_code == 200
    tml_text = tml_resp.get_data(as_text=True)
    assert "<h1>Welcome to LamaNet</h1>" in tml_text


@pytest.mark.web_ide
def test_compile_inline_tns_snippet_with_auth(web_client):
    client, _ = web_client
    resp = client.post(
        "/api/compile",
        json={"code": "answer = 40 + 2\nprint(answer)\n"},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert "[BITS 16]" in body["asm"]


@pytest.mark.web_ide
def test_build_lock_thread_safety_under_concurrent_fat12_updates(web_client):
    _, tmp_img = web_client
    errors: list[Exception] = []

    def _worker(idx: int) -> None:
        try:
            with server.BUILD_LOCK:
                upsert_binary_into_image(
                    str(tmp_img),
                    f"::APP{idx}.BIN",
                    f"BIN_PAYLOAD_{idx}".encode("ascii") * 20,
                    extra_overlay={f"/HOME/U{idx}.DAT": f"user_{idx}".encode("ascii")},
                )
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert not errors
    final_img = FAT12Image.from_file(tmp_img)
    assert final_img.fsck().ok is True
    for i in range(6):
        assert final_img.exists(f"/APP{i}.BIN")
        assert final_img.read_file(f"/HOME/U{i}.DAT") == f"user_{i}".encode("ascii")
