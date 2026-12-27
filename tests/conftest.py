"""Shared fixtures: the exchange-rate APIs faked at requests.get, and the
real OpenAI / Anthropic SDKs with only their HTTP transport faked."""
import importlib
import json
import os

import pytest

# config.py reads the environment when it is imported, so set it first.
for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "EXCHANGE_RATE_API_KEY", "FLASK_DEBUG"):
    os.environ.pop(key, None)
os.environ["AI_PROVIDER"] = "openai"

import requests  # noqa: E402

import app as app_module  # noqa: E402
from config import Config  # noqa: E402
from services import currency_service as currency_module  # noqa: E402


class FakeResponse:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


@pytest.fixture()
def rates(monkeypatch):
    """Fake Frankfurter / ExchangeRate-API. rates.calls records (url, params)."""
    class Rates:
        calls = []
        live = {"EUR": 0.9, "GBP": 0.8, "JPY": 150.0}
        fail = False

    def fake_get(url, params=None, timeout=None):
        Rates.calls.append((url, params))
        if Rates.fail:
            raise requests.ConnectionError("network down")
        if url.endswith("/currencies"):
            return FakeResponse({"USD": "US Dollar", "EUR": "Euro"})
        if url.endswith("/latest"):
            return FakeResponse({"rates": {params["to"]: Rates.live[params["to"]]}})
        if "/pair/" in url:
            return FakeResponse({"result": "success", "conversion_rate": Rates.live[url.rsplit("/", 1)[-1]]})
        if ".." in url:
            return FakeResponse({"rates": {"2026-12-01": {params["to"]: 0.90}, "2026-12-02": {params["to"]: 0.92}}})
        raise AssertionError(f"unexpected request to {url}")

    monkeypatch.setattr(currency_module.requests, "get", fake_get)
    monkeypatch.setattr(app_module.currency_service, "_cache", {})
    monkeypatch.setattr(app_module.currency_service, "api_key", "")
    monkeypatch.setattr(app_module, "_ai_service", None)
    return Rates


@pytest.fixture()
def client(rates):
    return app_module.app.test_client()


def chat_completion(text):
    return {"id": "c1", "object": "chat.completion", "created": 0, "model": "gpt-4o-mini",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}}


def claude_reply(text, stop_reason="end_turn"):
    content = [{"type": "thinking", "thinking": "", "signature": "sig"}]
    if text:
        content.append({"type": "text", "text": text})
    return {"id": "m1", "type": "message", "role": "assistant", "model": "claude-sonnet-5", "content": content,
            "stop_reason": stop_reason, "stop_sequence": None, "usage": {"input_tokens": 5, "output_tokens": 50}}


@pytest.fixture()
def ai(monkeypatch):
    """ai.use("openai" | "claude"); ai.reply = (status, json); ai.requests has each body."""
    class AI:
        requests = []
        reply = None

        @staticmethod
        def use(provider):
            monkeypatch.setattr(Config, "AI_PROVIDER", provider)
            monkeypatch.setattr(Config, "OPENAI_API_KEY", "sk-test" if provider == "openai" else "")
            monkeypatch.setattr(Config, "ANTHROPIC_API_KEY", "sk-ant-test" if provider == "claude" else "")
            monkeypatch.setattr(app_module, "_ai_service", None)

    for name in ("httpx", "httpx2"):
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue

        def handle_request(self, request, _response=module.Response):
            AI.requests.append(json.loads(request.content or b"{}"))
            status, body = AI.reply
            return _response(status, json=body)

        monkeypatch.setattr(module.HTTPTransport, "handle_request", handle_request)
    return AI
