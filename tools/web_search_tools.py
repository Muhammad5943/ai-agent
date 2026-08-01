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
            api_url = "https://api.duckduckgo.com/"
            params = {"q": query, "format": "json", "no_html": 1, "skip_disambig": 1}
            url = api_url + "?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers={"User-Agent": "aj-bot/1.0 (+https://example.com)"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))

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
        except Exception as e:
            return f"Error: Gagal melakukan pencarian web: {str(e)}"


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
