// v5_indexer.js - Async Debounced Workspace Indexer & @mem.struct Layout Analyzer (TensorLang v5.0)
'use strict';

const fs = require('fs');
const fsp = fs.promises;
const path = require('path');

const DEBOUNCE_MS = 250;

const PRIMITIVE_TYPE_INFO = {
    u8:      { bytes: 1, bits: 8,  signed: false, range: '0 .. 255' },
    byte:    { bytes: 1, bits: 8,  signed: false, range: '0 .. 255' },
    i8:      { bytes: 1, bits: 8,  signed: true,  range: '-128 .. 127' },
    bool:    { bytes: 1, bits: 8,  signed: false, range: '0 .. 1' },
    u16:     { bytes: 2, bits: 16, signed: false, range: '0 .. 65535' },
    word:    { bytes: 2, bits: 16, signed: false, range: '0 .. 65535' },
    i16:     { bytes: 2, bits: 16, signed: true,  range: '-32768 .. 32767' },
    int:     { bytes: 2, bits: 16, signed: true,  range: '-32768 .. 32767' },
    str:     { bytes: 2, bits: 16, signed: false, range: 'near ptr (DS:off)' },
    u32:     { bytes: 4, bits: 32, signed: false, range: '0 .. 4294967295' },
    dword:   { bytes: 4, bits: 32, signed: false, range: '0 .. 4294967295' },
    i32:     { bytes: 4, bits: 32, signed: true,  range: '-2147483648 .. 2147483647' },
    far_ptr: { bytes: 4, bits: 32, signed: false, range: 'seg:off (32-bit far pointer)' },
    void:    { bytes: 0, bits: 0,  signed: false, range: 'no value' },
};

function debounce(fn, delayMs = DEBOUNCE_MS) {
    let timer = null;
    return function debounced(...args) {
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => {
            timer = null;
            fn(...args);
        }, delayMs);
    };
}

function computeFieldBytes(typeExpr, knownStructs) {
    const clean = (typeExpr || '').trim();
    const arrMatch = clean.match(/^([a-zA-Z_]\w*)\s*\[\s*(\d+|0x[0-9a-fA-F]+)\s*\]$/);
    if (arrMatch) {
        const elemSize = computeFieldBytes(arrMatch[1], knownStructs);
        const count = parseInt(arrMatch[2], 0) || 1;
        return elemSize * count;
    }
    if (PRIMITIVE_TYPE_INFO[clean]) {
        return PRIMITIVE_TYPE_INFO[clean].bytes || 2;
    }
    if (knownStructs && knownStructs.has(clean)) {
        return knownStructs.get(clean).totalSize || 2;
    }
    return 2;
}

