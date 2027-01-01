# 📱 LLM Server Manager Mobile (llmMobile)
> A premium, mobile-first control center, streaming chat interface, image pipeline, and automated AI-as-a-Judge benchmarking suite for local GGUF models.

---

## 🔍 Overview

**llmMobile** is a high-fidelity, responsive Single Page Application (SPA) designed to manage local LLM inference engines and image generation pipelines on a single **NVIDIA RTX 3060 12 GB** GPU. It features a modular Python/FastAPI backend, a reactive Lit-based frontend, and integrations with `llama.cpp` (`llama-server`), **Strata** (`strata`), and `ComfyUI` Docker containers.

```mermaid
graph TD
    User([📱 Mobile Browser / Web UI]) <-->|HTTP / SSE| MobileBack[🐍 FastAPI Backend: llm-mobile]
    MobileBack <-->|Docker Socket| DockerEngine[🐋 Docker Daemon]
    MobileBack <-->|Control & Chat API| LLMServer[🧠 llama-server: Port 8080<br/>GPU 0 / RTX 3060 12GB]
    MobileBack <-->|Control & Chat API| Strata[🧠 strata: Port 8090<br/>GPU 0 / RTX 3060 12GB]
    MobileBack <-->|WS / Prompt API| ComfyUI[🎨 ComfyUI Container: Port 8188]
    MobileBack <-->|MQTT Telemetry| MQTT[📡 MQTT Broker: GPU/CPU/RAM/VRAM stats]
    MobileBack <-->|SQLite Query / Upsert| SQLite[(💾 SQLite: llm_bench.db)]
    SQLite <--- Read/Write
    LLMServer <-->|GGUF Weights / models.ini| ModelsFolder[📁 Local GGUF Storage]
```

---

## 🚀 Key Features

### 1. 🧠 LLM Orchestration & Server Control (Primary + Strata)
* **Multi-Server Management:** Independently start, stop, restart, and monitor health of **primary `llama-server`** (port 8080) **and the Strata server** (container `strata`, port 8090), sharing the single **RTX 3060 12 GB** GPU.
* **Model Control:** Full `models.ini` preset management with load/unload, scan, and delete capabilities for `llama-server`, plus dynamic `/models` discovery for Strata.
* **Stream Logs:** Live container output streaming from any managed server, including Strata, directly in the UI.

### 2. 💬 Interactive Streaming Chat
* **Server Selector:** Choose which `llama-server` instance to chat with via pill buttons at the top of the Chat tab. Currently loaded model name is displayed inline.
* **Model Selector:** Dropdown to switch models directly from the Chat tab, with a glow-until-ready loading indicator while the new model loads. The 🛠️ Tools toggle defaults to **OFF**.
* **SSE Streaming:** Real-time token-by-token delivery via Server-Sent Events (SSE), with support for `reasoning_content` from reasoning models.
* **Tool-Enabled Chat:** Toggle 🛠️ Tools ON/OFF to give the model access to **web search** (via DuckDuckGo using `curl_cffi` browser impersonation), **read/write/edit files** in a sandboxed workspace (`/mnt/dashboard/`). Orchestrated server-side with up to 10 tool iterations.
* **Thinking Box:** A 🧠 **Thinking Process...** box displays immediately when a message is sent, showing either the model's real-time `reasoning_content` (for DeepSeek-R1 style models) or a "Formulating thoughts..." placeholder until the response arrives.
* **Rich Text Rendering:** Full Markdown, inline code blocks, numbered lists, and clickable URLs parsed on-the-fly with styled `<a>` tags.
* **Per-Prompt Image Generation:** When the model outputs image prompts (lines starting with `>`), each prompt gets a 🎨 button that saves it to `localStorage` and switches to the Generator tab.
* **Vision Support:** Automatic detection of mmproj/vision models on the selected server, enabling image upload and multimodal chat.
* **Context Preservation:** Interactive chat history management saved to `localStorage`.

### 3. 🎨 ComfyUI Image Pipeline
* **Dynamic Parameter Tuning:** Slider controls for steps, cfg scale, denoise strength, sampler selection, and resolutions.
* **Workflow Selection:** Choose among **z-image-turbo**, **krea2-turbo**, **boogu-turbo**, and **krea2-edit** workflows — or tick multiple checkboxes to run several workflows in one batch.
* **Krea2 Identity Edit:** Load one image for text-guided editing, or two images to transfer a subject from image B into image A (steps slider 4–12).
* **Batch Generation:** Trigger single or multiple image generation requests.
* **On-Demand Lifecycle:** ComfyUI auto-starts when you submit a generation and auto-stops after **10 minutes idle** (watchdog). A status chip on the Generator tab shows `off` / `starting` / `ready` with manual Start/Stop buttons (4s polling).
* **Capacity Guard:** Every submit and start path first checks that the host can actually hold a ComfyUI job (RAM, RTX 3060 VRAM, and whether a blocking model such as Strata is loaded). When resources are insufficient the request is refused with a human-readable reason instead of starting ComfyUI and risking a host livelock. See `services/comfy/capacity.py` and `GET /api/comfyui/capacity`.
* **Strata Load Guard (reverse direction):** While ComfyUI is generating — or merely up inside its 10-minute idle window — chat, load, and start requests for Strata return **HTTP 409** instead of pulling its ~20 GB PLE + ~14 GB VRAM into a busy host. An already-loaded Strata model can still answer chat turns. See `services/strata_guard.py`.
* **Interactive Local Gallery:** Premium responsive layout with full-screen viewer (mobile lightbox), zoom capabilities, and generation metadata inspector.

