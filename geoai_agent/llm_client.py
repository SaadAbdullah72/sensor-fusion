
import os
import json
from urllib import error, request


GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = "openai/gpt-oss-120b"  # confirm current free model names at console.groq.com if this errors


def _call_groq(messages: list, max_tokens: int = 600) -> str:
    payload = json.dumps({
        "model": GROQ_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "reasoning_effort": "low",
    }).encode("utf-8")

    http_request = request.Request(
        GROQ_API_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "sensor-fusion-platform/1.0",
        },
        method="POST",
    )

    try:
        with request.urlopen(http_request, timeout=20) as response:
            result = json.load(response)

    except error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")

        try:
            error_data = json.loads(error_body).get("error", {})
            error_message = error_data.get("message", error_body)
            error_type = error_data.get("type", "unknown")
        except json.JSONDecodeError:
            error_message = error_body
            error_type = "unknown"

        raise RuntimeError(
            f"Groq API request failed with status {exc.code}: "
            f"{error_type}: {error_message}"
        ) from exc

    return (result["choices"][0]["message"].get("content") or "").strip()


def phrase_answer(question: str, structured_result: dict) -> str | None:
    system_prompt = (
        "You are a geospatial data assistant. Answer the user's question in 1-3 "
        "sentences using ONLY the facts in the provided JSON. Do not add facts, "
        "numbers or sensors that are not in the JSON. If the JSON does not "
        "contain the answer, say so."
    )

    user_prompt = (
        f"Question: {question}\n\n"
        f"Facts (JSON):\n{json.dumps(structured_result, default=str)}"
    )

    try:
        return _call_groq([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]) or None

    except Exception as e:
        print(f"GROQ CALL FAILED: {e}")
        return None


def extract_place_name(question: str) -> str | None:
    """
    Best-effort: pulls a place name out of a free-text question, if any,
    so the frontend can geocode it instead of requiring a map click.
    """

    system_prompt = (
        "Extract ONLY a place name (city, region, landmark) mentioned in the "
        "user's question, if any. Respond with just the place name, or the "
        "single word NONE if no place is mentioned. Do not add any other text."
    )

    try:
        result = _call_groq([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": question},
        ], max_tokens=300)

        result = result.strip()

        return None if result.upper() == "NONE" else result

    except Exception:
        return None
