import base64
import json
import logging
import mimetypes
import os

import httpx

from app.config import OLLAMA_API_KEY, OLLAMA_MODEL

try:
    import torch
    from faster_whisper import WhisperModel
except ImportError:
    torch = None
    WhisperModel = None

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Global model cache
_models = {}

_EXT_MIME_MAP = {
    ".wav": "audio/wav",
    ".mp3": "audio/mp3",
    ".mpeg": "audio/mpeg",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".flac": "audio/flac",
}


def _detect_audio_mime(file_path: str) -> str:
    ext = os.path.splitext(file_path)[1].lower()
    if ext in _EXT_MIME_MAP:
        return _EXT_MIME_MAP[ext]
    guessed, _ = mimetypes.guess_type(file_path)
    return guessed or "audio/webm"


def _use_gemini_transcription() -> bool:
    backend = os.getenv("TRANSCRIPTION_BACKEND", "").strip().lower()
    if backend == "gemini":
        return True
    if backend in ("whisper", "local"):
        return False
    return WhisperModel is None


def _transcribe_with_gemini(file_path: str, language: str = None, initial_prompt: str = None) -> dict:
    """Transcribe audio file using Gemini's multimodal generateContent API."""
    api_key = os.getenv("GEMINI_API_KEY") or OLLAMA_API_KEY
    model = os.getenv("GEMINI_TRANSCRIPTION_MODEL") or OLLAMA_MODEL or "gemini-3.5-flash-lite"
    if not api_key or api_key == "ollama":
        raise ValueError("Gemini API key is missing (set OLLAMA_API_KEY or GEMINI_API_KEY).")

    with open(file_path, "rb") as f:
        audio_b64 = base64.b64encode(f.read()).decode("utf-8")

    mime_type = _detect_audio_mime(file_path)
    lang_hint = f"The primary spoken language is {language}." if language else "Auto-detect the spoken language."
    prompt_hint = f" Previous context: {initial_prompt}" if initial_prompt else ""

    instruction = (
        "Transcribe the provided audio accurately into timestamped segments. "
        f"{lang_hint}{prompt_hint} "
        "Return ONLY valid JSON with this exact schema:\n"
        '{"language": "en", "duration": 0.0, "segments": [{"start": 0.0, "end": 0.0, "text": "..."}]}'
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": instruction},
                    {"inline_data": {"mime_type": mime_type, "data": audio_b64}},
                ]
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }

    logger.info(f"Transcribing {file_path} via Gemini ({model}, mime={mime_type})")
    with httpx.Client(timeout=120.0) as client:
        resp = client.post(url, params={"key": api_key}, json=payload)
        resp.raise_for_status()
        data = resp.json()

    raw_text = (
        data.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "")
        .strip()
    )

    # Strip markdown fences if present
    if raw_text.startswith("```"):
        lines = raw_text.splitlines()
        raw_text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        parsed = {"language": language or "en", "duration": 0.0, "segments": [{"start": 0.0, "end": 0.0, "text": raw_text}]}

    raw_segments = parsed.get("segments") or []
    all_segments = []
    full_text = []
    for seg in raw_segments:
        text_val = str(seg.get("text", "")).strip()
        if not text_val:
            continue
        all_segments.append({
            "start": float(seg.get("start", 0.0)),
            "end": float(seg.get("end", 0.0)),
            "text": text_val,
        })
        full_text.append(text_val)

    duration = float(parsed.get("duration") or (all_segments[-1]["end"] if all_segments else 0.0))
    return {
        "text": " ".join(full_text),
        "segments": all_segments,
        "language": parsed.get("language") or language or "en",
        "language_probability": 1.0,
        "duration": duration,
    }


def get_model(model_size="small"):
    """Load and cache Whisper model using faster-whisper."""
    if WhisperModel is None:
        raise RuntimeError("faster-whisper is not installed.")

    if model_size not in _models:
        logger.info(f"Loading faster-whisper model: {model_size}")
        device = "cuda" if (torch is not None and torch.cuda.is_available()) else "cpu"
        compute_type = "float16" if device == "cuda" else "int8"
        logger.info(f"Using device: {device}, compute_type: {compute_type}")

        try:
            _models[model_size] = WhisperModel(
                model_size,
                device=device,
                compute_type=compute_type,
                download_root=None,
                num_workers=4,
            )
            logger.info(f"Model {model_size} loaded successfully")
        except Exception as e:
            logger.error(f"Failed to load model: {e}")
            raise

    return _models[model_size]


def transcribe_audio(file_path: str, language: str = None, model_size: str = "small", initial_prompt: str = None):
    """
    Transcribe audio file using Gemini API (cloud/lightweight) or faster-whisper (local).
    Returns dict with 'text' and 'segments' keys.
    """
    if _use_gemini_transcription():
        return _transcribe_with_gemini(file_path, language=language, initial_prompt=initial_prompt)

    logger.info(f"Transcribing {file_path} with model={model_size}, language={language}")
    model = get_model(model_size)
    is_live = initial_prompt is not None
    segments, info = model.transcribe(
        file_path,
        language=language,
        beam_size=5 if not is_live else 2,
        initial_prompt=initial_prompt,
        vad_filter=not is_live,
        vad_parameters=dict(min_silence_duration_ms=500) if not is_live else None,
    )

    all_segments = []
    full_text = []
    for segment in segments:
        seg_dict = {
            "start": segment.start,
            "end": segment.end,
            "text": segment.text.strip(),
        }
        all_segments.append(seg_dict)
        full_text.append(segment.text.strip())

    result = {
        "text": " ".join(full_text),
        "segments": all_segments,
        "language": info.language,
        "language_probability": info.language_probability,
        "duration": info.duration,
    }
    logger.info(f"Transcription complete: {len(all_segments)} segments, {info.duration:.1f}s duration")
    return result


def transcribe_audio_chunked(file_path: str, language: str = None, model_size: str = "small", initial_prompt: str = None, chunk_callback=None):
    """Transcribe audio with streaming support - yields results as they're generated."""
    logger.info(f"Starting chunked transcription of {file_path}")

    if _use_gemini_transcription():
        result = _transcribe_with_gemini(file_path, language=language, initial_prompt=initial_prompt)
        for seg_dict in result["segments"]:
            if chunk_callback:
                chunk_callback(seg_dict)
            yield seg_dict
        return

    model = get_model(model_size)
    segments, info = model.transcribe(
        file_path,
        language=language,
        beam_size=1,
        initial_prompt=initial_prompt,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=500),
    )

    for segment in segments:
        seg_dict = {
            "start": segment.start,
            "end": segment.end,
            "text": segment.text.strip(),
        }
        if chunk_callback:
            chunk_callback(seg_dict)
        yield seg_dict
