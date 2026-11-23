# AJ-Bot — Architecture Audit & Task-Aware Model Router

Act as a Senior Python Architect and AI Infrastructure Engineer.

Your task is to audit and incrementally improve the existing AJ-Bot codebase.
AJ-Bot is a general-purpose agent, not only a coding agent. It is used for
coding, and also for construction cost estimates (RAB: AHS/volume/recap sheets
exported to Excel/PDF), UI/visual design, and media editing.
These non-coding capabilities must keep working.

## Existing environment (verify by reading the repo; do not assume)

- Language: **Python**. Tests: **pytest** (`test_*.py` in the repo root, `evals/`).
  Interfaces: CLI (`cli.py`, `aj-bot` launcher), Streamlit UI (`app.py`, `ui/`),
  web server (`web_server.py`), VS Code extension. Do NOT introduce Node.js or any
  new runtime.
- Agent loop: `core/agent.py`. It already has a task-mode classifier
  (`classify_text` / `classify_task` → `fix | analyze | refactor | generate | chat`)
  that the bug-fix gate, design gate and verification gates depend on.
- Router: `core/model_router.py` (`build_chain`, `RouterProvider`, `QuotaLedger`,
  `classify()` for 429 daily-vs-rate limits, `_retry_after`, adaptive cooldown,
  per-provider RPM/RPD limits). Providers: Gemini, OpenRouter, NVIDIA NIM, Groq,
  GitHub Models, Ollama (`core/openai_provider.py`, `core/ollama_provider.py`).
- Skills: `core/skills.py` injects markdown playbooks from `skills/*.md` and
  `<workspace>/.ajbot/skills/*.md` by trigger words.
- Context: `core/context.py`, `tools/repo_map.py`, `tools/code_context.py`.
- Safety: `core/permissions.py`, `core/shell_policy.py`, `core/sandbox.py` (bwrap).
- Verification: `tools/test_runner.py`, `tools/regression_check.py`,
  `tools/bug_hunt.py`, `tools/render_check.py`, `tools/design_review.py`,
  `tools/design_gate.py`, `tools/image_tools.py` (`view_image`).
- Non-coding deps in `requirements.txt` (openpyxl, matplotlib, reportlab, plotly,
  moviepy, pydub, librosa …) are not imported by AJ-Bot itself. They are used by
  scripts the agent writes and runs. Keep them.

## Models of interest (all already present in `build_chain`)

1. OpenRouter: `cohere/north-mini-code:free`
2. NVIDIA: `nvidia/nemotron-3.5-lightning-30b-a3b`
3. NVIDIA: `deepseek-ai/deepseek-v4.1-flash`
4. NVIDIA: `z-ai/glm-5.3-flash`
5. Groq: `openai/gpt-oss-120b`
6. Ollama: `qwen2.5-coder:14b-instruct`

Before changing any default, verify every ID against the provider's live
`GET /models` endpoint. Known failure shapes: an ID that never existed returns
404; a retired ID (including undated NIM aliases) returns 410 Gone. Some current
defaults may already be EOL (e.g. `AJBOT_NVIDIA_MODEL`). Free quotas are not
unlimited and change without notice. NIM credits do not reset; Gemini and
OpenRouter quotas reset daily.

## Main objective

Evolve the existing priority-based fallback chain into a **task-aware router**:
the same chain, reordered and filtered per task category, with today's chain as
the fallback. Preserve all existing behavior.

## Phase 0 — Audit (deliver first, change nothing)

- Read the modules listed above and document the current architecture: provider
  adapters, router, quota ledger, retry/cooldown, task-mode classifier, gates,
  skill injection, context building, permissions/sandbox.
- For each of the plan's areas (registry, task routing, health, context,
  execution, observability), report **what already exists, what is missing, and
  what is broken**, with file:line references. The default answer is "extend",
  not "rewrite".
- List the behaviors that must not break, including the non-coding flows (RAB
  Excel/PDF output, design with `render_check` / `view_image`, media scripts).
- Run the full test suite and report the baseline (pass/fail counts) before any
  change.

Wait for approval after Phase 0.

## Phase 1 — Model registry + task categories (only this, after approval)

### Model registry
Replace the scattered spec lambdas in `build_chain` with one declarative table,
keeping env-var overrides (`AJBOT_*_MODEL`, `*_RPM`, `*_RPD`) working exactly as
now. Each entry has:
- provider, model ID, label
- capabilities: `tools` (function calling verified agentically, not by a
  one-shot probe), `vision`, `long_context`, `reasoning_channel` (models that can
  spend the whole budget on reasoning and return empty output)
- context window, max output tokens
- quota type: `daily_reset` | `fixed_credit` | `local`
- per-task priority
- enabled flag

The default `build_chain()` order with no task given must be **identical** to
today's. Add a test that asserts this.

### Task categories
Add a task **category** dimension next to the existing task **mode**. Do not
replace or change `classify_text`; the gates depend on it.

