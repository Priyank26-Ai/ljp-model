"""Offline provider: deterministic questions built from the material text. For demos and tests."""
import hashlib
import math
import re

from app.ai.base import GenerationRequest, RawQuestion, VivaFollowup, VivaFollowupRequest, VivaGrade, VivaGradeRequest

_DIMS = 64


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def fake_embedding(text: str) -> list[float]:
    vec = [0.0] * _DIMS
    for tok in _tokens(text):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        vec[h % _DIMS] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _sentences(context: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", context)
    return [p.strip() for p in parts if len(p.strip()) >= 25]


class FakeProvider:
    def __init__(self) -> None:
        self.calls: list[GenerationRequest] = []
        self.embed_calls = 0
        self.fail_with: Exception | None = None
        self.return_fewer_by = 0  # drop this many questions from each response
        self.corrupt = False  # return invalid questions
        self.ungrounded = False  # source_excerpt not present in the material
        self.viva_fail: Exception | None = None  # raise this from viva_followup / grade_viva
        self.viva_grade_override: VivaGrade | None = None
        self.viva_calls: list = []
        self.audio_text = "This is my spoken answer about the process and the stage."
        self.audio_calls: list = []
        self.image_text = "Transcribed image text. " * 5
        self._counter = 0

    def generate_questions(self, req: GenerationRequest) -> list[RawQuestion]:
        self.calls.append(req)
        if self.fail_with is not None:
            raise self.fail_with
        sents = _sentences(req.context) or ["The material is short."]
        diffs: list[str] = []
        for d, n in req.difficulty_plan.items():
            diffs += [d] * n
        n = max(0, req.count - self.return_fewer_by)
        out: list[RawQuestion] = []
        for i in range(n):
            self._counter += 1
            sent = sents[(self._counter - 1) % len(sents)]
            excerpt = "not in the material at all" if self.ungrounded else sent[:150]
            diff = diffs[i] if i < len(diffs) else "medium"
            text = f"Q{self._counter} ({req.qtype}): Which statement matches the material? {sent[:80]}"
            if self.corrupt:
                out.append(RawQuestion(text="", options=["only one"], correct_option=9))
                continue
            common = dict(explanation="Because the material says so.", difficulty=diff, topic="General", source_excerpt=excerpt)
            if req.qtype == "mcq":
                out.append(RawQuestion(text=text, options=["Alpha", "Beta", "Gamma", "Delta"], correct_option=self._counter % 4, **common))
            elif req.qtype == "true_false":
                out.append(RawQuestion(text=text, options=["True", "False"], correct_option=self._counter % 2, **common))
            else:
                out.append(RawQuestion(text=text, model_answer=f"Key points: {sent[:100]}", **common))
        return out

    def embed(self, texts: list[str], *, is_query: bool = False) -> list[list[float]]:
        self.embed_calls += 1
        return [fake_embedding(t) for t in texts]

    def transcribe_image(self, data: bytes, mime_type: str) -> str:
        return self.image_text

    def transcribe_audio(self, data: bytes, mime_type: str) -> str:
        self.audio_calls.append((len(data), mime_type))
        if self.viva_fail is not None:
            raise self.viva_fail
        return self.audio_text

    # ---- viva (deterministic): follow up on short answers; grade by overlap with the key points
    def viva_followup(self, req: VivaFollowupRequest) -> VivaFollowup:
        self.viva_calls.append(("followup", req))
        if self.viva_fail is not None:
            raise self.viva_fail
        last = next((t.text for t in reversed(req.transcript) if t.role == "student"), "")
        if req.followups_left > 0 and len(last.split()) < 8:
            return VivaFollowup(ask_followup=True, followup="Can you explain that in a little more detail?")
        return VivaFollowup(ask_followup=False)

    def grade_viva(self, req: VivaGradeRequest) -> VivaGrade:
        self.viva_calls.append(("grade", req))
        if self.viva_fail is not None:
            raise self.viva_fail
        if self.viva_grade_override is not None:
            return self.viva_grade_override
        said = set(_tokens(" ".join(t.text for t in req.transcript if t.role == "student")))
        key = {w for w in _tokens(req.key_points) if len(w) > 3}
        frac = (len(said & key) / len(key)) if key else 0.0
        return VivaGrade(score=round(req.marks * frac, 2), feedback=f"Covered {len(said & key)} of {len(key)} key terms.")
