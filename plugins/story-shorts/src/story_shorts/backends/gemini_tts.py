"""Speech on the Gemini API: one line to a mono 48 kHz WAV."""
import subprocess
import wave
from pathlib import Path

from story_shorts import media
from story_shorts.project import ProjectError

SR = 48000
SRC_SR = 24000  # Gemini TTS returns 24 kHz 16-bit mono PCM


def build_prompt(text: str, style: str) -> str:
    """Direction and transcript on separate labelled lines, so only the transcript is spoken."""
    return (f"Style (never spoken): {style.strip().rstrip('. ')}.\n"
            f"Speak only the transcript, word for word.\n"
            f"Transcript: {text}")


def extract_pcm(resp) -> bytes:
    """24 kHz s16le mono bytes from a response; raises with the reason when there is no audio."""
    cands = getattr(resp, "candidates", None)
    if not cands:
        raise RuntimeError(f"no candidates in the response (prompt feedback: {getattr(resp, 'prompt_feedback', None)})")
    cand = cands[0]
    parts = getattr(getattr(cand, "content", None), "parts", None) or []
    for part in parts:
        inline = getattr(part, "inline_data", None)
        if inline is not None and inline.data:
            return inline.data
    raise RuntimeError(f"no audio in the reply (finish reason: {getattr(cand, 'finish_reason', None)}); "
                       "a safety block or a text-only reply")


class GeminiTts:
    def __init__(self, key: str, model: str, price_per_s: float):
        self.key = key
        self.model = model
        self.price_per_s = price_per_s  # US$ per second of audio, from [prices] tts_per_s
        self._client = None

    def speak(self, text: str, voice: str, style: str, out: Path) -> float:
        from google import genai
        from google.genai import types

        media.require_ffmpeg()
        if self._client is None:
            self._client = genai.Client(api_key=self.key)
        resp = self._client.models.generate_content(
            model=self.model,
            contents=build_prompt(text, style),
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)))))
        pcm = extract_pcm(resp)
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp.wav")  # a file, not a pipe: a piped WAV header has no length
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(SRC_SR), "-ac", "1", "-i", "-",
                            "-ar", str(SR), "-ac", "1", str(tmp)], input=pcm, capture_output=True)
        if r.returncode:
            raise ProjectError(f"ffmpeg failed: {r.stderr.decode(errors='replace')[-400:]}")
        tmp.replace(out)
        with wave.open(str(out)) as w:
            dur = w.getnframes() / w.getframerate()
        return round(dur * self.price_per_s, 4)
