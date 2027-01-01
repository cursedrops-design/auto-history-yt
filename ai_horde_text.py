"""Bounded free AI Horde text-generation fallback.

AI Horde is volunteer-worker infrastructure: requests may remain queued. This
client submits one JSON-generation job, waits only for the configured short
budget, and cancels unfinished work rather than stalling the documentary.
"""
import os
import time

BASE_URL = "https://aihorde.net/api"
ANONYMOUS_API_KEY = "0000000000"


def generate_horde_text(prompt, timeout_seconds=3):
    """Return a Horde generation string or raise a concise availability error.

    A registered AI_HORDE_API_KEY gets better queue priority. Without one, use
    the service's documented anonymous key so the free fallback is not silently
    disabled by an unset GitHub secret.
    """
    api_key = os.environ.get("AI_HORDE_API_KEY", "").strip() or ANONYMOUS_API_KEY

    import requests

    budget = max(1.0, min(float(timeout_seconds), 3.0))
    deadline = time.monotonic() + budget
    headers = {
        "apikey": api_key,
        "Client-Agent": "auto-history-yt:1.0:github-actions",
        "Content-Type": "application/json",
    }
    prompt_text = str(prompt or "")
    if len(prompt_text) > 4800:
        prompt_text = prompt_text[:4100] + "\n\n[Context compacted for free Horde limits.]\n\n" + prompt_text[-600:]
    payload = {
        "prompt": (
            "Return exactly one complete valid JSON object. No markdown or commentary.\n\n"
            + prompt_text
        ),
        "params": {
            "max_context_length": 4096,
            "max_length": 512,
            "temperature": 0.15,
            "top_p": 0.9,
            "rep_pen": 1.05,
        },
        "trusted_workers": False,
        "slow_workers": False,
        "allow_downgrade": True,
        "dry_run": False,
    }

    def request_timeout(max_request_seconds=0.75):
        # Reserve most of the 3-second wall-clock budget for worker polling.
        # The submit request must not consume the entire budget before a worker
        # can be checked. Connect + read stays within both limits.
        remaining = deadline - time.monotonic()
        request_budget = min(remaining, float(max_request_seconds))
        if request_budget <= 0.05:
            raise TimeoutError("AI Horde exceeded the 3-second generation budget.")
        connect_timeout = min(0.35, request_budget / 3.0)
        read_timeout = max(0.05, request_budget - connect_timeout)
        return (connect_timeout, read_timeout)

    request_id = None
    terminal = False
    try:
        response = requests.post(
            f"{BASE_URL}/v2/generate/text/async",
            headers=headers,
            json=payload,
            timeout=request_timeout(1.2),
        )
        if response.status_code not in (200, 202):
            raise RuntimeError(
                f"AI Horde submit failed (HTTP {response.status_code}): "
                f"{(response.text or '')[:300]}"
            )
        request_id = response.json().get("id")
        if not request_id:
            raise RuntimeError("AI Horde accepted no request ID.")

        while time.monotonic() < deadline:
            status = requests.get(
                f"{BASE_URL}/v2/generate/text/status/{request_id}",
                headers={"Client-Agent": headers["Client-Agent"]},
                timeout=request_timeout(0.65),
            )
            if not status.ok:
                raise RuntimeError(f"AI Horde status failed (HTTP {status.status_code}).")
            result = status.json()
            if result.get("faulted"):
                raise RuntimeError("AI Horde worker faulted the text-generation request.")
            if result.get("done"):
                terminal = True
                generations = result.get("generations") or []
                for generation in generations:
                    if not isinstance(generation, dict):
                        continue
                    generated_text = str(generation.get("text") or "").strip()
                    if generated_text and generation.get("state", "ok") == "ok":
                        print(
                            "[AI Fallback] AI Horde text generation succeeded via "
                            f"{generation.get('model', 'volunteer worker')}."
                        )
                        return generated_text
                raise RuntimeError("AI Horde completed without a usable text generation.")
            time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
        raise TimeoutError("AI Horde worker queue exceeded the 3-second generation budget.")
    finally:
        if request_id and not terminal:
            try:
                requests.delete(
                    f"{BASE_URL}/v2/generate/text/status/{request_id}",
                    headers={"Client-Agent": headers["Client-Agent"]},
                    timeout=(1, 1),
                )
            except Exception:
                pass