### 3b. 🎬 Video Generator (tela)
* **Host Video Service:** Calls the host's `tela serve` HTTP API (`TELA_URL`, default `http://host.docker.internal:8765`; optional `TELA_API_KEY` / `TELA_API_KEY_FILE`). The `llm-mobile` container has no GPU and no `tela` binary — run `tela serve --models ~/.tela/models --vram-budget 11gb --listen 0.0.0.0:8765 --start-free` on the host (binding `127.0.0.1` would not be reachable from the container via `host.docker.internal`; if the host firewall blocks 8765, pick an allowed port and set `TELA_URL` to it). On this host, `~/.config/systemd/user/tela-serve.service` runs `tela serve` on **8787** (ufw allows 8787, not 8765) and `/home/nui/llmaCPP/docker-compose.yml` sets `TELA_URL=http://host.docker.internal:8787`.
* **Form & Output:** Prompt, 6 resolutions (`736x1280`, `1280x736`, `1024x1024`, `480x832`, `832x480`, `512x512`), duration 1–10 s at **24 fps** (`frames = round(seconds × 24)`, default 5 s → 120 frames), steps (default 8), audio toggle (default ON → `audio=generate`, OFF → `audio=none`), and an optional first-frame image (`input_reference` data URI; omitted entirely when absent). Outputs are saved as `video-0001.mp4` … `video-9999.mp4` (wrap-around after 9999) with a JSON sidecar and a copy of the first frame (`video-NNNN-input.<ext>`) in `IMAGE_GEN_OUTPUT`.
* **Shared Queue & VRAM Swap:** Video jobs use the shared Generation Queue (`model: "tela-video"`) and run serially with image jobs. Before rendering, llama-server/Strata are unloaded and ComfyUI is freed/stopped so tela gets the RTX 3060; `POST /free` releases tela VRAM before the next image job or after the queue. A fail-closed MQTT capacity gate (`VIDEO_REQUIRED_VRAM_GB=11`, RAM job+reserve) refuses submission with HTTP 503 when the host cannot hold the job.
* **Guards:** While a video job is queued/running, llama-server/Strata lazy loads and benchmark starts return **HTTP 409**, and ComfyUI's capacity gate refuses to start ComfyUI. Video jobs can be cancelled, rerun, and are playable in the Generator queue and the Gallery (MP4 served from `/images` with range requests).

### 4. 📊 Automated AI-as-a-Judge Benchmarking & Multi-Run Aggregation
The system features an automated, background-scheduled 5-round evaluation suite with multi-run statistical post-processing:
* **Knowledge QA:** Audits factual correctness regarding Bangkok's full name, Thai script, and translations.
* **Technical Reasoning:** Examines llama.cpp dynamic KV cache allocation mechanics (PagedAttention vs static buffers).
* **Code Generation:** Evaluates async Python scrapers with token bucket rate limiters, backoff, and connection pooling.
* **Abstract Logic:** Solves multi-step matrix rotations and reflections mathematically.
* **Creative Writing:** Generates cyberpunk network engineer sci-fi short stories.
* **High-Efficiency Execution Modes:** Choose between **`full`** (all 5 rounds, ~15 mins) and **`fast_screen`** (3 core rounds: Knowledge QA + Code Gen + Abstract Reasoning, ~3–4 mins) with dynamic VRAM cooldowns (5s for models under 11 GB).
* **Multi-Run Score Aggregation:** Automatically preserves up to 5 historical runs per model/server, calculating aggregated Mean Score ($\mu$), Standard Deviation ($\sigma$), score variance, and run count ($N$).
* **Score Error Bars in Bubble Chart:** The VRAM-vs-Score bubble chart now draws a white **±σ standard-deviation whisker** (with end caps) through the center of every bubble whose model has multi-run variance (`score_stddev > 0`). Single-run models are left untouched, so score stability is readable at a glance.
* **Automated Model Categorization:** Auto-classifies models into 5 target categories: `⚡ Speed-First` ($\ge 60\text{ TPS}$), `🧠 Reasoning` (avg scores $\ge 14/18$), `🔋 VRAM-Efficient` ($<12\text{GB}$ VRAM), `⚖️ Balanced`, and `🎯 Specialized`. Filter rankings instantly by category pills.
* **The AI Judge:** Grades outputs using ground-truth rubrics in `answers1.json` / `answers2.json`. Includes a **resilient strip-think parser** to gracefully strip `<think>...</think>` tags generated by reasoning models (like DeepSeek-R1) before JSON parsing.
* **Empty Response Retry:** If the test model returns an empty response (e.g., hitting its token limit during long-form rounds), the system automatically retries up to 3 times with a 5-second pause between attempts. Server errors (non-200 HTTP responses) do not trigger retries — they are logged as-is.
* **Queue Benchmarking:** Automatically loads, tests, grades, and switches back and forth between test models and the designated Judge model to keep VRAM footprints clean. Supports **multi-run passes**: pick a mode (`full` / `fast_screen`) and a **Run Count**, and the queue runs N full benchmark passes per model — each stored as its own historical run — then grades them all in one batch so you can queue several models overnight and wake up to aggregated `avg Score + stddev`, `N runs` badges, and category pills.
* **Execution Mode UI Selector:** The Benchmarks tab has a **Mode** dropdown (`full` / `fast_screen` / `speed_multi`) and a **Run Count** input controlling both single-run and queue launches. `fast_screen` trims to 3 core rounds (~3–4 min/run). (`speed_multi` and single-path run_count are still pending backend implementation — see `docs/MultiRunPhaseS.md`.)
* **Temperature Sweep:** Test the currently loaded model across multiple temperatures (defaults: 0.2, 0.4, 0.6, 0.8, 1.0) on a fixed prompt, grade each run with the AI Judge, and compare scores by temperature.
* **Telegram Notifications:** When a benchmark queue finishes, an optional Telegram message is sent — set `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` in `.env`.
* **Low-Speed Abort Info:** When a model is aborted for low throughput, the reason is stored in the DB and surfaced in model details.
* **The 3 Strict Quality Filters:**
  1. *Speed:* Average throughput $\ge 20$ tokens per second.
  2. *Hallucination:* Zero factual hallucinations flagged by the Judge in Round 1 and Round 4.
  3. *Quality:* Cumulative qualitative + speed score $\ge 50$ out of 100 points.

