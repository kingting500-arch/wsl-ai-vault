# Workspace Environment Notes

## 3D & Rendering (Blender 4.5)
- Blender 4.5.14 is installed natively as `blender` (`/opt/blender-4.5.14-linux-x64`).
- Run headless scripts via:
  `blender --background --factory-startup --python-exit-code 1 --python your_script.py`
- For GPU Cycles rendering, configure `CUDA` on the NVIDIA GPU:
  `prefs = bpy.context.preferences.addons['cycles'].preferences; prefs.compute_device_type = 'CUDA'; prefs.get_devices()` and set `scene.cycles.device = 'GPU'`.
- **EEVEE Next memory-leak guard (Mesa D3D12)**: Long single-process EEVEE Next render loops leak ~40–60 MB of driver memory per frame (~9+ GB by ~180 frames) even though Blender's reported scene memory stays low. For sequences longer than ~60 frames, always render in chunks of **40–50 frames per fresh `blender` process** (e.g., via `--frames START-END` in a shell/Python wrapper) and run **at most 1 EEVEE Next process at a time** so driver memory is fully reclaimed between batches.

## Local GPU Media Tools (`local-gpu-bridge` MCP)
- `comfyui_workflow_catalog`: Inspect available ComfyUI node classes, installed checkpoints, and graph limits.
- `comfyui_run_dynamic`: Execute composed ComfyUI node graphs (`LoadImage.image` uses relative filenames under `io/inbox/`; `SaveImage` takes `images` only).
- `minimax_local_run`: Generate video clips via local MiniMax H3:
  - `minimax_h3_t2v` / `minimax_h3_i2v`: text/image-to-video (native audio decoded into output MP4; supports `<d>spoken line</d>` dialogue tags in prompt).
  - `minimax_h3_audio_drive`: **image + external audio-guided lip-sync video** (`MiniMaxH3AddGuide` anchored at `frame_idx=0`; `input_files={"image": "<rel_img>", "audio": "<rel_wav>"}`, `params={"prompt": "...", "seconds": 5..15, "aspect_ratio": "16:9 (Widescreen)", "megapixels": 0.5, "steps": 4..8, "seed": 42}`). Best for driving a 3D host shot directly from an existing TTS WAV track so voice timbre and pronunciation match the rest of the episode 100%.
- `blender_run_optix`: Run pre-registered OptiX templates when OptiX-specific rendering is needed.
- `gpu_job_status`: Poll job completion and retrieve output paths under `io/outbox/`.
- **GPU queue & polling discipline**:
  - **Never poll only for `io/outbox/<job_id>/000.mp4` in an infinite bash loop** — always check `gpu_job_status(job_id)` (or bound the loop with a timeout and inspect status) so a `failed` job surfaces immediately instead of hanging.
  - **Batch by modality**: finish all still image jobs before starting video (`i2v` / `audio_drive`) clips; avoid interleaving image and video templates (prevents ComfyUI model-swap slowdowns).
  - **Aspect-preserving scaling**: when upscaling `minimax_h3_*` outputs to `1920×1080` or `1080×1920`, always use `scale=W:H:force_original_aspect_ratio=increase:flags=lanczos,crop=W:H` (never stretch with fixed `scale=W:H`).

Place input assets in `/home/dev/workspace/io/inbox` and read generated artifacts from `/home/dev/workspace/io/outbox`.

## OpenAI API (`OPENAI_BASE_URL` / `OPENAI_API_KEY`) — Image Generation Only
- Pre-configured OpenAI-compatible API access is available globally via `OPENAI_BASE_URL` and `OPENAI_API_KEY` (if unset in a non-login shell, run `source /etc/profile.d/openai-proxy.sh`).
- Always send requests to `$OPENAI_BASE_URL` with `Authorization: Bearer $OPENAI_API_KEY` (compatible with standard OpenAI SDKs, `httpx`, `urllib`, Node `fetch`, and `curl`). Never hardcode `api.openai.com` or echo `$OPENAI_API_KEY`.
- **Policy: Use OpenAI ONLY for image generation/editing (`/images/generations`, `/images/edits`, `/images/variations`). Do NOT call OpenAI text, chat, coding, or reasoning models (`/responses`, `/chat/completions`, `gpt-5*`, reasoning/coding models, etc.)** — use Claude or Gemini for text/multimodal reasoning instead.
- **Image generation & editing**:
  - Prefer **`gpt-image-2.5-sunburst`** as default (higher visual fidelity than `gpt-image-2` and `gpt-image-2.5-flare`; `gpt-image-2.6-sunburst` is also available). `/images/edits` accepts custom sizes and reference images.
- Account/management endpoints (`/me`, `/files`, `/batches`, `/organization/*`, etc.) are disabled by gateway policy.

## Gemini API (`GEMINI_BASE_URL` / `GEMINI_API_KEY`) — Image, TTS & Music Only
- Pre-configured Gemini API access is available globally via `GEMINI_BASE_URL`, `GOOGLE_GEMINI_BASE_URL`, `GEMINI_API_KEY`, and `GOOGLE_API_KEY` (if unset in a non-login shell, run `source /etc/profile.d/gemini-proxy.sh`).
- **Never hardcode `generativelanguage.googleapis.com` or echo `$GEMINI_API_KEY` / `$GOOGLE_API_KEY`.**
  - With `google-genai` Python SDK (`>= 3.x`), `genai.Client()` automatically picks up `GOOGLE_GEMINI_BASE_URL` and `GOOGLE_API_KEY` with zero extra arguments.
  - With raw HTTP (`requests`, `httpx`, `curl`, `fetch`), send requests to `$GEMINI_BASE_URL/...` with header `x-goog-api-key: $GEMINI_API_KEY` (and `Api-Revision: 2026-05-20` for Interactions API).
