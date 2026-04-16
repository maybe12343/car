#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional
from urllib import error as urlerror
from urllib import request as urlrequest

import cv2
from flask import Flask, jsonify, request

app = Flask(__name__, static_folder="./html", static_url_path="/")

DRIVE_SCHEME = "http"
DRIVE_HOST = "192.168.50.142"
DRIVE_PORT = 7792
DRIVE_CMD_PATH = "/cmd"
DRIVE_HEALTH_PATH = "/health"
DRIVE_TIMEOUT = 2.0

RECORD_ROOT = (Path(__file__).parent / "records").resolve()
STREAM_SOURCES = {
    "rgb": "http://192.168.50.142:8080/stream?topic=/camera/rgb/image_raw",
    "depth": "http://192.168.50.142:8080/stream?topic=/camera/depth/image_colored",
    "yolo": "http://127.0.0.1:8081/yolo",
}
DEFAULT_FPS = 15
FOURCC = cv2.VideoWriter_fourcc(*"mp4v")

recordings: Dict[str, "StreamRecorder"] = {}
record_lock = threading.Lock()


class StreamRecorder:
    def __init__(self, name: str, source: str, out_dir: Path, fps: int = DEFAULT_FPS):
        self.name = name
        self.source = source
        self.out_dir = out_dir
        self.fps = fps
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.output_path: Optional[Path] = None
        self.last_error: Optional[str] = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return

        self.stop_event.clear()
        self.last_error = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)

    @property
    def is_running(self) -> bool:
        return self.thread is not None and self.thread.is_alive() and not self.stop_event.is_set()

    def snapshot(self) -> Dict[str, Any]:
        return {
            "running": self.is_running,
            "path": str(self.output_path) if self.output_path else None,
            "error": self.last_error,
        }

    def _run(self):
        cap = None
        writer = None
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            self.output_path = self.out_dir / f"{self.name}_{ts}.mp4"

            cap = cv2.VideoCapture(self.source, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(self.source)
            if not cap.isOpened():
                self.last_error = f"open stream failed: {self.source}"
                return

            ok, frame = cap.read()
            if not ok or frame is None:
                self.last_error = "unable to read first frame"
                return

            height, width = frame.shape[:2]
            writer = cv2.VideoWriter(str(self.output_path), FOURCC, self.fps, (width, height))
            if not writer.isOpened():
                self.last_error = "open writer failed"
                return

            writer.write(frame)

            while not self.stop_event.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.05)
                    continue
                writer.write(frame)
        except Exception as exc:  # pragma: no cover
            self.last_error = str(exc)
        finally:
            if writer is not None:
                writer.release()
            if cap is not None:
                cap.release()


@app.after_request
def add_cors_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


def build_driver_url(path: str) -> str:
    return f"{DRIVE_SCHEME}://{DRIVE_HOST}:{DRIVE_PORT}{path}"


def call_driver(path: str, method: str = "GET", payload: Any = None) -> Any:
    body = None
    headers = {}
    if payload is not None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urlrequest.Request(
        build_driver_url(path),
        data=body,
        headers=headers,
        method=method,
    )

    try:
        with urlrequest.urlopen(req, timeout=DRIVE_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            content_type = resp.headers.get("Content-Type", "")
    except urlerror.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"driver http {exc.code}: {detail or exc.reason}") from exc
    except urlerror.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError(f"driver request failed: {reason}") from exc

    if not raw:
        return {}

    if "application/json" in content_type.lower():
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"raw": raw}

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


def recordings_snapshot() -> Dict[str, Any]:
    with record_lock:
        return {name: rec.snapshot() for name, rec in recordings.items()}


def start_recording(stream: str):
    if stream not in STREAM_SOURCES:
        return False, f"unknown stream: {stream}", None

    with record_lock:
        existing = recordings.get(stream)
        if existing and existing.is_running:
            existing.stop()
            recordings.pop(stream, None)

        rec = StreamRecorder(
            name=stream,
            source=STREAM_SOURCES[stream],
            out_dir=RECORD_ROOT / stream,
            fps=DEFAULT_FPS,
        )
        recordings[stream] = rec
        rec.start()

    for _ in range(10):
        if rec.last_error:
            break
        if rec.output_path and rec.is_running:
            break
        time.sleep(0.1)

    if rec.last_error:
        return False, rec.last_error, rec.output_path
    return True, "started", rec.output_path


def stop_recording(stream: str):
    with record_lock:
        rec = recordings.get(stream)
        if rec is None or not rec.is_running:
            return False, "not recording", None
        rec.stop()
        recordings.pop(stream, None)
        return True, "stopped", rec.output_path


def record_all(action: str):
    action = action.lower()
    if action not in ("start", "stop"):
        return False, "unknown action", []

    results = []
    for stream in STREAM_SOURCES.keys():
        if action == "start":
            ok, msg, path = start_recording(stream)
        else:
            ok, msg, path = stop_recording(stream)
        results.append({
            "stream": stream,
            "ok": ok,
            "message": msg,
            "path": str(path) if path else None,
            "action": action,
        })

    overall_ok = all(item["ok"] for item in results)
    return overall_ok, action, results


@app.route("/")
def index():
    return app.send_static_file("index.html")


@app.route("/health", methods=["GET", "OPTIONS"])
def health():
    if request.method == "OPTIONS":
        return ("", 204)

    try:
        driver = call_driver(DRIVE_HEALTH_PATH, method="GET")
        return jsonify({
            "ok": True,
            "endpoint": build_driver_url(DRIVE_HEALTH_PATH),
            "driver": driver,
            "recordings": recordings_snapshot(),
            "streams": STREAM_SOURCES,
        })
    except Exception as exc:
        return jsonify({
            "ok": False,
            "endpoint": build_driver_url(DRIVE_HEALTH_PATH),
            "error": str(exc),
            "recordings": recordings_snapshot(),
            "streams": STREAM_SOURCES,
        }), 502


@app.route("/cmd", methods=["POST", "OPTIONS"])
def publish_cmd():
    if request.method == "OPTIONS":
        return ("", 204)

    payload = request.get_json(silent=True) or {}

    try:
        driver = call_driver(DRIVE_CMD_PATH, method="POST", payload=payload)
        return jsonify({
            "ok": True,
            "endpoint": build_driver_url(DRIVE_CMD_PATH),
            "payload": payload,
            "driver": driver,
        })
    except Exception as exc:
        return jsonify({
            "ok": False,
            "endpoint": build_driver_url(DRIVE_CMD_PATH),
            "payload": payload,
            "error": str(exc),
        }), 502


@app.route("/record/all/<action>", methods=["POST", "OPTIONS"])
def record_all_route(action: str):
    if request.method == "OPTIONS":
        return ("", 204)

    ok, message, results = record_all(action)
    status = 200 if ok else 400
    return jsonify({
        "ok": ok,
        "message": message,
        "results": results,
    }), status


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8090, debug=False, threaded=True)
