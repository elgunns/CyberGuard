"""Small client for the Gemini REST API (generateContent).

Only this file talks to Google. It never logs the API key, the prompt or the payload.
Every problem (no key, timeout, HTTP error, blocked or empty answer) becomes
AIUnavailable with a short reason, so the caller can show "AI is unavailable" (FR-21).

API reference: https://ai.google.dev/api/generate-content
"""
from typing import Optional

import httpx

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class AIUnavailable(Exception):
    """The AI answer could not be produced. `reason` is short and safe to log and store."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class GeminiClient:
    def __init__(self, api_key: Optional[str], model: Optional[str], timeout_seconds: float = 20,
                 transport: Optional[httpx.BaseTransport] = None):
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._transport = transport  # tests pass a fake transport; normally None

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.model)

    def generate(self, system_instruction: str, prompt: str) -> str:
        """Return Gemini's text answer, or raise AIUnavailable."""
        if not self.api_key:
            raise AIUnavailable("not_configured: GEMINI_API_KEY is not set")
        if not self.model:
            raise AIUnavailable("not_configured: GEMINI_MODEL is not set")

        body = {
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                response = client.post(GEMINI_URL.format(model=self.model), json=body, headers=headers)
        except httpx.TimeoutException:
            raise AIUnavailable(f"timeout: no answer within {self.timeout_seconds:g} seconds") from None
        except httpx.HTTPError as error:
            raise AIUnavailable(f"network: {type(error).__name__}") from None

        if response.status_code != 200:
            raise AIUnavailable(f"http_{response.status_code}: {_error_status(response)}")

        try:
            data = response.json()
        except ValueError:
            raise AIUnavailable("bad_response: the answer was not JSON") from None
        return _extract_text(data)


def _error_status(response: httpx.Response) -> str:
    """Google's short error status (e.g. RESOURCE_EXHAUSTED), without the full message."""
    try:
        return str(response.json()["error"]["status"])
    except (ValueError, KeyError, TypeError):
        return "error"


def _extract_text(data: object) -> str:
    """Extract text from a well-formed GenerateContent response or fail safely."""
    if not isinstance(data, dict):
        raise AIUnavailable("bad_response: unexpected JSON structure")
    feedback = data.get("promptFeedback") or {}
    if not isinstance(feedback, dict):
        raise AIUnavailable("bad_response: unexpected JSON structure")
    if feedback.get("blockReason"):
        raise AIUnavailable(f"blocked: {feedback['blockReason']}")

    candidates = data.get("candidates") or []
    if not isinstance(candidates, list):
        raise AIUnavailable("bad_response: unexpected JSON structure")
    if not candidates:
        raise AIUnavailable("bad_response: no candidates in the answer")
    candidate = candidates[0]
    if not isinstance(candidate, dict):
        raise AIUnavailable("bad_response: unexpected JSON structure")
    content = candidate.get("content") or {}
    if not isinstance(content, dict):
        raise AIUnavailable("bad_response: unexpected JSON structure")
    parts = content.get("parts") or []
    if not isinstance(parts, list):
        raise AIUnavailable("bad_response: unexpected JSON structure")
    # Skip "thought" parts that thinking models may return; keep only the answer text.
    output_parts = []
    for part in parts:
        if not isinstance(part, dict):
            raise AIUnavailable("bad_response: unexpected JSON structure")
        if part.get("thought"):
            continue
        part_text = part.get("text", "")
        if not isinstance(part_text, str):
            raise AIUnavailable("bad_response: unexpected JSON structure")
        output_parts.append(part_text)
    text = "".join(output_parts).strip()
    if not text:
        reason = candidate.get("finishReason", "EMPTY")
        raise AIUnavailable(f"bad_response: empty answer ({reason})")
    return text