Categories:
- coding, debugging, refactoring, code_review, testing, architecture, documentation
- **rab / cost_estimate**: construction cost, AHS, volume, recap, Excel/PDF reports
- **design**: UI/visual design, mockups, HTML/CSS, image input (needs `vision`)
- **media**: video/audio editing via scripts
- **general**: anything unclear. Uses today's chain unchanged.

Rules:
- Deterministic classification (keywords, Indonesian + English; reuse the
  bilingual handling already in the repo). Make it extensible.
- When unsure, pick `general`. A misclassification must never be worse than
  today's behavior.
- Never route `design` requests with images to a model without `vision`.
- Do not route `rab`/`general` to code-only models as first choice.
- Pick the route **once per user turn**, not per API call. Switching models
  mid-turn breaks the Ollama prefix cache and can corrupt tool-call history across
  providers (the agent's internal `{id, name, arguments: dict}` format is not the
  OpenAI wire format).
- Do not narrow the system prompt, skills, or tool set based on category. The
  category only affects model ordering.

### Phase 1 tests (required)
- Default chain order unchanged.
- Env overrides still apply.
- Classifier unit tests per category, including Indonesian phrasing
  ("hitung RAB rumah 2 lantai", "buatkan desain landing page", "potong video ini").
- Regression: a RAB request still gets a tool-capable, non-code-only model first,
  and the relevant skill is still injected. A design request with an image gets a
  vision-capable model and still has `render_check` / `view_image` available.
- The whole existing suite stays green. Compare against the Phase 0 baseline.
- Tests must not hit the network (mock providers).

After Phase 1: report changed files, test results (before vs after), and the
reasoning behind each architectural decision. Then stop and wait for approval.

## Later phases (propose only; each needs its own approval)

- **Provider health:** close the gaps found in Phase 0 (e.g. a circuit breaker if
  it is missing, timeout handling, credential errors 401/403 → disable the tier
  without retrying, 400 invalid request → no retry, 404/410 → mark the model
  retired). Build on `QuotaLedger` and `classify()`; do not add a parallel system.
- **Observability:** per call, record provider, model, latency, tokens, estimated
  cost, HTTP status, retry count, fallback count, success/failure. Never log API
  keys or request bodies containing secrets.
- **Context / execution:** only gaps found in the audit (e.g. `.gitignore`
  handling, secret-file exclusion). Existing permission/sandbox behavior stays.
  Destructive actions keep requiring approval.

## Engineering requirements

- Follow existing conventions (Python, Indonesian comments/docstrings explaining
  *why*, as in the current code).
- Small, focused changes; no new dependencies without justification.
- Backward compatible: CLI flags (e.g. `-p auto`, `-p ollama`), env vars, Streamlit
  UI and VS Code extension keep working.
- Never expose API keys in logs. Never hardcode credentials.
- Do not remove or weaken existing functionality, skills, gates, or non-coding
  capabilities.
- Do not run the agent with `--yolo` against its own repo during testing; use a
  temporary workspace.

## Execution instructions

Work incrementally. Phase 0 first, then wait for approval. Do not implement more
than one phase per approval. No large refactor in a single step.

---

## Status (diperbarui tiap fase)

- **Phase 0 — selesai 2026-11-23.** Laporan: `xplan/revision-aj-bot-4-phase0-audit.md`.
  Baseline 399 passed / 3 skipped. Keputusan user: tingkat yang modelnya mati TIDAK
  dikeluarkan dari `DEFAULT_CHAIN` (cukup dilewati router).
- **Uji kandidat OpenRouter — 2026-11-23** (s09+s14, n=1): ultra:free 2/2, super-vl:free
  s14 lulus / s09 gagal (ritual berlebihan), gemma-4-31b:free tak teruji (429 pool upstream).
- **Phase 1 — selesai 2026-11-23.** 440 passed / 3 skipped (+41 test baru).
  - 1b `BAD_REQUEST` (400/413/422 + penanda context-length) di `classify()`: tidak ada
    cooldown, tidak menambah `fails`, tetap dicoba di tingkat berikutnya.
  - 1c `core/task_category.py` (`classify_category`, `messages_have_images`);
    `Candidate` + field `vision` / `code_only` / `quota_type`;
    `RouterProvider.begin_turn(category, needs_vision)` + `ranked()`;
    dipanggil di `cli.py` `run_turn`. Kategori koding/general = urutan bawaan.
  - Tingkat baru `openrouter_ultra` (setelah Groq) dan `openrouter_vl` (setelah
    kelompok OpenRouter lama).
  - Deviasi dari rencana: spec lambda di `build_chain` TIDAK diubah jadi tabel. Registry
    diwujudkan sebagai field di `Candidate` + `status_rows()`, supaya komentar
    pengukuran bertanggal di tiap spec tetap utuh dan risiko regresi kecil.
  - Belum: gambar yang sudah dideskripsikan model lokal (karena model aktif buta saat
    gambar dilampirkan) tidak lagi memicu `needs_vision`; pengecualian file rahasia;
    observability (latensi/token/fallback).