- **Strict usage policy**:
  - **Allowed by default**: **Image generation/editing**, **TTS**, and **Music generation** ONLY.
  - **Video generation models (`gemini-omni-1.2-flash`, `veo-*`, etc.)**: **MUST ask the user first and wait for explicit approval before calling.** Never call a Gemini video generation model autonomously.
  - **Do NOT use Gemini for general text, chat, coding, or multimodal reasoning models** (`gemini-4-*`, `gemini-3.5-flash-lite`, `gemini-decision-1`, etc.).
- **Image generation & editing (Nano Banana)**:
  - Models: `gemini-nano-banana-3` (latest flagship), `gemini-nano-banana-2.1` (default high-efficiency, supports up to 14 reference images), `gemini-3-pro-image`, `gemini-3.1-flash-lite-image`.
  - Via Interactions API (`POST $GEMINI_BASE_URL/v1beta/interactions` or `client.interactions.create(...)`): pass `response_format={"type": "image", "aspect_ratio": "16:9", "image_size": "2K"}` (or `"9:16"`, `"1:1"`, `"1K"` / `"2K"` / `"4K"`); read base64 image from `interaction.output_image.data` (or `outputs`/`steps` in REST).
- **Music generation (`lyria-3.5`)**:
  - `POST $GEMINI_BASE_URL/v1beta/interactions` with header `Api-Revision: 2026-05-20`, body `{"model": "lyria-3.5", "input": "...", "response_format": {"type": "audio", "mime_type": "audio/wav"}}` (48 kHz WAV).
- **Gemini TTS & Batch API (`gemini-3.8-flash-tts` / `gemini-3.8-flash-lite-tts` / `gemini-3.1-flash-tts-preview`)**:
  - **Use Batch API for bulk synthesis (>20 lines)**: `POST $GEMINI_BASE_URL/v1beta/models/{model}:batchGenerateContent` with an uploaded JSONL file (via `$GEMINI_BASE_URL/upload/v1beta/files`) or `google-genai` `client.batches.create`. Batch jobs use a separate high quota pool and cost ~50% less.
  - **Never put English stage directions inside `text` on `gemini-3.8-flash-tts`**:
    - `gemini-3.8-flash-tts` treats `text` strictly as a verbatim transcript — legacy `Say in a warm voice: ...` prefixes inside `text` get read aloud.
    - For **Batch API (`batchGenerateContent`)**: send **only the clean verbatim transcript** in `contents[].parts[].text` (no English prose prefix, no `[clear]` which triggers throat-clearing).
    - For **expressive style control (interactive calls)**: use the Interactions API (`POST $GEMINI_BASE_URL/v1beta/interactions` / `client.interactions.create` with `model="gemini-3.8-flash-tts"`), keeping `text` verbatim and putting delivery/emotion in `annotations: [{"type": "speech_metadata", "speaker": "...", "style": "..."}]`; momentary vocal cues use angle brackets (`<short pause>`, `<sigh>`, `<laugh>`).
  - **Cache & QA**: Cache every take by content hash `(model, voice, style, text)` and run ASR verification (checking for spoken English words, non-speech coughs/laughs, dropped numerals, and runaway duration).
- Account-wide listing endpoints (`GET /v1beta/files`, `GET /v1beta/batches`, `tunedModels`, `cachedContents`, etc.) are disabled by gateway policy.

## Tripo 3D API (`TRIPO_BASE_URL` / `TRIPO_API_KEY`)
- Pre-configured Tripo OpenAPI v3 access is available globally via `TRIPO_BASE_URL` and `TRIPO_API_KEY` (if unset in a non-login shell, run `source /etc/profile.d/tripo-proxy.sh`).
- Always send requests to `$TRIPO_BASE_URL` with `Authorization: Bearer $TRIPO_API_KEY`. Never hardcode `openapi.tripo3d.ai` or echo `$TRIPO_API_KEY`.
- Enabled v3 endpoints:
  - `GET /account/balance` — check remaining credits (`balance` / `frozen`).
  - `POST /files` (multipart `file=@...`) and `POST /files/presign` — upload reference images or base meshes to obtain a `file_token`.
  - `POST /generation/{text-to-model,image-to-model,multiview-to-model,image-to-multiview,image-to-splat,text-to-image,image-to-image}` — create async 3D/image generation tasks (returns `data.task_id`).
  - `POST /models/{refine,texture,stylize,convert,import}`, `POST /mesh/{segment,complete,decimate}`, and `POST /animations/{rig-check,rig,retarget}` — post-process, re-texture, decimate, convert, or rig models.
  - `GET /tasks/{task_id}` and `POST /tasks/list` — poll async task status until `status == "success"`, then download `data.output.model_url` immediately (signed model URLs expire in ~5 minutes).
- Account history and management endpoints (`/account/usage`, `/account/profile`, `/api-keys`, etc.) are disabled by gateway policy.
