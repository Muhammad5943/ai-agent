"""
Nama tak terdefinisi di JS/TS/JSX/Vue (tools/js_scope_check.py) — temuan eval s16
23 Nov 2026: `emit` & prop dipakai sebagai variabel di <script setup>, lolos semua cek.

Kontrak nol tuduhan palsu diuji dari dua arah: bug nyata tertangkap, dan pola sah yang
sempat salah dituduh saat dipindai ke 972 file proyek nyata (kelas TS = type_identifier,
NodeJS.Timeout, re-export, global Web API/worker, namespace `_flutter`) tetap diam.
"""

import json
import os
import shutil
import tempfile

import pytest

from tools.js_scope_check import available, js_pattern_findings, vue_syntax_error

pytestmark = pytest.mark.skipif(not available(), reason="tree-sitter JS/TS tidak terpasang")


@pytest.fixture
def ws():
    root = tempfile.mkdtemp(prefix="ajbot-js-", dir="/var/tmp")
    with open(os.path.join(root, "package.json"), "w") as f:
        json.dump({"dependencies": {"vue": "^3.5", "react": "^18"}}, f)
    yield root
    shutil.rmtree(root, ignore_errors=True)


def check(ws, rel, code):
    path = os.path.join(ws, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(code)
    return js_pattern_findings(path, code)


def names(findings):
    return [f.split("'")[1] for f in findings]


S16_BUG = """<script setup>
defineProps({ title: { type: String, required: true }, price: String })
defineEmits(['add-to-cart'])
const handleClick = () => {
  emit('add-to-cart', { title, price })
}
</script>

<template>
  <button class="btn" @click="handleClick">{{ title }} {{ price }}</button>
</template>
"""


def test_bug_s16_tertangkap_dengan_petunjuk(ws):
    out = check(ws, "src/ProductCard.vue", S16_BUG)
    assert names(out) == ["emit", "title", "price"]
    assert all(f.startswith("baris 5: [BUG]") for f in out)
    assert "const emit = defineEmits" in out[0]
    assert "props.title" in out[1]


def test_vue_setup_yang_benar_bersih(ws):
    code = S16_BUG.replace("defineProps(", "const props = defineProps(").replace(
        "defineEmits(", "const emit = defineEmits(").replace(
        "{ title, price }", "{ title: props.title, price: props.price }")
    assert check(ws, "src/ProductCard.vue", code) == []


def test_vue_options_api_dan_dua_blok_script(ws):
    code = """<script>
import Card from './Card.vue'
export default { components: { Card }, data() { return { n: 1 } } }
</script>
<script setup lang="ts">
import { ref } from 'vue'
const count = ref<number>(0)
const t: ReturnType<typeof setTimeout> | null = null
function inc(): void { count.value++; Card }
</script>
<template><Card :n="undefinedInTemplateIsFine" /></template>
"""
    assert check(ws, "src/X.vue", code) == []


def test_komponen_react_tanpa_import(ws):
    code = """import { useState } from 'react'
export default function App() {
  const [n, setN] = useState(0)
  return <main><ProductCard n={n} onAdd={() => setN(n + 1)} /><div className="x" /></main>
}
"""
    out = check(ws, "src/App.jsx", code)
    assert names(out) == ["ProductCard"] and "tanpa import" in out[0]


def test_pola_sah_ts_tidak_dituduh(ws):
    code = """import type { Props } from './types'
export { useI18n } from './useI18n'
export type { LocaleCode } from './locale'
export class ApiError extends Error { constructor(public status: number) { super() } }
interface ToastProps { title: string; [key: string]: unknown }
type ToastActionElement = React.ReactElement
let timer: NodeJS.Timeout | undefined
export function isApi(e: unknown): e is ApiError { return e instanceof ApiError }
export type { ToastProps, ToastActionElement }
enum Color { Red }
const c: Color = Color.Red
declare const __APP_VERSION__: string
const dlg = document.querySelector('dialog') as HTMLDialogElement
const v = __APP_VERSION__ + String(c) + (timer ? 1 : 0)
"""
    assert check(ws, "src/lib/api.ts", code) == []


def test_global_web_worker_test_dan_library(ws):
    code = """import x from './x'
importScripts('a.js')
WebAssembly.instantiate(x)
const ok = typeof chrome !== 'undefined' && window._flutter
describe('a', () => { it('b', () => { expect(vi.fn()).toBeTruthy() }) })
M.toast({ html: 'ok' }); $('#a').hide(); new bootstrap.Modal('#m')
/* global myCdnLib */
myCdnLib.init()
"""
    assert check(ws, "src/worker.js", code) == []


def test_script_klasik_tanpa_modul_dilewati(ws):
    assert check(ws, "js/app.js", "jQueryPluginDariCdn.init();\n") == []


def test_nama_hilang_di_modul_js_tertangkap(ws):
    out = check(ws, "src/util.js", "import a from './a'\nexport const f = () => a + bb\n")
    assert names(out) == ["bb"] and out[0].startswith("baris 2:")


def test_proyek_auto_import_dilewati(ws):
    with open(os.path.join(ws, "package.json"), "w") as f:
        json.dump({"devDependencies": {"nuxt": "^3.13"}}, f)
    from tools import js_scope_check
    js_scope_check._auto_import_project.cache_clear()
    try:
        assert check(ws, "pages/index.vue",
                     "<script setup>\nconst n = ref(0)\nconst r = useRoute()\n</script>\n") == []
    finally:
        js_scope_check._auto_import_project.cache_clear()


def test_file_parse_error_dan_eval_dilewati(ws):
    assert check(ws, "src/rusak.ts", "export const = ;\nfoo()\n") == []
    assert check(ws, "src/e.js", "export const x = eval('y') + zz\n") == []


def test_sintaks_vue_dengan_nomor_baris_asli(ws):
    if not shutil.which("bun"):
        pytest.skip("bun tidak terpasang")
    path = os.path.join(ws, "src", "Rusak.vue")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    code = "<template><p>x</p></template>\n\n<script setup>\nconst a = 1\nconst = 2\n</script>\n"
    with open(path, "w") as f:
        f.write(code)
    err = vue_syntax_error(path)
    assert err and ":5:" in err and "ajbot-vue-" not in err
    assert vue_syntax_error(path, code.replace("const = 2", "const b = 2")) is None


def test_code_check_memeriksa_vue(ws):
    from tools.debug_tools import CodeCheckTool
    check(ws, "src/ProductCard.vue", S16_BUG)
    out = CodeCheckTool().execute(ws, paths=["src/ProductCard.vue"], render=False)
    assert "ADA BUG" in out and "'emit'" in out
    assert "tipe file tidak diperiksa" not in out


def test_write_file_vue_baru_langsung_diperingatkan(ws):
    from tools.file_tools import WriteFileTool
    out = WriteFileTool().execute(ws, relative_path="src/components/Card.vue", content=S16_BUG)
    assert "BUG BARU" in out and "'emit'" in out
