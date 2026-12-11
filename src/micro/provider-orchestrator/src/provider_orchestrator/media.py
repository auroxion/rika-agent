"""Image understanding and image generation over a provider's own HTTP API.

Chat streaming cannot carry an image the other way, so the two media features
live here: describing an attached picture with a vision model, and asking an
image model to draw one. Both return plain data, and both refuse with a clear
reason when the chosen provider has no route for the job instead of pretending
it worked.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

from resilience_kit import AiraError, ErrorCode, classify_http_error, parse_retry_after

from .catalog import base_url_for, protocol_for
from .models import ProviderProfile, ProviderProtocol

CredentialResolver = Callable[[str], str]

#: Protocols that can read an image on a chat-shaped request.
_VISION_PROTOCOLS = frozenset(
    {
        ProviderProtocol.OPENAI_CHAT,
        ProviderProtocol.AZURE_OPENAI,
        ProviderProtocol.CLOUDFLARE_WORKERS,
        ProviderProtocol.OLLAMA,
        ProviderProtocol.ANTHROPIC_MESSAGES,
        ProviderProtocol.GOOGLE_GEMINI,
        ProviderProtocol.GOOGLE_VERTEX,
    }
)

#: Protocols with a documented text-to-image route.
_IMAGE_PROTOCOLS = frozenset(
    {
        ProviderProtocol.OPENAI_CHAT,
        ProviderProtocol.AZURE_OPENAI,
        ProviderProtocol.GOOGLE_GEMINI,
        ProviderProtocol.GOOGLE_VERTEX,
    }
)

_IMAGE_MEDIA_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})

#: Protocols that accept recorded audio as an input part on a chat-shaped request.
_AUDIO_PROTOCOLS = frozenset(
    {
        ProviderProtocol.OPENAI_CHAT,
        ProviderProtocol.AZURE_OPENAI,
        ProviderProtocol.GOOGLE_GEMINI,
        ProviderProtocol.GOOGLE_VERTEX,
    }
)

#: Formats the OpenAI chat shape documents for an inline audio part. Only used as
#: a fallback for gateways that do not implement the transcription endpoint.
_OPENAI_AUDIO_FORMATS = {"audio/wav": "wav", "audio/mpeg": "mp3", "audio/mp3": "mp3"}

#: Formats the OpenAI transcription endpoint documents (checked 2026-12-11 against
#: developers.openai.com "File transcription": flac, mp3, mp4, mpeg, mpga, m4a,
#: ogg, wav, webm, up to 25 MB). Ogg/Opus is what Telegram records, so a voice
#: note goes straight there instead of being refused.
_OPENAI_TRANSCRIPTION_TYPES = {
    "audio/flac": "audio.flac",
    "audio/mpeg": "audio.mp3",
    "audio/mp3": "audio.mp3",
    "audio/mp4": "audio.mp4",
    "audio/x-m4a": "audio.m4a",
    "audio/m4a": "audio.m4a",
    "audio/ogg": "audio.ogg",
    "audio/opus": "audio.ogg",
    "audio/wav": "audio.wav",
    "audio/x-wav": "audio.wav",
    "audio/webm": "audio.webm",
}

#: The transcription endpoint refuses anything larger.
_OPENAI_TRANSCRIPTION_MAX_BYTES = 25 * 1024 * 1024

#: Formats Gemini accepts inline.
_GEMINI_AUDIO_TYPES = frozenset(
    {"audio/ogg", "audio/opus", "audio/mpeg", "audio/mp3", "audio/wav", "audio/mp4", "audio/m4a", "audio/webm", "audio/flac"}
)


def supports_vision(profile: ProviderProfile) -> bool:
    return protocol_for(profile) in _VISION_PROTOCOLS


def supports_audio(profile: ProviderProfile) -> bool:
    return protocol_for(profile) in _AUDIO_PROTOCOLS


def supports_image_generation(profile: ProviderProfile) -> bool:
    return protocol_for(profile) in _IMAGE_PROTOCOLS


def _headers(profile: ProviderProfile, credential: str) -> dict[str, str]:
    headers = {"User-Agent": "aira-desktop/0.1", "Content-Type": "application/json"}
    protocol = protocol_for(profile)
    if protocol is ProviderProtocol.ANTHROPIC_MESSAGES:
        headers["x-api-key"] = credential
        headers["anthropic-version"] = "2023-06-01"
    elif protocol in {ProviderProtocol.GOOGLE_GEMINI, ProviderProtocol.GOOGLE_VERTEX}:
        headers["x-goog-api-key"] = credential
    else:
        headers["Authorization"] = f"Bearer {credential}"
    extra = profile.configuration.get("headers", {})
    if isinstance(extra, Mapping):
        headers.update({str(key): str(value) for key, value in extra.items() if isinstance(value, str)})
    return headers


def _post(
    profile: ProviderProfile,
    model_id: str,
    url: str,
    body: Mapping[str, Any],
    credential: str,
    opener: Callable[..., Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    request = Request(
        url,
        data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
        headers=_headers(profile, credential),
        method="POST",
    )
    try:
        with opener(request, timeout=timeout_seconds) as response:
            raw = response.read()
    except HTTPError as error:
        retry_after = None
        try:
            retry_after = parse_retry_after(error.headers.get("Retry-After"))
        except (ValueError, AttributeError):
            pass
        raise classify_http_error(
            error.code,
            subsystem="provider",
            provider_id=profile.provider_id,
            model_id=model_id,
            retry_after_seconds=int(retry_after) if retry_after is not None else None,
            message="The provider rejected the image request.",
        ) from error
    except URLError as error:
        raise AiraError(
            ErrorCode.NETWORK_UNAVAILABLE,
            "Provider network connection is unavailable.",
            "provider",
            True,
            provider_id=profile.provider_id,
            model_id=model_id,
        ) from error
    try:
        decoded = json.loads(raw.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError as error:
        raise AiraError(
            ErrorCode.INTERNAL,
            "The provider returned a reply that was not JSON.",
            "provider",
            False,
            provider_id=profile.provider_id,
            model_id=model_id,
        ) from error
    return decoded if isinstance(decoded, dict) else {}


def _post_multipart(
    profile: ProviderProfile,
    model_id: str,
    url: str,
    fields: Mapping[str, str],
    files: Mapping[str, tuple[str, str, bytes]],
    credential: str,
    opener: Callable[..., Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    """POST a multipart/form-data body, which is the shape an upload endpoint takes."""
    boundary = f"----aira{uuid4().hex}"
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    for name, (filename, content_type, payload) in files.items():
        parts.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
            + payload
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    headers = _headers(profile, credential)
    headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    request = Request(url, data=body, headers=headers, method="POST")
    try:
        with opener(request, timeout=timeout_seconds) as response:
            raw = response.read()
    except HTTPError as error:
        retry_after = None
        try:
            retry_after = parse_retry_after(error.headers.get("Retry-After"))
        except (ValueError, AttributeError):
            pass
        raise classify_http_error(
            error.code,
            subsystem="provider",
            provider_id=profile.provider_id,
            model_id=model_id,
            retry_after_seconds=int(retry_after) if retry_after is not None else None,
            message="The provider rejected the transcription request.",
        ) from error
    except URLError as error:
        raise AiraError(
            ErrorCode.NETWORK_UNAVAILABLE,
            "Provider network connection is unavailable.",
            "provider",
            True,
            provider_id=profile.provider_id,
            model_id=model_id,
        ) from error
    try:
        decoded = json.loads(raw.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError as error:
        raise AiraError(
            ErrorCode.INTERNAL,
            "The provider returned a reply that was not JSON.",
            "provider",
            False,
            provider_id=profile.provider_id,
            model_id=model_id,
        ) from error
    return decoded if isinstance(decoded, dict) else {}


def _media_call_target(
    profile: ProviderProfile, resolve_credential: CredentialResolver
) -> tuple[str, str]:
    """The credential and base URL every media call needs, resolved once."""
    return resolve_credential(profile.credential_reference), base_url_for(profile).rstrip("/")


def _openai_text(reply: Mapping[str, Any], profile: ProviderProfile, model_id: str) -> str:
    choices = reply.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], Mapping):
        message = choices[0].get("message")
        content = message.get("content") if isinstance(message, Mapping) else None
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            return "".join(
                str(part.get("text", "")) for part in content if isinstance(part, Mapping) and part.get("type") == "text"
            ).strip()
        return ""
    raise AiraError(
        ErrorCode.INTERNAL,
        "The provider answered without any description.",
        "provider",
        False,
        provider_id=profile.provider_id,
        model_id=model_id,
    )


def _gemini_text(reply: Mapping[str, Any], _profile: ProviderProfile | None = None, _model_id: str = "") -> str:
    """The text of a generateContent reply, which Gemini and Vertex share."""
    candidates = reply.get("candidates")
    if isinstance(candidates, list) and candidates and isinstance(candidates[0], Mapping):
        content = candidates[0].get("content")
        parts = content.get("parts") if isinstance(content, Mapping) else None
        if isinstance(parts, list):
            return "".join(str(part.get("text", "")) for part in parts if isinstance(part, Mapping)).strip()
    return ""


def _anthropic_text(reply: Mapping[str, Any], _profile: ProviderProfile | None = None, _model_id: str = "") -> str:
    blocks = reply.get("content")
    if isinstance(blocks, list):
        return "".join(str(block.get("text", "")) for block in blocks if isinstance(block, Mapping)).strip()
    return ""


def _ollama_text(reply: Mapping[str, Any], _profile: ProviderProfile | None = None, _model_id: str = "") -> str:
    message = reply.get("message") if isinstance(reply.get("message"), Mapping) else {}
    text = message.get("content") if isinstance(message, Mapping) else None
    return str(text or "").strip()


def _data_url(media_type: str, image: bytes) -> str:
    return f"data:{media_type};base64,{base64.b64encode(image).decode('ascii')}"


@dataclass(frozen=True)
class _MediaShape:
    """What one protocol family needs in order to read a picture or a recording.

    The request body, the path and the reply reader live here as data, so
    describe_image and describe_audio have one code path and a new shape is an
    entry in the table rather than a branch in two functions.
    """

    #: (prompt, media_type, base64 data) -> (path, body) for an attached picture.
    image: Callable[[str, str, str], tuple[str, dict[str, Any]]] | None
    #: Same, for a recording. ``None`` means this shape cannot hear audio.
    audio: Callable[[str, str, str], tuple[str, dict[str, Any]]] | None
    #: The text of a reply in this shape. Called with the reply, the profile and
    #: the model, because a reader that finds nothing has to raise with both.
    read: Callable[..., str]


def _openai_part(kind: str) -> Callable[[str, str, str], tuple[str, dict[str, Any]]]:
    """A chat-completions body that carries media as an inline part."""

    def build(prompt: str, media_type: str, encoded: str) -> tuple[str, dict[str, Any]]:
        part = (
            {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{encoded}"}}
            if kind == "image"
            else {"type": "input_audio", "input_audio": {"data": encoded, "format": media_type}}
        )
        return "/chat/completions", {
            "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, part]}]
        }

    return build


def _gemini_part(prompt: str, media_type: str, encoded: str) -> tuple[str, dict[str, Any]]:
    return ":generateContent", {
        "contents": [
            {"role": "user", "parts": [{"text": prompt}, {"inline_data": {"mime_type": media_type, "data": encoded}}]}
        ]
    }


def _anthropic_part(prompt: str, media_type: str, encoded: str) -> tuple[str, dict[str, Any]]:
    return "/v1/messages", {
        "max_tokens": 1024,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": encoded}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }


def _ollama_part(prompt: str, media_type: str, encoded: str) -> tuple[str, dict[str, Any]]:
    return "/api/chat", {"messages": [{"role": "user", "content": prompt, "images": [encoded]}], "stream": False}


#: One entry per protocol family. A shape that cannot do something says so with
#: ``None`` instead of being handled by a branch somewhere else.
_MEDIA_SHAPES: Mapping[ProviderProtocol, _MediaShape] = {
    ProviderProtocol.OPENAI_CHAT: _MediaShape(
        image=_openai_part("image"), audio=_openai_part("audio"), read=_openai_text
    ),
    ProviderProtocol.AZURE_OPENAI: _MediaShape(
        image=_openai_part("image"), audio=_openai_part("audio"), read=_openai_text
    ),
    ProviderProtocol.CLOUDFLARE_WORKERS: _MediaShape(
        image=_openai_part("image"), audio=_openai_part("audio"), read=_openai_text
    ),
    ProviderProtocol.ANTHROPIC_MESSAGES: _MediaShape(image=_anthropic_part, audio=None, read=_anthropic_text),
    ProviderProtocol.OLLAMA: _MediaShape(image=_ollama_part, audio=None, read=_ollama_text),
    ProviderProtocol.GOOGLE_GEMINI: _MediaShape(image=_gemini_part, audio=_gemini_part, read=_gemini_text),
    ProviderProtocol.GOOGLE_VERTEX: _MediaShape(image=_gemini_part, audio=_gemini_part, read=_gemini_text),
}


def _media_path(profile: ProviderProfile, model_id: str, path: str) -> str:
    """Where a shape's media request goes, for the two shapes with a path template."""
    protocol = protocol_for(profile)
    base = base_url_for(profile).rstrip("/")
    if path == ":generateContent":
        if protocol is ProviderProtocol.GOOGLE_VERTEX:
            return f"{base}/publishers/google/models/{quote(model_id, safe='')}:generateContent"
        return f"{base}/models/{quote(model_id, safe='')}:generateContent"
    return f"{base}{path}"


