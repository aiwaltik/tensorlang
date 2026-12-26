/**
 * Live COM1 (0x3F8) Serial Console for LamaOS & v86.
 *
 * Listens to `emulator.add_listener("serial0-output-char", ...)` (and bridges
 * `serial0-output-byte` when running against v86 builds emitting raw UART bytes)
 * to stream real-time `[BOOT]`, `[MEM]`, `[FS]`, `[NET]`, `dmesg`, and panic
 * diagnostics into the dedicated `Serial (COM1)` panel tab, with Clear/Copy
 * controls and interactive `serial0_send` input.
 */
(function () {
  'use strict';

  const MAX_SERIAL_CHARS = 131072;
  let serialRawBuffer = '';
  let autoScroll = true;
  let unreadLines = 0;
  let currentBoundEmulator = null;
  let uiMounted = false;
  let nativeCharEventSeen = false;

  function escHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function colorizeSerialLine(line) {
    const safe = escHtml(line);
    if (/PANIC|EXCEPTION|FAULT|ERROR|FAIL/i.test(line)) {
      return `<span style="color:#f48771;font-weight:600;">${safe}</span>`;
    }
    if (/\[BOOT\]/i.test(line)) {
      return `<span style="color:#4ec9b0;">${safe}</span>`;
    }
    if (/\[MEM\]/i.test(line)) {
      return `<span style="color:#dcdcaa;">${safe}</span>`;
    }
    if (/\[FS\]|\[FAT12\]/i.test(line)) {
      return `<span style="color:#9cdcfe;">${safe}</span>`;
    }
    if (/\[NET\]|\[IPC\]/i.test(line)) {
      return `<span style="color:#c586c0;">${safe}</span>`;
    }
    if (/\[DRV\]|\[PCI\]|\[IRQ\]/i.test(line)) {
      return `<span style="color:#b5cea8;">${safe}</span>`;
    }
    return safe;
  }

  function renderSerialBuffer() {
    const outEl = document.getElementById('serial-console-output');
    if (!outEl) return;
    if (!serialRawBuffer) {
      outEl.innerHTML = '<span style="color:#6e7681;">[COM1 0x3F8 115200 8N1] Listening for LamaOS kernel UART telemetry ([BOOT], [MEM], [FS], [NET], dmesg)...</span>';
      return;
    }
    const normalized = serialRawBuffer.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    const lines = normalized.split('\n');
    outEl.innerHTML = lines.map(colorizeSerialLine).join('\n');

    if (autoScroll) {
      const scrollHost = document.getElementById('pview-serial');
      if (scrollHost) {
        scrollHost.scrollTop = scrollHost.scrollHeight;
      }
      outEl.scrollTop = outEl.scrollHeight;
    }
  }

  function updateTabBadge() {
    const tabBtn = document.getElementById('ptab-serial');
    if (!tabBtn) return;
    const isActive = tabBtn.classList.contains('active');
    if (isActive) {
      unreadLines = 0;
    }
    tabBtn.textContent = unreadLines > 0 ? `Serial (COM1) (${unreadLines})` : 'Serial (COM1)';
  }

  function handleIncomingSerialChar(ch) {
    if (typeof ch !== 'string' || ch.length === 0) return;
    serialRawBuffer += ch;
    if (serialRawBuffer.length > MAX_SERIAL_CHARS) {
      serialRawBuffer = serialRawBuffer.slice(serialRawBuffer.length - MAX_SERIAL_CHARS);
    }
    if (ch.includes('\n')) {
      const tabBtn = document.getElementById('ptab-serial');
      if (tabBtn && !tabBtn.classList.contains('active')) {
        unreadLines += 1;
        updateTabBadge();
      }
    }
    renderSerialBuffer();
  }

  function sendToSerial0(text, appendCrLf = true) {
    const emu = currentBoundEmulator || window.emulator;
    if (!emu) return false;
    const payload = appendCrLf ? (String(text) + '\r\n') : String(text);
    if (typeof emu.serial0_send === 'function') {
      emu.serial0_send(payload);
      return true;
    }
    if (emu.bus && typeof emu.bus.send === 'function') {
      for (let i = 0; i < payload.length; i++) {
        emu.bus.send('serial0-input', payload.charCodeAt(i) & 0xFF);
      }
      return true;
    }
    return false;
  }

  function clearSerialConsole() {
    serialRawBuffer = '';
    unreadLines = 0;
    updateTabBadge();
    renderSerialBuffer();
  }

  async function copySerialConsole(btnEl) {
    const text = serialRawBuffer || '';
    if (typeof window.copyTextToSystemClipboard === 'function') {
      window.copyTextToSystemClipboard(text, btnEl);
      return;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(text);
      } catch (e) {}
    }
  }

  function mountSerialDom() {
    const container = document.getElementById('pview-serial');
    if (!container || uiMounted) return;
    uiMounted = true;

    container.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding-bottom:6px;margin-bottom:6px;border-bottom:1px solid #2b2b2b;flex-shrink:0;">
        <div style="display:flex;align-items:center;gap:8px;font-size:11.5px;color:#8b949e;">
          <span style="color:#4ec9b0;font-weight:600;">● COM1 (0x3F8)</span>
          <span>UART 16550A Stream</span>
        </div>
        <div style="display:flex;align-items:center;gap:6px;">
          <label style="display:inline-flex;align-items:center;gap:4px;font-size:11px;color:#9da5b4;cursor:pointer;">
            <input type="checkbox" id="serial-chk-autoscroll" checked /> Auto-scroll
          </label>
          <button type="button" class="quick-btn" id="serial-btn-copy" title="Copy COM1 log to clipboard">📋 Copy</button>
          <button type="button" class="quick-btn" id="serial-btn-clear" title="Clear COM1 log">🗑 Clear</button>
        </div>
      </div>
      <div id="serial-console-output" style="flex:1;min-height:60px;overflow-y:auto;white-space:pre-wrap;word-break:break-word;font-family:var(--font-mono);font-size:12px;line-height:1.45;padding-bottom:6px;"></div>
      <div style="display:flex;align-items:center;gap:6px;padding-top:6px;border-top:1px solid #2b2b2b;flex-shrink:0;">
        <span style="color:#4ec9b0;font-family:var(--font-mono);font-size:12px;font-weight:600;">COM1&gt;</span>
        <input type="text" id="serial-input-box" spellcheck="false" autocomplete="off" placeholder="Send text to guest COM1 UART (serial0_send) and press Enter..." style="flex:1;background:#252526;color:#fff;border:1px solid #3c3c3c;border-radius:3px;padding:3px 8px;font-family:var(--font-mono);font-size:12px;outline:none;" />
        <button type="button" class="quick-btn" id="serial-btn-send">Send</button>
      </div>
    `;

    document.getElementById('serial-chk-autoscroll').addEventListener('change', (ev) => {
      autoScroll = Boolean(ev.target.checked);
    });
    document.getElementById('serial-btn-clear').addEventListener('click', clearSerialConsole);
    document.getElementById('serial-btn-copy').addEventListener('click', (ev) => {
      copySerialConsole(ev.currentTarget);
    });

    const inputEl = document.getElementById('serial-input-box');
    const submitInput = () => {
      if (!inputEl) return;
      const val = inputEl.value;
      inputEl.value = '';
      sendToSerial0(val, true);
    };

    inputEl.addEventListener('focus', () => {
      if (window.emulator && typeof window.emulator.keyboard_set_status === 'function') {
        window.emulator.keyboard_set_status(false);
      }
    });
    inputEl.addEventListener('keydown', (ev) => {
      ev.stopPropagation();
      if (ev.key === 'Enter') {
        ev.preventDefault();
        submitInput();
      }
    });
    document.getElementById('serial-btn-send').addEventListener('click', submitInput);

    renderSerialBuffer();
  }

  function attachEmulator(emulator) {
    mountSerialDom();
    if (!emulator || emulator === currentBoundEmulator) return;
    currentBoundEmulator = emulator;
    nativeCharEventSeen = false;

    if (typeof emulator.add_listener === 'function') {
      emulator.add_listener('serial0-output-char', function (charStr) {
        nativeCharEventSeen = true;
        handleIncomingSerialChar(String(charStr));
      });

      emulator.add_listener('serial0-output-byte', function (byteVal) {
        if (nativeCharEventSeen) return;
        const ch = String.fromCharCode(byteVal & 0xFF);
        handleIncomingSerialChar(ch);
      });
    }
  }

  window.SerialConsoleCOM1 = {
    attachEmulator,
    clear: clearSerialConsole,
    copy: copySerialConsole,
    send: sendToSerial0,
    onTabActivated: updateTabBadge,
    getBuffer: function () { return serialRawBuffer; },
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountSerialDom);
  } else {
    mountSerialDom();
  }
})();
