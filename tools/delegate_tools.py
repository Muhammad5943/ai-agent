"""
Delegasi tugas ke sub-agent dengan context terpisah.

Ini mekanisme anti-halusinasi yang paling kuat di seluruh agent, dan alasannya bukan
soal kepintaran model: eksplorasi itu MAHAL dalam token. Pertanyaan seperti "di mana
saja `ToolRegistry` dipakai" menghabiskan 8 pemanggilan tool dan belasan ribu token
hasil `grep`/`read_file`. Semua token itu menetap di context utama sampai akhir sesi,
mendesak keluar system prompt dan permintaan asli user.

Sub-agent menjalankan eksplorasi yang sama di context yang KOSONG dan TERPISAH, lalu
membuang seluruh jejaknya. Yang kembali ke agent utama hanya laporan akhirnya —
ratusan token, bukan belasan ribu.

Runner-nya disuntikkan dari luar (`configure`) karena tool ini butuh provider, registry,
dan callback izin milik sesi yang sedang berjalan; mengimpornya langsung dari sini akan
membuat ketergantungan melingkar antara `tools` dan `core`.
"""

from tools.base import BaseTool

# Batas panjang laporan sub-agent yang boleh masuk ke context utama. Kalau laporannya
# lebih panjang dari ini, isolasi context-nya gagal mencapai tujuannya.
MAX_REPORT_CHARS = 4000

_runner = None


def configure(runner) -> None:
    """
    Memasang fungsi yang benar-benar menjalankan sub-agent.

    runner(role: str, task: str, context_hint: str) -> str
    """
    global _runner
    _runner = runner


def is_configured() -> bool:
    return _runner is not None


ROLE_HINTS = {
    "researcher": "menyelidiki & mengumpulkan fakta dari codebase (read-only)",
    "planner": "menyusun rencana implementasi bertahap (read-only)",
    "reviewer": "mengkritik perubahan yang baru dibuat, mencari bug (read-only)",
}


class DelegateTaskTool(BaseTool):
    @property
    def name(self) -> str:
        return "delegate_task"

    @property
    def description(self) -> str:
        return (
            "Mendelegasikan satu tugas mandiri ke sub-agent yang bekerja di context TERPISAH, "
            "lalu mengembalikan laporan akhirnya saja. Pakai ini untuk pekerjaan yang butuh "
            "BANYAK pembacaan file tetapi hanya menghasilkan kesimpulan pendek — "
            "mis. 'cari semua pemakaian fungsi X di seluruh repo', 'pahami bagaimana modul Y bekerja', "
            "'periksa apakah perubahan saya barusan ada bugnya'. "
            "Keuntungannya: puluhan ribu token hasil eksplorasi TIDAK masuk ke percakapan ini. "
            "Peran: 'researcher' (menyelidiki), 'planner' (merencanakan), 'reviewer' (mengkritik "
            "perubahan secara adversarial). Semuanya read-only — sub-agent tidak bisa mengubah kode. "
            "Tugas yang dikirim harus MANDIRI dan spesifik: sub-agent tidak melihat percakapan kita."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "role": {
                    "type": "string",
                    "enum": ["researcher", "planner", "reviewer"],
                    "description": "researcher = menyelidiki codebase; planner = menyusun rencana; reviewer = mencari bug pada perubahan terakhir.",
                },
                "task": {
                    "type": "string",
                    "description": (
                        "Instruksi lengkap dan MANDIRI untuk sub-agent, satu paragraf. Sebutkan apa "
                        "yang harus dicari/dinilai dan bentuk jawaban yang Anda harapkan. Sub-agent "
                        "tidak bisa melihat percakapan ini, jadi jangan memakai kata 'itu'/'tadi'."
                    ),
                },
                "context_hint": {
                    "type": "string",
                    "description": "Fakta yang sudah Anda ketahui (path file, nama simbol, gejala error) agar sub-agent tidak mengulang pencarian dari nol.",
                },
            },
            "required": ["role", "task"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"{kwargs.get('role', 'researcher')}: {str(kwargs.get('task', ''))[:100]}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        if _runner is None:
            return ("Error: delegasi sub-agent belum aktif di sesi ini. "
                    "Kerjakan sendiri dengan grep/read_file/code_context.")

        role = str(kwargs.get("role") or "researcher").strip().lower()
        if role not in ROLE_HINTS:
            role = "researcher"
        task = str(kwargs.get("task") or "").strip()
        if not task:
            return "Error: parameter 'task' wajib diisi dengan instruksi yang mandiri dan spesifik."
        if len(task) < 20:
            return (
                "Error: instruksi terlalu pendek. Sub-agent TIDAK melihat percakapan ini, jadi "
                "tugasnya harus berdiri sendiri — sebutkan file/simbol/gejala yang dimaksud dan "
                "bentuk jawaban yang Anda harapkan."
            )

        hint = str(kwargs.get("context_hint") or "").strip()
        try:
            report = _runner(role, task, hint)
        except Exception as e:
            return f"Error saat menjalankan sub-agent '{role}': {type(e).__name__}: {e}"

        report = (report or "").strip()
        if not report:
            return (f"Sub-agent '{role}' selesai tanpa menghasilkan laporan. "
                    f"Perjelas tugasnya, atau kerjakan sendiri.")
        if len(report) > MAX_REPORT_CHARS:
            report = report[:MAX_REPORT_CHARS] + "\n[... laporan sub-agent dipotong]"
        return f"=== Laporan {role} ===\n{report}"
