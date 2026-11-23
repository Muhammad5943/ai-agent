"""
Nama tak terdefinisi di JS/TS/JSX/TSX/Vue — padanan `undefined_name_findings` Python
(revisi #5, temuan eval s16 23 Nov 2026).

Kenapa ada: di s16 agent menulis `<script setup>` yang memanggil `emit(...)` tanpa
`const emit = defineEmits(...)` dan memakai `title`/`price` (nama prop) sebagai variabel.
Sintaksnya sah, `bun build` diam, render tidak mengklik tombol — bug baru meledak sebagai
ReferenceError saat user menekan "Tambah ke Keranjang". `.vue` bahkan tidak diperiksa
sama sekali oleh code_check sebelum ini.

Kontrak sama dengan lapisan deteksi bug lainnya: NOL TUDUHAN PALSU. Karena itu sangat
konservatif:
  - nama dianggap aman bila diikat DI MANA PUN di file (scope mana pun, termasuk blok
    <script> lain di .vue yang sama)
  - daftar global browser/Node/ES lengkap + macro Vue + komentar `/* global a, b */`
  - file dengan error parse, `eval(`, atau `with (` dilewati seluruhnya
  - proyek dengan auto-import (Nuxt, unplugin-auto-import, auto-imports.d.ts) dilewati
    seluruhnya: di sana `ref`/`computed`/`useState` tanpa import memang sah
  - template Vue TIDAK diperiksa (prop & komponen global sah dipakai di sana)
  - nama elemen JSX huruf kecil (`<div>`) adalah elemen bawaan, bukan rujukan
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache

from tools.syntax_check import CERTAIN_MARK

JS_SCOPE_EXT = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".vue"}

_ES_GLOBALS = {
    "undefined", "NaN", "Infinity", "globalThis", "arguments", "Object", "Function", "Array",
    "Number", "parseFloat", "parseInt", "Boolean", "String", "Symbol", "Date", "Promise",
    "RegExp", "Error", "AggregateError", "EvalError", "RangeError", "ReferenceError",
    "SyntaxError", "TypeError", "URIError", "JSON", "Math", "Intl", "ArrayBuffer",
    "SharedArrayBuffer", "Atomics", "DataView", "Uint8Array", "Int8Array", "Uint16Array",
    "Int16Array", "Uint32Array", "Int32Array", "Float32Array", "Float64Array",
    "Uint8ClampedArray", "BigInt", "BigInt64Array", "BigUint64Array", "Map", "Set", "WeakMap",
    "WeakSet", "WeakRef", "FinalizationRegistry", "Proxy", "Reflect", "isFinite", "isNaN",
    "decodeURI", "decodeURIComponent", "encodeURI", "encodeURIComponent", "escape",
    "unescape", "eval", "Iterator",
}
_BROWSER_GLOBALS = {
    "window", "self", "document", "navigator", "location", "history", "screen", "console",
    "alert", "confirm", "prompt", "fetch", "Request", "Response", "Headers", "URL",
    "URLSearchParams", "FormData", "Blob", "File", "FileReader", "FileList", "localStorage",
    "sessionStorage", "indexedDB", "caches", "crypto", "performance", "setTimeout",
    "clearTimeout", "setInterval", "clearInterval", "setImmediate", "clearImmediate",
    "requestAnimationFrame", "cancelAnimationFrame", "requestIdleCallback",
    "cancelIdleCallback", "queueMicrotask", "structuredClone", "atob", "btoa",
    "getComputedStyle", "matchMedia", "scrollTo", "scrollBy", "open", "close", "print",
    "postMessage", "addEventListener", "removeEventListener", "dispatchEvent",
    "Event", "CustomEvent", "EventTarget", "KeyboardEvent", "MouseEvent", "PointerEvent",
    "TouchEvent", "FocusEvent", "InputEvent", "SubmitEvent", "DragEvent", "ClipboardEvent",
    "ErrorEvent", "MessageEvent", "ProgressEvent", "AbortController", "AbortSignal",
    "Node", "Element", "HTMLElement", "HTMLInputElement", "HTMLFormElement",
    "HTMLButtonElement", "HTMLDivElement", "HTMLImageElement", "HTMLAnchorElement",
    "HTMLCanvasElement", "HTMLVideoElement", "HTMLAudioElement", "HTMLSelectElement",
    "HTMLTextAreaElement", "SVGElement", "Document", "DocumentFragment", "Text", "Range",
    "Selection", "DOMParser", "XMLSerializer", "XMLHttpRequest", "WebSocket", "EventSource",
    "Worker", "SharedWorker", "ServiceWorker", "BroadcastChannel", "MessageChannel",
    "MutationObserver", "IntersectionObserver", "ResizeObserver", "PerformanceObserver",
    "Image", "Audio", "Option", "Notification", "TextEncoder", "TextDecoder",
    "ReadableStream", "WritableStream", "TransformStream", "CSS", "CSSStyleSheet",
    "DOMRect", "DOMException", "ImageData", "OffscreenCanvas", "CanvasRenderingContext2D",
    "WebGLRenderingContext", "Path2D", "visualViewport", "devicePixelRatio", "innerWidth",
    "innerHeight", "outerWidth", "outerHeight", "scrollX", "scrollY", "pageXOffset",
    "pageYOffset", "customElements", "frames", "parent", "top", "opener", "name", "status",
    "origin", "isSecureContext", "trustedTypes", "reportError", "createImageBitmap",
}
_WORKER_GLOBALS = {"importScripts", "WorkerGlobalScope", "DedicatedWorkerGlobalScope",
                   "WebAssembly", "chrome", "browser", "ImageDecoder", "VideoDecoder",
                   "VideoEncoder", "AudioDecoder", "AudioEncoder", "EncodedVideoChunk",
                   "VideoFrame", "AudioData", "ImageBitmap", "SpeechSynthesisUtterance",
                   "speechSynthesis", "webkitSpeechRecognition", "SpeechRecognition",
                   "Intl", "Temporal", "NodeJS", "Gpu", "EyeDropper"}
# Antarmuka Web API berpola: HTMLDialogElement, SVGPathElement, WebGL2RenderingContext,
# IDBDatabase, RTCPeerConnection, MediaStream, XRSession, GPUDevice, CSSStyleRule, ...
_WEB_API = re.compile(r"^(HTML|SVG|WebGL|WebGL2|CSS|DOM|IDB|RTC|Media|Audio|Video|XR|GPU|"
                      r"Performance|Payment|Clipboard|Gamepad|Speech|Bluetooth|USB|Serial|"
                      r"Navigator|Screen|Storage|Push|Credential|Crypto|Subtle|Font|Canvas|"
                      r"Offscreen|Readable|Writable|Transform|Text|Blob|File|Web)\w+$")
_NODE_GLOBALS = {
    "process", "Buffer", "global", "require", "module", "exports", "__dirname", "__filename",
    "Bun", "Deno",
}
_VUE_MACROS = {
    "defineProps", "defineEmits", "defineExpose", "defineOptions", "defineSlots",
    "defineModel", "withDefaults", "$props", "$emit", "$attrs", "$slots", "$refs", "$el",
}
# Global test runner (jest/vitest globals:true, cypress) dan library yang lazim dimuat lewat
# <script> CDN atau menempel ke window saat diimpor (Materialize `M`, Bootstrap `bootstrap`).
# Menganggapnya aman berarti melewatkan "lupa import axios" — harga yang pantas untuk
# nol tuduhan palsu di stack user (React/Vue × Tailwind/Bootstrap/Materialize/MUI).
_TEST_GLOBALS = {"describe", "it", "test", "expect", "beforeEach", "afterEach", "beforeAll",
                 "afterAll", "jest", "vi", "cy", "Cypress", "suite", "context"}
_LIBRARY_GLOBALS = {"$", "jQuery", "M", "bootstrap", "Swal", "Chart", "gtag", "dataLayer",
                    "google", "_", "moment", "dayjs", "axios", "Vue", "React", "ReactDOM",
                    "Alpine", "htmx", "Toastify", "AOS", "Swiper", "gsap", "L"}
GLOBALS = (_ES_GLOBALS | _BROWSER_GLOBALS | _NODE_GLOBALS | _TEST_GLOBALS | _LIBRARY_GLOBALS
           | _WORKER_GLOBALS)
# Konteks TIPE TypeScript: identifier di sini merujuk tipe/namespace, bukan nilai runtime
# (`NodeJS.Timeout`, `[key: string]: T`, `typeof x`). Tidak pernah memicu ReferenceError.
_TYPE_CONTEXT = {"type_annotation", "type_arguments", "type_parameters", "nested_type_identifier",
                 "type_alias_declaration", "interface_declaration", "generic_type",
                 "type_predicate", "implements_clause", "extends_type_clause", "type_query",
                 "index_signature", "object_type", "property_signature", "method_signature",
                 "call_signature", "construct_signature", "function_type", "constructor_type",
                 "union_type", "intersection_type", "tuple_type", "array_type", "lookup_type",
                 "index_type_query", "mapped_type_clause", "conditional_type", "infer_type",
                 "type_assertion", "as_expression_type", "asserts", "ambient_declaration",
                 "abstract_method_signature", "enum_body"}
# File .js tanpa import/export/require adalah script klasik: bisa bergantung pada global apa
# pun dari <script> lain di halaman yang sama — tidak bisa dinilai dari file itu sendiri.
_MODULE_SYNTAX = re.compile(r"^\s*(import\s|export\s)|\brequire\s*\(", re.MULTILINE)

# Posisi binding: (tipe induk, nama field | None untuk anak langsung tanpa field).
_BINDING = {
    ("variable_declarator", "name"), ("function_declaration", "name"),
    ("function_expression", "name"), ("function", "name"),
    ("generator_function_declaration", "name"), ("generator_function", "name"),
    ("class_declaration", "name"), ("class", "name"), ("abstract_class_declaration", "name"),
    ("enum_declaration", "name"), ("function_signature", "name"), ("internal_module", "name"),
    ("module", "name"), ("arrow_function", "parameter"), ("formal_parameters", None),
    ("required_parameter", "pattern"), ("optional_parameter", "pattern"),
    ("rest_pattern", None), ("array_pattern", None), ("assignment_pattern", "left"),
    ("object_assignment_pattern", "left"), ("pair_pattern", "value"),
    ("catch_clause", "parameter"), ("for_in_statement", "left"), ("import_clause", None),
    ("namespace_import", None), ("import_specifier", "alias"),
    ("assignment_expression", "left"),  # global implisit (mode sloppy) — anggap terikat
}

_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.DOTALL | re.IGNORECASE)
_GLOBAL_COMMENT = re.compile(r"/\*\s*global\s+([^*]+)\*/")


@lru_cache(maxsize=4)
def _parser(kind: str):
    from tree_sitter import Language, Parser
    if kind in ("ts", "tsx"):
        import tree_sitter_typescript as tst
        lang = tst.language_tsx() if kind == "tsx" else tst.language_typescript()
    else:
        import tree_sitter_javascript as tsj
        lang = tsj.language()
    return Parser(Language(lang))


def available() -> bool:
    try:
        _parser("js")
        _parser("ts")
        return True
    except Exception:
        return False


def _kind(ext: str, lang_attr: str = "") -> str:
    lang = (lang_attr or "").lower()
    if ext == ".vue":
        return "tsx" if lang == "tsx" else "ts" if lang == "ts" else "js"
    return {".ts": "ts", ".mts": "ts", ".cts": "ts", ".tsx": "tsx"}.get(ext, "js")


def script_blocks(source: str) -> list[dict]:
    """Blok <script> di file .vue: kode, baris awal (1-based), setup?, lang."""
    blocks = []
    for m in _SCRIPT.finditer(source):
        attrs = m.group(1)
        lang = re.search(r"""\blang\s*=\s*["']?(\w+)""", attrs)
        blocks.append({
            "code": m.group(2),
            "line": source.count("\n", 0, m.start(2)) + 1,
            "setup": bool(re.search(r"\bsetup\b", attrs)),
            "lang": lang.group(1) if lang else "",
        })
    return blocks


