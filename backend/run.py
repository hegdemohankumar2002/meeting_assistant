import os
import warnings
warnings.filterwarnings("ignore", module="pyannote.audio.core.io")

import uvicorn

if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    reload = os.getenv("ENV", "development").lower() != "production"
    uvicorn.run("app.main:app", host=host, port=port, reload=reload)
