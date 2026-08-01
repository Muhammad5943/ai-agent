import os
import re
import json
import math
from collections import defaultdict, Counter
from tools.base import BaseTool

VALID_EXT = {'.py', '.js', '.ts', '.java', '.go', '.rb', '.cpp', '.c', '.h', '.json', '.md'}

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# Simple symbol extractor for common languages
def extract_symbols_from_text(text: str, filename: str = ''):
    symbols = []
    lines = text.splitlines()
    for i, line in enumerate(lines, start=1):
        s = line.strip()
        # Python: def/class
        m = re.match(r"^class\s+([A-Za-z_][A-Za-z0-9_]*)", s)
        if m:
            symbols.append({'name': m.group(1), 'type': 'class', 'line': i, 'context': s})
            continue
        m = re.match(r"^def\s+([A-Za-z_][A-Za-z0-9_]*)", s)
        if m:
            symbols.append({'name': m.group(1), 'type': 'function', 'line': i, 'context': s})
            continue
        # JS/TS: function/class, const/let assignment to arrow
        m = re.match(r"^class\s+([A-Za-z_][A-Za-z0-9_]*)", s)
        if m:
            symbols.append({'name': m.group(1), 'type': 'class', 'line': i, 'context': s})
            continue
        m = re.match(r"^function\s+([A-Za-z_][A-Za-z0-9_]*)", s)
        if m:
            symbols.append({'name': m.group(1), 'type': 'function', 'line': i, 'context': s})
            continue
        m = re.match(r"^(?:const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=", s)
        if m:
            symbols.append({'name': m.group(1), 'type': 'variable', 'line': i, 'context': s})
            continue
        # Java/C/C++: class and method-like heuristics
        m = re.match(r"^(public|private|protected)?\s*(static\s+)?[\w<>\[\]]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", s)
        if m:
            symbols.append({'name': m.group(3), 'type': 'function', 'line': i, 'context': s})
            continue
    return symbols

class CodeIndexerTool(BaseTool):
    @property
    def name(self) -> str:
        return "code_indexer"

    @property
    def description(self) -> str:
        return "Membuat index sederhana (TF-IDF) untuk file sumber di workspace dan menyimpan ke .agent_index/.tfidf.json"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "extensions": {"type": "array", "items": {"type": "string"}, "description": "List ekstensi file yang diindex."}
            }
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        exts = set(kwargs.get('extensions') or []) or VALID_EXT
        workspace_path = os.path.abspath(workspace_path)
        doc_tokens = {}
        df = defaultdict(int)
        files = []
        symbols_map = {}

        for root, dirs, filenames in os.walk(workspace_path):
            if any(p in root for p in ['.git', 'node_modules', '__pycache__', 'venv', '.venv', '.agent_index']):
                continue
            for fn in filenames:
                if os.path.splitext(fn)[1] in exts:
                    fp = os.path.join(root, fn)
                    try:
                        with open(fp, 'r', encoding='utf-8', errors='ignore') as f:
                            text = f.read()
                    except Exception:
                        continue
                    tokens = [t.lower() for t in _TOKEN_RE.findall(text)]
                    if not tokens:
                        continue
                    # extract symbols
                    try:
                        symbols = extract_symbols_from_text(text, fn)
                    except Exception:
                        symbols = []
                    symbols_map[fp] = symbols

                    files.append(fp)
                    tf = Counter(tokens)
                    doc_tokens[fp] = tf
                    for term in set(tokens):
                        df[term] += 1

        if not files:
            return "No source files indexed."

        # Build vocab
        vocab = sorted(df.keys())
        N = len(files)

        # Compute TF-IDF vectors (sparse)
        vectors = {}
        for fp, tf in doc_tokens.items():
            vec = {}
            norm = 0.0
            for term, freq in tf.items():
                idf = math.log((N + 1) / (df[term] + 1)) + 1.0
                val = (1 + math.log(freq)) * idf
                vec[term] = val
                norm += val * val
            norm = math.sqrt(norm) if norm > 0 else 1.0
            # normalize
            for term in list(vec.keys()):
                vec[term] = vec[term] / norm
            vectors[fp] = vec

        index_dir = os.path.join(workspace_path, '.agent_index')
        os.makedirs(index_dir, exist_ok=True)
        index_path = os.path.join(index_dir, 'tfidf_index.json')
        payload = {
            'files': files,
            'vocab_size': len(vocab),
            'df_counts': dict(df),
            'vectors': vectors,
            'symbols': symbols_map
        }
        try:
            with open(index_path, 'w', encoding='utf-8') as f:
                json.dump(payload, f)
            return f"Indexed {len(files)} files. Index saved to {index_path}"
        except Exception as e:
            return f"Error saving index: {e}"