### 5. 📡 MQTT-Powered System Metrics
* **Multi-GPU Telemetry:** CPU/GPU temperature, utilization, RAM, VRAM, and storage stats sourced exclusively from Home Assistant via MQTT.
* **GPU Telemetry:** Live RTX 3060 metrics (temperature, utilization, VRAM usage) via Home Assistant MQTT topics (legacy `tesla_p100_*` topic names are mapped to the RTX 3060; GTX widgets are retired).

---

## 🛠️ Technology Stack

### Backend
* **Core Framework:** Python 3.11 with **FastAPI** & **Uvicorn**
* **Database:** **SQLite3** for benchmark storage and telemetry
* **Container Management:** **Docker SDK for Python**
* **Async Network Client:** **httpx**
* **Schemas:** **Pydantic v2**
* **Messaging:** **MQTT** (Paho client) for hardware telemetry

### Frontend
* **UI Components:** **Lit** (Reactive Web Components)
* **Build System:** **Vite** (Next-gen frontend tooling)
* **Styling:** Premium vanilla CSS variables, glassmorphism, responsive grid layouts, and active micro-animations
* **Routing:** Single-page view router in Lit

---

## 📂 Repository Layout

```
llmMobile/
├── app/
│   └── main.py                   # Thin FastAPI router — delegates all logic to services/
├── services/                     # Backend service layer (modular business logic)
│   ├── docker_svc.py             # Container lifecycle (llm-server/llm-server-mini + app containers: llm-mobile/comfyui/localnginx/kokoro-tts) & MQTT system stats (localnginx in /status)
│   ├── model_svc.py              # Model loading, scanning, INI management (primary + mini)
│   ├── chat_svc.py               # Streaming chat orchestration (primary + mini)
│   ├── strata_guard.py           # Refuse Strata loads while ComfyUI is up/generating
│   ├── sse_svc.py                # Server-Sent Event management
│   ├── comfy/                    # ComfyUI image pipeline (sub-package)
│   │   ├── __init__.py, client.py, workflow.py, comfyio.py
│   │   ├── queue_state.py, worker.py, api.py, lifecycle.py
│   │   ├── capacity.py           # Pre-flight RAM/VRAM gate + structured capacity report
│   ├── download/                 # Model download queue (sub-package)
│   │   ├── __init__.py, state.py, hf.py, worker.py, api.py
│   ├── benchmark/                # Benchmark execution & scoring (sub-package)
│   │   ├── __init__.py, logging.py, state.py, runner.py, reader.py, api.py
│   │   └── aggregation.py        # Multi-run statistical aggregation & auto-categorization
│   ├── judge/                    # AI-as-a-Judge evaluation (sub-package)
│   │   ├── __init__.py, gold.py, judge.py
│   ├── video/                    # tela video generation (sub-package)
│   │   ├── __init__.py, client.py, service.py, capacity.py, api.py
│   ├── gallery_svc.py            # Image/video gallery CRUD & metadata
│   ├── push_svc.py               # Push notification service
│   ├── vram_svc.py               # VRAM capture & idle-trigger detection
│   └── tools/                    # Tool-enabled chat orchestration (sub-package)
│       ├── __init__.py, registry.py
│       ├── executor.py           # execute_tool_call() — web search, file ops
│       └── chat.py               # chat_with_tools() — tool loop + streaming final response
├── utils/                        # Shared utilities
│   ├── common.py                 # Constants, paths, helpers
│   ├── db_utils.py               # SQLite connection & transaction helpers
│   └── bench_log.py              # Benchmark logging & rotation
├── models/
│   └── requests.py               # Pydantic request schemas
├── tests/                        # Automated verification (Phase H)
│   ├── conftest.py
│   └── test_endpoints.py
├── main.py                       # Re-exports app for Uvicorn
├── mcp_server/                   # MCP server (FastMCP tools for LLM agent access)
│   ├── server.py                 # FastMCP server entry point (port 8002)
│   ├── utils.py                  # Shared helpers (VRAM/disk/state checks)
│   └── tools/                    # 32 guarded tool implementations
│       ├── model_tools.py        # Model load/unload/delete/list
│       ├── download_tools.py     # HuggingFace download with disk checks
│       ├── benchmark_tools.py    # Benchmark run/queue/sweep
│       ├── generation_tools.py   # Image generation queue
│       ├── gallery_tools.py      # Gallery browse/delete/create
│       ├── server_tools.py       # Server lifecycle + stats
│       └── config_tools.py       # INI config read/write
├── docker-entrypoint.sh          # Launches FastAPI + MCP background worker
├── Dockerfile                    # Multi-stage Dockerfile (Vite build + Python env)
├── package.json                  # Frontend dependencies & Vite scripts
├── requirements.txt              # Python dependencies (includes mcp)
├── PROMPTS/                      # Predefined prompt templates
├── public/                       # Static frontend assets
├── src/                          # Frontend source code (Lit + Vite)
│   ├── index.css                 # Core design tokens & animations
│   ├── llm-app/                  # SPA shell (styles, router, templates, SSE)
│   ├── assets/                   # Centralized SVG icons
│   ├── components/               # Lit web components
│   │   ├── _primitives.js        # Shared CSS primitives
│   │   ├── _confirm.js           # Async confirm-dialog primitive
│   │   ├── data-table.js         # Generic sortable/paginated data table
│   │   ├── toast-host.js         # Global toast notification singleton
│   │   ├── server-status-card.js # Dual-server status with Start/Stop/Restart
│   │   ├── models-config-editor.js # Primary INI editor (models.ini)
│   │   ├── model-downloader.js   # HuggingFace search & download queue
│   │   ├── server-logs.js        # Multi-container live log viewer
│   │   ├── server-tab/           # Server tab orchestrator (styles, logic, templates)
│   │   ├── chat-tab/             # Chat tab (styles, logic, templates)
│   │   ├── generator-tab/        # ComfyUI prompt & parameter console
│   │   ├── gallery-tab/          # Image gallery & inspector
│   │   └── benchmark-tab/        # Benchmark tab (table, runner, bubble chart)
│   └── utils/
│       ├── api.js                # Centralized fetch wrapper
│       ├── polling.js            # Polling mixin with concurrency guards
│       ├── state-mixin.js        # Loading/error state mixin
│       ├── toast.js              # Toast.show() static service
│       └── op-queue.js           # Offline operation queue
├── scripts/                      # Host-side recovery & benchmark-repair tooling
│   ├── restore_benchmark_runs.py # Re-insert test_runs rows from saved JSON results
│   ├── regrade_restored_runs.py  # Re-grade restored runs with the AI Judge (resumable)
│   └── regrade.sh                # Convenience wrapper (fixed judge model + localhost:8080)
└── AGENTS.md                     # AI Agent coding guidelines
```

