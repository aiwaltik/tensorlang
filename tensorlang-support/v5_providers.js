// v5_providers.js - Outline, @mem.struct Hover, Go-to-Definition, F2 Rename & v5 SDK IntelliSense
'use strict';

const path = require('path');
const { PRIMITIVE_TYPE_INFO, debounce, DEBOUNCE_MS } = require('./v5_indexer');

const LAMAOS_V5_COMPLETIONS = [
    { label: 'mem.read8', detail: 'def mem.read8(seg: u16, off: u16) -> u8', snippet: 'read8(${1:seg}, ${2:off})', doc: 'Читает 1 байт по дальнему адресу seg:off.' },
    { label: 'mem.read16', detail: 'def mem.read16(seg: u16, off: u16) -> u16', snippet: 'read16(${1:seg}, ${2:off})', doc: 'Читает 16-битное слово по адресу seg:off.' },
    { label: 'mem.read32', detail: 'def mem.read32(seg: u16, off: u16) -> u32', snippet: 'read32(${1:seg}, ${2:off})', doc: 'Читает 32-битное двойное слово по адресу seg:off.' },
    { label: 'mem.write8', detail: 'def mem.write8(seg: u16, off: u16, val: u8) -> void', snippet: 'write8(${1:seg}, ${2:off}, ${3:val})', doc: 'Записывает 1 байт по адресу seg:off.' },
    { label: 'mem.write16', detail: 'def mem.write16(seg: u16, off: u16, val: u16) -> void', snippet: 'write16(${1:seg}, ${2:off}, ${3:val})', doc: 'Записывает 16-битное слово по адресу seg:off.' },
    { label: 'mem.write32', detail: 'def mem.write32(seg: u16, off: u16, val: u32) -> void', snippet: 'write32(${1:seg}, ${2:off}, ${3:val})', doc: 'Записывает 32-битное слово по адресу seg:off.' },
    { label: 'mem.copy_far', detail: 'def mem.copy_far(dst_seg: u16, dst_off: u16, src_seg: u16, src_off: u16, len: u16) -> void', snippet: 'copy_far(${1:dst_seg}, ${2:dst_off}, ${3:src_seg}, ${4:src_off}, ${5:len})', doc: 'Межсегментное копирование блока памяти.' },
    { label: 'sys_mcb_alloc', detail: 'def sys_mcb_alloc(paragraphs: u16) -> u16', snippet: 'sys_mcb_alloc(${1:paragraphs})', doc: 'Выделяет сегмент памяти через параграфный аллокатор MCB (INT 0x80 #31).' },
    { label: 'sys_mcb_free', detail: 'def sys_mcb_free(seg: u16) -> int', snippet: 'sys_mcb_free(${1:seg})', doc: 'Освобождает выделенный MCB-сегмент памяти (INT 0x80 #32).' },
    { label: 'sys_ticks32', detail: 'def sys_ticks32() -> u32', snippet: 'sys_ticks32()', doc: 'Возвращает 32-битный монотонный счётчик тиков PIT без переполнения за 1 час.' },
    { label: 'sys_load_ovl', detail: 'def sys_load_ovl(ovl_name: str, slot: u8) -> int', snippet: 'sys_load_ovl(${1:"PASS1.OVL"}, ${2:0})', doc: 'Загружает кодовый оверлей .OVL (OVL1) в оверлейное окно процесса.' },
    { label: 'fs_open', detail: 'def fs_open(path: str, mode: u8) -> int', snippet: 'fs_open(${1:path}, ${2:0})', doc: 'Открывает потоковый дескриптор файла VFS/FAT12 (поддержка >32 КБ и подкаталогов).' },
    { label: 'fs_read_far', detail: 'def fs_read_far(fd: int, dst_seg: u16, dst_off: u16, count: u16) -> int', snippet: 'fs_read_far(${1:fd}, ${2:seg}, ${3:off}, ${4:count})', doc: 'Читает поток байт из открытого файла VFS в дальний буфер.' },
    { label: 'fs_write_far', detail: 'def fs_write_far(fd: int, src_seg: u16, src_off: u16, count: u16) -> int', snippet: 'fs_write_far(${1:fd}, ${2:seg}, ${3:off}, ${4:count})', doc: 'Записывает буфер в открытый дескриптор VFS.' },
    { label: 'fs_seek', detail: 'def fs_seek(fd: int, offset: u32) -> int', snippet: 'fs_seek(${1:fd}, ${2:0})', doc: 'Перемещает 32-битный курсор открытого файла VFS.' },
    { label: 'fs_close', detail: 'def fs_close(fd: int) -> int', snippet: 'fs_close(${1:fd})', doc: 'Закрывает дескриптор файла VFS и сбрасывает метаданные FAT12.' },
    { label: 'fs_mkdir', detail: 'def fs_mkdir(path: str) -> int', snippet: 'fs_mkdir(${1:path})', doc: 'Создаёт настоящий подкаталог FAT12 (attr=0x10 с записями . и ..).' },
    { label: 'fs_chdir', detail: 'def fs_chdir(path: str) -> int', snippet: 'fs_chdir(${1:path})', doc: 'Меняет текущий рабочий каталог процесса (CWD).' },
    { label: 'net_http_get', detail: 'def net_http_get(url: str, dst_path: str) -> int', snippet: 'net_http_get(${1:url}, ${2:dst_path})', doc: 'Выполняет потоковый HTTP/1.0 GET через резидентный стек SYSNET (INT 0x82).' },
];

