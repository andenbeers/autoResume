"""
Model providers.

Google Gemini is the default: an AI Studio key is free, and the free tier
covers far more resumes than anyone generates. Anthropic stays supported for
anyone who'd rather pay for it. Adding a provider means adding one entry to
PROVIDERS and one _generate_* function.
"""

import json
import re
import time
from pathlib import Path

import paths


class ProviderError(Exception):
    """Anything the user can fix: missing key, bad key, refused request."""


PROVIDERS = {
    "google": {
        "label": "Google Gemini",
        # Fallback only. Model availability changes and differs per key, so the
        # real list is fetched with list_models() and cached in settings.json.
        "models": ["gemini-3.5-flash", "gemini-flash-latest", "gemini-pro-latest",
                   "gemini-flash-lite-latest"],
        "default_model": "gemini-3.5-flash",
        "key_file": "google_key.pem",
        "package": "google-genai",
        "free": True,
        "key_hint": "Free key from aistudio.google.com/apikey",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "models": ["claude-sonnet-5", "claude-opus-5", "claude-haiku-4-5-20251001"],
        "default_model": "claude-sonnet-5",
        "key_file": "key.pem",
        "package": "anthropic",
        "free": False,
        "key_hint": "Paid key from console.anthropic.com (starts with sk-ant-)",
    },
}

DEFAULT_PROVIDER = "google"


def key_path(provider: str) -> Path:
    return paths.DATA_DIR / PROVIDERS[provider]["key_file"]


def load_key(provider: str) -> str:
    path = key_path(provider)
    if not path.exists():
        raise ProviderError(
            f"No API key for {PROVIDERS[provider]['label']}. "
            f"Add one in Settings. {PROVIDERS[provider]['key_hint']}")
    key = path.read_text(encoding="utf-8").strip()
    if not key:
        raise ProviderError(f"{path.name} is empty. Paste your key in Settings.")
    return key


def save_key(provider: str, key: str) -> None:
    paths.ensure()
    key_path(provider).write_text(key.strip(), encoding="utf-8")


# What a durable key looks like, per provider. Anything else still gets saved,
# but the user is told, because the failure otherwise shows up much later.
_KEY_PREFIX = {"google": "AIza", "anthropic": "sk-ant-"}


def key_warning(provider: str, key: str) -> str:
    """Empty when the key looks right, otherwise what's suspicious about it."""
    key = (key or "").strip()
    expected = _KEY_PREFIX.get(provider)
    if not key or not expected or key.startswith(expected):
        return ""
    if provider == "google" and key.startswith("AQ."):
        return ("That looks like a temporary AI Studio session token, not an API "
                "key. It will stop working within hours. Create a real key at "
                "aistudio.google.com/apikey; it starts with AIza.")
    return f"That doesn't look like a {PROVIDERS[provider]['label']} key (expected it to start with {expected})."


def has_key(provider: str) -> bool:
    path = key_path(provider)
    return path.exists() and bool(path.read_text(encoding="utf-8").strip())


def available_providers() -> list[str]:
    return [name for name in PROVIDERS if has_key(name)]


# ------------------------------------------------------------------ schema shims


_GEMINI_KEYS = {"type", "description", "enum", "items", "properties",
                "required", "nullable", "format"}


def _to_gemini_schema(node):
    """Strip the JSON Schema keywords Gemini's response_schema doesn't accept."""
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key not in _GEMINI_KEYS:
            continue
        if key == "properties":
            out[key] = {k: _to_gemini_schema(v) for k, v in value.items()}
        elif key == "items":
            out[key] = _to_gemini_schema(value)
        else:
            out[key] = value
    if out.get("type") == "object" and "properties" not in out:
        out["properties"] = {}
    return out



# Transient server-side conditions worth retrying rather than surfacing.
_RETRY_CODES = ("503", "429", "500", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "overloaded")
_RETRY_DELAYS = (2, 5, 12)


def _is_transient(exc) -> bool:
    text = str(exc)
    return any(code in text for code in _RETRY_CODES)


def _readable(exc) -> str:
    """Pull the human sentence out of an SDK error instead of dumping JSON."""
    text = str(exc)
    match = re.search(r"'message':\s*'([^']+)'", text)
    if match:
        return match.group(1)
    match = re.search(r'"message":\s*"([^"]+)"', text)
    return match.group(1) if match else text[:300]


def _with_retries(call, label):
    """Run `call`, retrying the overload/rate-limit errors that free tiers hit."""
    last = None
    for attempt, delay in enumerate((*_RETRY_DELAYS, None)):
        try:
            return call()
        except Exception as exc:  # noqa: BLE001 - both SDKs raise their own types
            last = exc
            if delay is None or not _is_transient(exc):
                break
            time.sleep(delay)
    message = _readable(last)
    if _is_transient(last):
        message = f"{message} (retried {len(_RETRY_DELAYS)} times)"
    raise ProviderError(f"{label}: {message}")