@lru_cache(maxsize=64)
def _auto_import_project(start_dir: str) -> bool:
    """Proyek dengan auto-import — analisis nama dimatikan (lihat docstring modul)."""
    d = start_dir
    for _ in range(8):
        pkg = os.path.join(d, "package.json")
        if os.path.isfile(pkg):
            try:
                with open(pkg, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                data = {}
            deps: set[str] = set()
            for section in ("dependencies", "devDependencies"):
                if isinstance(data.get(section), dict):
                    deps |= set(data[section])
            if deps & {"nuxt", "nuxt3", "unplugin-auto-import", "@nuxt/kit", "unplugin-vue-components"} \
                    or any(dep.startswith("@nuxt/") for dep in deps):
                return True
            for cand in ("auto-imports.d.ts", "src/auto-imports.d.ts", ".nuxt"):
                if os.path.exists(os.path.join(d, cand)):
                    return True
            return False
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return False


def _walk(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


def _field(node) -> str | None:
    parent = node.parent
    if parent is None:
        return None
    for i, child in enumerate(parent.children):
        if child.id == node.id:
            return parent.field_name_for_child(i)
    return None


def _in_type_context(node) -> bool:
    p = node.parent
    while p is not None:
        if p.type in _TYPE_CONTEXT:
            return True
        if p.type in ("statement_block", "program", "class_body"):
            return False
        p = p.parent
    return False


def _reexport(node) -> bool:
    """`export { a } from './x'` — nama milik modul lain, bukan rujukan lokal."""
    p = node.parent
    while p is not None and p.type in ("export_specifier", "export_clause"):
        p = p.parent
    return p is not None and p.type == "export_statement" and p.child_by_field_name("source") is not None


def _generated(code: str) -> bool:
    """Kode hasil generate/minify: konteks globalnya tidak bisa dinilai dari file ini."""
    head = code[:2000].lower()
    if any(k in head for k in ("generated", "do not edit", "emscripten", "@generated", "webpack")):
        return True
    lines = code.splitlines() or [""]
    return len(code) / len(lines) > 250


def _scan(code: str, kind: str) -> tuple[set[str], list[tuple[str, int]], bool]:
    """(nama terikat, [(rujukan, baris 0-based)], bisa dipercaya?)."""
    if _generated(code):
        return set(), [], False
    tree = _parser(kind).parse(code.encode("utf-8"))
    root = tree.root_node
    if root.has_error:
        return set(), [], False
    bound: set[str] = set()
    refs: list[tuple[str, int]] = []
    for n in _walk(root):
        t = n.type
        if t == "with_statement":
            return set(), [], False
        if t == "type_identifier":
            # Di grammar TS nama kelas, interface, type alias, enum berbentuk type_identifier.
            # Semua dianggap terikat: `instanceof ApiError` / `export { ToastProps }` sah.
            bound.add(n.text.decode())
            continue
        if t == "shorthand_property_identifier_pattern":
            bound.add(n.text.decode())
            continue
        if t == "shorthand_property_identifier":
            refs.append((n.text.decode(), n.start_point[0]))
            continue
        if t != "identifier":
            continue
        name = n.text.decode()
        parent = n.parent
        ptype = parent.type if parent else ""
        field = _field(n)
        if (ptype, field) in _BINDING:
            bound.add(name)
            continue
        if ptype == "import_specifier" and field == "name":
            # `import { a }` mengikat a; `import { a as b }` hanya mengikat b.
            if parent.child_by_field_name("alias") is None:
                bound.add(name)
            continue
        if ptype in ("jsx_opening_element", "jsx_closing_element", "jsx_self_closing_element") \
                and field == "name" and name[:1].islower():
            continue
        if ptype in ("export_specifier",) and field == "alias":
            continue
        if _reexport(n) or _in_type_context(n):
            continue
        refs.append((name, n.start_point[0]))
    if any(name == "eval" for name, _ in refs):
        return set(), [], False
    return bound, refs, True


def _prop_names(code: str) -> set[str]:
    """Nama prop dari defineProps(...) — hanya untuk petunjuk, bukan deteksi."""
    m = re.search(r"defineProps\s*(<[^>]*>)?\s*\(([^)]*(?:\([^)]*\)[^)]*)*)\)", code, re.DOTALL)
    if not m:
        return set()
    body = (m.group(1) or "") + (m.group(2) or "")
    names = set(re.findall(r"(\w+)\s*\??\s*:", body))
    names |= set(re.findall(r"""['"](\w+)['"]""", body))
    return names - {"type", "required", "default", "validator"}


def _hint(name: str, code: str, is_vue_setup: bool) -> str:
    if is_vue_setup and name == "emit" and "defineEmits" in code:
        return (" Di <script setup> `defineEmits(...)` tidak membuat variabel `emit` sendiri: "
                "tulis `const emit = defineEmits([...])`.")
    if is_vue_setup and name in _prop_names(code):
        return (f" '{name}' adalah prop: di <script setup> prop tidak tersedia sebagai variabel "
                f"(hanya di template). Tulis `const props = defineProps(...)` lalu pakai "
                f"`props.{name}`.")
    if name[:1].isupper():
        return " Komponen/kelas yang dipakai tanpa import — tambahkan importnya."
    return " Penyebab tersering: import yang terlupa, atau nama yang diganti di satu tempat saja."


def js_pattern_findings(abs_path: str, source: str) -> list[str]:
    """Temuan `baris N: [BUG] ...` untuk nama tak terdefinisi. Kosong bila ragu."""
    ext = os.path.splitext(abs_path)[1].lower()
    if ext not in JS_SCOPE_EXT or not available():
        return []
    if _auto_import_project(os.path.dirname(os.path.abspath(abs_path))):
        return []
    if ext in (".js", ".mjs", ".cjs") and not _MODULE_SYNTAX.search(source):
        return []

    if ext == ".vue":
        units = [(b["code"], b["line"] - 1, _kind(ext, b["lang"]), b["setup"])
                 for b in script_blocks(source)]
    else:
        units = [(source, 0, _kind(ext), False)]
    if not units:
        return []

    bound: set[str] = set()
    scanned = []
    for code, offset, kind, setup in units:
        b, refs, ok = _scan(code, kind)
        if not ok:
            return []
        bound |= b
        scanned.append((code, offset, setup, refs))

    declared_globals = {g.strip() for m in _GLOBAL_COMMENT.finditer(source)
                        for g in re.split(r"[,\s]+", m.group(1)) if g.strip()}
    safe = bound | GLOBALS | declared_globals | (_VUE_MACROS if ext == ".vue" else set())

    seen: dict[str, tuple[int, str]] = {}
    for code, offset, setup, refs in scanned:
        for name, line in refs:
            # `_flutter`, `__NUXT__`: namespace global yang dipasang script lain lewat
            # window._x — lintas file, tidak bisa dinilai dari file ini.
            if name in safe or name in seen or name.startswith("_") or _WEB_API.match(name):
                continue
            seen[name] = (offset + line + 1, _hint(name, code, setup))
    return [
        f"baris {line}: {CERTAIN_MARK} nama '{name}' dipakai tapi tidak pernah didefinisikan "
        f"atau diimpor di file ini — akan memicu ReferenceError saat baris itu dijalankan.{hint}"
        for name, (line, hint) in sorted(seen.items(), key=lambda kv: kv[1][0])[:8]
    ]


def vue_syntax_error(abs_path: str, source: str | None = None) -> str | None:
    """
    Sintaks blok <script> .vue lewat transpiler Bun, seperti .ts/.jsx (syntax_check).
    Kode disalin ke file sementara dengan baris kosong di depan supaya nomor baris pesan
    error sama dengan baris di file .vue.
    """
    import tempfile

    from tools.syntax_check import ts_syntax_error

    if source is None:
        try:
            with open(abs_path, encoding="utf-8", errors="replace") as f:
                source = f.read()
        except OSError as e:
            return f"tidak bisa dibaca: {e}"
    for block in script_blocks(source):
        ext = {"ts": ".ts", "tsx": ".tsx"}.get(block["lang"].lower(), ".js")
        fd, tmp = tempfile.mkstemp(suffix=ext, prefix="ajbot-vue-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n" * (block["line"] - 1) + block["code"])
            err = ts_syntax_error(tmp)
        finally:
            os.remove(tmp)
        if err:
            return err.replace(tmp, abs_path)
    return None
