# tests/unit/lamaos_vm_mocks.py
"""
Mock LamaOS Kernel & Subsystem Interrupt Handlers (`LamaOSVMMocks`) for `X86SegVM`:
  - INT 0x80: Kernel Syscalls (ticks32, kheap, hierarchical VFS, MCB paragraph
              allocator 0x3000..0x7FFF, unified CLI args, 16-slot env, IPC queues)
  - INT 0x81: SYSUI Event Injector & Draw Call Log
  - INT 0x82: SYSNET Mock Ping / DNS / HTTP
"""
from collections import deque
import posixpath
import shlex
from typing import Any, Deque, Dict, List, Optional, Set, Tuple, Union

from tests.unit.x86_asm_vm import X86AsmVM

# INT 0x80 Syscall Numbers
SYS_VERSION = 0
SYS_TICKS = 1
SYS_SYSCALL_COUNT = 2
SYS_KHEAP_ALLOC = 3
SYS_KHEAP_FREE = 4
SYS_KHEAP_USED = 5
SYS_SERIAL_LOG = 6
SYS_BEEP = 7
SYS_POWER = 8
SYS_TASK_STEP = 9
SYS_FS_EXISTS = 10
SYS_FS_SIZE = 11
SYS_FS_READ = 12
SYS_FS_WRITE = 13
SYS_FS_DELETE = 14
SYS_FS_ENTRY = 15
SYS_SET_CMDLINE = 16
SYS_GET_CMDLINE = 17
SYS_RTC = 18
SYS_DRV_INFO = 19
SYS_FS_LOAD_SEG = 20
SYS_FS_RENAME = 21
SYS_TASK_CTL = 22
SYS_KLOG = 23
SYS_ENV = 24
SYS_IPC = 25
SYS_VIDEO = 26
SYS_SOUND = 27
SYS_TIMER = 28
SYS_WORKSPACE = 29
SYS_TOAST = 30
SYS_TICKS32 = 31
SYS_VFS_MKDIR = 32
SYS_VFS_CHDIR = 33
SYS_VFS_GETCWD = 34
SYS_VFS_RMDIR = 35
SYS_VFS_LISTDIR = 36
SYS_CLI_ARGS = 37
SYS_MCB_ALLOC = 40
SYS_MCB_FREE = 41
SYS_MCB_STAT = 42

# INT 0x81 SYSUI Function Codes & Event Types
SYSUI_INIT = 0
SYSUI_POLL_EVENT = 1
SYSUI_DRAW_RECT = 2
SYSUI_DRAW_TEXT = 3
SYSUI_DRAW_WINDOW = 4
SYSUI_DRAW_BUTTON = 5
SYSUI_FLIP = 6
SYSUI_CLEAR = 7
SYSUI_EVENT_COUNT = 8

UI_EVT_NONE = 0
UI_EVT_KEY = 1
UI_EVT_MOUSE_MOVE = 2
UI_EVT_MOUSE_DOWN = 3
UI_EVT_MOUSE_UP = 4
UI_EVT_CLOSE = 5
UI_EVT_TIMER = 6

# INT 0x82 SYSNET Function Codes
SYSNET_STATUS = 0
SYSNET_PING = 1
SYSNET_DNS = 2
SYSNET_HTTP_GET = 3
SYSNET_HTTP_POST = 4


