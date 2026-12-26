/**
 * Live v86 16-bit x86 Real-Mode Hardware Debugger & LamaOS Physical RAM Inspector.
 *
 * Provides:
 *  - Live 16-bit GPRs (AX, BX, CX, DX, SI, DI, BP, SP, IP), Segment Registers (CS, DS, ES, SS),
 *    and FLAGS (CF, ZF, SF, OF, IF, DF)
 *  - Pause / Resume / Single-Step execution controls on the active v86 instance
 *  - Source-line correlation via /api/debug-map/<app>
 *  - Live physical RAM decoders for LamaOS KCB (0x08000 / 0x1000:0x9800),
 *    MCB segment chain (0x30000..0x7FFFF + 0x90000), TCB task slots, and arbitrary seg:off hex dump.
 */
(function () {
  'use strict';

  const GPR_DEFS = [
    { name: 'AX', idx: 0 },
    { name: 'BX', idx: 3 },
    { name: 'CX', idx: 1 },
    { name: 'DX', idx: 2 },
    { name: 'SI', idx: 6 },
    { name: 'DI', idx: 7 },
    { name: 'BP', idx: 5 },
    { name: 'SP', idx: 4 },
  ];

  const SREG_DEFS = [
    { name: 'CS', idx: 1 },
    { name: 'DS', idx: 3 },
    { name: 'ES', idx: 0 },
    { name: 'SS', idx: 2 },
  ];

  const FLAG_DEFS = [
    { name: 'CF', bit: 0, desc: 'Carry Flag' },
    { name: 'ZF', bit: 6, desc: 'Zero Flag' },
    { name: 'SF', bit: 7, desc: 'Sign Flag' },
    { name: 'OF', bit: 11, desc: 'Overflow Flag' },
    { name: 'IF', bit: 9, desc: 'Interrupt Enable Flag' },
    { name: 'DF', bit: 10, desc: 'Direction Flag' },
  ];

  const TCB_STATE_NAMES = {
    0: 'FREE',
    1: 'READY',
    2: 'RUNNING',
    3: 'SLEEP/DONE',
    4: 'BLOCKED',
  };

  let attachedEmulator = null;
  let pollTimer = null;
  let autoPollEnabled = true;
  let activeInspectorTab = 'kcb';
  let hexAddrSpec = '1000:9800';
  let hexByteCount = 128;
  let loadedDebugMap = null;
  let loadedDebugMapApp = '';
  let uiMounted = false;

  function hex16(val) {
    return ((val >>> 0) & 0xFFFF).toString(16).toUpperCase().padStart(4, '0');
  }

  function hex20(val) {
    return ((val >>> 0) & 0xFFFFF).toString(16).toUpperCase().padStart(5, '0');
  }

  function hex8(val) {
    return ((val >>> 0) & 0xFF).toString(16).toUpperCase().padStart(2, '0');
  }

  function escHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function getEmulator() {
    if (attachedEmulator && attachedEmulator.v86 && attachedEmulator.v86.cpu) {
      return attachedEmulator;
    }
    if (typeof window.emulator !== 'undefined' && window.emulator && window.emulator.v86 && window.emulator.v86.cpu) {
      return window.emulator;
    }
    return attachedEmulator || window.emulator || null;
  }

  function getCpu() {
    const emu = getEmulator();
    return emu && emu.v86 && emu.v86.cpu ? emu.v86.cpu : null;
  }

  function readU8(mem, physAddr) {
    if (!mem || physAddr < 0 || physAddr >= mem.length) return 0;
    return mem[physAddr] & 0xFF;
  }

  function readU16(mem, physAddr) {
    if (!mem || physAddr < 0 || physAddr + 1 >= mem.length) return 0;
    return (mem[physAddr] & 0xFF) | ((mem[physAddr + 1] & 0xFF) << 8);
  }

  function readAscii(mem, physAddr, maxLen) {
    let out = '';
    for (let i = 0; i < maxLen; i++) {
      const b = readU8(mem, physAddr + i);
      if (b === 0) break;
      out += (b >= 32 && b < 127) ? String.fromCharCode(b) : '.';
    }
    return out;
  }

  function readCpuSnapshot() {
    const emu = getEmulator();
    const cpu = getCpu();
    if (!cpu || !cpu.reg32 || !cpu.sreg) {
      return null;
    }

    const regs = {};
    for (const def of GPR_DEFS) {
      regs[def.name] = cpu.reg32[def.idx] & 0xFFFF;
    }

    const sregs = {};
    for (const def of SREG_DEFS) {
      sregs[def.name] = cpu.sreg[def.idx] & 0xFFFF;
    }

    const csBase = (cpu.segment_offsets && cpu.segment_offsets.length > 1)
      ? (cpu.segment_offsets[1] >>> 0)
      : ((sregs.CS << 4) >>> 0);

    let linearIp = 0;
    if (typeof cpu.get_real_eip === 'function') {
      linearIp = cpu.get_real_eip() >>> 0;
    } else if (cpu.instruction_pointer && cpu.instruction_pointer.length > 0) {
      linearIp = cpu.instruction_pointer[0] >>> 0;
    }
    regs.IP = (linearIp - csBase) & 0xFFFF;

    let eflags = 0;
    if (typeof cpu.get_eflags === 'function') {
      eflags = cpu.get_eflags() >>> 0;
    } else if (cpu.flags && cpu.flags.length > 0) {
      eflags = cpu.flags[0] >>> 0;
    }
    const flags16 = eflags & 0xFFFF;
    const flags = {};
    for (const f of FLAG_DEFS) {
      flags[f.name] = (flags16 >> f.bit) & 1;
    }

    const running = Boolean(emu && emu.v86 && emu.v86.running);
    const physCsIp = ((sregs.CS << 4) + regs.IP) & 0xFFFFF;
    return {
      running,
      regs,
      sregs,
      flags16,
      flags,
      physCsIp,
      mem: cpu.mem8 || null,
    };
  }

  function decodeMiniX86Instruction(mem, physAddr) {
    if (!mem) return 'N/A';
    const b0 = readU8(mem, physAddr);
    const b1 = readU8(mem, physAddr + 1);
    const w1 = readU16(mem, physAddr + 1);
    const bytesHex = `${hex8(b0)} ${hex8(b1)} ${hex8(readU8(mem, physAddr + 2))}`;
    const simpleMap = {
      0x90: 'nop',
      0xF4: 'hlt',
      0xFA: 'cli',
      0xFB: 'sti',
      0xFC: 'cld',
      0xFD: 'std',
      0xC3: 'ret',
      0xCB: 'retf',
      0xCF: 'iret',
      0xAC: 'lodsb',
      0xAA: 'stosb',
      0xA4: 'movsb',
      0x60: 'pusha',
      0x61: 'popa',
      0x9C: 'pushf',
      0x9D: 'popf',
    };
    if (simpleMap[b0]) return `${bytesHex}  ${simpleMap[b0]}`;
    if (b0 === 0xCD) return `${bytesHex}  int 0x${hex8(b1)}`;
    if (b0 === 0xE8) {
      const rel = (w1 & 0x8000) ? (w1 - 0x10000) : w1;
      return `${bytesHex}  call rel ${rel >= 0 ? '+' : ''}${rel}`;
    }
    if (b0 === 0xE9) {
      const rel = (w1 & 0x8000) ? (w1 - 0x10000) : w1;
      return `${bytesHex}  jmp near ${rel >= 0 ? '+' : ''}${rel}`;
    }
    if (b0 === 0xEB) {
      const rel = (b1 & 0x80) ? (b1 - 0x100) : b1;
      return `${bytesHex}  jmp short ${rel >= 0 ? '+' : ''}${rel}`;
    }
    if (b0 >= 0xB8 && b0 <= 0xBF) {
      const rNames = ['ax', 'cx', 'dx', 'bx', 'sp', 'bp', 'si', 'di'];
      return `${bytesHex}  mov ${rNames[b0 - 0xB8]}, 0x${hex16(w1)}`;
    }
    if (b0 >= 0x50 && b0 <= 0x57) {
      const rNames = ['ax', 'cx', 'dx', 'bx', 'sp', 'bp', 'si', 'di'];
      return `${bytesHex}  push ${rNames[b0 - 0x50]}`;
    }
    if (b0 >= 0x58 && b0 <= 0x5F) {
      const rNames = ['ax', 'cx', 'dx', 'bx', 'sp', 'bp', 'si', 'di'];
      return `${bytesHex}  pop ${rNames[b0 - 0x58]}`;
    }
    return `${bytesHex}  db 0x${hex8(b0)}, 0x${hex8(b1)}`;
  }

  function resolveDebugSourceLine(ipOffset) {
    if (!loadedDebugMap || !Array.isArray(loadedDebugMap.entries) || loadedDebugMap.entries.length === 0) {
      return null;
    }
    const entries = loadedDebugMap.entries;
    let lo = 0;
    let hi = entries.length - 1;
    let best = null;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (entries[mid].offset <= ipOffset) {
        best = entries[mid];
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    return best;
  }

  function decodeKcbRegion(mem) {
    const candidates = [
      { label: '0x0800:0x0000 (0x08000)', phys: 0x08000 },
      { label: '0x1000:0x9800 (0x19800)', phys: 0x19800 },
    ];
    return candidates.map((c) => {
      const magic = readU16(mem, c.phys + 0x00);
      const version = readU16(mem, c.phys + 0x02);
      const ticks = readU16(mem, c.phys + 0x04);
      const syscalls = readU16(mem, c.phys + 0x06);
      const boots = readU16(mem, c.phys + 0x08);
      const pciDevs = readU16(mem, c.phys + 0x0A);
      const drvMask = readU16(mem, c.phys + 0x0E);
      const heapCur = readU16(mem, c.phys + 0x20);
      const heapEnd = readU16(mem, c.phys + 0x22);
      const heapAllocs = readU16(mem, c.phys + 0x24);
      const m0 = magic & 0xFF;
      const m1 = (magic >> 8) & 0xFF;
      const magicStr = ((m0 >= 32 && m0 < 127) ? String.fromCharCode(m0) : '.') +
        ((m1 >= 32 && m1 < 127) ? String.fromCharCode(m1) : '.');
      const isValidLk = magic === 0x4C4B || magic === 0x4B4C || version > 0 || ticks > 0;
      return {
        ...c,
        magic,
        magicStr,
        isValidLk,
        version,
        ticks,
        syscalls,
        boots,
        pciDevs,
        drvMask,
        heapCur,
        heapEnd,
        heapAllocs,
      };
    });
  }

  function decodeMcbChain(mem) {
    const blocks = [];
    // 1. Walk standard paragraph-aligned MCB headers starting at 0x3000:0x0000 (0x30000..0x7FFFF)
    let seg = 0x3000;
    let steps = 0;
    while (seg >= 0x3000 && seg < 0x8000 && steps < 64) {
      const phys = seg << 4;
      const sig = readU8(mem, phys);
      if (sig !== 0x4D && sig !== 0x5A) {
        break;
      }
      const owner = readU16(mem, phys + 1);
      const sizeParas = readU16(mem, phys + 3);
      const tag = readAscii(mem, phys + 8, 8) || (owner === 0 ? '<FREE>' : `PID:${owner}`);
      blocks.push({
        seg,
        phys,
        type: String.fromCharCode(sig),
        owner,
        sizeParas,
        sizeBytes: sizeParas * 16,
        tag,
      });
      if (sig === 0x5A || sizeParas === 0) break;
      seg = seg + 1 + sizeParas;
      steps++;
    }

    // 2. Also inspect LamaOS user/transient segment slots (0x3000..0x7000 + 0x9000)
    const slotSegments = [0x3000, 0x4000, 0x5000, 0x6000, 0x7000, 0x9000];
    const slotSummary = slotSegments.map((s) => {
      const p = s << 4;
      let nonZero = 0;
      for (let i = 0; i < 64; i++) {
        if (readU8(mem, p + i) !== 0) nonZero++;
      }
      const role = s === 0x9000 ? 'Transient Disk/Overlay Arena' : 'User Task/Server Segment';
      return {
        seg: s,
        phys: p,
        occupied: nonZero > 0,
        headWord0: readU16(mem, p),
        headWord1: readU16(mem, p + 2),
        role,
      };
    });

    return { blocks, slotSummary };
  }

  function decodeTcbSlots(mem) {
    // Primary LamaOS TCB table at 0x1000:0x9900 (physical 0x19900), fallback 0x08100 if populated
    const base19900 = 0x19900;
    const base08100 = 0x08100;
    let useBase = base19900;
    let anyPrimary = false;
    for (let i = 0; i < 64; i += 2) {
      if (readU16(mem, base19900 + i) !== 0) {
        anyPrimary = true;
        break;
      }
    }
    if (!anyPrimary) {
      for (let i = 0; i < 64; i += 2) {
        if (readU16(mem, base08100 + i) !== 0) {
          useBase = base08100;
          break;
        }
      }
    }

    const slots = [];
    for (let slot = 0; slot < 8; slot++) {
      const off = useBase + slot * 16;
      const id = readU16(mem, off + 0);
      const sp = readU16(mem, off + 2);
      const ss = readU16(mem, off + 4);
      const entryIp = readU16(mem, off + 6);
      const stateCode = readU16(mem, off + 8);
      const runs = readU16(mem, off + 10);
      slots.push({
        slot,
        phys: off,
        id,
        sp,
        ss,
        entryIp,
        stateCode,
        stateLabel: TCB_STATE_NAMES[stateCode] || `STATE_${stateCode}`,
        runs,
      });
    }
    return { base: useBase, slots };
  }

  function parseSegOffSpec(spec, snap) {
    const raw = (spec || '').trim();
    if (!raw) return { phys: 0x19800, label: '1000:9800' };
    const upper = raw.toUpperCase();
    if (upper === 'CS:IP' && snap) {
      return {
        phys: ((snap.sregs.CS << 4) + snap.regs.IP) & 0xFFFFF,
        label: `${hex16(snap.sregs.CS)}:${hex16(snap.regs.IP)}`,
      };
    }
    if (upper === 'SS:SP' && snap) {
      return {
        phys: ((snap.sregs.SS << 4) + snap.regs.SP) & 0xFFFFF,
        label: `${hex16(snap.sregs.SS)}:${hex16(snap.regs.SP)}`,
      };
    }
    if (raw.includes(':')) {
      const [sPart, oPart] = raw.split(':', 2);
      const seg = parseInt(sPart.replace(/^0x/i, ''), 16);
      const off = parseInt(oPart.replace(/^0x/i, ''), 16);
      if (!Number.isNaN(seg) && !Number.isNaN(off)) {
        const phys = (((seg & 0xFFFF) << 4) + (off & 0xFFFF)) >>> 0;
        return { phys, label: `${hex16(seg)}:${hex16(off)}` };
      }
    }
    const lin = parseInt(raw.replace(/^0x/i, ''), 16);
    if (!Number.isNaN(lin) && lin >= 0) {
      return { phys: lin >>> 0, label: `0x${hex20(lin)}` };
    }
    return { phys: 0x19800, label: '1000:9800' };
  }

  function formatHexDump(mem, startPhys, byteCount) {
    if (!mem) return 'Emulator physical RAM buffer not ready.';
    const lines = [];
    const count = Math.max(16, Math.min(512, byteCount));
    for (let rowOff = 0; rowOff < count; rowOff += 16) {
      const addr = startPhys + rowOff;
      if (addr >= mem.length) break;
      const hexCols = [];
      let asciiCol = '';
      for (let i = 0; i < 16; i++) {
        const b = readU8(mem, addr + i);
        hexCols.push((i === 8 ? ' ' : '') + hex8(b));
        asciiCol += (b >= 32 && b < 127) ? String.fromCharCode(b) : '.';
      }
      lines.push(`${hex20(addr)}  ${hexCols.join(' ')}  |${asciiCol}|`);
    }
    return lines.join('\n');
  }

  async function pauseVm() {
    const emu = getEmulator();
    if (!emu) return;
    try {
      if (typeof emu.stop === 'function') {
        await emu.stop();
      } else if (emu.v86) {
        emu.v86.running = false;
      }
    } catch (err) {
      console.warn('[Debugger] Pause error:', err);
    }
    refreshDebuggerView();
  }

  async function resumeVm() {
    const emu = getEmulator();
    if (!emu) return;
    try {
      if (typeof emu.run === 'function') {
        await emu.run();
      } else if (emu.v86) {
        emu.v86.running = true;
      }
    } catch (err) {
      console.warn('[Debugger] Resume error:', err);
    }
    refreshDebuggerView();
  }

  async function singleStepVm() {
    const emu = getEmulator();
    const cpu = getCpu();
    if (!emu || !cpu) return;

    try {
      if (emu.v86 && emu.v86.running && typeof emu.stop === 'function') {
        await emu.stop();
      }
      if (typeof emu.single_step === 'function') {
        await emu.single_step();
      } else if (typeof cpu.cycle_internal === 'function') {
        if (cpu.in_hlt) cpu.in_hlt[0] = 0;
        cpu.cycle_internal();
      } else if (typeof cpu.do_many_cycles_native === 'function') {
        if (cpu.in_hlt) cpu.in_hlt[0] = 0;
        cpu.do_many_cycles_native();
      } else if (typeof cpu.main_loop === 'function') {
        if (cpu.in_hlt) cpu.in_hlt[0] = 0;
        cpu.main_loop();
        if (emu.v86) emu.v86.running = false;
      }
    } catch (err) {
      console.warn('[Debugger] Single-step error:', err);
    }
    refreshDebuggerView();
  }

  async function loadDebugMapForSelectedApp(appName) {
    const target = (appName || '').trim() || 'calc';
    try {
      const res = await fetch('/api/debug-map/' + encodeURIComponent(target));
      const data = await res.json();
      if (data && data.ok) {
        loadedDebugMap = data;
        loadedDebugMapApp = data.app || target;
        refreshDebuggerView();
      }
    } catch (err) {
      console.warn('[Debugger] Failed loading debug map:', err);
    }
  }

  function mountDebuggerDom() {
    const container = document.getElementById('pview-debug');
    if (!container || uiMounted) return;
    uiMounted = true;

    container.innerHTML = `
      <div class="v86-dbg-root" style="display:flex;flex-direction:column;gap:8px;font-size:12px;line-height:1.45;">
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px;padding-bottom:6px;border-bottom:1px solid #2b2b2b;">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span id="dbg-vm-state-badge" style="padding:1px 7px;border-radius:3px;font-weight:600;background:#1e4620;color:#89d185;">RUNNING</span>
            <button type="button" class="quick-btn" id="dbg-btn-pause" title="Pause x86 CPU">⏸ Pause</button>
            <button type="button" class="quick-btn" id="dbg-btn-resume" title="Resume x86 CPU">▶ Resume</button>
            <button type="button" class="quick-btn" id="dbg-btn-step" title="Single-Step x86 CPU">⏭ Step</button>
            <button type="button" class="quick-btn" id="dbg-btn-refresh" title="Refresh Registers & RAM">↻ Refresh</button>
            <label style="display:inline-flex;align-items:center;gap:4px;color:#9da5b4;cursor:pointer;font-size:11px;">
              <input type="checkbox" id="dbg-chk-autopoll" checked /> Auto (250ms)
            </label>
          </div>
          <div style="display:flex;align-items:center;gap:5px;">
            <input type="text" id="dbg-map-app-input" value="kernel" placeholder="app (e.g. kernel, calc)" style="width:92px;background:#252526;color:#fff;border:1px solid #3c3c3c;border-radius:3px;padding:2px 6px;font-family:var(--font-mono);font-size:11px;" />
            <button type="button" class="quick-btn" id="dbg-btn-load-map" title="Load .tns Debug Map">🗺 Map</button>
          </div>
        </div>

        <div id="dbg-regs-grid" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(88px,1fr));gap:4px;"></div>

        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px;background:#1b1b1d;border:1px solid #2b2b2b;border-radius:3px;padding:4px 8px;">
          <div id="dbg-flags-row" style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;"></div>
          <div id="dbg-csip-disasm" style="color:#dcdcaa;font-family:var(--font-mono);font-size:11.5px;"></div>
        </div>

        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <button type="button" class="quick-btn dbg-ram-tab" data-tab="kcb">KCB (0x08000 / 1000:9800)</button>
          <button type="button" class="quick-btn dbg-ram-tab" data-tab="mcb">MCB Chain (0x30000..0x90000)</button>
          <button type="button" class="quick-btn dbg-ram-tab" data-tab="tcb">TCB Task Slots</button>
          <button type="button" class="quick-btn dbg-ram-tab" data-tab="hex">Hex Dump (seg:off)</button>
        </div>

        <div id="dbg-hex-controls" style="display:none;align-items:center;gap:5px;flex-wrap:wrap;">
          <span style="color:#8b949e;font-size:11px;">Address (seg:off):</span>
          <input type="text" id="dbg-hex-addr-input" value="1000:9800" style="width:105px;background:#252526;color:#fff;border:1px solid #3c3c3c;border-radius:3px;padding:2px 6px;font-family:var(--font-mono);font-size:11px;" />
          <select id="dbg-hex-len-select" class="quick-btn">
            <option value="64">64 B</option>
            <option value="128" selected>128 B</option>
            <option value="256">256 B</option>
          </select>
          <button type="button" class="quick-btn" data-preset="0800:0000">0800:0000</button>
          <button type="button" class="quick-btn" data-preset="1000:9800">1000:9800</button>
          <button type="button" class="quick-btn" data-preset="3000:0000">3000:0000</button>
          <button type="button" class="quick-btn" data-preset="9000:0000">9000:0000</button>
          <button type="button" class="quick-btn" data-preset="B800:0000">B800:0000</button>
          <button type="button" class="quick-btn" data-preset="CS:IP">CS:IP</button>
        </div>

        <div id="dbg-ram-inspector-body" style="background:#141416;border:1px solid #2b2b2b;border-radius:3px;padding:7px 9px;font-family:var(--font-mono);font-size:11.5px;white-space:pre-wrap;overflow-x:auto;"></div>
      </div>
    `;

    document.getElementById('dbg-btn-pause').addEventListener('click', pauseVm);
    document.getElementById('dbg-btn-resume').addEventListener('click', resumeVm);
    document.getElementById('dbg-btn-step').addEventListener('click', singleStepVm);
    document.getElementById('dbg-btn-refresh').addEventListener('click', refreshDebuggerView);
    document.getElementById('dbg-chk-autopoll').addEventListener('change', (ev) => {
      autoPollEnabled = Boolean(ev.target.checked);
    });
    document.getElementById('dbg-btn-load-map').addEventListener('click', () => {
      const inp = document.getElementById('dbg-map-app-input');
      loadDebugMapForSelectedApp(inp ? inp.value : 'kernel');
    });

    container.querySelectorAll('.dbg-ram-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeInspectorTab = btn.getAttribute('data-tab') || 'kcb';
        refreshDebuggerView();
      });
    });

    const hexInput = document.getElementById('dbg-hex-addr-input');
    hexInput.addEventListener('change', () => {
      hexAddrSpec = hexInput.value;
      refreshDebuggerView();
    });
    hexInput.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Enter') {
        hexAddrSpec = hexInput.value;
        refreshDebuggerView();
      }
    });

    const mapInput = document.getElementById('dbg-map-app-input');
    mapInput.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Enter') {
        loadDebugMapForSelectedApp(mapInput.value);
      }
    });

    document.getElementById('dbg-hex-len-select').addEventListener('change', (ev) => {
      hexByteCount = parseInt(ev.target.value, 10) || 128;
      refreshDebuggerView();
    });

    container.querySelectorAll('[data-preset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        hexAddrSpec = btn.getAttribute('data-preset') || '1000:9800';
        hexInput.value = hexAddrSpec;
        refreshDebuggerView();
      });
    });
  }

  function refreshDebuggerView() {
    if (!uiMounted) mountDebuggerDom();
    const container = document.getElementById('pview-debug');
    if (!container) return;

    const snap = readCpuSnapshot();
    const badge = document.getElementById('dbg-vm-state-badge');
    const regsGrid = document.getElementById('dbg-regs-grid');
    const flagsRow = document.getElementById('dbg-flags-row');
    const disasmEl = document.getElementById('dbg-csip-disasm');
    const hexCtrls = document.getElementById('dbg-hex-controls');
    const bodyEl = document.getElementById('dbg-ram-inspector-body');

    container.querySelectorAll('.dbg-ram-tab').forEach((btn) => {
      const active = btn.getAttribute('data-tab') === activeInspectorTab;
      btn.style.borderColor = active ? '#007fd4' : '#3c3c3c';
      btn.style.color = active ? '#ffffff' : '#cccccc';
      btn.style.background = active ? '#04395e' : '#252526';
    });
    hexCtrls.style.display = activeInspectorTab === 'hex' ? 'flex' : 'none';

    if (!snap) {
      badge.textContent = 'VM STARTING';
      badge.style.background = '#3c3c3c';
      badge.style.color = '#cccccc';
      bodyEl.textContent = 'Waiting for v86 x86 CPU & physical memory initialization...';
      return;
    }

    if (snap.running) {
      badge.textContent = 'RUNNING';
      badge.style.background = '#1e4620';
      badge.style.color = '#89d185';
    } else {
      badge.textContent = 'PAUSED';
      badge.style.background = '#5a3e1b';
      badge.style.color = '#cca700';
    }

    const regCards = [];
    for (const rName of ['AX', 'BX', 'CX', 'DX', 'SI', 'DI', 'BP', 'SP', 'IP']) {
      regCards.push(
        `<div style="background:#202022;border:1px solid #2e2e32;border-radius:3px;padding:2px 6px;display:flex;justify-content:space-between;">` +
        `<span style="color:#569cd6;font-weight:600;">${rName}</span>` +
        `<span style="color:#ce9178;">0x${hex16(snap.regs[rName])}</span></div>`
      );
    }
    for (const sName of ['CS', 'DS', 'ES', 'SS']) {
      regCards.push(
        `<div style="background:#1c222b;border:1px solid #2b384b;border-radius:3px;padding:2px 6px;display:flex;justify-content:space-between;">` +
        `<span style="color:#4ec9b0;font-weight:600;">${sName}</span>` +
        `<span style="color:#dcdcaa;">0x${hex16(snap.sregs[sName])}</span></div>`
      );
    }
    regsGrid.innerHTML = regCards.join('');

    flagsRow.innerHTML = `<span style="color:#8b949e;margin-right:2px;">FLAGS 0x${hex16(snap.flags16)}:</span>` +
      FLAG_DEFS.map((f) => {
        const on = snap.flags[f.name] === 1;
        return `<span title="${f.desc}" style="padding:0 5px;border-radius:2px;font-size:11px;font-weight:600;border:1px solid ${on ? '#0e639c' : '#333'};background:${on ? '#094771' : '#222'};color:${on ? '#fff' : '#666'};">${f.name}=${on ? 1 : 0}</span>`;
      }).join('');

    const disasmText = decodeMiniX86Instruction(snap.mem, snap.physCsIp);
    const srcMatch = resolveDebugSourceLine(snap.regs.IP);
    let srcHtml = '';
    if (srcMatch) {
      srcHtml = ` · <a href="#" id="dbg-src-jump-link" style="color:#4fc1ff;text-decoration:underline;">${escHtml(srcMatch.file)}:${srcMatch.line} (${escHtml(srcMatch.symbol)})</a>`;
    } else if (loadedDebugMapApp) {
      srcHtml = ` · <span style="color:#8b949e;">map:${escHtml(loadedDebugMapApp)}</span>`;
    }
    disasmEl.innerHTML = `<span>CS:IP ${hex16(snap.sregs.CS)}:${hex16(snap.regs.IP)} [0x${hex20(snap.physCsIp)}] → ${escHtml(disasmText)}</span>${srcHtml}`;
    const jumpLink = document.getElementById('dbg-src-jump-link');
    if (jumpLink && srcMatch && typeof window.openFileInTab === 'function') {
      jumpLink.onclick = async (ev) => {
        ev.preventDefault();
        await window.openFileInTab(srcMatch.file, true);
      };
    }

    if (activeInspectorTab === 'kcb') {
      const kcbs = decodeKcbRegion(snap.mem);
      const lines = kcbs.map((k) => {
        const heapUsed = (k.heapCur >= 0xA000 && k.heapCur <= 0xE000) ? (k.heapCur - 0xA000) : 0;
        return (
          `[KCB @ ${k.label}] ${k.isValidLk ? '✓ ACTIVE' : '(uninitialized / zero)'}\n` +
          `  Magic: 0x${hex16(k.magic)} ("${k.magicStr}")  |  ABI Ver: 0x${hex16(k.version)}  |  PIT Ticks: ${k.ticks}\n` +
          `  INT 0x80 Syscalls: ${k.syscalls}  |  Shell Boots: ${k.boots}  |  PCI Devs: ${k.pciDevs}  |  DrvMask: 0x${hex16(k.drvMask)}\n` +
          `  Kernel Arena: cur=0x${hex16(k.heapCur)} end=0x${hex16(k.heapEnd)} used=${heapUsed}B allocs=${k.heapAllocs}`
        );
      });
      bodyEl.textContent = lines.join('\n\n');
    } else if (activeInspectorTab === 'mcb') {
      const { blocks, slotSummary } = decodeMcbChain(snap.mem);
      const out = [];
      if (blocks.length > 0) {
        out.push('MCB Paragraph Chain (0x30000..0x7FFFF):');
        for (const b of blocks) {
          out.push(
            `  [${b.type}] Seg 0x${hex16(b.seg)} (0x${hex20(b.phys)})  Owner=0x${hex16(b.owner)}  Size=${b.sizeParas}p (${b.sizeBytes} B)  Tag="${b.tag}"`
          );
        }
        out.push('');
      } else {
        out.push('MCB Chain Header @ 0x3000:0000: (No M/Z paragraph chain active; showing segment arena map)');
      }
      out.push('Physical Segment Arena Map (0x30000..0x7FFFF + 0x90000):');
      for (const s of slotSummary) {
        out.push(
          `  Seg 0x${hex16(s.seg)} [0x${hex20(s.phys)}]  ${s.occupied ? 'POPULATED' : 'FREE     '}  w0=0x${hex16(s.headWord0)} w1=0x${hex16(s.headWord1)}  (${s.role})`
        );
      }
      bodyEl.textContent = out.join('\n');
    } else if (activeInspectorTab === 'tcb') {
      const tcb = decodeTcbSlots(snap.mem);
      const rows = [`LamaOS TCB Task Table @ 0x${hex20(tcb.base)}:`];
      rows.push('  SLOT  PHYS     ID    STATE        SS:SP        ENTRY_IP  RUNS');
      for (const s of tcb.slots) {
        rows.push(
          `  #${s.slot}    0x${hex20(s.phys)}  ${String(s.id).padEnd(4)}  ${s.stateLabel.padEnd(11)}  ${hex16(s.ss)}:${hex16(s.sp)}  0x${hex16(s.entryIp)}    ${s.runs}`
        );
      }
      bodyEl.textContent = rows.join('\n');
    } else {
      const resolved = parseSegOffSpec(hexAddrSpec, snap);
      bodyEl.textContent = `Physical RAM Hex Dump @ ${resolved.label} (linear 0x${hex20(resolved.phys)}, ${hexByteCount} bytes):\n` +
        formatHexDump(snap.mem, resolved.phys, hexByteCount);
    }
  }

  function startAutoPoll() {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(() => {
      if (!autoPollEnabled) return;
      const panel = document.getElementById('pview-debug');
      if (panel && panel.classList.contains('active')) {
        refreshDebuggerView();
      }
    }, 250);
  }

  function attachEmulator(emu) {
    attachedEmulator = emu || window.emulator || null;
    mountDebuggerDom();
    startAutoPoll();
    refreshDebuggerView();
  }

  window.V86HardwareDebugger = {
    attachEmulator,
    refresh: refreshDebuggerView,
    pause: pauseVm,
    resume: resumeVm,
    singleStep: singleStepVm,
    readCpuSnapshot,
    decodeKcbRegion,
    decodeMcbChain,
    decodeTcbSlots,
    loadDebugMap: loadDebugMapForSelectedApp,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      mountDebuggerDom();
      startAutoPoll();
    });
  } else {
    mountDebuggerDom();
    startAutoPoll();
  }
})();
