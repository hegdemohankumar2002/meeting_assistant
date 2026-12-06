import os
import warnings

warnings.filterwarnings("ignore", module="pyannote.audio.core.io")

import gradio as gr
import spaces
import uvicorn
from app.main import app


@spaces.GPU
def check_gpu():
    return "ZeroGPU ready"


with gr.Blocks() as demo:
    gr.Markdown("# Meeting Assistant API")
    btn = gr.Button("Check GPU")
    out = gr.Textbox(label="Status")
    btn.click(check_gpu, outputs=out)

app = gr.mount_gradio_app(app, demo, path="/gradio")

if __name__ == "__main__":
    port = int(os.getenv("PORT", "7860"))
    uvicorn.run(app, host="0.0.0.0", port=port)