def describe_image(
    profile: ProviderProfile,
    model_id: str,
    *,
    image: bytes,
    media_type: str,
    prompt: str,
    resolve_credential: CredentialResolver,
    opener: Callable[..., Any] = urlopen,
    timeout_seconds: float = 120.0,
) -> str:
    """Ask a vision model what a picture shows, and return its text.

    The picture is sent inline as base64 so nothing has to be uploaded
    somewhere first. Only protocols with a documented image-input shape are
    accepted; anything else raises rather than silently dropping the image.
    """
    if not image:
        raise AiraError(ErrorCode.VALIDATION, "There is no image to describe.", "provider", False)
    if media_type not in _IMAGE_MEDIA_TYPES:
        raise AiraError(
            ErrorCode.VALIDATION,
            f"{media_type or 'That file'} is not an image a model can look at.",
            "provider",
            False,
        )
    shape = _MEDIA_SHAPES.get(protocol_for(profile))
    if shape is None or shape.image is None:
        raise AiraError(
            ErrorCode.VALIDATION,
            "The selected provider cannot look at images.",
            "provider",
            False,
            provider_id=profile.provider_id,
            model_id=model_id,
        )
    credential, _base = _media_call_target(profile, resolve_credential)
    encoded = base64.b64encode(image).decode("ascii")
    path, body = shape.image(prompt, media_type, encoded)
    reply = _post(profile, model_id, _media_path(profile, model_id, path), body, credential, opener, timeout_seconds)
    return shape.read(reply, profile, model_id)


