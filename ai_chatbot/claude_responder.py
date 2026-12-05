import os
import time
from datetime import datetime, timezone

import anthropic
from django.conf import settings

from .models import LlmCall
from .responders import Responder, RuleBasedResponder
from .validation import SYSTEM_PROMPT, build_prompt, check_output

# Only these answer kinds are reworded. Help, errors and "not available" stay standard text.
LLM_KINDS = {"analysis", "explain", "mtf", "compare", "recent", "position_size", "followup"}


class ClaudeResponder(Responder):
    name = "claude"

    def __init__(self, client=None):
        self._client = client
        self.fallback = RuleBasedResponder()
        self.info = {}

    @staticmethod
    def _config():
        return getattr(settings, "CHATBOT", {})

    def _get_client(self):
        if self._client is None:
            self._client = anthropic.Anthropic(
                timeout=float(self._config().get("CLAUDE_TIMEOUT_SECONDS", 20)),
                max_retries=1,
            )
        return self._client

    def _log(self, user, kind, outcome, started, detail="", usage=None):
        LlmCall.objects.create(
            user=user if getattr(user, "is_authenticated", False) else None,
            kind=kind,
            model=self._config().get("CLAUDE_MODEL", "claude-haiku-5-5"),
            outcome=outcome,
            detail=detail[:200],
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    @staticmethod
    def _facts(answer, base_text):
        if answer["kind"] == "followup":
            decision = answer["decision"]
            return decision.get("report_text") or decision["explanation"]
        return base_text

    def render(self, answer, question="", user=None):
        base = self.fallback.render(answer, question, user)
        self.info = {"responder": "rule"}
        kind = answer["kind"]
        if kind not in LLM_KINDS:
            return base

        if self._client is None and not os.getenv("ANTHROPIC_API_KEY"):
            self.info["fallback"] = "no ANTHROPIC_API_KEY is configured"
            return base

        config = self._config()
        if getattr(user, "is_authenticated", False):
            midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            used = LlmCall.objects.filter(user=user, created_at__gte=midnight).count()
            if used >= int(config.get("DAILY_LLM_CALL_LIMIT", 100)):
                self.info["fallback"] = "the daily Claude call limit was reached"
                return base

        facts = self._facts(answer, base)
        prompt = build_prompt(facts, question or "Summarise this analysis.")
        started = time.monotonic()
        try:
            response = self._get_client().messages.create(
                model=config.get("CLAUDE_MODEL", "claude-haiku-5-5"),
                max_tokens=int(config.get("CLAUDE_MAX_TOKENS", 700)),
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:  # network, auth, rate limit, timeout: always fall back
            self._log(user, kind, "error", started, detail=type(exc).__name__)
            self.info["fallback"] = f"Claude API unavailable ({type(exc).__name__})"
            return base

        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
        usage = getattr(response, "usage", None)

        problem = check_output(text, facts)
        if problem:
            self._log(user, kind, "rejected", started, detail=problem, usage=usage)
            self.info["fallback"] = f"Claude's wording was rejected ({problem})"
            return base

        self._log(user, kind, "ok", started, usage=usage)
        self.info = {"responder": "claude"}
        return text