"""Verify your Gemini key and model names:  python -m app.ai.check"""
import sys

from app.ai import get_ai_provider
from app.ai.base import AIError, GenerationRequest
from app.config import get_settings


def main() -> int:
    s = get_settings()
    if s.ai_provider == "nvidia":
        print(f"Provider: {s.ai_provider}  model: {s.nvidia_model}  embedding: {s.nvidia_embedding_model or 'local-fallback'}")
    else:
        print(f"Provider: {s.ai_provider}  model: {s.gemini_model}  embedding: {s.gemini_embedding_model}")
    try:
        p = get_ai_provider()
        qs = p.generate_questions(
            GenerationRequest(
                context="The Sun is a star at the centre of the Solar System. It is about 4.6 billion years old.",
                qtype="mcq",
                count=1,
                difficulty_plan={"easy": 1},
            )
        )
        print(f"Question generation OK ({len(qs)} question): {qs[0].text if qs else '(none)'}")
        vec = p.embed(["hello world"], is_query=True)
        print(f"Embedding OK (dimension {len(vec[0])})")
    except AIError as exc:
        print(f"FAILED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