class LamaOSVMMocks:
    """Pluggable LamaOS INT 0x80 / 0x81 / 0x82 mock suite for `X86SegVM`."""

    KERNEL_SEG = 0x1000
    KHEAP_START = 0xA000
    KHEAP_END = 0xE000

    MCB_START_SEG = 0x3000
    MCB_END_SEG = 0x7FFF  # Inclusive usable ceiling (0x3000..0x7FFF = 0x5000 paragraphs)
    MCB_SIG_CONT = 0x4D   # 'M'
    MCB_SIG_LAST = 0x5A   # 'Z'

    ENV_MAX_SLOTS = 16
    IPC_CHANNELS = 8
    IPC_MAX_DEPTH = 32

    def __init__(self, vm: Optional[X86AsmVM] = None, *, ticks: int = 0):
        self.vm: Optional[X86AsmVM] = None
        self.kernel_version: int = 0x0500
        self.ticks: int = ticks & 0xFFFFFFFF
        self.syscall_count: int = 0

        # Kernel Arena Heap (0x1000:0xA000..0xE000)
        self.kheap_ptr: int = self.KHEAP_START

        # Hierarchical In-Memory VFS
        self.cwd: str = "/"
        self.vfs_dirs: Set[str] = {"/"}
        self.vfs_files: Dict[str, bytes] = {}

        # Unified CLI Arguments
        self.raw_cmdline: str = ""
        self.cli_args: List[str] = []

        # 16-Slot Environment Store
        self.env_slots: List[Optional[Tuple[str, str]]] = [None] * self.ENV_MAX_SLOTS
        self.env_slots[0] = ("USER", "root")
        self.env_slots[1] = ("HOST", "lama-pc")
        self.env_slots[2] = ("PATH", "/bin")
        self.env_slots[3] = ("OS", "LamaOS_v5.0")

        # Multi-Channel FIFO IPC Queues
        self.ipc_queues: List[Deque[bytes]] = [deque() for _ in range(self.IPC_CHANNELS)]

        # Sound / Serial /Timers / Toast
        self.serial_logs: List[str] = []
        self.beeps: List[Tuple[int, int]] = []
        self.sound_muted: int = 0
        self.timers: Dict[int, Tuple[bool, int, int]] = {}
        self.toast_state: Optional[Tuple[str, int, int]] = None

        # INT 0x81 SYSUI State
        self.ui_events: Deque[Tuple[int, int, int, int]] = deque()
        self.draw_log: List[Dict[str, Any]] = []
        self.ui_frames: int = 0

        # INT 0x82 SYSNET State
        self.net_online: bool = True
        self.dns_records: Dict[str, Tuple[int, int, int, int]] = {
            "localhost": (127, 0, 0, 1),
            "lamaos.org": (93, 184, 216, 34),
            "api.local": (10, 0, 2, 15),
        }
        self.ping_hosts: Dict[str, int] = {
            "127.0.0.1": 1,
            "localhost": 1,
            "10.0.2.15": 8,
            "93.184.216.34": 24,
        }
        self.http_routes: Dict[Tuple[str, str], Tuple[int, bytes]] = {
            ("GET", "http://localhost/"): (200, b"OK"),
            ("GET", "http://lamaos.org/status"): (200, b"LamaOS Net Ready"),
        }
        self.net_log: List[Dict[str, Any]] = []

        if vm is not None:
            self.attach(vm)

    def attach(self, vm: X86AsmVM) -> "LamaOSVMMocks":
        """Attach INT 0x80, INT 0x81, and INT 0x82 handlers and initialize kernel/MCB RAM."""
        self.vm = vm
        vm.register_int_handler(0x80, self.handle_int80)
        vm.register_int_handler(0x81, self.handle_int81)
        vm.register_int_handler(0x82, self.handle_int82)

        # Mirror LamaOS Kernel header fields into segment 0x1000
        vm.write16(self.KERNEL_SEG, 0x9800, 0x4C4B)  # "LK"
        vm.write16(self.KERNEL_SEG, 0x9802, self.kernel_version)
        self._sync_ticks_to_ram()
        vm.write16(self.KERNEL_SEG, 0x9806, self.syscall_count & 0xFFFF)

        # Initialize MCB arena across physical segments 0x3000..0x7FFF
        self.mcb_init()
        return self

    # ------------------------------------------------------------------
    # Ticks32 Helpers
    # ------------------------------------------------------------------
    def _sync_ticks_to_ram(self) -> None:
        if self.vm is not None:
            self.vm.write16(self.KERNEL_SEG, 0x9804, self.ticks & 0xFFFF)
            self.vm.write16(self.KERNEL_SEG, 0x9828, (self.ticks >> 16) & 0xFFFF)

    def set_ticks(self, value: int) -> None:
        self.ticks = value & 0xFFFFFFFF
        self._sync_ticks_to_ram()

    def advance_ticks(self, delta: int) -> int:
        self.ticks = (self.ticks + delta) & 0xFFFFFFFF
        self._sync_ticks_to_ram()
        return self.ticks

    # ------------------------------------------------------------------
    # MCB Paragraph Allocator (Segments 0x3000..0x7FFF)
    # ------------------------------------------------------------------
    def _write_mcb(self, mcb_seg: int, sig: int, owner: int, size_paras: int) -> None:
        assert self.vm is not None
        if not (self.MCB_START_SEG <= mcb_seg <= self.MCB_END_SEG):
            raise RuntimeError(f"MCB header segment out of arena range: 0x{mcb_seg:04X}")
        self.vm.write8(mcb_seg, 0, sig & 0xFF)
        self.vm.write16(mcb_seg, 1, owner & 0xFFFF)
        self.vm.write16(mcb_seg, 3, size_paras & 0xFFFF)
        for k in range(5, 16):
            self.vm.write8(mcb_seg, k, 0)

    def _read_mcb(self, mcb_seg: int) -> Tuple[int, int, int]:
        assert self.vm is not None
        sig = self.vm.read8(mcb_seg, 0)
        owner = self.vm.read16(mcb_seg, 1)
        size_paras = self.vm.read16(mcb_seg, 3)
        return sig, owner, size_paras

    def mcb_init(self) -> None:
        """Initialize single free MCB covering segments 0x3000..0x7FFF (0x4FFF usable paras)."""
        if self.vm is None:
            return
        initial_paras = self.MCB_END_SEG - self.MCB_START_SEG  # 0x4FFF
        self._write_mcb(self.MCB_START_SEG, self.MCB_SIG_LAST, 0x0000, initial_paras)

    def mcb_coalesce(self) -> None:
        """Coalesce adjacent free MCB blocks across 0x3000..0x7FFF."""
        if self.vm is None:
            return
        cur = self.MCB_START_SEG
        while self.MCB_START_SEG <= cur <= self.MCB_END_SEG:
            sig, owner, sz = self._read_mcb(cur)
            if sig not in (self.MCB_SIG_CONT, self.MCB_SIG_LAST):
                break
            if sig == self.MCB_SIG_LAST:
                break
            nxt = cur + 1 + sz
            if nxt > self.MCB_END_SEG:
                break
            nsig, nowner, nsz = self._read_mcb(nxt)
            if nsig not in (self.MCB_SIG_CONT, self.MCB_SIG_LAST):
                break
            if owner == 0 and nowner == 0:
                merged_sz = sz + 1 + nsz
                self._write_mcb(cur, nsig, 0, merged_sz)
                # Stay at `cur` to merge any further adjacent free blocks
                continue
            cur = nxt

    def mcb_alloc(self, paragraphs: int, owner: Optional[int] = None) -> int:
        """Allocate `paragraphs` (16B units) from 0x3000..0x7FFF. Returns usable seg or 0."""
        if self.vm is None or paragraphs <= 0:
            return 0
        self.mcb_coalesce()
        cur = self.MCB_START_SEG
        while self.MCB_START_SEG <= cur <= self.MCB_END_SEG:
            sig, blk_owner, sz = self._read_mcb(cur)
            if sig not in (self.MCB_SIG_CONT, self.MCB_SIG_LAST):
                return 0
            if blk_owner == 0 and sz >= paragraphs:
                usable_seg = cur + 1
                eff_owner = (usable_seg if not owner else owner) & 0xFFFF
                if sz >= paragraphs + 2:
                    rem_mcb = cur + 1 + paragraphs
                    rem_sz = sz - paragraphs - 1
                    self._write_mcb(cur, self.MCB_SIG_CONT, eff_owner, paragraphs)
                    self._write_mcb(rem_mcb, sig, 0x0000, rem_sz)
                else:
                    self._write_mcb(cur, sig, eff_owner, sz)
                return usable_seg
            if sig == self.MCB_SIG_LAST:
                break
            cur = cur + 1 + sz
        return 0

    def mcb_free(self, usable_seg: int) -> bool:
        """Free a previously allocated segment in 0x3001..0x7FFF and coalesce free blocks."""
        if self.vm is None:
            return False
        mcb_seg = usable_seg - 1
        if not (self.MCB_START_SEG <= mcb_seg < self.MCB_END_SEG):
            return False
        sig, owner, sz = self._read_mcb(mcb_seg)
        if sig not in (self.MCB_SIG_CONT, self.MCB_SIG_LAST) or owner == 0:
            return False
        self._write_mcb(mcb_seg, sig, 0x0000, sz)
        self.mcb_coalesce()
        return True

    def mcb_stats(self) -> Tuple[int, int]:
        """Return `(total_free_paragraphs, largest_free_paragraphs)` in 0x3000..0x7FFF."""
        if self.vm is None:
            return 0, 0
        self.mcb_coalesce()
        total_free = 0
        largest_free = 0
        cur = self.MCB_START_SEG
        while self.MCB_START_SEG <= cur <= self.MCB_END_SEG:
            sig, owner, sz = self._read_mcb(cur)
            if sig not in (self.MCB_SIG_CONT, self.MCB_SIG_LAST):
                break
            if owner == 0:
                total_free += sz
                if sz > largest_free:
                    largest_free = sz
            if sig == self.MCB_SIG_LAST:
                break
            cur = cur + 1 + sz
        return total_free, largest_free

    def mcb_resize(self, usable_seg: int, new_paragraphs: int) -> bool:
        """Resize an allocated MCB block in place if space permits."""
        if self.vm is None or new_paragraphs <= 0:
            return False
        mcb_seg = usable_seg - 1
        if not (self.MCB_START_SEG <= mcb_seg < self.MCB_END_SEG):
            return False
        sig, owner, sz = self._read_mcb(mcb_seg)
        if sig not in (self.MCB_SIG_CONT, self.MCB_SIG_LAST) or owner == 0:
            return False
        if new_paragraphs == sz:
            return True
        if new_paragraphs < sz:
            if sz - new_paragraphs >= 2:
                rem_mcb = mcb_seg + 1 + new_paragraphs
                rem_sz = sz - new_paragraphs - 1
                self._write_mcb(mcb_seg, self.MCB_SIG_CONT, owner, new_paragraphs)
                self._write_mcb(rem_mcb, sig, 0x0000, rem_sz)
                self.mcb_coalesce()
            return True
        # Grow into immediately following free MCB if available
        if sig == self.MCB_SIG_LAST:
            return False
        nxt = mcb_seg + 1 + sz
        nsig, nowner, nsz = self._read_mcb(nxt)
        if nowner != 0:
            return False
        combined = sz + 1 + nsz
        if combined < new_paragraphs:
            return False
        if combined >= new_paragraphs + 2:
            rem_mcb = mcb_seg + 1 + new_paragraphs
            rem_sz = combined - new_paragraphs - 1
            self._write_mcb(mcb_seg, self.MCB_SIG_CONT, owner, new_paragraphs)
            self._write_mcb(rem_mcb, nsig, 0x0000, rem_sz)
        else:
            self._write_mcb(mcb_seg, nsig, owner, combined)
        return True

    # ------------------------------------------------------------------
    # Hierarchical VFS Helpers
    # ------------------------------------------------------------------
    def normalize_path(self, raw_path: str) -> str:
        p = raw_path.strip().replace('\\', '/')
        if len(p) >= 2 and p[1] == ':' and p[0].isalpha():
            p = p[2:]
            if not p.startswith('/'):
                p = '/' + p
        if not p:
            return self.cwd
        if not p.startswith('/'):
            p = posixpath.join(self.cwd, p)
        norm = posixpath.normpath(p)
        if not norm.startswith('/'):
            norm = '/' + norm
        return norm

    def _ensure_parent_dirs(self, norm_path: str) -> None:
        parent = posixpath.dirname(norm_path)
        while parent and parent not in self.vfs_dirs:
            self.vfs_dirs.add(parent)
            nxt = posixpath.dirname(parent)
            if nxt == parent:
                break
            parent = nxt

    def vfs_mkdir(self, path: str) -> bool:
        norm = self.normalize_path(path)
        if norm in self.vfs_files:
            return False
        self._ensure_parent_dirs(norm)
        self.vfs_dirs.add(norm)
        return True

    def vfs_chdir(self, path: str) -> bool:
        norm = self.normalize_path(path)
        if norm in self.vfs_dirs:
            self.cwd = norm
            return True
        return False

    def vfs_rmdir(self, path: str) -> bool:
        norm = self.normalize_path(path)
        if norm == "/" or norm not in self.vfs_dirs:
            return False
        prefix = norm + "/"
        if any(d.startswith(prefix) for d in self.vfs_dirs) or any(f.startswith(prefix) for f in self.vfs_files):
            return False
        self.vfs_dirs.remove(norm)
        if self.cwd == norm:
            self.cwd = posixpath.dirname(norm) or "/"
        return True

    def vfs_write(self, path: str, content: Union[bytes, str]) -> int:
        norm = self.normalize_path(path)
        data = content.encode('cp866', errors='replace') if isinstance(content, str) else bytes(content)
        self._ensure_parent_dirs(norm)
        self.vfs_files[norm] = data
        return len(data)

    def vfs_read(self, path: str) -> Optional[bytes]:
        norm = self.normalize_path(path)
        if norm in self.vfs_files:
            return self.vfs_files[norm]
        # Case-insensitive fallback for legacy 8.3 paths
        low = norm.lower()
        for k, v in self.vfs_files.items():
            if k.lower() == low:
                return v
        return None

    def vfs_delete(self, path: str) -> bool:
        norm = self.normalize_path(path)
        if norm in self.vfs_files:
            del self.vfs_files[norm]
            return True
        return False

    def vfs_listdir(self, path: Optional[str] = None) -> List[str]:
        target = self.cwd if not path else self.normalize_path(path)
        if target not in self.vfs_dirs:
            return []
        prefix = "/" if target == "/" else (target + "/")
        entries: Set[str] = set()
        for d in self.vfs_dirs:
            if d != target and d.startswith(prefix):
                rel = d[len(prefix):]
                if '/' not in rel and rel:
                    entries.add(rel + "/")
        for f in self.vfs_files:
            if f.startswith(prefix):
                rel = f[len(prefix):]
                if '/' not in rel and rel:
                    entries.add(rel)
        return sorted(entries)

    # ------------------------------------------------------------------
    # Unified CLI Arguments & 16-Slot Env Helpers
    # ------------------------------------------------------------------
    def set_cli_args(self, args_or_cmdline: Union[str, List[str]]) -> int:
        if isinstance(args_or_cmdline, str):
            self.raw_cmdline = args_or_cmdline
            try:
                self.cli_args = shlex.split(args_or_cmdline)
            except ValueError:
                self.cli_args = args_or_cmdline.split()
        else:
            self.cli_args = [str(a) for a in args_or_cmdline]
            self.raw_cmdline = " ".join(self.cli_args)
        return len(self.cli_args)

    def env_get(self, key: str) -> Optional[str]:
        for slot in self.env_slots:
            if slot is not None and slot[0] == key:
                return slot[1]
        return None

    def env_set(self, key: str, value: str) -> bool:
        if not key:
            return False
        for idx, slot in enumerate(self.env_slots):
            if slot is not None and slot[0] == key:
                self.env_slots[idx] = (key, value)
                return True
        for idx, slot in enumerate(self.env_slots):
            if slot is None:
                self.env_slots[idx] = (key, value)
                return True
        return False

    def env_unset(self, key: str) -> bool:
        for idx, slot in enumerate(self.env_slots):
            if slot is not None and slot[0] == key:
                self.env_slots[idx] = None
                return True
        return False

    def env_count(self) -> int:
        return sum(1 for s in self.env_slots if s is not None)

    # ------------------------------------------------------------------
    # SYSUI & SYSNET Test Configuration Helpers
    # ------------------------------------------------------------------
    def inject_ui_event(self, evt_type: int, p1: int = 0, p2: int = 0, p3: int = 0) -> None:
        self.ui_events.append((evt_type & 0xFFFF, p1 & 0xFFFF, p2 & 0xFFFF, p3 & 0xFFFF))

    def inject_key(self, keycode: int, modifiers: int = 0) -> None:
        self.inject_ui_event(UI_EVT_KEY, keycode, modifiers, 0)

    def inject_mouse(self, x: int, y: int, buttons: int = 1, evt_type: int = UI_EVT_MOUSE_DOWN) -> None:
        self.inject_ui_event(evt_type, x, y, buttons)

    def register_dns(self, hostname: str, ip: Union[str, Tuple[int, int, int, int]]) -> None:
        if isinstance(ip, str):
            octets = tuple(int(p) & 0xFF for p in ip.strip().split('.'))
            if len(octets) != 4:
                raise ValueError(f"Invalid IPv4 string: {ip}")
            ip_tuple = (octets[0], octets[1], octets[2], octets[3])
        else:
            ip_tuple = (ip[0] & 0xFF, ip[1] & 0xFF, ip[2] & 0xFF, ip[3] & 0xFF)
        self.dns_records[hostname.lower()] = ip_tuple
        ip_str = ".".join(str(x) for x in ip_tuple)
        self.ping_hosts.setdefault(ip_str, 15)
        self.ping_hosts.setdefault(hostname.lower(), 15)

    def register_ping(self, target: str, rtt_ms: int) -> None:
        self.ping_hosts[target.lower()] = rtt_ms

    def register_http(
        self,
        url: str,
        status: int = 200,
        body: Union[bytes, str] = b"OK",
        method: str = "GET",
    ) -> None:
        raw = body.encode('cp866', errors='replace') if isinstance(body, str) else bytes(body)
        self.http_routes[(method.upper(), url)] = (status, raw)

    # ------------------------------------------------------------------
    # INT 0x80: Kernel Syscall Handler
    # ------------------------------------------------------------------
    def handle_int80(self, vm: X86AsmVM) -> None:
        self.syscall_count += 1
        vm.write16(self.KERNEL_SEG, 0x9806, self.syscall_count & 0xFFFF)

        sys_num = vm.regs['ax'] & 0xFFFF
        bx = vm.regs['bx'] & 0xFFFF
        cx = vm.regs['cx'] & 0xFFFF
        dx = vm.regs['dx'] & 0xFFFF
        ds = vm.regs['ds'] & 0xFFFF
        vm.cf = False

        if sys_num == SYS_VERSION:
            vm.regs['ax'] = self.kernel_version & 0xFFFF

        elif sys_num in (SYS_TICKS, SYS_TICKS32):
            vm.regs['ax'] = self.ticks & 0xFFFF
            vm.regs['dx'] = (self.ticks >> 16) & 0xFFFF
            if sys_num == SYS_TICKS32 and bx != 0:
                vm.write32(ds, bx, self.ticks)

        elif sys_num == SYS_SYSCALL_COUNT:
            vm.regs['ax'] = self.syscall_count & 0xFFFF

        elif sys_num == SYS_KHEAP_ALLOC:
            if bx == 0 or (self.kheap_ptr + bx) > self.KHEAP_END:
                vm.regs['ax'] = 0
                vm.cf = True
            else:
                ptr = self.kheap_ptr
                self.kheap_ptr += bx
                vm.regs['ax'] = ptr & 0xFFFF

        elif sys_num == SYS_KHEAP_FREE:
            if cx == 1:
                self.kheap_ptr = self.KHEAP_START
            vm.regs['ax'] = (self.KHEAP_END - self.kheap_ptr) & 0xFFFF

        elif sys_num == SYS_KHEAP_USED:
            vm.regs['ax'] = (self.kheap_ptr - self.KHEAP_START) & 0xFFFF

        elif sys_num == SYS_SERIAL_LOG:
            msg = vm.read_cstr(ds, bx)
            self.serial_logs.append(msg)
            vm.regs['ax'] = len(msg) & 0xFFFF

        elif sys_num == SYS_BEEP:
            if not self.sound_muted:
                self.beeps.append((bx, cx))
            vm.regs['ax'] = 1

        elif sys_num == SYS_FS_EXISTS:
            path = vm.read_cstr(ds, bx)
            norm = self.normalize_path(path)
            if norm in self.vfs_files or self.vfs_read(path) is not None:
                vm.regs['ax'] = 1
            elif norm in self.vfs_dirs:
                vm.regs['ax'] = 2 if cx == 1 else 1
            else:
                vm.regs['ax'] = 0

        elif sys_num == SYS_FS_SIZE:
            path = vm.read_cstr(ds, bx)
            data = self.vfs_read(path)
            vm.regs['ax'] = (len(data) & 0xFFFF) if data is not None else 0

        elif sys_num == SYS_FS_READ:
            path = vm.read_cstr(ds, bx)
            data = self.vfs_read(path)
            if data is None:
                vm.regs['ax'] = 0
                vm.cf = True
            else:
                chunk = data[:dx]
                vm.write_bytes(ds, cx, chunk)
                if len(chunk) < dx:
                    vm.write8(ds, (cx + len(chunk)) & 0xFFFF, 0)
                vm.regs['ax'] = len(chunk) & 0xFFFF

        elif sys_num == SYS_FS_WRITE:
            path = vm.read_cstr(ds, bx)
            raw = vm.read_bytes(ds, cx, dx)
            written = self.vfs_write(path, raw)
            vm.regs['ax'] = written & 0xFFFF

        elif sys_num == SYS_FS_DELETE:
            path = vm.read_cstr(ds, bx)
            vm.regs['ax'] = 1 if self.vfs_delete(path) else 0

        elif sys_num == SYS_FS_ENTRY:
            entries = self.vfs_listdir()
            if cx == 0:
                vm.regs['ax'] = len(entries) & 0xFFFF
            elif 0 <= bx < len(entries):
                entry_name = entries[bx]
                vm.write_cstr(ds, cx, entry_name, 64)
                full = self.vfs_read(entry_name.rstrip('/'))
                vm.regs['ax'] = (len(full) & 0xFFFF) if full is not None else 1
            else:
                vm.write8(ds, cx, 0)
                vm.regs['ax'] = 0

        elif sys_num == SYS_FS_LOAD_SEG:
            path = vm.read_cstr(ds, bx)
            data = self.vfs_read(path)
            if data is None:
                vm.regs['ax'] = 0
                vm.cf = True
            else:
                vm.write_bytes(cx, dx, data)
                vm.regs['ax'] = len(data) & 0xFFFF

        elif sys_num == SYS_FS_RENAME:
            old_p = self.normalize_path(vm.read_cstr(ds, bx))
            new_p = self.normalize_path(vm.read_cstr(ds, cx))
            if old_p in self.vfs_files:
                self._ensure_parent_dirs(new_p)
                self.vfs_files[new_p] = self.vfs_files.pop(old_p)
                vm.regs['ax'] = 1
            else:
                vm.regs['ax'] = 0

        elif sys_num == SYS_VFS_MKDIR:
            path = vm.read_cstr(ds, bx)
            ok = self.vfs_mkdir(path)
            vm.regs['ax'] = 1 if ok else 0
            vm.cf = not ok

        elif sys_num == SYS_VFS_CHDIR:
            path = vm.read_cstr(ds, bx)
            ok = self.vfs_chdir(path)
            vm.regs['ax'] = 1 if ok else 0
            vm.cf = not ok

        elif sys_num == SYS_VFS_GETCWD:
            max_l = cx if cx > 0 else 256
            n = vm.write_cstr(ds, bx, self.cwd, max_l)
            vm.regs['ax'] = n & 0xFFFF

        elif sys_num == SYS_VFS_RMDIR:
            path = vm.read_cstr(ds, bx)
            ok = self.vfs_rmdir(path)
            vm.regs['ax'] = 1 if ok else 0
            vm.cf = not ok

        elif sys_num == SYS_VFS_LISTDIR:
            dir_p = self.cwd if bx == 0 else vm.read_cstr(ds, bx)
            items = self.vfs_listdir(dir_p)
            if cx == 0:
                vm.regs['ax'] = len(items) & 0xFFFF
            elif 0 <= dx < len(items):
                vm.write_cstr(ds, cx, items[dx], 64)
                vm.regs['ax'] = 1
            else:
                vm.write8(ds, cx, 0)
                vm.regs['ax'] = 0

        elif sys_num == SYS_SET_CMDLINE:
            cmd = vm.read_cstr(ds, bx, 240)
            self.set_cli_args(cmd)
            vm.regs['ax'] = len(self.raw_cmdline) & 0xFFFF

        elif sys_num == SYS_GET_CMDLINE:
            if bx == 0:
                vm.regs['ax'] = len(self.raw_cmdline) & 0xFFFF
            else:
                max_c = cx if cx > 0 else 240
                n = vm.write_cstr(ds, bx, self.raw_cmdline, max_c + 1)
                vm.regs['ax'] = n & 0xFFFF

        elif sys_num == SYS_CLI_ARGS:
            if dx == 0:
                vm.regs['ax'] = len(self.cli_args) & 0xFFFF
            elif dx == 1:
                if 0 <= bx < len(self.cli_args):
                    n = vm.write_cstr(ds, cx, self.cli_args[bx], 128)
                    vm.regs['ax'] = n & 0xFFFF
                else:
                    vm.write8(ds, cx, 0)
                    vm.regs['ax'] = 0
                    vm.cf = True
            elif dx == 2:
                cmd = vm.read_cstr(ds, bx, 240)
                vm.regs['ax'] = self.set_cli_args(cmd) & 0xFFFF
            else:
                vm.regs['ax'] = 0

        elif sys_num == SYS_ENV:
            if dx == 0:
                key = vm.read_cstr(ds, bx, 64)
                val = self.env_get(key)
                if val is None:
                    vm.write8(ds, cx, 0)
                    vm.regs['ax'] = 0
                else:
                    n = vm.write_cstr(ds, cx, val, 128)
                    vm.regs['ax'] = n & 0xFFFF
            elif dx == 1:
                key = vm.read_cstr(ds, bx, 64)
                val = vm.read_cstr(ds, cx, 128)
                ok = self.env_set(key, val)
                vm.regs['ax'] = 1 if ok else 0
                vm.cf = not ok
            elif dx == 3:
                key = vm.read_cstr(ds, bx, 64)
                ok = self.env_unset(key)
                vm.regs['ax'] = 1 if ok else 0
            elif dx == 4:
                vm.regs['ax'] = self.env_count() & 0xFFFF
            else:
                if 0 <= bx < self.ENV_MAX_SLOTS and self.env_slots[bx] is not None:
                    k, v = self.env_slots[bx]
                    kv = f"{k}={v}"
                    n = vm.write_cstr(ds, cx, kv, 192)
                    vm.regs['ax'] = n & 0xFFFF
                else:
                    vm.write8(ds, cx, 0)
                    vm.regs['ax'] = 0

        elif sys_num == SYS_IPC:
            ch = bx % self.IPC_CHANNELS
            q = self.ipc_queues[ch]
            if dx == 0:
                msg_str = vm.read_cstr(ds, cx, 128)
                payload = msg_str.encode('cp866', errors='replace')
                if len(q) >= self.IPC_MAX_DEPTH:
                    vm.regs['ax'] = 0
                    vm.cf = True
                else:
                    q.append(payload)
                    vm.regs['ax'] = len(payload) & 0xFFFF
            elif dx == 1:
                if not q:
                    vm.write8(ds, cx, 0)
                    vm.regs['ax'] = 0
                else:
                    payload = q.popleft()
                    vm.write_bytes(ds, cx, payload)
                    vm.write8(ds, (cx + len(payload)) & 0xFFFF, 0)
                    vm.regs['ax'] = len(payload) & 0xFFFF
            elif dx == 2:
                vm.regs['ax'] = len(q) & 0xFFFF
            elif dx == 3:
                q.clear()
                vm.regs['ax'] = 1
            elif dx == 4:
                if not q:
                    vm.write8(ds, cx, 0)
                    vm.regs['ax'] = 0
                else:
                    payload = q[0]
                    vm.write_bytes(ds, cx, payload)
                    vm.write8(ds, (cx + len(payload)) & 0xFFFF, 0)
                    vm.regs['ax'] = len(payload) & 0xFFFF

        elif sys_num == SYS_SOUND:
            if dx == 0:
                if not self.sound_muted:
                    self.beeps.append((bx, cx))
                    vm.regs['ax'] = 1
                else:
                    vm.regs['ax'] = 0
            elif dx == 1:
                self.sound_muted = bx & 1
                vm.regs['ax'] = self.sound_muted
            else:
                vm.regs['ax'] = self.sound_muted

        elif sys_num == SYS_TIMER:
            slot = bx & 7
            now = self.ticks
            if dx == 0:
                self.timers[slot] = (True, cx, now + cx)
                vm.regs['ax'] = 1
            elif dx == 1:
                active, interval, deadline = self.timers.get(slot, (False, 0, 0))
                if active and now >= deadline:
                    self.timers[slot] = (True, interval, now + interval)
                    vm.regs['ax'] = 1
                else:
                    vm.regs['ax'] = 0
            else:
                self.timers[slot] = (False, 0, 0)
                vm.regs['ax'] = 0

        elif sys_num == SYS_TOAST:
            if dx == 0:
                msg = vm.read_cstr(ds, bx, 54)
                self.toast_state = (msg, cx & 3, self.ticks + 45)
                vm.regs['ax'] = 1
            elif dx == 1:
                if self.toast_state is not None and self.ticks <= self.toast_state[2]:
                    msg, kind, _ = self.toast_state
                    if bx != 0:
                        vm.write_cstr(ds, bx, msg, 55)
                    vm.regs['ax'] = 1 + (kind << 8)
                else:
                    self.toast_state = None
                    vm.regs['ax'] = 0
            else:
                self.toast_state = None
                vm.regs['ax'] = 0

        elif sys_num == SYS_MCB_ALLOC:
            seg = self.mcb_alloc(bx, owner=cx if cx != 0 else None)
            if seg == 0:
                _, largest = self.mcb_stats()
                vm.regs['ax'] = 0
                vm.regs['bx'] = largest & 0xFFFF
                vm.cf = True
            else:
                vm.regs['ax'] = seg & 0xFFFF
                vm.cf = False

        elif sys_num == SYS_MCB_FREE:
            ok = self.mcb_free(bx)
            vm.regs['ax'] = 1 if ok else 0
            vm.cf = not ok

        elif sys_num == SYS_MCB_STAT:
            if dx == 0:
                total_f, largest_f = self.mcb_stats()
                vm.regs['ax'] = total_f & 0xFFFF
                vm.regs['bx'] = largest_f & 0xFFFF
            elif dx == 1:
                ok = self.mcb_resize(bx, cx)
                vm.regs['ax'] = 1 if ok else 0
                vm.cf = not ok
            else:
                vm.regs['ax'] = 0

        else:
            vm.regs['ax'] = 0xFFFF
            vm.cf = True

    # ------------------------------------------------------------------
    # INT 0x81: SYSUI Event Injector & Draw Call Log
    # ------------------------------------------------------------------
    def handle_int81(self, vm: X86AsmVM) -> None:
        op = vm.regs['ax'] & 0xFFFF
        bx = vm.regs['bx'] & 0xFFFF
        cx = vm.regs['cx'] & 0xFFFF
        dx = vm.regs['dx'] & 0xFFFF
        si = vm.regs['si'] & 0xFFFF
        di = vm.regs['di'] & 0xFFFF
        ds = vm.regs['ds'] & 0xFFFF
        vm.cf = False

        if op == SYSUI_INIT:
            self.draw_log.append({"op": "init", "w": bx, "h": cx, "mode": dx})
            vm.regs['ax'] = 1

        elif op == SYSUI_POLL_EVENT:
            if self.ui_events:
                etype, p1, p2, p3 = self.ui_events.popleft()
            else:
                etype, p1, p2, p3 = (UI_EVT_NONE, 0, 0, 0)
            if bx != 0:
                vm.write16(ds, bx, etype)
                vm.write16(ds, (bx + 2) & 0xFFFF, p1)
                vm.write16(ds, (bx + 4) & 0xFFFF, p2)
                vm.write16(ds, (bx + 6) & 0xFFFF, p3)
            vm.regs['ax'] = etype
            vm.regs['bx'] = p1
            vm.regs['cx'] = p2
            vm.regs['dx'] = p3

        elif op == SYSUI_DRAW_RECT:
            self.draw_log.append({
                "op": "rect",
                "x": bx,
                "y": cx,
                "w": dx,
                "h": si,
                "color": di,
            })
            vm.regs['ax'] = 1

        elif op == SYSUI_DRAW_TEXT:
            text = vm.read_cstr(ds, dx, 128)
            self.draw_log.append({
                "op": "text",
                "x": bx,
                "y": cx,
                "text": text,
                "color": si,
            })
            vm.regs['ax'] = len(text) & 0xFFFF

        elif op == SYSUI_DRAW_WINDOW:
            title = vm.read_cstr(ds, dx, 128)
            self.draw_log.append({
                "op": "window",
                "x": bx,
                "y": cx,
                "w": si,
                "h": di,
                "title": title,
            })
            vm.regs['ax'] = 1

        elif op == SYSUI_DRAW_BUTTON:
            label = vm.read_cstr(ds, dx, 128)
            self.draw_log.append({
                "op": "button",
                "x": bx,
                "y": cx,
                "w": si,
                "h": di,
                "label": label,
            })
            vm.regs['ax'] = 1

        elif op == SYSUI_FLIP:
            self.ui_frames += 1
            self.draw_log.append({"op": "flip", "frame": self.ui_frames})
            vm.regs['ax'] = self.ui_frames & 0xFFFF

        elif op == SYSUI_CLEAR:
            self.draw_log.append({"op": "clear", "color": bx})
            vm.regs['ax'] = 1

        elif op == SYSUI_EVENT_COUNT:
            vm.regs['ax'] = len(self.ui_events) & 0xFFFF

        else:
            vm.regs['ax'] = 0xFFFF
            vm.cf = True

    # ------------------------------------------------------------------
    # INT 0x82: SYSNET Mock Ping / DNS / HTTP
    # ------------------------------------------------------------------
    def handle_int82(self, vm: X86AsmVM) -> None:
        op = vm.regs['ax'] & 0xFFFF
        bx = vm.regs['bx'] & 0xFFFF
        cx = vm.regs['cx'] & 0xFFFF
        dx = vm.regs['dx'] & 0xFFFF
        si = vm.regs['si'] & 0xFFFF
        di = vm.regs['di'] & 0xFFFF
        ds = vm.regs['ds'] & 0xFFFF

        if op == SYSNET_STATUS:
            vm.regs['ax'] = 1 if self.net_online else 0
            vm.cf = not self.net_online
            return

        if not self.net_online:
            vm.regs['ax'] = 0xFFFF if op == SYSNET_PING else 0
            vm.regs['dx'] = 0
            vm.cf = True
            return

        if op == SYSNET_PING:
            target = vm.read_cstr(ds, bx, 128).strip()
            low_t = target.lower()
            rtt: Optional[int] = self.ping_hosts.get(low_t)
            if rtt is None and low_t in self.dns_records:
                ip_str = ".".join(str(x) for x in self.dns_records[low_t])
                rtt = self.ping_hosts.get(ip_str, 15)
            self.net_log.append({"op": "ping", "target": target, "rtt": rtt})
            if rtt is not None:
                vm.regs['ax'] = rtt & 0xFFFF
                vm.cf = False
            else:
                vm.regs['ax'] = 0xFFFF
                vm.cf = True

        elif op == SYSNET_DNS:
            host = vm.read_cstr(ds, bx, 128).strip()
            ip_octets = self.dns_records.get(host.lower())
            self.net_log.append({"op": "dns", "host": host, "ip": ip_octets})
            if ip_octets is None:
                vm.regs['ax'] = 0
                vm.regs['dx'] = 0
                vm.cf = True
            else:
                a, b, c, d = ip_octets
                if cx != 0:
                    vm.write8(ds, cx, a)
                    vm.write8(ds, (cx + 1) & 0xFFFF, b)
                    vm.write8(ds, (cx + 2) & 0xFFFF, c)
                    vm.write8(ds, (cx + 3) & 0xFFFF, d)
                vm.regs['dx'] = ((a << 8) | b) & 0xFFFF
                vm.regs['ax'] = ((c << 8) | d) & 0xFFFF
                vm.cf = False

        elif op in (SYSNET_HTTP_GET, SYSNET_HTTP_POST):
            method = "GET" if op == SYSNET_HTTP_GET else "POST"
            url = vm.read_cstr(ds, bx, 256).strip()
            req_body = b""
            if op == SYSNET_HTTP_POST and si != 0:
                if di > 0:
                    req_body = vm.read_bytes(ds, si, di)
                else:
                    req_body = vm.read_cstr(ds, si, 256).encode('cp866', errors='replace')
            route = self.http_routes.get((method, url))
            if route is None and method == "POST":
                route = self.http_routes.get(("GET", url))
            if route is None:
                status, body = 404, b"Not Found"
            else:
                status, body = route
            self.net_log.append({
                "op": f"http_{method.lower()}",
                "url": url,
                "req_body": req_body,
                "status": status,
            })
            copied = body[:dx] if dx > 0 else b""
            if cx != 0 and dx > 0:
                vm.write_bytes(ds, cx, copied)
                if len(copied) < dx:
                    vm.write8(ds, (cx + len(copied)) & 0xFFFF, 0)
            vm.regs['ax'] = status & 0xFFFF
            vm.regs['cx'] = len(copied) & 0xFFFF
            vm.cf = False

        else:
            vm.regs['ax'] = 0xFFFF
            vm.cf = True