const RESERVED_WORDS = new Set([
    'def', 'class', 'enum', 'match', 'case', 'if', 'elif', 'else', 'while', 'for', 'in',
    'return', 'break', 'continue', 'pass', 'import', 'from', 'as', 'global', 'nonlocal',
    'try', 'except', 'finally', 'raise', 'True', 'False', 'None', 'and', 'or', 'not', 'self',
]);

function makeLineRange(vscode, doc, lineNum) {
    const safeLine = Math.max(0, Math.min(lineNum, Math.max(0, doc.lineCount - 1)));
    return doc.lineAt(safeLine).range;
}

function formatStructMarkdown(vscode, st) {
    const md = new vscode.MarkdownString();
    const segNote = st.seg ? `(seg=${st.seg})` : '';
    md.appendCodeblock(`@mem.struct${segNote}\nclass ${st.name}:  # SIZE = ${st.totalSize} bytes`, 'python');
    if (st.fields.length > 0) {
        md.appendMarkdown('| Offset | Field | Type | Size |\n|---|---|---|---|\n');
        for (const f of st.fields) {
            const hexOff = '0x' + f.offset.toString(16).toUpperCase().padStart(2, '0');
            md.appendMarkdown(`| \`+${f.offset}\` (\`${hexOff}\`) | \`${f.name}\` | \`${f.type}\` | ${f.size} B |\n`);
        }
    }
    return md;
}

function findStructAny(name, localSyms, indexer) {
    if (localSyms && localSyms.structs.has(name)) return localSyms.structs.get(name);
    for (const [, entry] of indexer.fileCache) {
        if (entry.symbols && entry.symbols.structs.has(name)) return entry.symbols.structs.get(name);
    }
    return null;
}

