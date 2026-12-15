"""Reuse the shared ledger/client while making retries bounded across restarts."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import threading

from pilot.client import HTTPTransport, ModelError
from pilot.config import canonical, digest
from research_pilots.common import TrackedClient
from coop_search.paired.wire import Counter


class TokenCounter:
    def __init__(self, config, live=False):
        self.path = config["path"]
        self.worker = None
        if live and not self.path:
            raise ValueError("Live runs require the receiving model's local tokenizer")
        if self.path:
            path = Path(self.path).resolve()
            self.worker = Counter(path, config["python"])
            self.identity = {"method": "local_tokenizer",
                             "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        else:
            self.identity = {"method": "fixture_utf8_bytes", "research_valid": False}

    def __enter__(self):
        if self.worker:
            self.worker.__enter__()
            self.identity["library"] = self.worker.version
        return self

    def count(self, text):
        return self.worker.count(text) if self.worker else len(text.encode("utf-8"))

    def __exit__(self, *args):
        if self.worker:
            self.worker.__exit__(*args)


class MockTransport:
    """Engineering fixture. Its decisions do not read the evaluator."""
    def __init__(self):
        self.count = 0

    def __call__(self, payload, context):
        self.count += 1
        packet = json.loads(payload["messages"][1]["content"])
        operation = context["operation"]
        if operation == "investigate":
            action = next(iter(packet["available_actions"]))
            body = {"action": action, "reason": "Fixture investigation"}
        elif operation == "summarize":
            evidence = packet["evidence"][0]
            ref = [evidence["id"]]
            body = {"blocks": [
                {"kind": "condition", "text": "Source command only.", "evidence_ids": ref},
                {"kind": "result", "text": "Read the measured result.", "evidence_ids": ref},
                {"kind": "other", "text": "Check behavior.", "evidence_ids": ref},
            ]}
        else:
            actions = packet["available_actions"]
            action = next(iter(actions), "stop")
            body = {"action": action, "reason": "Fixture choice; no capability inference",
                    "evidence_ids": []}
        content = canonical(body)
        return {"id": "fixture-" + digest([payload, context]), "model": "offline-fixture",
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"prompt_tokens": len(canonical(payload).encode()) // 3 + 1,
                          "completion_tokens": len(content.encode()) // 3 + 1}}


class Caller:
    def __init__(self, config, store, live=False, transport=None):
        self.config, self.store = config, store
        if live and (not config["pricing_verified"] or any(
                m["name"].startswith("SET_") for m in config["models"].values())):
            raise ValueError("Set and verify model names and prices before --live")
        self.transport = transport or (HTTPTransport(config["api"]) if live else MockTransport())
        self.lock = threading.RLock()

    def ask(self, logical, role, messages, stage, operation):
        key = digest(logical)
        with self.lock:
            old = self.store.get("answers", key)
            model = self.config["models"][role]
            payload = {"model": model["name"], "messages": messages,
                       "temperature": model["temperature"], "max_tokens": model["max_tokens"]}
            for option in ("enable_thinking", "thinking", "reasoning_effort"):
                if option in model:
                    payload[option] = model[option]
            request_key = digest({"logical_key": logical, "payload": payload})
            if old is not None:
                if old["request_key"] != request_key:
                    raise ValueError("Immutable request changed for existing logical key")
                return old
            previous = self.store.attempt_errors(request_key)
            maximum = 1 + self.config["api"]["max_retries"]
            cfg = deepcopy(self.config)
            if self.store.cached_response(request_key) is None:
                if any(error != "interrupted_before_settlement" and
                       not (error or "").startswith(("API connection", "HTTP 429", "HTTP 5"))
                       for error in previous):
                    raise ModelError("Previous non-retryable request failure; inspect retained receipt")
                if len(previous) >= maximum:
                    raise ModelError("Transport attempt limit reached across resumes")
                cfg["api"]["max_retries"] = maximum - len(previous) - 1
            client = TrackedClient(cfg, self.store, self.transport)
            raw = client.complete(role, messages, logical, stage, {"operation": operation})
            receipt = self.store.cached_response(request_key)
            try:
                if receipt["choices"][0].get("finish_reason") != "stop":
                    raise ValueError("Incomplete output")
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError("Expected JSON object")
                status, error = "ok", None
            except (KeyError, ValueError, TypeError) as exc:
                value, status, error = {}, "invalid_output", str(exc)
            answer = {"logical": logical, "request_key": request_key, "status": status,
                      "value": value, "error": error, "raw": raw}
            self.store.put_once("answers", key, answer)
            return answer