function parseTnsV5Symbols(text) {
    const lines = (text || '').split(/\r?\n/);
    const structs = new Map();
    const enums = new Map();
    const classes = new Map();
    const functions = new Map();
    const imports = [];

    let pendingDecorators = [];
    let currentBlock = null;

    for (let i = 0; i < lines.length; i++) {
        const raw = lines[i];
        const trimmed = raw.replace(/#.*$/, '').trim();
        if (!trimmed) continue;
        const indent = raw.length - raw.trimStart().length;

        if (currentBlock && indent <= currentBlock.indent && !trimmed.startsWith('@')) {
            currentBlock = null;
        }

        if (trimmed.startsWith('@')) {
            pendingDecorators.push(trimmed);
            continue;
        }

        const fromM = trimmed.match(/^from\s+([a-zA-Z_.][\w.]*)\s+import\s+(.+)$/);
        if (fromM && indent === 0) {
            imports.push({ kind: 'from', mod: fromM[1], items: fromM[2], line: i });
            pendingDecorators = [];
            continue;
        }
        const impM = trimmed.match(/^import\s+([a-zA-Z_][\w.]*)(?:\s+as\s+([a-zA-Z_]\w*))?$/);
        if (impM && indent === 0) {
            imports.push({ kind: 'import', mod: impM[1], alias: impM[2] || impM[1], line: i });
            pendingDecorators = [];
            continue;
        }

        const enumM = trimmed.match(/^(?:enum\s+([a-zA-Z_]\w*)|class\s+([a-zA-Z_]\w*)\s*\(\s*(?:Int)?Enum\s*\))\s*:/);
        if (enumM) {
            const name = enumM[1] || enumM[2];
            const info = { name, line: i, endLine: i, members: [], nextVal: 0 };
            enums.set(name, info);
            currentBlock = { type: 'enum', indent, target: info };
            pendingDecorators = [];
            continue;
        }

        const clsM = trimmed.match(/^class\s+([a-zA-Z_]\w*)(?:\s*\(([^)]*)\))?\s*:/);
        if (clsM) {
            const name = clsM[1];
            const decs = pendingDecorators.slice();
            pendingDecorators = [];
            const memStructDec = decs.find(d => d.startsWith('@mem.struct'));
            if (memStructDec) {
                const segM = memStructDec.match(/seg\s*=\s*(0x[0-9a-fA-F]+|\d+)/);
                const info = {
                    name,
                    line: i,
                    endLine: i,
                    seg: segM ? segM[1] : null,
                    fields: [],
                    totalSize: 0,
                };
                structs.set(name, info);
                currentBlock = { type: 'struct', indent, target: info };
            } else {
                const info = { name, base: clsM[2] || '', line: i, endLine: i, decorators: decs, methods: [], fields: [] };
                classes.set(name, info);
                currentBlock = { type: 'class', indent, target: info };
            }
            continue;
        }

        const defM = trimmed.match(/^def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\)(?:\s*->\s*([^:]+))?\s*:/);
        if (defM) {
            const fnName = defM[1];
            const params = defM[2].trim();
            const retType = (defM[3] || 'int').trim();
            const decs = pendingDecorators.slice();
            pendingDecorators = [];
            const isIrq = decs.some(d => d.includes('irq.handler'));
            const fnInfo = {
                name: fnName,
                params,
                returnType: retType,
                sig: `def ${fnName}(${params}) -> ${retType}`,
                decorators: decs,
                isIrq,
                line: i,
            };
            if (currentBlock && currentBlock.type === 'class' && indent > currentBlock.indent) {
                currentBlock.target.methods.push(fnInfo);
                currentBlock.target.endLine = i;
            } else {
                functions.set(fnName, fnInfo);
            }
            continue;
        }

        pendingDecorators = [];

        if (currentBlock && indent > currentBlock.indent) {
            currentBlock.target.endLine = i;
            if (currentBlock.type === 'struct') {
                const fldM = trimmed.match(/^([a-zA-Z_]\w*)\s*:\s*([^=]+?)(?:\s*=\s*(0x[0-9a-fA-F]+|\d+))?$/);
                if (fldM) {
                    const fldName = fldM[1];
                    const fldType = fldM[2].trim();
                    const explicitOff = fldM[3] !== undefined ? parseInt(fldM[3], 0) : null;
                    const sz = computeFieldBytes(fldType, structs);
                    const offset = explicitOff !== null ? explicitOff : currentBlock.target.totalSize;
                    currentBlock.target.fields.push({ name: fldName, type: fldType, offset, size: sz, line: i });
                    currentBlock.target.totalSize = Math.max(currentBlock.target.totalSize, offset + sz);
                }
            } else if (currentBlock.type === 'enum') {
                const memM = trimmed.match(/^([a-zA-Z_]\w*)(?:\s*=\s*(-?(?:0x[0-9a-fA-F]+|\d+)))?$/);
                if (memM) {
                    const val = memM[2] !== undefined ? parseInt(memM[2], 0) : currentBlock.target.nextVal;
                    currentBlock.target.members.push({ name: memM[1], value: val, line: i });
                    currentBlock.target.nextVal = val + 1;
                }
            } else if (currentBlock.type === 'class') {
                const attrM = trimmed.match(/^(?:self\.)?([a-zA-Z_]\w*)\s*(?::\s*([^=]+))?\s*=/);
                if (attrM && !currentBlock.target.fields.some(f => f.name === attrM[1])) {
                    currentBlock.target.fields.push({ name: attrM[1], type: (attrM[2] || 'any').trim(), line: i });
                }
            }
        }
    }

    return { structs, enums, classes, functions, imports };
}