---

## 🏗️ Multi-Server Architecture

The app manages the primary `llama-server` instance plus the Strata endpoint, both sharing the single **RTX 3060 12 GB** GPU:

| Server | Container | Port | GPU | INI File | Role |
|---|---|---|---|---|---|
| **Primary** | `llm-server` | 8080 | GPU 0 (RTX 3060 12 GB) | `models.ini` | Main inference server |
| **Strata** | `strata` | 8090 | GPU 0 (RTX 3060 12 GB) | — (Strata-managed) | Swift-Qwen4 / Qwen4-35B-A3B GSQ-RCO |

The former Secondary server (`llm-server-mini`, port 8081, GTX 1060, `modelg.ini`) was retired on **2026-12-30** when the Tesla P100 + GTX 1060 were replaced with a single RTX 3060 12 GB. Historical `"secondary"` benchmark rows remain in `llm_bench.db` and display as retired (`GTX 1060 (6GB · retired)`).

Qwen4's **thinking level** is `low` by default for every Strata chat, set client-side in
`utils/common.py` (`STRATA_REASONING_EFFORT`) because the Strata server has no restart-proof
setting for it. A request can still name its own level (`"reasoning_effort":
"off|low|high|xhigh"`) and wins. See `AGENTS.md` ("Multi-Server Architecture") for the measured
trade-off and why `off` is not the default.

The **Strata** row is container `strata` (image `strata:0.2.44-qwen4-pascal-gsqmtp`), deployed from
`~/dev/strata` and controlled here through the published port `8090`. Because both stacks share
the single 12 GiB RTX 3060, only one heavy model should be loaded at a time. Note that when Strata
runs with `STRATA_NO_API_KEY=1`, its DNS rebinding check must allow `host.docker.internal:8090`
(via `allowed_hosts` / `STRATA_ALLOWED_HOSTS` in Strata, or by enabling an API key) so `llm-mobile`
can reach `/slots` and `/v1/chat/completions`.

---

## 🚥 Quick Start & Run Guides

### Option A: Local Development Run (Frontend + Backend)

#### 1. Start Frontend (Vite)
```bash
cd /home/nui/dev/llmMobile
npm install
npm run dev
```
Frontend dev server at `http://localhost:5173`.

#### 2. Run Backend (FastAPI)
```bash
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```
Backend server at `http://localhost:8000`.

---

### Option B: Deploying inside Docker Compose (Recommended)

```bash
cd /home/nui/llmaCPP
docker compose build llm-mobile
docker compose up -d --force-recreate llm-mobile
```
Mobile portal at `http://localhost:8000`.

There is one image and one tag, `llmacpp-llm-mobile:latest` — the default compose build tag; the
`llm-mobile` service in `llmaCPP/docker-compose.yml` deliberately does not pin an `image:`, so no
second tag can drift from it. It manages the Strata container `strata` (Qwen4-35B-A3B Compact since
2026-12-06). Verify after deploying:

```bash
curl -s localhost:8000/status | python3 -m json.tool | grep -A4 '"strata"'   # container: strata
```

---

## 📡 API Reference Highlight

### Server Management
| Endpoint | Method | Description |
|---|---|---|
| `/status` | `GET` | Retrieves state of `llama-server`, `strata`, and app containers (`llm-mobile`, `comfyui`, `localnginx`, `kokoro-tts`) |
| `/system_stats` | `GET` | System telemetry (CPU/GPU/RAM/VRAM via MQTT) |
| `/servers/{name}/start` | `POST` | Start a managed server by name |
| `/servers/{name}/stop` | `POST` | Stop a managed server by name |
| `/servers/{name}/restart` | `POST` | Restart a managed server by name |
| `/api/logs` | `GET` | Container logs (supports all containers) |

### Model Management (Primary / `models.ini`)
| Endpoint | Method | Description |
|---|---|---|
| `/models` | `GET` | List models from `models.ini` |
| `/api/models_ini` | `GET` | Raw content of `models.ini` |
| `/api/models_ini` | `POST` | Save `models.ini` content |
| `/api/llm/models` | `GET` | Active model status on primary server |
| `/api/llm/models/load` | `POST` | Load a model on primary server |
| `/api/llm/models/unload` | `POST` | Unload model from primary server |
| `/api/models/scan_and_register` | `POST` | Scan disk and auto-add to `models.ini` |
| `/models/{filename}` | `DELETE` | Delete model file + clean `models.ini` |

### Chat
| Endpoint | Method | Description |
|---|---|---|
| `/api/chat/completions` | `POST` | Stream chat from primary server (supports `tools` param for tool calling) |
| `/api/chat-strata/completions` | `POST` | Stream chat from Strata server (supports `tools` param for tool calling) |

> **Tool calling:** When the request body includes a `tools` array, the backend switches to server-side orchestration mode. Tool rounds use non-streaming requests for proper tool-call detection; the *final* assistant response is always streamed token-by-token with full `reasoning_content` preservation.

### Vision
| Endpoint | Method | Description |
|---|---|---|
| `/models/vision-capabilities` | `GET` | mmproj/vision detection on primary server |
| `/models-strata/vision-capabilities` | `GET` | mmproj/vision detection on Strata server |


