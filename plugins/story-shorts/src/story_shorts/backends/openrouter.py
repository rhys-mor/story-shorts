"""Image generation on OpenRouter (vendor/name model ids)."""
import io
import json
from pathlib import Path

_MODALITIES: dict[str, list[str]] = {}


def openrouter_modalities(model: str) -> list[str]:
    """What the model outputs, from OpenRouter's public model page: ["image"] or ["image", "text"]."""
    if model not in _MODALITIES:
        import urllib.request

        try:
            with urllib.request.urlopen(f"https://openrouter.ai/api/v1/models/{model}/endpoints", timeout=30) as r:
                out = json.load(r)["data"]["architecture"]["output_modalities"]
            _MODALITIES[model] = ["image", "text"] if "text" in out else ["image"]
        except Exception:
            _MODALITIES[model] = ["image", "text"]
    return _MODALITIES[model]


def openrouter_image(model, refs, prompt, aspect, size, key):
    """One image from an OpenRouter image model. Returns (image bytes, cost in US$ or None).

    refs are PIL images. Chat models that also draw (e.g. openai/gpt-5.4-image-2) go through
    /chat/completions; image-only models through /images, which has no size tier, so their
    resolution is the model's own.
    """
    import base64
    import urllib.error
    import urllib.request

    parts = []
    for im in refs:  # downscaled JPEGs keep the request small
        im = im.convert("RGB")
        im.thumbnail((1536, 1536))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
        url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        parts.append({"type": "image_url", "image_url": {"url": url}})
    chat = "text" in openrouter_modalities(model)
    if chat:
        endpoint = "chat/completions"
        body = {
            "model": model,
            "modalities": ["image", "text"],
            "messages": [{"role": "user", "content": [*parts, {"type": "text", "text": prompt}]}],
            "image_config": {"aspect_ratio": aspect, "image_size": size},
            "usage": {"include": True},
        }
    else:
        endpoint = "images"
        body = {"model": model, "prompt": prompt, "aspect_ratio": aspect, "quality": "high", "n": 1}
        if parts:
            body["input_references"] = parts
    req = urllib.request.Request(
        f"https://openrouter.ai/api/v1/{endpoint}",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:  # OpenRouter explains the refusal in the body
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:400]}") from None
    if "error" in resp:
        raise RuntimeError(str(resp["error"])[:300])
    cost = (resp.get("usage") or {}).get("cost")
    if not chat:
        for img in resp.get("data") or []:
            if img.get("b64_json"):
                return base64.b64decode(img["b64_json"]), cost
        raise RuntimeError(f"no image: {json.dumps(resp)[:200]}")
    msg = resp["choices"][0]["message"]
    for img in msg.get("images") or []:
        return base64.b64decode(img["image_url"]["url"].split(",", 1)[1]), cost
    raise RuntimeError(f"no image: {(msg.get('content') or '')[:200]}")


class OpenRouterImages:
    def __init__(self, key: str):
        self.key = key

    def generate(self, model: str, refs: list[Path], prompt: str, aspect: str, size: str) -> tuple[bytes, float]:
        from PIL import Image

        images = [Image.open(p) for p in refs]
        try:
            data, cost = openrouter_image(model, images, prompt, aspect, size, self.key)
        finally:
            for im in images:
                im.close()
        return data, cost or 0.0