class SemanticSearchTool(BaseTool):
    @property
    def name(self) -> str:
        return "semantic_search"

    @property
    def description(self) -> str:
        return "Mencari kode relevan berdasarkan query menggunakan index TF-IDF yang dibuat oleh code_indexer."

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "default": 5}
            },
            "required": ["query"]
        }

    def _score(self, qvec, dvec):
        # both are dict term->value (normalized). Cosine is dot product
        s = 0.0
        for t, v in qvec.items():
            if t in dvec:
                s += v * dvec[t]
        return s

    def execute(self, workspace_path: str, **kwargs) -> str:
        query = kwargs.get('query', '')
        max_results = int(kwargs.get('max_results', 5))
        if not query:
            return "Error: parameter 'query' wajib diisi."
        index_path = os.path.join(os.path.abspath(workspace_path), '.agent_index', 'tfidf_index.json')
        if not os.path.exists(index_path):
            return "Index tidak ditemukan. Jalankan tool 'code_indexer' terlebih dahulu."
        try:
            with open(index_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            return f"Error membaca index: {e}"

        # build query vector
        tokens = [t.lower() for t in _TOKEN_RE.findall(query)]
        if not tokens:
            return "Query tidak mengandung kata yang valid."
        tf = Counter(tokens)
        N = len(data.get('files', []))
        df = data.get('df_counts', {})
        qvec = {}
        norm = 0.0
        for term, freq in tf.items():
            idf = math.log((N + 1) / (df.get(term, 0) + 1)) + 1.0
            val = (1 + math.log(freq)) * idf
            qvec[term] = val
            norm += val * val
        norm = math.sqrt(norm) if norm > 0 else 1.0
        for term in list(qvec.keys()):
            qvec[term] = qvec[term] / norm

        scores = []
        vectors = data.get('vectors', {})
        for fp, dvec in vectors.items():
            s = self._score(qvec, dvec)
            if s > 0:
                scores.append((s, fp))
        scores.sort(reverse=True)
        out = []
        for s, fp in scores[:max_results]:
            snippet = ''
            try:
                with open(fp, 'r', encoding='utf-8', errors='ignore') as f:
                    lines = f.readlines()
                    snippet = ''.join(lines[:20]).strip()
            except Exception:
                snippet = ''
            out.append({'score': s, 'path': fp, 'snippet': snippet[:1000]})

        if not out:
            return "Tidak ditemukan dokumen relevan." 
        return json.dumps(out, indent=2)


class SymbolSearchTool(BaseTool):
    @property
    def name(self) -> str:
        return "symbol_search"

    @property
    def description(self) -> str:
        return "Mencari simbol (fungsi/kelas/variabel) yang terindex oleh code_indexer."

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "default": 10}
            },
            "required": ["query"]
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        query = kwargs.get('query', '')
        max_results = int(kwargs.get('max_results', 10))
        if not query:
            return "Error: parameter 'query' wajib diisi."
        index_path = os.path.join(os.path.abspath(workspace_path), '.agent_index', 'tfidf_index.json')
        if not os.path.exists(index_path):
            return "Index tidak ditemukan. Jalankan tool 'code_indexer' terlebih dahulu."
        try:
            with open(index_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            return f"Error membaca index: {e}"

        symbols = data.get('symbols', {})
        matches = []
        q = query.lower()
        for fp, syms in symbols.items():
            for sym in syms:
                name = sym.get('name', '').lower()
                if q in name or q in sym.get('context','').lower():
                    matches.append({'path': fp, 'name': sym.get('name'), 'type': sym.get('type'), 'line': sym.get('line'), 'context': sym.get('context')})
        if not matches:
            return "Tidak ditemukan simbol yang cocok."
        # sort by filename then line
        matches = sorted(matches, key=lambda x: (x['path'], x['line']))[:max_results]
        return json.dumps(matches, indent=2)
