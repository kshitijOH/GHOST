"""One live request. Run explicitly with python -m scripts.test_gemini_connection."""

from ghost.core.llm_client import GeminiClient, GeminiError

PROMPT = (
    "Introduce yourself as GHOST, an autonomous digital employee under development. "
    "Explain in two short sentences what an autonomous AI agent is."
)


def main() -> int:
    client = GeminiClient(max_attempts=1)
    try:
        print(client.generate_text(PROMPT))
        print(client.last_stats)
        return 0
    except GeminiError as error:
        print(error)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
