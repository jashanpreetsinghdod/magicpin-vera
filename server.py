from __future__ import annotations

"""HTTP adapter implementing the judge_simulator /v1 contract using bot.compose."""

import json
import os
import re
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from bot import compose

STARTED = time.time()
LOCK = threading.RLock()
CONTEXTS: dict[tuple[str, str], dict[str, Any]] = {}
CONVERSATIONS: dict[str, dict[str, Any]] = {}
TEAM_NAME = os.environ.get("VERA_TEAM_NAME", "Jashan")
PORT = int(os.environ.get("PORT", "8080"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _response(handler: BaseHTTPRequestHandler, status: int, data: dict[str, Any]) -> None:
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


def _contains(text: str, terms: tuple[str, ...]) -> bool:
    lowered = text.casefold()
    return any(term in lowered for term in terms)


def _reply(conversation_id: str, merchant_id: str | None, customer_id: str | None,
           message: str, turn_number: int) -> dict[str, Any]:
    text = message.strip()
    with LOCK:
        state = CONVERSATIONS.setdefault(conversation_id, {
            "turns": [], "recent_inbound": [], "merchant_id": merchant_id,
            "customer_id": customer_id, "ended": False, "committed": False,
        })
        if merchant_id:
            state["merchant_id"] = merchant_id
        if customer_id:
            state["customer_id"] = customer_id
        state["turns"].append({"role": "merchant", "body": text, "turn": turn_number, "at": _utc_now()})
        if state["ended"]:
            return {"action": "end", "rationale": "Conversation already closed."}

        if _contains(text, ("stop", "unsubscribe", "don't message", "do not message", "not interested", "useless spam", "leave me alone")):
            state["ended"] = True
            return {"action": "end", "rationale": "Honored opt-out or clear rejection."}

        normalized = re.sub(r"\W+", " ", text.casefold()).strip()
        recent = state["recent_inbound"]
        recent.append(normalized)
        state["recent_inbound"] = recent[-5:]
        if len(recent) >= 3 and recent[-1] == recent[-2] == recent[-3]:
            state["ended"] = True
            return {"action": "end", "rationale": "Repeated identical inbound messages detected as an automated reply."}

        if _contains(text, ("yes", "let's do it", "lets do it", "go ahead", "proceed", "sign me up", "join magicpin", "ok do it", "okay do it")):
            state["committed"] = True
            reply = "Perfect — I’ll move this to the next step now. I’ll prepare the details for your review; no changes will be made without your confirmation."
            state["turns"].append({"role": "vera", "body": reply, "at": _utc_now()})
            return {"action": "send", "body": reply, "cta": "open_ended", "rationale": "Recognized explicit intent and switched to action mode."}

        if _contains(text, ("thank you for contacting", "team will respond shortly", "automated assistant", "auto reply", "out of office")):
            reply = "Thanks — I may have reached an automated inbox. I’ll pause here so I don’t add noise; the owner or manager can message when available."
            state["turns"].append({"role": "vera", "body": reply, "at": _utc_now()})
            return {"action": "send", "body": reply, "cta": "none", "rationale": "Acknowledged likely auto-reply and avoided repeated qualification."}

        if state["committed"]:
            reply = "I’m ready to help with the next step. Share the detail you’d like me to use, and I’ll prepare a draft for your review."
        else:
            reply = "Understood. I can pull together the relevant details and a practical next step. Would that be useful?"
        state["turns"].append({"role": "vera", "body": reply, "at": _utc_now()})
        return {"action": "send", "body": reply, "cta": "open_ended", "rationale": "Acknowledged the reply and kept the conversation on the original task."}


class Handler(BaseHTTPRequestHandler):
    server_version = "VeraChallenge/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("VERA_HTTP_LOG", "0") == "1":
            super().log_message(fmt, *args)

    def do_GET(self) -> None:
        if self.path == "/v1/healthz":
            counts: dict[str, int] = defaultdict(int)
            with LOCK:
                for scope, _ in CONTEXTS:
                    counts[scope] += 1
            _response(self, 200, {"status": "ok", "uptime_seconds": int(time.time() - STARTED), "contexts_loaded": dict(counts)})
        elif self.path == "/v1/metadata":
            _response(self, 200, {"team_name": TEAM_NAME, "team_members": [TEAM_NAME], "model": "deterministic-trigger-router", "approach": "context-grounded deterministic composer", "version": "1.0.0", "submitted_at": _utc_now()})
        else:
            _response(self, 404, {"error": "not_found"})

    def do_POST(self) -> None:
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size > 500_000:
                _response(self, 413, {"error": "payload_too_large"})
                return
            body = json.loads(self.rfile.read(size) or b"{}")
            if self.path == "/v1/context":
                self._context(body)
            elif self.path == "/v1/tick":
                self._tick(body)
            elif self.path == "/v1/reply":
                self._reply(body)
            else:
                _response(self, 404, {"error": "not_found"})
        except (json.JSONDecodeError, UnicodeDecodeError):
            _response(self, 400, {"error": "invalid_json"})
        except Exception as exc:
            _response(self, 500, {"error": "internal_error", "detail": str(exc)})

    def _context(self, data: dict[str, Any]) -> None:
        scope, cid = data.get("scope"), data.get("context_id")
        version, payload = data.get("version"), data.get("payload")
        if scope not in {"category", "merchant", "customer", "trigger"} or not isinstance(cid, str) or not isinstance(version, int) or not isinstance(payload, dict):
            _response(self, 400, {"accepted": False, "reason": "invalid_context"})
            return
        key = (scope, cid)
        with LOCK:
            current = CONTEXTS.get(key)
            if current and current["version"] >= version:
                _response(self, 200, {"accepted": False, "reason": "stale_version", "current_version": current["version"]})
                return
            CONTEXTS[key] = {"version": version, "payload": payload, "delivered_at": data.get("delivered_at")}
        _response(self, 200, {"accepted": True, "ack_id": f"ack_{cid}_v{version}", "stored_at": _utc_now()})

    def _tick(self, data: dict[str, Any]) -> None:
        trigger_ids = data.get("available_triggers")
        if not isinstance(trigger_ids, list):
            _response(self, 400, {"error": "available_triggers_must_be_list"})
            return
        actions: list[dict[str, Any]] = []
        with LOCK:
            for trigger_id in trigger_ids:
                trig_ctx = CONTEXTS.get(("trigger", str(trigger_id)))
                if not trig_ctx:
                    continue
                trigger = trig_ctx["payload"]
                merchant_id = trigger.get("merchant_id")
                merchant_ctx = CONTEXTS.get(("merchant", str(merchant_id)))
                if not merchant_ctx:
                    continue
                merchant = merchant_ctx["payload"]
                category_ctx = CONTEXTS.get(("category", str(merchant.get("category_slug"))))
                if not category_ctx:
                    continue
                customer_id = trigger.get("customer_id")
                customer_ctx = CONTEXTS.get(("customer", str(customer_id))) if customer_id else None
                customer = customer_ctx["payload"] if customer_ctx else None
                category = category_ctx["payload"]
                composed = compose(category, merchant, trigger, customer)
                conversation_id = f"conv_{merchant_id}_{trigger_id}"
                actions.append({
                    "conversation_id": conversation_id,
                    "merchant_id": merchant_id,
                    "customer_id": customer_id,
                    "send_as": composed["send_as"],
                    "trigger_id": trigger_id,
                    "template_name": "vera_contextual_v1",
                    "template_params": [merchant.get("identity", {}).get("name", ""), trigger.get("kind", ""), composed["body"]],
                    "body": composed["body"],
                    "cta": composed["cta"],
                    "suppression_key": composed["suppression_key"],
                    "rationale": composed["rationale"],
                })
                state = CONVERSATIONS.setdefault(conversation_id, {"turns": [], "recent_inbound": [], "ended": False, "committed": False})
                state.update({"merchant_id": merchant_id, "customer_id": customer_id, "trigger_id": trigger_id})
                state["turns"].append({"role": "vera", "body": composed["body"], "at": _utc_now()})
        _response(self, 200, {"actions": actions[:20]})

    def _reply(self, data: dict[str, Any]) -> None:
        required = ("conversation_id", "message")
        if any(not isinstance(data.get(key), str) for key in required):
            _response(self, 400, {"error": "conversation_id_and_message_required"})
            return
        result = _reply(data["conversation_id"], data.get("merchant_id"), data.get("customer_id"), data["message"], int(data.get("turn_number", 1)))
        _response(self, 200, result)


def main() -> None:
    server = ThreadingHTTPServer((os.environ.get("HOST", "127.0.0.1"), PORT), Handler)
    print(f"Vera simulator adapter listening on http://{server.server_address[0]}:{server.server_address[1]}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Vera adapter")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