### Benchmarks
| Endpoint | Method | Description |
|---|---|---|
| `/api/benchmarks` | `GET` | Queries SQLite. Returns ranked list with **3 Quality Filters**, `avg_score`, `score_stddev`, `category_label`, and `runs_count`. A Strata row is `is_ready` only while Strata's `/models` still lists it; a deleted model comes back `is_retired` and stays revealable |
| `/api/benchmarks/run` | `POST` | Starts a background benchmark — supports `execution_mode` (`full`/`fast_screen`) and `temperature` params |
| `/api/benchmarks/aggregate` | `POST` | Manually triggers multi-run statistical aggregation & auto-categorization for a model |
| `/api/benchmarks/judge` | `POST` | Sequentially scores a target run using the AI Judge model |
| `/api/benchmarks/status` | `GET` | Returns live telemetry of the current active run or queue progress |
| `/api/benchmarks/queue/run` | `POST` | Launches batch queue testing and automatic scoring |
| `/api/benchmarks/temperature-sweep` | `POST` | Runs a temperature sweep on the loaded model (background) |

### Generation
| Endpoint | Method | Description |
|---|---|---|
| `/api/generate/queue` | `GET` `POST` `DELETE` | ComfyUI generation queue management |
| `/api/generate/edit` | `POST` | Krea2 identity edit (multipart: prompt, steps, image_a, optional image_b) |
| `/api/generate/video` | `POST` | Queue a tela video job (multipart: prompt, resolution, duration_seconds, steps, audio, optional first_frame) |
| `/api/generate/video/{queue_id}/rerun` | `POST` | Re-queue a previous video job using its stored metadata + first frame |
| `/api/video/status` | `GET` | tela serve reachability/readiness (`GET /health`) + video defaults/resolutions |
| `/api/video/capacity` | `GET` | Pre-flight video RAM/VRAM + tela readiness report (`?allow_unload=false` measures only currently free resources) |
| `/api/comfy/free` | `POST` | Free ComfyUI VRAM cache |
| `/api/comfyui/status` | `GET` | ComfyUI container + HTTP readiness (`off`/`starting`/`ready`), idle seconds, auto-stop countdown |
| `/api/comfyui/capacity` | `GET` | Pre-flight RAM/VRAM report (`ok`, `blocked`, `reason`, `blockers`, `required`, `available`, `loaded`); `?allow_unload=false` measures only currently free resources |
| `/api/comfyui/start` | `POST` | Start the ComfyUI container on demand (capacity-gated; `?force=true` bypasses the capacity check — operator override) |
| `/api/comfyui/stop` | `POST` | Stop the ComfyUI container |
| `/api/apps/{name}/start\|stop\|restart` | `POST` | App Manager — docker control for `llm-mobile`, `comfyui`, `localnginx` (nginx), `kokoro-tts` (via `_MANAGED_APP_CONTAINERS` in `docker_svc.py`). `comfyui` start/restart is routed through the capacity gate instead of a raw `docker start`. |

### MCP Server (for LLM Agent Access)
| Tool Name | Description | Safety Guardrails |
|---|---|---|
| `list_models` | List all GGUF models on disk | — |
| `load_model` | Load a model onto a server | ✅ VRAM check, ✅ state conflict check, ✅ file existence |
| `unload_model` | Unload current model from server | ✅ Verify unload via polling |
| `delete_model` | Permanently delete a model file | ✅ Requires `confirm=True`, ✅ checks if loaded |
| `download_model` | Download from HuggingFace | ✅ Disk space check, ✅ duplicate check |
| `run_benchmark` | Run 5-round benchmark | ✅ State conflict check, ✅ model loaded check |
| `run_benchmark_queue` | Run multi-model benchmark queue | ✅ All models exist check, ✅ estimated time |
| `generate_image` | Queue image generation | ✅ Prompt validation, ✅ num_images clamp, ✅ capacity pre-flight (`status="blocked"` before queueing) |
| `delete_gallery_images` | Delete gallery images | ✅ Requires `confirm=True` |
| `start_server` / `stop_server` / `restart_server` | Server lifecycle | ✅ Benchmark conflict check on stop/restart |
| `save_ini_config` | Save server configuration | ✅ INI syntax validation |

> **MCP Port:** The MCP SSE server runs on **port 8002** inside the container. Start via `python mcp_server/server.py`. See `mcp_server/` for the full tool registry.

---

## 🔒 Critical

* **Build Safety:** Always run `npm run build` after any frontend change. Fix all Vite/Lit errors before considering work complete.
* **Docker Rebuild Required:** Code changes are not hot-reloaded in production. Use `docker compose build llm-mobile && docker compose up -d --no-deps llm-mobile` to deploy.
* **MQTT Only:** System stats must come from MQTT. Do not reintroduce local `nvidia-smi` or `psutil` queries for telemetry.
* **Run Retention Policy:** Benchmark re-runs use `prune_old_runs(model_id, max_keep=5)` to keep the last 5 historical runs per model (never hard-delete all). `ON DELETE CASCADE` on `round_scores` and `model_hallucinations` handles orphan cleanup automatically. Statistical aggregates (`avg_total_score`, `score_stddev`, `category`) are recalculated after every grading via `calculate_and_store_model_aggregates(model_id)`.

---

## 📜 Full Roadmap

This repository implements the complete roadmap for the `llmMobile` project:

### Backend Modularization (Phases A–H)
- **Phase A – Baseline & Guard Rails**: Setup automated verification via `tests/` and Docker build pipeline.
- **Phase B – Pure Utilities**: Extracted constants, helpers, DB utilities.
- **Phase C – Service Layer (Docker & Model)**: Created `docker_svc.py`, `model_svc.py`.
- **Phase D – Service Layer (Chat & SSE)**: Added `chat_svc.py`, `sse_svc.py`.
- **Phase E – Service Layer (ComfyUI, Queue, Gallery, Push)**: Built `comfy_svc.py`, `queue_svc.py`, `gallery_svc.py`, `push_svc.py`.
- **Phase F – Service Layer (Download, Benchmark, Judge)**: Added `download_svc.py`, `benchmark_svc.py`, `judge_svc.py`.
- **Phase G – Thin Router**: `app/main.py` refactored into a pure façade delegating to services.
- **Phase H – Automated Verification**: Added comprehensive endpoint tests and verified Docker builds.