def describe_audio(
    profile: ProviderProfile,
    model_id: str,
    *,
    audio: bytes,
    media_type: str,
    prompt: str,
    resolve_credential: CredentialResolver,
    opener: Callable[..., Any] = urlopen,
    timeout_seconds: float = 180.0,
) -> str:
    """Ask a model that can hear to write down what a recording says.

    A chat request cannot carry a recording, so a voice note would otherwise
    reach the model as a file name. The OpenAI-compatible shape is sent to the
    transcription endpoint, which takes the file as it is (Ogg/Opus included),
    and falls back to the inline audio part only when a gateway answers 404 or
    405. Every other shape uses the same shared path as images.
    """
    if not audio:
        raise AiraError(ErrorCode.VALIDATION, "There is no recording to transcribe.", "provider", False)
    shape = _MEDIA_SHAPES.get(protocol_for(profile))
    if shape is None or shape.audio is None:
        raise AiraError(
            ErrorCode.VALIDATION,
            "The selected provider cannot hear audio.",
            "provider",
            False,
            provider_id=profile.provider_id,
            model_id=model_id,
        )
    protocol = protocol_for(profile)
    credential, base = _media_call_target(profile, resolve_credential)
    media = (media_type or "").lower()
    encoded = base64.b64encode(audio).decode("ascii")

    if protocol in {ProviderProtocol.OPENAI_CHAT, ProviderProtocol.AZURE_OPENAI, ProviderProtocol.CLOUDFLARE_WORKERS}:
        filename = _OPENAI_TRANSCRIPTION_TYPES.get(media)
        tried: list[str] = []
        if filename is not None and len(audio) <= _OPENAI_TRANSCRIPTION_MAX_BYTES:
            tried.append("the transcription endpoint")
            try:
                reply = _post_multipart(
                    profile,
                    model_id,
                    f"{base}/audio/transcriptions",
                    {"model": model_id},
                    {"file": (filename, media, audio)},
                    credential,
                    opener,
                    timeout_seconds,
                )
                text = reply.get("text")
                if isinstance(text, str) and text.strip():
                    return text.strip()
                raise AiraError(
                    ErrorCode.INTERNAL,
                    "The provider returned no transcript.",
                    "provider",
                    False,
                    provider_id=profile.provider_id,
                    model_id=model_id,
                )
            except AiraError as error:
                # A gateway without the upload endpoint answers 404/405; that is the
                # one case worth a second route. A refused file or a bad key is not.
                if getattr(error, "http_status", None) not in {404, 405}:
                    raise AiraError(
                        error.code,
                        f"Transcription failed on the transcription endpoint: {error.message}",
                        "provider",
                        error.retryable,
                        provider_id=profile.provider_id,
                        model_id=model_id,
                    ) from error
        audio_format = _OPENAI_AUDIO_FORMATS.get(media)
        if audio_format is None:
            raise AiraError(
                ErrorCode.VALIDATION,
                "This provider cannot take this recording: "
                + ("the transcription endpoint refused it" if tried else "the format is not one it accepts")
                + ", and the inline audio path only accepts wav or mp3.",
                "provider",
                False,
                provider_id=profile.provider_id,
                model_id=model_id,
            )
        path, body = shape.audio(prompt, audio_format, encoded)
        reply = _post(profile, model_id, _media_path(profile, model_id, path), body, credential, opener, timeout_seconds)
        return shape.read(reply, profile, model_id)

    if media not in _GEMINI_AUDIO_TYPES:
        raise AiraError(
            ErrorCode.VALIDATION,
            f"{media_type or 'That recording'} is not an audio format this provider accepts.",
            "provider",
            False,
            provider_id=profile.provider_id,
            model_id=model_id,
        )
    path, body = shape.audio(prompt, media, encoded)
    reply = _post(profile, model_id, _media_path(profile, model_id, path), body, credential, opener, timeout_seconds)
    return shape.read(reply, profile, model_id)