# ---------------------------------------------------------------------- google


def _generate_google(model, system_prompt, user_content, schema):
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise ProviderError(
            "The Google SDK isn't installed. Run: pip install google-genai") from exc

    client = genai.Client(api_key=load_key("google"))
    config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        response_mime_type="application/json",
        response_schema=_to_gemini_schema(schema),
        max_output_tokens=16000,
        temperature=0.4,
        # we never pass callable tools; this silences the SDK's AFC warning
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    response = _with_retries(
        lambda: client.models.generate_content(
            model=model, contents=user_content, config=config),
        f"Gemini ({model})")

    text = (response.text or "").strip()
    if not text:
        reason = getattr(response, "prompt_feedback", None)
        raise ProviderError(f"Gemini returned nothing. {reason or 'Try again.'}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Gemini returned malformed JSON: {exc}") from exc


# ------------------------------------------------------------------- anthropic


def _generate_anthropic(model, system_prompt, user_content, schema):
    try:
        import anthropic
    except ImportError as exc:
        raise ProviderError(
            "The Anthropic SDK isn't installed. Run: pip install anthropic") from exc

    client = anthropic.Anthropic(api_key=load_key("anthropic"))
    tool = {"name": "generate_resume",
            "description": "Return a tailored resume as structured data.",
            "input_schema": schema}
    response = _with_retries(
        lambda: client.messages.create(
            model=model,
            max_tokens=16000,
            system=system_prompt,
            tools=[tool],
            tool_choice={"type": "tool", "name": "generate_resume"},
            messages=[{"role": "user", "content": user_content}],
        ),
        f"Claude ({model})")

    for block in response.content:
        if block.type == "tool_use" and block.name == "generate_resume":
            return block.input
    raise ProviderError("Claude did not return a generate_resume tool call.")


_BACKENDS = {"google": _generate_google, "anthropic": _generate_anthropic}


def generate(provider: str, model: str, system_prompt: str,
             user_content: str, schema: dict) -> dict:
    if provider not in _BACKENDS:
        raise ProviderError(f"Unknown provider: {provider}")
    return _BACKENDS[provider](model, system_prompt, user_content, schema)


# ------------------------------------------------------------- model discovery

# Substrings that mark a model as not a text generator we can use here.
_EXCLUDE = ("embedding", "embed", "aqa", "imagen", "veo", "image",
            "tts", "-audio", "transcribe", "learnlm", "gemma",
            "deep-research", "antigravity", "computer-use", "robotics", "guard")


def _list_google_models():
    from google import genai

    client = genai.Client(api_key=load_key("google"))
    names = []
    for model in client.models.list():
        name = (model.name or "").removeprefix("models/")
        actions = getattr(model, "supported_actions", None) or []
        if actions and "generateContent" not in actions:
            continue
        if any(bad in name.lower() for bad in _EXCLUDE):
            continue
        names.append(name)
    return names


def _list_anthropic_models():
    import anthropic

    client = anthropic.Anthropic(api_key=load_key("anthropic"))
    return [m.id for m in client.models.list(limit=50).data]


_LISTERS = {"google": _list_google_models, "anthropic": _list_anthropic_models}


def _rank(name: str) -> tuple:
    """Newest family version first, then fast models, then stable over preview.

    Only the first number counts: it's the family version. Later numbers are
    date stamps (gemini-2.5-flash-preview-09-2025) and would otherwise read as
    a version 9 model.
    """
    lowered = name.lower()
    match = re.search(r"(\d+(?:\.\d+)?)", lowered)
    version = float(match.group(1)) if match else 0.0
    if "latest" in lowered:  # an alias that always points at a current model
        version = 99.0
    preview = any(tag in lowered for tag in ("preview", "exp", "beta"))
    fast = any(tag in lowered for tag in ("flash", "haiku", "mini"))
    return (-version, 1 if preview else 0, 0 if fast else 1, name)


def list_models(provider: str) -> list[str]:
    """Models this key can actually call, best-guess default first."""
    if provider not in _LISTERS:
        raise ProviderError(f"Unknown provider: {provider}")
    try:
        names = _LISTERS[provider]()
    except ProviderError:
        raise
    except Exception as exc:  # noqa: BLE001 - network/auth errors from either SDK
        raise ProviderError(f"Couldn't list models: {exc}") from exc
    if not names:
        raise ProviderError("The API returned no usable models for this key.")
    return sorted(set(names), key=_rank)


def test_key(provider: str, model: str) -> str:
    """Round-trip the smallest possible request, to prove a pasted key works."""
    schema = {"type": "object", "properties": {"ok": {"type": "string"}},
              "required": ["ok"]}
    result = generate(provider, model, "Reply with ok.",
                      "Set ok to 'working'.", schema)
    return str(result.get("ok", "?"))
