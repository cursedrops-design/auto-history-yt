"""Continuous-documentary visual/audio smoke test through the production visual renderer."""
import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
import base64

import cv2
import imageio_ffmpeg
import visual_engine
import archive_visual_sources

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output.mp4"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def run(command):
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def test_internet_archive_public_domain_video():
    class FakeResponse:
        def __init__(self, payload=None, content=b"", status_code=200):
            self.payload = payload or {}
            self.content = content
            self.status_code = status_code
            self.ok = 200 <= status_code < 300
            self.headers = {}

        def json(self):
            return self.payload

        def raise_for_status(self):
            if not self.ok:
                raise RuntimeError(f"HTTP {self.status_code}")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def iter_content(self, chunk_size):
            yield self.content

    video_bytes = b"archival-video-content" * 3000
    def fake_get(url, **kwargs):
        if "advancedsearch.php" in url:
            return FakeResponse({"response": {"docs": [{
                "identifier": "test-franklin-film",
                "title": "Franklin expedition public domain film",
                "licenseurl": "https://creativecommons.org/publicdomain/mark/1.0/",
            }]}})
        if "/metadata/test-franklin-film" in url:
            return FakeResponse({"files": [{
                "name": "franklin.mp4", "format": "MPEG4", "size": str(len(video_bytes))
            }]})
        if "/download/test-franklin-film/" in url:
            return FakeResponse(content=video_bytes)
        raise AssertionError(f"Unexpected Internet Archive URL: {url}")

    with tempfile.TemporaryDirectory(prefix="ia-video-test-") as temp_dir:
        registry = Path(temp_dir) / "used_visuals.json"
        output = Path(temp_dir) / "clip.mp4"
        original_path = visual_engine._commons_used_assets_path
        visual_engine._commons_used_assets_path = lambda _path: str(registry)
        try:
            with patch.object(visual_engine.requests, "get", side_effect=fake_get), \
                 patch.object(visual_engine, "run_cmd", side_effect=lambda command: Path(command[-1]).write_bytes(b"rendered-video")), \
                 patch.object(visual_engine, "is_valid_video", return_value=True):
                result = visual_engine.fetch_internet_archive_broll(
                    "Franklin expedition Arctic ship", 4.0, str(output)
                )
            if result != str(output) or not output.exists():
                raise SystemExit("Internet Archive public-domain video was not rendered.")
            stored = json.loads(registry.read_text(encoding="utf-8"))
            if not any("internet-archive:test-franklin-film" in title for title in stored["titles"]):
                raise SystemExit("Internet Archive source identity was not persisted for duplicate prevention.")
        finally:
            visual_engine._commons_used_assets_path = original_path
    print("[Internet Archive Test] Explicit public-domain video retrieval, render and source fingerprint passed.")


def test_archive_query_expansion_and_network_budgets():
    variants = archive_visual_sources._query_variants(
        "The Lost Franklin Arctic Expedition cinematic historical documentary scene",
        {"franklin", "arctic", "expedition"},
    )
    if len(variants) < 3 or not any("Franklin" in item for item in variants):
        raise SystemExit(f"Archive search did not expand meaningful subject queries: {variants!r}")
    if archive_visual_sources.SEARCH_TIMEOUT[0] < 5 or archive_visual_sources.DOWNLOAD_TIMEOUT[1] < 12:
        raise SystemExit("Archive network timeouts are too short for normal public-archive latency.")
    print("[Archive Search Test] Expanded subject queries and realistic bounded network timeouts passed.")


def test_ai_horde_model_discovery():
    selected = visual_engine._select_ai_horde_models([
        {"name": "Flux.1-Schnell fp8 (Compact)", "count": 2},
        {"name": "flux.1-schnell (new worker build)", "count": 1},
        {"name": "Z-Image-Turbo", "count": 1},
        {"name": "Unknown commercial model", "count": 99},
        {"name": "Flux.1-Schnell offline", "count": 0},
        {"name": "", "count": 4},
    ])
    expected = [
        "Flux.1-Schnell fp8 (Compact)",
        "flux.1-schnell (new worker build)",
        "Z-Image-Turbo",
    ]
    if selected != expected:
        raise SystemExit(f"AI Horde model discovery regression: {selected!r}")
    wrapped = visual_engine._select_ai_horde_models({"models": [{"name": "Z-Image-Turbo", "count": 1}]})
    if wrapped != ["Z-Image-Turbo"]:
        raise SystemExit(f"AI Horde wrapped model response regression: {wrapped!r}")
    print("[AI Horde Test] Case-insensitive approved model discovery and online-worker filtering passed.")