### Frontend Refactor (Phase I)
- **Phase I – Component Extraction**: Decomposed monolithic tabs into reusable primitives (`_primitives.js`, `_confirm.js`, `_data-table.js`, `toast-host.js`), shared utilities (`utils/api.js`, `utils/polling.js`, `utils/state-mixin.js`), and clean child-component trees for `server-tab` and `benchmark-tab`. Centralized icons in `assets/icons.js`.

### Large-File Modularization (Phase J)
- **Phase J – Sub-package & Sub-folder Splits**: Centralized `get_quantization_from_name` in `utils/common.py`. Split `download_svc.py` → `services/download/`, `comfy_svc.py` → `services/comfy/`, `benchmark_svc.py` → `services/benchmark/`, `judge_svc.py` → `services/judge/`. Split all large Lit components into `_styles.js`/`_logic.js`/`_templates.js` sub-folder pattern.

### Multi-Server Support (Phase K)
- **Phase K – Dual llama-server Management**: Added per-server status/control (Start/Stop/Restart) for both `llama-server` and `llama-server-mini`. Full model management for both servers including separate INI files (`models.ini` / `modelg.ini`), model load/unload, scan/delete. Chat server selector with dual streaming endpoints. GTX secondary GPU telemetry via MQTT. Vision capability detection on both servers.

### Tool-Enabled Chat (Phase L)
- **Phase L – Tool-Calling & Streaming Improvements**: Implemented server-side tool/function-calling orchestration in `services/tools/`. 4 tools (web search via DuckDuckGo/`curl_cffi`, read/write/edit file in `/mnt/dashboard/` sandbox). Tool rounds non-streaming; final response streamed token-by-token with `reasoning_content` preservation. Frontend: thinking box (`!response && !m.done`), URL clickability, per-prompt 🎨 image generation buttons, service worker cache management.

### Live Server Activity & Further Code Splitting (Phase M)
- **Phase M – Chat-tab Logic Splitting & Inference Activity Indicator**: Further split `chat-tab/_logic.js` (923 → 35 lines) into `_tools.js`, `_formatting.js`, and `_api.js` with barrel re-export. Added live `○ Idle`/`● Inferring…` per-server activity badge via llama-server `/slots` endpoint, polled every 2.5s. All repository source files are now under 550 lines.

### MCP Server Integration (Phase N)
- **Phase N – MCP Server for Safe LLM Agent Access**: Added `mcp_server/` package with 32 guarded FastMCP tools wrapping all FastAPI endpoints. Background worker on port 8002 with pre-flight validation (VRAM, disk, state) and post-flight verification. See `docs/MCPnSkills.md` for the implementation plan.

### On-Demand ComfyUI Lifecycle & Image Workflow Expansion (Phase O)
- **Phase O – On-Demand ComfyUI Lifecycle & Image Workflow Expansion**: ComfyUI is now started/stopped on demand via the Docker SDK (`services/comfy/lifecycle.py`) with HTTP readiness probing and a **10-minute idle watchdog** that auto-stops the container. Queue worker auto-starts ComfyUI on submit; Generator tab has a status chip + Start/Stop. Added **Krea2 Identity Edit** (single/dual image), **Boogu Image Turbo** T2I, and checkbox multi-workflow batch selection.

### Benchmark & UX Enhancements (Phase P)
- **Phase P – Benchmark & UX Enhancements**: Temperature Sweep with JSON-retry grading, Telegram notifications on queue completion, low-speed abort info in DB, Chat tab model selector with glow-until-ready indicator, Tools toggle default OFF, gallery mobile lightbox, floating ⚡ hard-refresh (PWA cache-bust) button, MCP port moved to 8002.

### MQTT Telemetry Resilience (Phase Q)
- **Phase Q – Self-Healing MQTT Telemetry**: Hardened the MQTT telemetry pipeline after Server-tab VRAM bars froze at stale values (paho `loop_start()` thread died silently). `_start_mqtt_listener()` now tears down stale clients, registers `on_connect`/`on_disconnect` logging, enables paho auto-reconnect (`reconnect_delay_set(1, 30)`), and configures the `paho.mqtt` logger. Added `start_mqtt_watchdog()` (daemon thread) that restarts the listener after 90s without telemetry (checked every 30s). Stats remain **exclusively MQTT** — no `nvidia-smi`/`psutil` fallback.

### LLM Idle Unload (Phase R)
- **Phase R – LLM Idle Unload to Free VRAM**: New `services/llm_lifecycle.py` watchdog unloads the loaded model from each llama-server independently after 10 minutes (default) of no inference activity, freeing VRAM per GPU. Activity = busy `/slots` slots (probed every 30s) plus `touch_activity()` from model-load and chat send paths. Skipped while benchmarks run or the ComfyUI generation queue is active. `get_server_slots_status()` now returns `loaded_model`. Env: `LLM_IDLE_UNLOAD_ENABLED` (default `1`), `LLM_IDLE_UNLOAD_SECONDS` (default `600`). Unloads logged via `[LLM Idle] …`; no frontend UI changes.

### Multi-Run Benchmarking & Statistical Aggregation (Phase S)
- **Phase S – Multi-Run Score Averaging, High-Efficiency Execution & Auto-Categorization**: Implemented a complete multi-run benchmarking and statistical analysis system:
  - **DB Schema Extensions** (`utils/db_utils.py`): Added `run_number`, `run_group_id`, `execution_mode`, `temperature` to `test_runs`; added `category`, `avg_total_score`, `avg_tps`, `score_stddev`, `runs_count` to `models`. Non-destructive run retention policy via `prune_old_runs(model_id, max_keep=5)` replaces the old hard-delete pattern.
  - **High-Efficiency Execution Modes** (`services/benchmark/runner.py`): `fast_screen` mode runs only 3 core rounds (Knowledge QA + Code Gen + Abstract Reasoning) in ~3–4 mins; `full` mode runs all 5 rounds. Dynamic VRAM cooldown: 5s for models $< 11\text{GB}$, 10s for larger models.
  - **Statistical Aggregation Engine** (`services/benchmark/aggregation.py`): New module calculates mean score ($\mu$), standard deviation ($\sigma$), average TPS, and run count across all retained runs. Auto-triggered by the AI Judge after each grading round. Also available via `POST /api/benchmarks/aggregate`.
  - **Auto-Categorization** (`classify_model()`): Models are automatically classified into `⚡ Speed-First`, `🧠 Reasoning`, `🔋 VRAM-Efficient`, `⚖️ Balanced`, `🎯 Specialized`, or `❓ Unclassified` based on aggregated TPS, reasoning/code scores, and VRAM footprint.
  - **Frontend UI**: Benchmark table displays `★ μ ± σ` score chips and `🔄 N runs` badges. Category filter pills in the toolbar. Model details modal includes a statistical summary card and a full historical run-history list.
  - **Multi-Pass Queue (follow-up)**: The queue (`run_benchmark_queue_task`) accepts `execution_mode`, `run_count`, and `temperature`; it runs N `full`/`fast_screen` passes per model (each with its own `test_runs` row + `run_number`/`run_group_id`), then batch-grades all passes with the Judge once. This is the supported flow for overnight multi-run benchmarking (select models ⟶ set Run Count ⟶ **🚀 Run Automated Queue Benchmark**).

