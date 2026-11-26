"""Launcher for the HireMind backend on a free Hugging Face Gradio Space (ZeroGPU).

Docker Spaces are paid on this account, and on ZeroGPU the Space's own Gradio server
owns port 7860. So Gradio runs the web server, and the normal FastAPI backend
(backend/main.py) is attached inside it under /api:

    https://<user>-hiremind-backend.hf.space/api/docs        API documentation
    https://<user>-hiremind-backend.hf.space/api/shortlist   etc.

Therefore NGROK_URL (Space secret) and NEXT_PUBLIC_BACKEND_URL (Vercel) must both end
in /api. ZeroGPU also requires at least one @spaces.GPU function; HireMind does not use
the GPU, so a small check function is provided only to satisfy that rule.

Space layout (copy these into the Space repository root):
    app.py  requirements.txt  packages.txt  README.md   <- from deploy/huggingface/
    backend/                                            <- the whole backend folder
"""
import os
import sys

try:  # on ZeroGPU, `spaces` must be imported before anything that touches torch/CUDA
    import spaces
except ImportError:  # running outside Hugging Face
    spaces = None

ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(ROOT, "backend")

# Gradio's SSR mode puts a Node.js server in front of Python that only forwards Gradio's
# own routes, so /api/... would never reach the backend. Turn it off (must be set before
# Gradio starts; also set GRADIO_SSR_MODE=false as a Space variable to be safe).
os.environ["GRADIO_SSR_MODE"] = "false"

os.environ.setdefault("PROJECT_ROOT", ROOT)
os.environ.setdefault("TESSERACT_CMD", "/usr/bin/tesseract")
os.makedirs(os.path.join(ROOT, "public", "audio", "calls"), exist_ok=True)

sys.path.insert(0, BACKEND)
os.chdir(BACKEND)

# Fixed call prompts (opening, closing, ...) are not stored in git; create them if missing.
try:
    from calls.voice import generate_static_audio
    generate_static_audio()
except Exception as exc:  # the server can still start; prompts are retried on next start
    print(f"[app] could not generate static audio: {exc}")

from main import app as backend_app  # noqa: E402  (the FastAPI app)

import gradio as gr  # noqa: E402
from gradio import routes as _gradio_routes  # noqa: E402
from starlette.routing import Mount  # noqa: E402


def _attach_backend(gradio_app):
    """Put the FastAPI backend in front of Gradio's own routes, under /api."""
    if not any(isinstance(r, Mount) and r.path == "/api" for r in gradio_app.router.routes):
        gradio_app.router.routes.insert(0, Mount("/api", app=backend_app))
        print("[app] HireMind backend mounted at /api", flush=True)
    return gradio_app


# On Hugging Face, the Space starts the Gradio app itself (not via __main__ below), so
# hook into the point where Gradio builds its web server and attach the backend there.
_original_create_app = _gradio_routes.App.create_app


def _create_app_with_backend(*args, **kwargs):
    return _attach_backend(_original_create_app(*args, **kwargs))


_gradio_routes.App.create_app = staticmethod(_create_app_with_backend)


def _gpu_check() -> str:
    """Required by ZeroGPU (at least one GPU function). HireMind itself runs on CPU."""
    return "HireMind backend is running. API documentation: /api/docs"


if spaces is not None:
    _gpu_check = spaces.GPU(duration=10)(_gpu_check)


with gr.Blocks(title="HireMind backend") as demo:
    gr.Markdown(
        "# HireMind backend is running\n"
        "API documentation: open **/api/docs** on this Space's address."
    )
    check_button = gr.Button("Check status")
    check_output = gr.Textbox(label="Status")
    check_button.click(_gpu_check, inputs=None, outputs=check_output)


if __name__ == "__main__":
    # Gradio owns the port (7860); the backend is attached by the hook above.
    demo.launch(server_name="0.0.0.0", server_port=int(os.getenv("PORT", "7860")), ssr_mode=False)
