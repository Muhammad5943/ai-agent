import urllib.parse
import urllib.request
import json
from tools.base import BaseTool

class GoogleSearchTool(BaseTool):
    @property
    def name(self) -> str:
        return "google_search"

    @property
    def description(self) -> str:
        return "Mencari web menggunakan DuckDuckGo Instant Answer API (digunakan sebagai pengganti Google untuk hasil cepat)."

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Kueri pencarian."},
                "max_results": {"type": "integer", "description": "Jumlah hasil maksimum (default 5)."}
            },
            "required": ["query"]
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        query = kwargs.get("query")
        max_results = int(kwargs.get("max_results", 5))
        if not query:
            return "Error: parameter 'query' wajib diisi."
        try:
            import ssl
            import urllib.request
            import urllib.parse
            import json
            # Buat konteks SSL yang sangat permissive untuk mengatasi handshake failure
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            # Untuk kompatibilitas dengan sistem yang lebih lama
            try:
                context.minimum_version = ssl.TLSVersion.TLSv1_2
            except AttributeError:
                pass
            api_url = "https://api.duckduckgo.com/"
            params = {"q": query, "format": "json", "no_html": 1, "skip_disambig": 1}
            url = api_url + "?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(
                url, 
                headers={
                    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
                }
            )
            with urllib.request.urlopen(req, context=context, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            # Beri pesan error yang lebih spesifik untuk masalah SSL
            error_str = str(e)
            if "SSLV3_ALERT_HANDSHAKE_FAILURE" in error_str or "tlsv1 alert handshake failure" in error_str:
                return ("Error: Gagal melakukan pencarian web karena gagal melakukan SSL/TLS handshake dengan DuckDuckGo. "
                        "Ini biasanya terjadi karena konfigurasi SSL sistem yang lama atau kompatibilitas protokol. "
                        "Solusi mungkin termasuk memperbaiki sertifikat CA sistem atau menggunakan versi Python/OpenSSL yang lebih baru.")
            return f"Error: Gagal melakukan pencarian web: {error_str}"

        results = []
        # Parse AbstractText if present
        if data.get("AbstractText"):
            results.append({"title": data.get("Heading", "Result"), "snippet": data.get("AbstractText"), "url": data.get("AbstractURL") or ""})

        # Parse RelatedTopics
        for item in data.get("RelatedTopics", []):
            if len(results) >= max_results:
                break
            if isinstance(item, dict) and item.get("Text"):
                text = item.get("Text")
                first_url = item.get("FirstURL", "")
                # split text into title/snippet heuristically
                if " - " in text:
                    title, snippet = text.split(" - ", 1)
                else:
                    title = text
                    snippet = ""
                results.append({"title": title, "snippet": snippet, "url": first_url})

        if not results:
            return "Tidak ditemukan hasil dari DuckDuckGo untuk query: {}".format(query)

        out_lines = []
        for i, r in enumerate(results[:max_results], 1):
            out_lines.append(f"{i}. {r.get('title')}\n   {r.get('snippet')}\n   {r.get('url')}")

        return "\n\n".join(out_lines)


class StackOverflowSearchTool(BaseTool):
    @property
    def name(self) -> str:
        return "stackoverflow_search"

    @property
    def description(self) -> str:
        return "Mencari pertanyaan/jawaban di StackOverflow (menggunakan Stack Exchange API)."

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Kueri pencarian."},
                "max_results": {"type": "integer", "description": "Jumlah hasil maksimum (default 5)."}
            },
            "required": ["query"]
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        query = kwargs.get("query")
        max_results = int(kwargs.get("max_results", 5))
        if not query:
            return "Error: parameter 'query' wajib diisi."
        try:
            base = "https://api.stackexchange.com/2.3/search/advanced"
            params = {
                "order": "desc",
                "sort": "relevance",
                "q": query,
                "site": "stackoverflow",
                "filter": "!9_bDE(fI5",  # minimal fields: title, link, is_answered, accepted_answer_id, score
                "pagesize": max_results
            }
            url = base + "?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers={"User-Agent": "aj-bot/1.0 (+https://example.com)"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            items = data.get("items", [])
            if not items:
                return "Tidak ditemukan hasil di StackOverflow untuk query: {}".format(query)

            out_lines = []
            for i, it in enumerate(items[:max_results], 1):
                title = it.get("title")
                link = it.get("link")
                is_answered = it.get("is_answered")
                score = it.get("score")
                accepted = it.get("accepted_answer_id", None) is not None
                out_lines.append(f"{i}. {title}\n   Answered: {is_answered} | Accepted: {accepted} | Score: {score}\n   {link}")

            return "\n\n".join(out_lines)
        except Exception as e:
            return f"Error: Gagal mencari di StackOverflow: {str(e)}"