### Benchmark Data Recovery & Score Visualization (Phase T)
- **Phase T – Run-Recovery Scripts & Bubble-Chart Error Bars**: Recovered per-model statistics after historical `round_scores` rows were lost:
  - **`scripts/restore_benchmark_runs.py`**: Re-inserts `test_runs` rows (metadata only) for every `benchmark_*.json` still present in `benchmark_results/`, honoring the 5-run retention window (`--max-keep 5`). Dry-run by default — use `--apply` to write. Derives model/server/execution-mode deterministically from existing data.
  - **`scripts/regrade_restored_runs.py`**: Re-runs the AI-Judge pipeline (`judge_benchmark()`) over restored runs so `round_scores` (and hence `avg_total_score`, `score_stddev`, `runs_count`) come back **without re-running the benchmarks** — responses come from the saved JSON. Resumable (skips runs that already have scores), `--redo` re-grades runs whose rounds recorded a grading failure, `--only-model`/`--limit` for smoke tests.
  - **Host-safe judge calls**: the wrapper passes the **exact resolved preset id** (e.g. `NVIDIA-…Q5_K_M.gguf`) into the judge pipeline instead of the lowercased user-facing id, so `localhost:8080` accepts every request (the in-pipeline default container hostname `llm-server` is not reachable from the host).
  - **Bubble-chart error bars** (`src/components/benchmark-bubble-chart.js`, Chart.js): white `±score_stddev` whiskers with end caps drawn only when `score_stddev > 0`; tooltips show `± StdDev (N runs)`.
  - **`consolidate_database()` hardening** (`utils/db_utils.py`): duplicate-model merging now re-assigns **all** runs (including `.gguf` variants) to the clean id before applying the 5-run retention window, preserves aggregate fields (`category`, `avg_*`, `score_stddev`, `runs_count`), and merges hallucinations across variants — no hard deletes of surviving history.

### App Manager — localnginx Control (was okf-graph, renamed 2026-12-06)
- **Phase U – okf-graph Docker Control**: Added `okf-graph` (`nginx:alpine`, container `okf-graph`) to the Server-tab **App Manager** grid below `comfyui`. Backend: `services/docker_svc.py` exposes `okf-graph` via `_MANAGED_APP_CONTAINERS` (`POST /api/apps/okf-graph/{start|stop|restart}`) and `get_status()` returns `okf_graph` (`_container_info("okf-graph")`) alongside `comfyui`/`kokoro`. Frontend: `src/components/server-status-card.js` renders an `okf-graph` card (status badge, image, uptime) with Start/Stop/Restart, mirroring `comfyui` without the Free-VRAM button. Polled via existing `/status`.
- **2026-12-06 – okf-graph → localnginx**: the `okf-graph` container and its compose project are gone; the replacement is **`localnginx`** (`nginx:alpine`, compose project `localnginx`, service `web`, compose dir `/home/nui/dev/localnginx`, host port `8011` → container `80`). `_MANAGED_APP_CONTAINERS`, the `get_status()` key (`localnginx`) and the App Manager card all name `localnginx` now; the endpoints are `POST /api/apps/localnginx/{start|stop|restart}`. Nothing runs compose for it — the App Manager uses `docker start/stop/restart` on the container like every other tile, so the compose file's location only matters if you deploy it by hand.

### ComfyUI Capacity Guard (Phase V)
- **Phase V – Pre-flight RAM/VRAM gate for ComfyUI**: `services/comfy/capacity.py` refuses to start or queue a ComfyUI job when the host cannot hold it, and returns a structured report (`blocked`, `reason`, `blockers`, `required`, `available`, `loaded`, `telemetry`). It exists because an agent-submitted image job auto-started ComfyUI while Strata held ~20 GB of mlocked PLE in RAM and ~14 GB of the P100, and the 32 GB host livelocked in zram reclaim on 2026-12-11.
  - **Blockers:** a loaded model on a server listed in `COMFY_BLOCK_WHEN_LOADED` (default `strata`); projected free RAM below `COMFY_REQUIRED_RAM_GB + SYSTEM_RESERVE_RAM_GB` (default 22 + 2 GB); projected free VRAM below `COMFY_REQUIRED_VRAM_GB` (default 10 GB; `COMFY_FREE_VRAM_AFTER_UNLOAD_GB` default 11 GB on the RTX 3060 12 GB); stale/missing MQTT telemetry (`COMFY_TELEMETRY_MAX_AGE_SECONDS`, default 120 s — fails closed, with a short `COMFY_TELEMETRY_WAIT_SECONDS` startup grace). When the ComfyUI container is already running, the footprint check is skipped because the next job reuses the resident models — only a 2 GB free-RAM floor remains.
  - **Enforcement points:** `ensure_comfy_ready()` (queue worker + persisted-queue retry), `start_comfy()` (manual Generator chip and App Manager tile, `allow_unload=False` and a small idle-boot footprint), `submit_to_queue()` / `submit_edit_to_queue()` (HTTP 503 with the reason, skipped when a generation is already active because a follow-up only appends work), and the MCP `generate_image` tool (returns `{"status": "blocked", ...}` before queueing).
  - **Reporting:** `GET /api/comfyui/capacity` exposes the report; the same `reason`/`blockers` are surfaced to the UI and MCP callers. `force_generate` does **not** bypass the gate; the operator escape hatches are `COMFY_CAPACITY_ENFORCE=0` (report only) and `COMFY_BLOCK_WHEN_LOADED=""` (restore auto-unload of a loaded model).
  - `swap_vram_for_generation()` still unloads llama-server/Strata once a job is admitted. The guard deliberately treats a loaded `strata` as a hard blocker rather than relying on that unload, because the two workloads together do not fit on this host.
  - **Host fuse (2026-12-12):** `~/dev/comfyui-container/docker-compose.yml` keeps the proven default flags and adds `mem_limit: 27g`, `memswap_limit: 27g`, `oom_score_adj: 500`. The value is a fuse just above the measured cgroup peak (~27.5 GiB), not the 14 GB originally sketched. Before/after: zimage cold 80.17 s → 79.41 s, Krea2 cold 149.21 s → 148.01 s, host peak ~22 GB, no page-allocation failures. `--cache-ram 2 4 --disable-pinned-memory` was measured and rejected (zimage 97.9 s, Krea2 peak up); do not re-add it without re-measuring.

