"""NVIDIA NIM (OpenAI-compatible) AI provider."""
import base64
import json
import logging
import re
import time
import urllib.error
import urllib.request

from app.ai.base import AIError, GenerationRequest, RawQuestion, VivaFollowup, VivaFollowupRequest, VivaGrade, VivaGradeRequest
from app.ai.viva_prompts import FOLLOWUP_SYSTEM, GRADE_SYSTEM, followup_prompt, grade_prompt
from app.ai.fake import fake_embedding
from app.ai.gemini import parse_questions
from app.ai.prompts import SYSTEM_INSTRUCTION, build_user_prompt
from app.config import get_settings

log = logging.getLogger(__name__)

_TRANSCRIBE_PROMPT = (
    "Transcribe all readable text from this image exactly as written, preserving headings and list structure. "
    "If it contains diagrams or tables, describe their content briefly in text. Output only the transcription."
)

_JSON_SCHEMA_HINT = (
    "\n\nReturn ONLY a JSON array of objects (no markdown fences, no extra text). Each object must have:\n"
    '{"text": str, "options": list[str] | null, "correct_option": int | null, '
    '"model_answer": str | null, "explanation": str, "difficulty": "easy"|"medium"|"hard", '
    '"topic": str, "source_excerpt": str}'
)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _extract_json(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = _FENCE_RE.sub("", cleaned).strip()
    if not cleaned.startswith("[") and not cleaned.startswith("{"):
        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return cleaned


class NvidiaProvider:
    supports_audio = False  # no speech-to-text through this API; the browser transcribes instead

    def __init__(self) -> None:
        s = get_settings()
        if not s.nvidia_api_key:
            raise AIError("NVIDIA_API_KEY is not set. Add it to .env and restart.")
        self.settings = s
        self.base_url = s.nvidia_base_url.rstrip("/")

    def _post(self, path: str, payload: dict) -> dict:
        url = f"{self.base_url}{path}"
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.settings.nvidia_api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        attempts = max(1, self.settings.ai_max_retries)
        last_code: int | None = None
        last_exc: Exception | None = None

        for i in range(attempts):
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.settings.ai_timeout_seconds) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_code = exc.code
                last_exc = exc
                if (exc.code == 429 or exc.code >= 500) and i < attempts - 1:
                    delay = 2**i
                    log.warning("NVIDIA call failed (HTTP %s); retrying in %ss", exc.code, delay)
                    time.sleep(delay)
                    continue
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last_exc = exc
                if i < attempts - 1:
                    delay = 2**i
                    log.warning("NVIDIA call failed (%s); retrying in %ss", exc.__class__.__name__, delay)
                    time.sleep(delay)
                    continue
                break

        if last_code in (401, 403):
            raise AIError("NVIDIA rejected the API key (check NVIDIA_API_KEY and its permissions).") from last_exc
        if last_code == 404:
            raise AIError("NVIDIA model not found. Check NVIDIA_MODEL in .env.") from last_exc
        if last_code == 429:
            raise AIError("NVIDIA rate limit or quota reached. Try again later.") from last_exc
        if last_code is not None:
            raise AIError(f"NVIDIA request failed (HTTP {last_code}).") from last_exc
        raise AIError(f"NVIDIA request failed ({last_exc.__class__.__name__}).") from last_exc

    def generate_questions(self, req: GenerationRequest) -> list[RawQuestion]:
        data = self._post(
            "/chat/completions",
            {
                "model": self.settings.nvidia_model,
                "messages": [
                    {"role": "system", "content": SYSTEM_INSTRUCTION + _JSON_SCHEMA_HINT},
                    {"role": "user", "content": build_user_prompt(req)},
                ],
                "temperature": 0.7,
                "max_tokens": 8192,
                "chat_template_kwargs": {"enable_thinking": False},
            },
        )
        choices = data.get("choices") or []
        content = choices[0].get("message", {}).get("content") if choices else None
        if not content:
            raise AIError("NVIDIA returned an empty response.")
        return parse_questions(_extract_json(content))

    def embed(self, texts: list[str], *, is_query: bool = False) -> list[list[float]]:
        if not self.settings.nvidia_embedding_model:
            return [fake_embedding(t) for t in texts]
        out: list[list[float]] = []
        for i in range(0, len(texts), 50):
            batch = texts[i : i + 50]
            data = self._post(
                "/embeddings",
                {
                    "model": self.settings.nvidia_embedding_model,
                    "input": batch,
                    "input_type": "query" if is_query else "passage",
                },
            )
            items = sorted(data.get("data") or [], key=lambda d: d.get("index", 0))
            vectors = [list(item["embedding"]) for item in items]
            if len(vectors) != len(batch):
                raise AIError("NVIDIA returned an unexpected number of embeddings.")
            out.extend(vectors)
        return out

    def transcribe_image(self, data: bytes, mime_type: str) -> str:
        b64 = base64.b64encode(data).decode("ascii")
        resp = self._post(
            "/chat/completions",
            {
                "model": self.settings.nvidia_model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": _TRANSCRIBE_PROMPT},
                            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
                        ],
                    }
                ],
                "temperature": 0.2,
                "max_tokens": 2048,
                "chat_template_kwargs": {"enable_thinking": False},
            },
        )
        choices = resp.get("choices") or []
        content = choices[0].get("message", {}).get("content") if choices else ""
        return (content or "").strip()

    def transcribe_audio(self, data: bytes, mime_type: str) -> str:
        raise AIError("Voice answers need AI_PROVIDER=gemini. Ask the admin to switch the AI provider, or type your answer.")

    def _viva_json(self, system: str, prompt: str, schema, temperature: float):
        data = self._post(
            "/chat/completions",
            {
                "model": self.settings.nvidia_model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "temperature": temperature,
                "max_tokens": 1024,
                "chat_template_kwargs": {"enable_thinking": False},
            },
        )
        choices = data.get("choices") or []
        content = choices[0].get("message", {}).get("content") if choices else None
        if not content:
            raise AIError("NVIDIA returned an empty response.")
        try:
            return schema.model_validate_json(_extract_json(content))
        except Exception as exc:  # noqa: BLE001
            raise AIError("NVIDIA returned an invalid viva response.") from exc

    def viva_followup(self, req: VivaFollowupRequest) -> VivaFollowup:
        return self._viva_json(FOLLOWUP_SYSTEM, followup_prompt(req), VivaFollowup, 0.5)

    def grade_viva(self, req: VivaGradeRequest) -> VivaGrade:
        return self._viva_json(GRADE_SYSTEM, grade_prompt(req), VivaGrade, 0.1)