def generate_image(
    profile: ProviderProfile,
    model_id: str,
    *,
    prompt: str,
    size: str | None = None,
    quality: str | None = None,
    count: int = 1,
    resolve_credential: CredentialResolver,
    opener: Callable[..., Any] = urlopen,
    timeout_seconds: float = 240.0,
) -> list[bytes]:
    """Draw ``count`` pictures and return their bytes.

    Nothing is written to disk here: the caller decides where the pictures go
    and what to tell the user about them.
    """
    if not prompt.strip():
        raise AiraError(ErrorCode.VALIDATION, "An image needs a description.", "provider", False)
    protocol = protocol_for(profile)
    if protocol not in _IMAGE_PROTOCOLS:
        raise AiraError(
            ErrorCode.VALIDATION,
            "The selected provider cannot draw images.",
            "provider",
            False,
            provider_id=profile.provider_id,
            model_id=model_id,
        )
    wanted = max(1, min(int(count), 4))
    credential = resolve_credential(profile.credential_reference)
    base = base_url_for(profile).rstrip("/")

    if protocol in {ProviderProtocol.OPENAI_CHAT, ProviderProtocol.AZURE_OPENAI}:
        body: dict[str, Any] = {"model": model_id, "prompt": prompt, "n": wanted, "response_format": "b64_json"}
        if size and size != "auto":
            body["size"] = size
        if quality and quality != "auto":
            body["quality"] = quality
        reply = _post(profile, model_id, f"{base}/images/generations", body, credential, opener, timeout_seconds)
        images: list[bytes] = []
        for entry in reply.get("data") or []:
            if isinstance(entry, Mapping) and isinstance(entry.get("b64_json"), str):
                images.append(base64.b64decode(entry["b64_json"]))
        if not images:
            raise AiraError(
                ErrorCode.INTERNAL,
                "The provider answered without an image.",
                "provider",
                False,
                provider_id=profile.provider_id,
                model_id=model_id,
            )
        return images

    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}}
    url = f"{base}/models/{model_id}:generateContent" if protocol is ProviderProtocol.GOOGLE_GEMINI else (
        f"{base}/publishers/google/models/{model_id}:generateContent"
    )
    reply = _post(profile, model_id, url, body, credential, opener, timeout_seconds)
    images = []
    for candidate in reply.get("candidates") or []:
        if not isinstance(candidate, Mapping):
            continue
        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, Mapping) else None
        for part in parts or []:
            inline = part.get("inlineData") or part.get("inline_data") if isinstance(part, Mapping) else None
            if isinstance(inline, Mapping) and isinstance(inline.get("data"), str):
                images.append(base64.b64decode(inline["data"]))
    if not images:
        raise AiraError(
            ErrorCode.INTERNAL,
            "The provider answered without an image.",
            "provider",
            False,
            provider_id=profile.provider_id,
            model_id=model_id,
        )
    return images


