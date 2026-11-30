"""Image generation on the Gemini API (Nano Banana)."""
from pathlib import Path


class GeminiImages:
    def __init__(self, key: str, price: float = 0.13):
        self.key = key
        self.price = price  # US$ per image, from [prices] image
        self._client = None

    def generate(self, model: str, refs: list[Path], prompt: str, aspect: str, size: str) -> tuple[bytes, float]:
        from google import genai
        from google.genai import types
        from PIL import Image

        if self._client is None:
            self._client = genai.Client(api_key=self.key)
        cfg = types.GenerateContentConfig(
            response_modalities=["TEXT", "IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=aspect, image_size=size),
        )
        images = [Image.open(p) for p in refs]
        try:
            resp = self._client.models.generate_content(model=model, contents=[*images, prompt], config=cfg)
        finally:
            for im in images:
                im.close()
        parts = [p for c in (resp.candidates or []) if c.content for p in (c.content.parts or [])]
        data = next((p.inline_data.data for p in parts if p.inline_data), None)
        if not data:
            reason = resp.candidates[0].finish_reason if resp.candidates else "no candidates"
            raise RuntimeError(f"no image ({reason}) {' '.join(p.text for p in parts if p.text)[:200]}")
        return data, self.price
