"""Model provider: any OpenAI-compatible chat API, or MOCK=1 for offline runs.

MOCK mode never touches the network. For each call it first looks for a recorded
reply (runs/<pack>/recordings.json) whose prompt hash matches; if there is none it
falls back to the pack's deterministic templates. Live mode records every reply so
the next MOCK run reproduces the canonical live run exactly.
"""
import fcntl
import hashlib
import json
import math
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid


class BudgetExceeded(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: the API key must only go to the host that was configured."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _check_base_url(base):
    u = urllib.parse.urlparse(base)
    if u.scheme == "https" or (u.scheme == "http" and u.hostname in _LOCAL_HOSTS):
        return
    raise SystemExit("MODEL_BASE_URL must use https (plain http is allowed only for localhost); the API key is sent to it.")


class Provider:
    def __init__(self, run_dir, mock):
        self.mock = mock
        self.run_dir = run_dir
        self.base = os.environ.get("MODEL_BASE_URL", "").rstrip("/")
        self.model = os.environ.get("MODEL_NAME", "") if not mock else "mock"
        self._key = os.environ.get("MODEL_API_KEY", "")
        self.price_in = float(os.environ.get("MODEL_PRICE_IN_PER_M", "0.30"))
        self.price_out = float(os.environ.get("MODEL_PRICE_OUT_PER_M", "2.50"))
        self.cap = float(os.environ.get("MAX_SPEND_USD", "5"))
        if not (math.isfinite(self.cap) and self.cap > 0):
            raise SystemExit("MAX_SPEND_USD must be a positive number (got %r)." % os.environ.get("MAX_SPEND_USD"))
        self.run_id = uuid.uuid4().hex[:12]
        self.started_at = None
        self.pack = os.path.basename(os.path.normpath(run_dir))
        self.per_call_reserve = 0.01  # never start a call within 1 cent of the cap
        self.ledger_path = os.path.join(os.path.dirname(os.path.normpath(run_dir)), "spend_ledger.json")
        self.rec_path = os.path.join(run_dir, "recordings.json")
        self.recordings = {}
        if os.path.exists(self.rec_path):
            with open(self.rec_path, encoding="utf-8") as fh:
                self.recordings = json.load(fh)
        self.recorded_model = self.recordings.get("_meta", {}).get("model", "")
        self.new_recordings = {}
        self.lock = threading.Lock()
        self.calls = 0
        self.replayed = 0
        self.templated = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost = 0.0
        if not mock and not (self.base and self.model and self._key):
            raise SystemExit(
                "Live mode needs MODEL_BASE_URL, MODEL_NAME and MODEL_API_KEY. "
                "Run with MOCK=1 to use recorded/template outputs offline."
            )
        if not mock:
            _check_base_url(self.base)

    # ledger -------------------------------------------------------------
    def ledger(self):
        if not os.path.exists(self.ledger_path):
            return {"total_usd": 0.0, "cap_usd": self.cap, "runs": []}
        with open(self.ledger_path, encoding="utf-8") as fh:
            return json.load(fh)

    def ledger_total(self, exclude_run=None):
        """Spend recorded in the ledger, optionally leaving out this run's own (partial) entry."""
        runs = self.ledger().get("runs", [])
        return float(sum(r.get("usd", 0.0) for r in runs if not (exclude_run and r.get("run_id") == exclude_run)))

    def _write_ledger_entry(self):
        """Upsert this run's entry in the ledger under a file lock, with an atomic replace.

        Called after every live call, so a killed run or two parallel runs still count."""
        os.makedirs(os.path.dirname(self.ledger_path), exist_ok=True)
        with open(self.ledger_path + ".lock", "w") as lock_fh:
            fcntl.flock(lock_fh, fcntl.LOCK_EX)
            data = self.ledger()
            runs = [r for r in data.get("runs", []) if r.get("run_id") != self.run_id]
            runs.append(
                {
                    "run_id": self.run_id,
                    "pack": self.pack,
                    "started_at": self.started_at,
                    "model": self.model,
                    "calls": self.calls,
                    "tokens_in": self.tokens_in,
                    "tokens_out": self.tokens_out,
                    "usd": round(self.cost, 6),
                }
            )
            data["runs"] = runs
            data["total_usd"] = round(sum(r.get("usd", 0.0) for r in runs), 6)
            data["cap_usd"] = self.cap
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.ledger_path), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp, self.ledger_path)
        return data["total_usd"]

    def commit_ledger(self, pack, started_at):
        if self.mock or self.calls == 0:
            return self.ledger_total()
        self.pack, self.started_at = pack, started_at
        with self.lock:
            return self._write_ledger_entry()

    def save_recordings(self, started_at):
        if self.mock or not self.new_recordings:
            return
        os.makedirs(self.run_dir, exist_ok=True)
        out = dict(self.new_recordings)
        out["_meta"] = {"model": self.model, "recorded_at": started_at, "calls": self.calls}
        with open(self.rec_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1, sort_keys=True)

    # calls --------------------------------------------------------------
    _gate = threading.Lock()
    _last_call = [0.0]

    def _throttle(self):
        """Space calls at least MODEL_MIN_INTERVAL_S apart (free tiers have low request-per-minute limits)."""
        gap = float(os.environ.get("MODEL_MIN_INTERVAL_S", "0") or 0)
        if gap <= 0:
            return
        with Provider._gate:
            wait = Provider._last_call[0] + gap - time.time()
            if wait > 0:
                time.sleep(wait)
            Provider._last_call[0] = time.time()

    def ask(self, key, messages, fallback):
        """Return (text, source) where source is live, replay or template."""
        h = hashlib.sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest()[:16]
        if self.mock:
            rec = self.recordings.get(key)
            with self.lock:
                if rec and rec.get("hash") == h:
                    self.replayed += 1
                    return rec["text"], "replay"
                self.templated += 1
            return fallback(), "template"
        with self.lock:
            if self.ledger_total(exclude_run=self.run_id) + self.cost + self.per_call_reserve > self.cap:
                raise BudgetExceeded("spend cap $%.2f reached" % self.cap)
        body = json.dumps({"model": self.model, "messages": messages, "temperature": 0.2}).encode()
        req = urllib.request.Request(
            self.base + "/chat/completions",
            data=body,
            headers={"Authorization": "Bearer " + self._key, "Content-Type": "application/json"},
        )
        last = None
        data = None
        for attempt in range(7):
            self._throttle()
            try:
                with _OPENER.open(req, timeout=90) as resp:
                    data = json.load(resp)
                break
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code < 500 and exc.code != 429:
                    raise RuntimeError("model API returned HTTP %s" % exc.code) from None
                wait = min(60, 5 * 2 ** attempt)
                try:
                    wait = max(wait, int(exc.headers.get("Retry-After", 0)))
                except (TypeError, ValueError):
                    pass
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last = exc
                wait = min(60, 5 * 2 ** attempt)
            time.sleep(wait)
        if data is None:
            raise RuntimeError("model call failed after retries: %s" % last)
        text = data["choices"][0]["message"].get("content") or ""
        usage = data.get("usage") or {}
        tin = int(usage.get("prompt_tokens", 0))
        tout = max(int(usage.get("completion_tokens", 0)), int(usage.get("total_tokens", 0)) - tin)
        with self.lock:
            self.calls += 1
            self.tokens_in += tin
            self.tokens_out += tout  # includes any hidden thinking tokens
            self.cost += tin / 1e6 * self.price_in + tout / 1e6 * self.price_out
            self.new_recordings[key] = {"hash": h, "text": text}
            if self.started_at is None:
                self.started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            self._write_ledger_entry()
        return text, "live"