### Strata Load Guard (Phase W)
- **Phase W – Block Strata Loads While ComfyUI Holds the Host**: `services/strata_guard.py` is the mirror of the Phase V gate. Strata's chat path calls the engine's `ensure_loaded()`, so a chat to an unloaded Strata is a weight-load path.
  - **Enforced on:** `proxy_chat_strata` and the tool loop (`services/tools/chat.py`), `/api/llm-strata/models/load` (`services/model_svc.py`), and Strata container start/restart (`services/docker_svc.py`).
  - **Blocks when:** the ComfyUI queue worker is running or has a `queued`/`running` item (`is_generation_active()`), or the ComfyUI container is merely up — it keeps its models cached during the 10-minute idle window. An already-loaded Strata model is still allowed to chat, because that adds no footprint.
  - **Response:** HTTP 409 with an actionable message (queue counts when generating; "stop ComfyUI or wait for auto-stop" when idle). The chat tab now surfaces `detail` instead of a generic error code.
  - **Kill switch:** `STRATA_BLOCK_DURING_GENERATION=0`.
  - **Container-level fence (2026-12-12, revised):** the app guard cannot see a manual `docker restart strata` / `docker compose up -d`. The Strata deployment (`~/dev/strata`) now sets `restart: always` but starts **unloaded** (`STRATA_LAZY=1`), so a boot or direct restart no longer re-mlocks ~10 GB. The first request runs the strict `gsq/preload-check.sh` `before_load` hook (HTTP 503 unless ≥18 GB host RAM and ≥15 GB free P100 VRAM) plus `min_free_vram_mib=15000`; `idle_unload_s=900` returns to unloaded after 15 min. Measured: a direct restart → API 200 in 10 s, P100 3 MiB, model `unloaded`. `STRATA_PREFLIGHT=0` disables the start-up + hook guards; `STRATA_MIN_FREE_VRAM_MIB=0` disables only the VRAM gate.

### Video Generator Capacity Guard
- **Pre-flight gate:** `services/video/capacity.py` reports `blocked`/`reason`/`blockers` (`GET /api/video/capacity`) and refuses submission with HTTP 503 when the host cannot fit a render. It uses MQTT telemetry only and fails closed on stale/missing data.
- **Defaults & env:** job RAM `VIDEO_REQUIRED_RAM_GB` (12), reserve `VIDEO_SYSTEM_RESERVE_RAM_GB` (2), VRAM `VIDEO_REQUIRED_VRAM_GB` (11), ComfyUI RAM reclaimed by stopping it `VIDEO_COMFY_RAM_RECLAIM_GB` (8), telemetry age `VIDEO_TELEMETRY_MAX_AGE_SECONDS` (120) with startup grace `VIDEO_TELEMETRY_WAIT_SECONDS` (5), and kill switch `VIDEO_CAPACITY_ENFORCE=0` (report only). LLM/Strata residency is treated as reclaimable (unloaded before rendering); the gate also checks `tela` `/health`.
- **Video service env:** `TELA_URL` (default `http://host.docker.internal:8765`; this host uses `:8787`), optional `TELA_API_KEY` or `TELA_API_KEY_FILE`.

### Hybrid Agentic RAG & OpenUI Charts (Phase X, shipped 2026-12-24/25, v20 → v40)
- **📚 RAG toggle** in the Chat tab (default OFF) gates a hybrid agentic layer: BM25+alias search and full reads over OKF bundles (`/data/okf`) plus **read-only SQLite** tools for `llm_bench.db` and the CMMS DB (`file:...?mode=ro`, single-SELECT validator). Index + Q&A cache live in a persistent writable volume (`~/llmaCPP/rag-data`).
- **Q&A cache** replays identical questions sub-50 ms with ⚡/↻ UI; chart-intent queries bypass it and prose-only chart answers are never cached.
- **OpenUI renderer** (`src/components/openui-renderer.js`) renders `kpi_row`, `data_table`, `comparison_card`, `tabs` and charts — `bar_chart`, `vertical_bar_chart`, `line_chart`, `pie_chart` via bundled **chart.js** (Option B), with backend+client schema normalization for positional tables and loose `data[]` shapes, per-block degradation, and silent fallback to Markdown.
- **Chart reliability:** word-boundary intent detection, paired-turn auto-chart from markdown/space-aligned/fenced tables, validated correction retry in the stream guard, full-width bubbles, and a `demo` command that renders every block from live ranking data.
- Specs moved to `docs/` (`hybrid_agentic_rag_adaptive_openui_*`, `openui_inline_svg_charts_spec_for_llm_mobile.md`, `rag_speed_optimization_q_a_cache_spec_for_llm_mobile.md`).