function registerV5Providers(vscode, context, tnsSelector, indexer) {
    const roots = (vscode.workspace.workspaceFolders || []).map(f => f.uri.fsPath);
    if (roots.length > 0) indexer.scheduleScan(roots);

    const debouncedDocSync = debounce(doc => {
        if (doc && doc.fileName && doc.fileName.endsWith('.tns')) {
            indexer.updateLiveDocument(doc.fileName, doc.getText());
        }
    }, DEBOUNCE_MS);

    context.subscriptions.push(
        vscode.workspace.onDidChangeTextDocument(e => debouncedDocSync(e.document)),
        vscode.workspace.onDidOpenTextDocument(doc => debouncedDocSync(doc)),
        vscode.workspace.onDidSaveTextDocument(doc => {
            if (doc.fileName.endsWith('.tns')) indexer.indexSingleFile(doc.fileName);
        })
    );

    // 1. DocumentSymbolProvider (Outline View)
    const symbolProvider = vscode.languages.registerDocumentSymbolProvider(tnsSelector, {
        provideDocumentSymbols(document) {
            const syms = indexer.getSymbolsForFile(document.fileName, document.getText());
            if (!syms) return [];
            const out = [];
            for (const st of syms.structs.values()) {
                const r = makeLineRange(vscode, document, st.line);
                const sym = new vscode.DocumentSymbol(
                    st.name,
                    `@mem.struct (${st.totalSize}B)`,
                    vscode.SymbolKind.Struct,
                    new vscode.Range(r.start, makeLineRange(vscode, document, st.endLine).end),
                    r
                );
                for (const f of st.fields) {
                    const fr = makeLineRange(vscode, document, f.line);
                    sym.children.push(new vscode.DocumentSymbol(f.name, `+${f.offset}: ${f.type} (${f.size}B)`, vscode.SymbolKind.Field, fr, fr));
                }
                out.push(sym);
            }
            for (const en of syms.enums.values()) {
                const r = makeLineRange(vscode, document, en.line);
                const sym = new vscode.DocumentSymbol(en.name, 'enum', vscode.SymbolKind.Enum, r, r);
                for (const m of en.members) {
                    const mr = makeLineRange(vscode, document, m.line);
                    sym.children.push(new vscode.DocumentSymbol(m.name, `= ${m.value}`, vscode.SymbolKind.EnumMember, mr, mr));
                }
                out.push(sym);
            }
            for (const cl of syms.classes.values()) {
                const r = makeLineRange(vscode, document, cl.line);
                const sym = new vscode.DocumentSymbol(cl.name, cl.base ? `(${cl.base})` : 'class', vscode.SymbolKind.Class, r, r);
                for (const fn of cl.methods) {
                    const mr = makeLineRange(vscode, document, fn.line);
                    sym.children.push(new vscode.DocumentSymbol(fn.name, `(${fn.params}) -> ${fn.returnType}`, vscode.SymbolKind.Method, mr, mr));
                }
                out.push(sym);
            }
            for (const fn of syms.functions.values()) {
                const r = makeLineRange(vscode, document, fn.line);
                out.push(new vscode.DocumentSymbol(
                    fn.name,
                    `(${fn.params}) -> ${fn.returnType}`,
                    fn.isIrq ? vscode.SymbolKind.Event : vscode.SymbolKind.Function,
                    r,
                    r
                ));
            }
            return out;
        }
    });

    // 2. HoverProvider (@mem.struct offsets, typed functions, primitive types)
    const hoverProvider = vscode.languages.registerHoverProvider(tnsSelector, {
        provideHover(document, position) {
            const wordRange = document.getWordRangeAtPosition(position, /[a-zA-Z_]\w*/);
            if (!wordRange) return null;
            const word = document.getText(wordRange);
            const lineText = document.lineAt(position.line).text;
            const localSyms = indexer.getSymbolsForFile(document.fileName, document.getText());

            const dotBefore = lineText.slice(0, wordRange.start.character).match(/([a-zA-Z_]\w*)\s*\.\s*$/);
            if (dotBefore) {
                const owner = dotBefore[1];
                const st = findStructAny(owner, localSyms, indexer);
                if (st) {
                    if (word === 'SIZE') {
                        const md = new vscode.MarkdownString();
                        md.appendCodeblock(`${st.name}.SIZE == ${st.totalSize}  # bytes`, 'python');
                        return new vscode.Hover(md, wordRange);
                    }
                    const fldName = word.replace(/^(?:get_|set_|offset_)/, '');
                    const fld = st.fields.find(f => f.name === fldName);
                    if (fld) {
                        const md = new vscode.MarkdownString();
                        md.appendCodeblock(`${st.name}.${fld.name}: ${fld.type}  # offset +${fld.offset}, size ${fld.size}B (struct ${st.totalSize}B)`, 'python');
                        return new vscode.Hover(md, wordRange);
                    }
                }
            }

            const stDirect = findStructAny(word, localSyms, indexer);
            if (stDirect) return new vscode.Hover(formatStructMarkdown(vscode, stDirect), wordRange);

            if (localSyms && localSyms.functions.has(word)) {
                const fn = localSyms.functions.get(word);
                const md = new vscode.MarkdownString();
                md.appendCodeblock(fn.sig, 'python');
                return new vscode.Hover(md, wordRange);
            }

            if (PRIMITIVE_TYPE_INFO[word]) {
                const p = PRIMITIVE_TYPE_INFO[word];
                const md = new vscode.MarkdownString();
                md.appendCodeblock(`type ${word}  # ${p.bits}-bit ${p.signed ? 'signed' : 'unsigned'} (${p.bytes}B), range: ${p.range}`, 'python');
                return new vscode.Hover(md, wordRange);
            }
            return null;
        }
    });

    // 3. Cross-module .tns DefinitionProvider
    const defProvider = vscode.languages.registerDefinitionProvider(tnsSelector, {
        async provideDefinition(document, position) {
            const wordRange = document.getWordRangeAtPosition(position, /[a-zA-Z_]\w*/);
            if (!wordRange) return null;
            const word = document.getText(wordRange);
            const localSyms = indexer.getSymbolsForFile(document.fileName, document.getText());
            if (localSyms) {
                if (localSyms.structs.has(word)) return new vscode.Location(document.uri, new vscode.Position(localSyms.structs.get(word).line, 0));
                if (localSyms.enums.has(word)) return new vscode.Location(document.uri, new vscode.Position(localSyms.enums.get(word).line, 0));
                if (localSyms.classes.has(word)) return new vscode.Location(document.uri, new vscode.Position(localSyms.classes.get(word).line, 0));
                if (localSyms.functions.has(word)) return new vscode.Location(document.uri, new vscode.Position(localSyms.functions.get(word).line, 0));

                for (const imp of localSyms.imports) {
                    const targetPath = indexer.resolveModulePath(imp.mod, document.fileName);
                    if (!targetPath) continue;
                    const extSyms = await indexer.indexSingleFile(targetPath);
                    if (!extSyms) continue;
                    const hit = extSyms.structs.get(word) || extSyms.enums.get(word) || extSyms.classes.get(word) || extSyms.functions.get(word);
                    if (hit) return new vscode.Location(vscode.Uri.file(targetPath), new vscode.Position(hit.line, 0));
                    if (imp.alias === word || imp.mod.endsWith(word)) {
                        return new vscode.Location(vscode.Uri.file(targetPath), new vscode.Position(0, 0));
                    }
                }
            }
            return null;
        }
    });

    // 4. F2 RenameProvider (safe lexical identifier rename within document)
    const renameProvider = vscode.languages.registerRenameProvider(tnsSelector, {
        prepareRename(document, position) {
            const r = document.getWordRangeAtPosition(position, /[a-zA-Z_]\w*/);
            if (!r) throw new Error('Курсор не находится на идентификаторе TensorLang.');
            const w = document.getText(r);
            if (RESERVED_WORDS.has(w)) throw new Error(`Ключевое слово '${w}' нельзя переименовать.`);
            const line = document.lineAt(position.line).text;
            const hashIdx = line.indexOf('#');
            if (hashIdx >= 0 && r.start.character >= hashIdx) throw new Error('Нельзя переименовывать текст внутри комментария.');
            return r;
        },
        provideRenameEdits(document, position, newName) {
            if (!/^[a-zA-Z_]\w*$/.test(newName) || RESERVED_WORDS.has(newName)) return null;
            const r = document.getWordRangeAtPosition(position, /[a-zA-Z_]\w*/);
            if (!r) return null;
            const oldName = document.getText(r);
            const edit = new vscode.WorkspaceEdit();
            const esc = oldName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
            const re = new RegExp(`\\b${esc}\\b`, 'g');
            for (let i = 0; i < document.lineCount; i++) {
                const raw = document.lineAt(i).text;
                const hashIdx = raw.indexOf('#');
                const codePart = hashIdx >= 0 ? raw.slice(0, hashIdx) : raw;
                let m;
                re.lastIndex = 0;
                while ((m = re.exec(codePart)) !== null) {
                    const before = codePart.slice(0, m.index);
                    const dq = (before.match(/"/g) || []).length;
                    const sq = (before.match(/'/g) || []).length;
                    if ((dq % 2 === 1) || (sq % 2 === 1)) continue;
                    edit.replace(
                        document.uri,
                        new vscode.Range(new vscode.Position(i, m.index), new vscode.Position(i, m.index + oldName.length)),
                        newName
                    );
                }
            }
            return edit;
        }
    });

    // 5. LamaOS v5 SDK & Width-Aware Types CompletionProvider
    const v5CompletionProvider = vscode.languages.registerCompletionItemProvider(tnsSelector, {
        provideCompletionItems(document, position) {
            const linePrefix = document.lineAt(position.line).text.slice(0, position.character);
            const items = [];
            const isMemDot = /\bmem\.\w*$/.test(linePrefix);
            for (const spec of LAMAOS_V5_COMPLETIONS) {
                if (isMemDot && !spec.label.startsWith('mem.')) continue;
                if (!isMemDot && spec.label.startsWith('mem.')) continue;
                const label = isMemDot ? spec.label.slice(4) : spec.label;
                const item = new vscode.CompletionItem(label, vscode.CompletionItemKind.Function);
                item.detail = spec.detail;
                item.documentation = new vscode.MarkdownString(spec.doc);
                item.insertText = new vscode.SnippetString(spec.snippet);
                item.sortText = '00_v5_' + label;
                items.push(item);
            }
            if (!isMemDot && /:\s*\w*$/.test(linePrefix)) {
                for (const [tName, tInfo] of Object.entries(PRIMITIVE_TYPE_INFO)) {
                    const ti = new vscode.CompletionItem(tName, vscode.CompletionItemKind.TypeParameter);
                    ti.detail = `${tInfo.bits}-bit (${tInfo.bytes}B) ${tInfo.range}`;
                    ti.sortText = '00_type_' + tName;
                    items.push(ti);
                }
            }
            return items;
        }
    }, '.', ':');

    context.subscriptions.push(symbolProvider, hoverProvider, defProvider, renameProvider, v5CompletionProvider);
}

module.exports = { registerV5Providers };
