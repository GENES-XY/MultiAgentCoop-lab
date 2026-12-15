import json
import os
import threading
import time
import urllib.error
import urllib.request

from .config import canonical, digest
from .store import BudgetExceeded


class ModelError(RuntimeError):
    pass


class FatalModelError(ModelError):
    pass


class TransportError(ModelError):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


class HTTPTransport:
    def __init__(self, api):
        self.api = api
        self.secret = os.environ.get(api["key_env"], "")
        if not self.secret:
            raise ModelError(f"Set credential environment variable {api['key_env']}; do not put it in config")

    def __call__(self, payload, context):
        request = urllib.request.Request(
            self.api["base_url"].rstrip("/") + "/chat/completions",
            data=canonical(payload).encode(),
            headers={"Authorization": "Bearer " + self.secret, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.api["timeout_seconds"]) as response:
                body = response.read().decode("utf-8")
            # Keep raw JSON responses, but never persist the configured credential.
            return json.loads(body.replace(self.secret, "[REDACTED]"))
        except urllib.error.HTTPError as exc:
            raise TransportError(f"HTTP {exc.code} for model {payload['model']}; model/credentials are never auto-replaced",
                                 exc.code == 429 or exc.code >= 500) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise TransportError("API connection/timeout; billing status unknown", True) from None
        except (UnicodeError, ValueError):
            raise TransportError("Invalid API JSON response; billing status unknown") from None


class Client:
    def __init__(self, config, store, transport):
        self.config, self.store, self.transport = config, store, transport
        self.semaphore = threading.BoundedSemaphore(config["api"]["concurrency"])
        self.locks, self.guard = {}, threading.Lock()
        self.halted = threading.Event()

    def complete(self, role, messages, logical_key, stage, context=None):
        model = self.config["models"][role]
        payload = {"model": model["name"], "messages": messages,
                   "temperature": model["temperature"], "max_tokens": model["max_tokens"]}
        for option in ("enable_thinking", "thinking", "reasoning_effort"):
            if option in model:
                payload[option] = model[option]
        if role in {"judge", "proposer"}:
            payload["response_format"] = {"type": "json_object"}
        size = len(canonical(messages).encode("utf-8"))
        if size > self.config["api"]["max_input_bytes"]:
            raise ModelError("Input exceeds fixed byte limit; do not silently discard evidence")
        key = digest({"logical_key": logical_key, "payload": payload})
        with self.guard:
            lock = self.locks.setdefault(key, threading.Lock())
        with lock:
            cached = self.store.cached_response(key)
            if cached is not None:
                return self._content(cached)
            # UTF-8 byte count plus framing allowance is deliberately conservative.
            reserve = ((size + 2048) * model["input_price"] +
                       model["max_tokens"] * model["output_price"]) / 1_000_000
            for retry in range(self.config["api"]["max_retries"] + 1):
                with self.semaphore:
                    if self.halted.is_set() or self.store.get("marker", "billing_anomaly"):
                        raise FatalModelError("Dispatch stopped after a budget or fatal provider error")
                    try:
                        call_id = self.store.reserve(key, stage, role, payload, reserve)
                    except BudgetExceeded:
                        self.halted.set()
                        raise
                    try:
                        response = self.transport(payload, context or {})
                    except Exception as exc:
                        safe_error = str(exc) if isinstance(exc, TransportError) else type(exc).__name__
                        self.store.settle(call_id, error=safe_error)
                        if isinstance(exc, TransportError) and exc.retryable and retry < self.config["api"]["max_retries"]:
                            time.sleep(min(2 ** retry, 4))
                            continue
                        if isinstance(exc, TransportError) and not exc.retryable:
                            self.halted.set()
                            raise FatalModelError(safe_error) from None
                        raise ModelError(safe_error) from None
                    usage = (response.get("usage") or {}) if isinstance(response, dict) else {}
                    if not isinstance(usage, dict):
                        usage = {}
                    tokens = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
                    known = all(type(n) is int and n >= 0 for n in tokens)
                    charge = ((tokens[0] * model["input_price"] + tokens[1] * model["output_price"]) / 1_000_000) if known else None
                    try:
                        content = self._content(response)
                    except ModelError as exc:
                        self.store.settle(call_id, response=response, charge=charge, error=str(exc))
                        raise
                    self.store.settle(call_id, response=response, charge=charge)
                    if charge is not None and charge > reserve + 1e-9:
                        self.halted.set()
                        self.store.put_once("marker", "billing_anomaly", {"call_id": call_id})
                        raise FatalModelError("Provider usage exceeded reserved upper bound; stop and reconcile billing")
                    return content
        raise ModelError("No response")

    @staticmethod
    def _content(response):
        try:
            content = response["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError
            return content
        except (KeyError, IndexError, TypeError, ValueError):
            raise ModelError("Malformed completion; response retained, no free retry assumed") from None


def parse_json(text):
    try:
        result = json.loads(text)
    except ValueError:
        raise ModelError("Model output is not valid JSON") from None
    if not isinstance(result, dict):
        raise ModelError("Model output must be a JSON object")
    return result


class DemoTransport:
    """Deterministic synthetic responses. Does not contact or emulate model capability."""
    def __init__(self):
        self.count = 0
        self.requests = []
        self.lock = threading.Lock()

    def __call__(self, payload, context):
        with self.lock:
            self.count += 1
            self.requests.append(payload)
        operation = context.get("operation")
        if operation == "propose":
            quality = (context["index"] % 4) - 1
            content = canonical({"new_prompt": f"Synthetic policy DEMO_QUALITY={quality}; variant {context['tag']}. Check the specification.",
                                 "rationale": "Synthetic pipeline fixture, not a model recommendation."})
        elif operation == "judge":
            texts = context["options"]
            def quality(text):
                import re
                found = re.search(r"DEMO_QUALITY=(-?\d+)", text)
                return int(found[1]) if found else 0
            winner = "A" if quality(texts[0]) > quality(texts[1]) else "B"
            content = canonical({"choice": winner})
        elif operation == "solve":
            content = "def solve(x):\n    return x\n# SYNTHETIC_FIXTURE_ONLY"
        else:
            content = "{}" if "response_format" in payload else "OK"
        return {"id": "demo-" + digest([payload, context])[:16], "model": payload["model"],
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": len(canonical(payload).encode()) // 3 + 1,
                          "completion_tokens": len(content.encode()) // 3 + 1}}
