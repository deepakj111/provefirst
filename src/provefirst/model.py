"""The model, reached through the local Google Cloud sign-in."""

import google.auth
import openai
from google.auth.transport.requests import Request
from opentelemetry import trace

BASE_URL = (
    "https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/endpoints/openapi"
)
MODEL = "google/gemini-3.5-flash-lite"
SETTINGS = {"reasoning_effort": "medium", "max_tokens": 8192}
# Dollars per million tokens, read on 24 December 2026.
INPUT, CACHED_INPUT, OUTPUT = 0.30, 0.03, 2.50

tracer = trace.get_tracer("provefirst")


class SpendingLimitReached(Exception):
    pass


def connect() -> openai.OpenAI:
    credentials, project = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )

    def token() -> str:
        # Tokens last an hour, which is shorter than a full evaluation.
        if not credentials.valid:
            credentials.refresh(Request())
        return credentials.token

    return openai.OpenAI(
        base_url=BASE_URL.format(project=project), api_key=token, timeout=900, max_retries=8
    )


def cost_of(usage: dict) -> float:
    prompt = usage["prompt_tokens"]
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    # Everything that isn't input is billed as output, including thinking tokens.
    output = usage["total_tokens"] - prompt
    return ((prompt - cached) * INPUT + cached * CACHED_INPUT + output * OUTPUT) / 1e6


class Model:
    def __init__(self, max_cost: float):
        self.client = connect()
        self.max_cost = max_cost
        self.spent = 0.0

    def call(self, messages: list[dict], **options) -> dict:
        """One reply, as a message that can be sent back unchanged."""
        if self.spent >= self.max_cost:
            raise SpendingLimitReached(f"${self.max_cost} spent")
        with tracer.start_as_current_span("model_call") as span:
            response = self.client.chat.completions.create(
                model=MODEL, messages=messages, **SETTINGS, **options
            )
            usage = response.usage.model_dump()
            cost = cost_of(usage)
            self.spent += cost
            choice = response.choices[0] if response.choices else None
            thinking = usage.get("completion_tokens_details") or {}
            span.set_attributes(
                {
                    "gen_ai.response.model": response.model,
                    "gen_ai.response.finish_reasons": [str(choice and choice.finish_reason)],
                    "gen_ai.usage.input_tokens": usage["prompt_tokens"],
                    "gen_ai.usage.output_tokens": usage["total_tokens"] - usage["prompt_tokens"],
                    "provefirst.thinking_tokens": thinking.get("reasoning_tokens") or 0,
                    "provefirst.cost": cost,
                }
            )
        # Includes the signature Gemini attaches to its tool calls and expects back.
        return choice.message.model_dump(exclude_none=True) if choice else {"role": "assistant"}