class AsyncWorkspaceIndexer {
    constructor() {
        this.fileCache = new Map();
        this.moduleMap = new Map();
        this.liveOverlay = new Map();
        this.scheduleScan = debounce(roots => this._scanRoots(roots), DEBOUNCE_MS);
    }

    updateLiveDocument(filePath, text) {
        if (!filePath || !filePath.endsWith('.tns')) return;
        const norm = path.normalize(filePath);
        const symbols = parseTnsV5Symbols(text);
        this.liveOverlay.set(norm, symbols);
        const modName = path.basename(norm, '.tns');
        if (!this.moduleMap.has(modName)) this.moduleMap.set(modName, norm);
    }

    getSymbolsForFile(filePath, liveText) {
        const norm = path.normalize(filePath);
        if (typeof liveText === 'string') {
            const parsed = parseTnsV5Symbols(liveText);
            this.liveOverlay.set(norm, parsed);
            return parsed;
        }
        if (this.liveOverlay.has(norm)) return this.liveOverlay.get(norm);
        const cached = this.fileCache.get(norm);
        return cached ? cached.symbols : null;
    }

    resolveModulePath(modSpec, fromFilePath) {
        const clean = (modSpec || '').replace(/^\.+/, '');
        const parts = clean.split('.').filter(Boolean);
        if (parts.length === 0) return null;
        const baseDir = fromFilePath ? path.dirname(fromFilePath) : '';
        const candidates = [];
        if (baseDir) {
            candidates.push(path.join(baseDir, ...parts) + '.tns');
            candidates.push(path.join(baseDir, ...parts, '__init__.tns'));
            candidates.push(path.join(baseDir, '..', ...parts) + '.tns');
            candidates.push(path.join(baseDir, '..', ...parts, '__init__.tns'));
        }
        const leaf = parts[parts.length - 1];
        if (this.moduleMap.has(leaf)) candidates.push(this.moduleMap.get(leaf));
        for (const cand of candidates) {
            const norm = path.normalize(cand);
            if (this.fileCache.has(norm) || this.liveOverlay.has(norm)) return norm;
        }
        return this.moduleMap.get(leaf) || null;
    }

    async indexSingleFile(filePath) {
        try {
            const norm = path.normalize(filePath);
            const st = await fsp.stat(norm);
            const prev = this.fileCache.get(norm);
            if (prev && prev.mtimeMs === st.mtimeMs) return prev.symbols;
            const content = await fsp.readFile(norm, 'utf8');
            const symbols = parseTnsV5Symbols(content);
            this.fileCache.set(norm, { mtimeMs: st.mtimeMs, symbols });
            const base = path.basename(norm, '.tns');
            if (base === '__init__') {
                this.moduleMap.set(path.basename(path.dirname(norm)), norm);
            } else {
                this.moduleMap.set(base, norm);
            }
            return symbols;
        } catch (_) {
            return null;
        }
    }

    async _scanDir(dirPath, depth = 0) {
        if (depth > 6) return;
        let entries;
        try {
            entries = await fsp.readdir(dirPath, { withFileTypes: true });
        } catch (_) {
            return;
        }
        const skipDirs = new Set(['.git', '__pycache__', 'node_modules', 'build', '.pytest_cache', '.venv', 'venv']);
        for (const ent of entries) {
            const full = path.join(dirPath, ent.name);
            if (ent.isDirectory()) {
                if (!skipDirs.has(ent.name)) await this._scanDir(full, depth + 1);
            } else if (ent.isFile() && ent.name.endsWith('.tns')) {
                await this.indexSingleFile(full);
            }
        }
    }

    async _scanRoots(roots) {
        for (const r of roots || []) {
            if (r) await this._scanDir(r, 0);
        }
    }
}

module.exports = {
    DEBOUNCE_MS,
    PRIMITIVE_TYPE_INFO,
    debounce,
    parseTnsV5Symbols,
    AsyncWorkspaceIndexer,
};
