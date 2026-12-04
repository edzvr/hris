import json
import logging
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


logger = logging.getLogger(__name__)
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"


class JobDutiesGenerationError(Exception):
    pass


def generate_job_duties(title, api_key):
    if not api_key:
        raise JobDutiesGenerationError("Gemini is not configured. Set GEMINI_API_KEY on the server.")
    payload = {
        "contents": [{"parts": [{"text": (
            "Draft a concise, generic list of job duties in English for the job title below. "
            "Return only the duties, one per line. Do not invent company-specific facts. "
            "The administrator will review and edit before publishing.\nJob title: " + title
        )}]}],
        "generationConfig": {"maxOutputTokens": 2048, "thinkingConfig": {"thinkingBudget": 0}},
    }
    request = Request(
        GEMINI_URL, data=json.dumps(payload).encode("utf-8"),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            result = json.loads(response.read())
        candidates = result.get("candidates", [])
        if not candidates or candidates[0].get("finishReason") != "STOP":
            raise JobDutiesGenerationError("Gemini did not return a complete draft. Please try again.")
        parts = candidates[0].get("content", {}).get("parts", [])
        duties = "\n".join(part.get("text", "") for part in parts).strip()
        if not duties or len(duties) > 6000:
            raise JobDutiesGenerationError("Gemini returned an empty or overly long draft.")
        return duties
    except HTTPError as error:
        logger.warning("Gemini job duties request failed with HTTP %s.", error.code)
        error.close()
        raise JobDutiesGenerationError("Gemini request failed. Check the API key and quota.") from error
    except (URLError, TimeoutError, OSError):
        logger.warning("Gemini job duties request failed or timed out.")
        raise JobDutiesGenerationError("Could not reach Gemini. Please try again.") from None
    except (ValueError, UnicodeError, AttributeError, TypeError, KeyError, IndexError):
        logger.warning("Gemini returned an invalid job duties response.")
        raise JobDutiesGenerationError("Gemini returned an invalid response.") from None