def test_ai_horde_400_circuit_breaker():
    class ModelResponse:
        status_code = 200
        ok = True
        def json(self):
            return [{"name": "Z-Image-Turbo", "count": 1}]

    class BadRequest:
        status_code = 400
        headers = {}
        text = '{"message":"Input payload validation failed","field":"params"}'

    old_count = visual_engine._AI_HORDE_CONSECUTIVE_400S
    old_disabled = visual_engine._AI_HORDE_DISABLED_FOR_RUN
    visual_engine._AI_HORDE_CONSECUTIVE_400S = 0
    visual_engine._AI_HORDE_DISABLED_FOR_RUN = False
    try:
        import io
        from contextlib import redirect_stdout
        output = io.StringIO()
        # The production renderer now skips Horde when no key is configured.
        # Supply a fake key here so this unit test reaches the mocked HTTP 400 path.
        with patch.dict(os.environ, {"AI_HORDE_API_KEY": "test-key"}):
            with patch.object(visual_engine.requests, "get", return_value=ModelResponse()) as get:
                with patch.object(visual_engine.requests, "post", return_value=BadRequest()) as post:
                    with redirect_stdout(output):
                        for _ in range(3):
                            visual_engine._generate_ai_horde_image("test scene", "unused.mp4", {}, max_attempts=1)
                        # Fourth request must be short-circuited before model discovery or submit.
                        visual_engine._generate_ai_horde_image("another scene", "unused.mp4", {}, max_attempts=1)
        if post.call_count != 3 or get.call_count != 3:
            raise SystemExit(
                f"AI Horde circuit breaker did not stop provider calls: GET={get.call_count}, POST={post.call_count}"
            )
        if "Input payload validation failed" not in output.getvalue():
            raise SystemExit("AI Horde HTTP 400 raw response body was not logged.")
        if not visual_engine._AI_HORDE_DISABLED_FOR_RUN:
            raise SystemExit("AI Horde circuit breaker did not remain open for the run.")
    finally:
        visual_engine._AI_HORDE_CONSECUTIVE_400S = old_count
        visual_engine._AI_HORDE_DISABLED_FOR_RUN = old_disabled
    print("[AI Horde Test] Three consecutive HTTP 400s log raw response and open run-level circuit breaker.")


def test_ai_horde_queue_wait_and_result():
    class FakeResponse:
        def __init__(self, payload, status_code=200):
            self.payload = payload
            self.status_code = status_code
            self.ok = 200 <= status_code < 300
            self.headers = {}

        def json(self):
            return self.payload

        def raise_for_status(self):
            if not self.ok:
                raise RuntimeError(f"HTTP {self.status_code}")

    image_bytes = b"\\x89PNG\\r\\n\\x1a\\n" + (b"fresh-ai-image" * 1100)
    image_data = "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
    responses = [
        FakeResponse([{"name": "Z-Image-Turbo", "count": 1}]),
        # A high queue estimate is not proof that an otherwise possible job
        # cannot finish. The renderer must keep polling within its hard deadline.
        FakeResponse({"done": False, "faulted": False, "is_possible": True, "wait_time": 240}),
        FakeResponse({"done": True, "faulted": False, "is_possible": True}),
        FakeResponse({"generations": [{"img": image_data, "worker_name": "test-worker", "model": "Z-Image-Turbo"}]}),
    ]
    captured = {}

    def fake_submit(url, headers=None, json=None, timeout=None):
        captured.update(json or {})
        return FakeResponse({"id": "test-request"}, 202)

    # Use a fake credential so the test exercises the mocked provider lifecycle;
    # production still skips Horde when no real key is configured.
    with patch.dict(os.environ, {"AI_HORDE_API_KEY": "test-key"}):
        with patch.object(visual_engine.requests, "get", side_effect=responses), patch.object(visual_engine.requests, "post", side_effect=fake_submit), patch.object(visual_engine.time, "sleep", return_value=None), patch.object(visual_engine, "_is_near_duplicate_image", return_value=False):
            result = visual_engine._generate_ai_horde_image("test historical scene", "unused.mp4", {})
    if captured.get("slow_workers") is not True or captured.get("allow_downgrade") is not True:
        raise SystemExit("AI Horde anonymous request must allow slow workers and free-tier downgrade.")
    if "###" not in str(captured.get("prompt") or ""):
        raise SystemExit("AI Horde negative prompt must use the documented prompt separator.")
    if "negative_prompt" in (captured.get("params") or {}):
        raise SystemExit("AI Horde must not receive an unsupported negative_prompt params field.")
    if result != image_bytes:
        raise SystemExit("AI Horde queue lifecycle regression: did not retrieve completed image.")
    params = captured.get("params") or {}
    if (params.get("width"), params.get("height"), params.get("steps")) != (768, 448, 16):
        raise SystemExit(f"AI Horde must use the faster 16:9 generation profile: {params!r}")
    print("[AI Horde Test] Long-but-possible queue is polled to completion and image is retrieved.")