__all__ = [
    "LamaOSVMMocks",
    "SYS_VERSION",
    "SYS_TICKS",
    "SYS_TICKS32",
    "SYS_KHEAP_ALLOC",
    "SYS_KHEAP_FREE",
    "SYS_KHEAP_USED",
    "SYS_FS_EXISTS",
    "SYS_FS_SIZE",
    "SYS_FS_READ",
    "SYS_FS_WRITE",
    "SYS_FS_DELETE",
    "SYS_FS_ENTRY",
    "SYS_SET_CMDLINE",
    "SYS_GET_CMDLINE",
    "SYS_FS_LOAD_SEG",
    "SYS_FS_RENAME",
    "SYS_ENV",
    "SYS_IPC",
    "SYS_VFS_MKDIR",
    "SYS_VFS_CHDIR",
    "SYS_VFS_GETCWD",
    "SYS_VFS_RMDIR",
    "SYS_VFS_LISTDIR",
    "SYS_CLI_ARGS",
    "SYS_MCB_ALLOC",
    "SYS_MCB_FREE",
    "SYS_MCB_STAT",
    "SYSUI_INIT",
    "SYSUI_POLL_EVENT",
    "SYSUI_DRAW_RECT",
    "SYSUI_DRAW_TEXT",
    "SYSUI_DRAW_WINDOW",
    "SYSUI_DRAW_BUTTON",
    "SYSUI_FLIP",
    "SYSUI_CLEAR",
    "SYSUI_EVENT_COUNT",
    "UI_EVT_NONE",
    "UI_EVT_KEY",
    "UI_EVT_MOUSE_MOVE",
    "UI_EVT_MOUSE_DOWN",
    "UI_EVT_MOUSE_UP",
    "UI_EVT_CLOSE",
    "UI_EVT_TIMER",
    "SYSNET_STATUS",
    "SYSNET_PING",
    "SYSNET_DNS",
    "SYSNET_HTTP_GET",
    "SYSNET_HTTP_POST",
]