def main():
    test_ai_horde_model_discovery()
    test_ai_horde_400_circuit_breaker()
    test_internet_archive_public_domain_video()
    test_ai_horde_queue_wait_and_result()
    # Force offline mode so this proof specifically exercises the bundled
    # repository fallback rather than depending on archive uptime or API keys.
    visual_engine.fetch_free_historical_image = lambda *args, **kwargs: None
    visual_engine._generate_ai_horde_image = lambda *args, **kwargs: None
    visual_engine.run_cmd = lambda command: run([FFMPEG if command[0] == "ffmpeg" else command[0], *command[1:]])
    scenes = [
        ("Antikythera mechanism artifact", "archive_artifact"),
        ("Bronze age ancient city ruins", "ancient_city"),
        ("Sea peoples maritime expedition", "maritime_expedition"),
    ]
    with tempfile.TemporaryDirectory(prefix="history-smoke-") as temp_dir:
        temp = Path(temp_dir)
        # Isolate the persistent cross-run registry so CI proves fresh local
        # fallback rendering without inheriting production history from main.
        registry_path = temp / "used_commons_visuals.json"
        visual_engine._commons_used_assets_path = lambda _video_path: str(registry_path)
        # Missing coordinates must skip map rendering cleanly; the documentary's
        # following visual path is then supplied by the bundled fallback pack.
        missing_map = visual_engine.render_map_animation([], 2.5, str(temp / "missing_map.mp4"))
        if missing_map is not None:
            raise SystemExit("MAP renderer unexpectedly invented a route without verified coordinates.")
        print("[Map Fallback] Missing route coordinates skipped safely; historical visual fallback follows.")
        segments = []
        for index, (prompt, label) in enumerate(scenes, start=1):
            visual = temp / f"visual_{index}.mp4"
            muxed = temp / f"segment_{index}.mp4"
            if index == len(scenes):
                rendered = visual_engine.render_illustrated_2d_animation(prompt, 2.5, str(visual))
                renderer_label = "offline illustrated 2D fallback"
            else:
                rendered = visual_engine.generate_25d_parallax_vfx(prompt, 2.5, str(visual))
                renderer_label = "historical still with camera movement"
            if not rendered or not visual_engine.is_valid_video(rendered):
                raise SystemExit(f"Production {renderer_label} failed local fallback scene: {label}")
            run([
                FFMPEG, "-y", "-i", str(visual),
                "-f", "lavfi", "-i", f"sine=frequency={390 + index * 70}:sample_rate=44100",
                "-t", "2.5", "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "96k", "-shortest", str(muxed),
            ])
            segments.append(muxed)
            print(f"[Smoke Visual] {label}: {renderer_label} passed.")
        concat = temp / "concat.txt"
        concat.write_text("".join(f"file '{p.as_posix()}'\n" for p in segments), encoding="utf-8")
        if OUTPUT.exists():
            OUTPUT.unlink()
        run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(OUTPUT)])

    if not OUTPUT.is_file() or OUTPUT.stat().st_size <= 0:
        raise SystemExit("Smoke test failed: output.mp4 is missing or empty.")
    capture = cv2.VideoCapture(str(OUTPUT))
    frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = capture.get(cv2.CAP_PROP_FPS)
    decoded, first_frame = capture.read()
    capture.release()
    if not decoded or first_frame is None or frames <= 0 or (width, height) != (1920, 1080):
        raise SystemExit(f"Smoke test failed: invalid decoded video proof ({width}x{height}, {frames} frames).")
    size = OUTPUT.stat().st_size
    summary = (
        "## Continuous-documentary production-renderer smoke test\n"
        f"- Result: PASS\n- Output: output.mp4\n- Size: {size:,} bytes\n"
        f"- Video: {width}x{height} at {fps:.2f} fps\n"
        f"- Decoded frame count: **{frames:,}**\n"
        "- Scope: three continuous-documentary visual segments rendered through visual_engine's bundled offline fallback, "
        "audio-muxed and concatenated. AI-provider/TTS/YouTube OAuth are not exercised by this CI smoke.\n"
    )
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(summary)
    print(summary)


if __name__ == "__main__":
    main()
