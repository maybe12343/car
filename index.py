#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import time
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional

import cv2
from flask import Flask, jsonify, request
import paho.mqtt.client as mqtt

app = Flask(__name__, static_folder="./html", static_url_path="/")


@app.after_request
def add_cors_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


# =========================
# 配置区
# =========================
MQTT_BROKER = "192.168.50.2"      # MQTT服务器地址
MQTT_PORT = 1883                   # MQTT端口
MQTT_USERNAME = None               # 例如 "admin"
MQTT_PASSWORD = None               # 例如 "123456"
MQTT_KEEPALIVE = 60
MQTT_CMD_TOPIC = "cmd"            # 控制指令发布主题


# 订阅全部主题，前端再按 topic 读取最新值
MQTT_TOPICS = [
    ("#", 0),
]

MAX_HISTORY = 200


# =========================
# 录制配置
# =========================
RECORD_ROOT = (Path(__file__).parent / "records").resolve()
STREAM_SOURCES = {
    "rgb": "http://192.168.50.2:8080/stream?topic=/camera/rgb/image_raw",
    "depth": "http://192.168.50.2:8080/stream?topic=/camera/depth/image_web",
    "yolo": "http://127.0.0.1:8081/yolo",
}
DEFAULT_FPS = 15
FOURCC = cv2.VideoWriter_fourcc(*"mp4v")
recordings: Dict[str, "StreamRecorder"] = {}
record_lock = threading.Lock()


class StreamRecorder:
    """Background recorder for a single HTTP video stream."""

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
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)

    @property
    def is_running(self) -> bool:
        return self.thread is not None and self.thread.is_alive() and not self.stop_event.is_set()

    def _run(self):
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]  # 精确到毫秒，避免重名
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
                cap.release()
                return

            height, width = frame.shape[:2]
            writer = cv2.VideoWriter(str(self.output_path), FOURCC, self.fps, (width, height))
            if not writer.isOpened():
                self.last_error = "open writer failed"
                cap.release()
                return

            writer.write(frame)

            while not self.stop_event.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    # brief wait then retry
                    time.sleep(0.05)
                    continue
                writer.write(frame)

            writer.release()
            cap.release()
        except Exception as exc:  # pragma: no cover
            self.last_error = str(exc)


# =========================
# 全局数据区
# =========================
latest_messages: Dict[str, Dict[str, Any]] = {}
message_history = deque(maxlen=MAX_HISTORY)

mqtt_status = {
    "connected": False,
    "broker": MQTT_BROKER,
    "port": MQTT_PORT,
    "last_connect_time": None,
    "last_message_time": None,
}

# 全局 MQTT 客户端实例（__main__ 中赋值），供 /cmd 路由复用
mqtt_client: Optional[mqtt.Client] = None

data_lock = threading.Lock()


def try_parse_payload(payload_bytes: bytes):
    """尽量把 payload 转成可读文本，并尝试解析 JSON。"""
    try:
        text = payload_bytes.decode("utf-8", errors="replace")
    except Exception:
        return {
            "raw_text": str(payload_bytes),
            "json": None,
        }

    try:
        parsed_json = json.loads(text)
    except Exception:
        parsed_json = None

    return {
        "raw_text": text,
        "json": parsed_json,
    }


# =========================
# MQTT 回调
# =========================
def on_connect(client, userdata, flags, rc):
    if rc == 0:
        print("[MQTT] Connected successfully.")
        with data_lock:
            mqtt_status["connected"] = True
            mqtt_status["last_connect_time"] = time.time()

        for topic, qos in MQTT_TOPICS:
            client.subscribe(topic, qos=qos)
            print(f"[MQTT] Subscribed to: {topic} (qos={qos})")
    else:
        print(f"[MQTT] Connect failed, rc={rc}")
        with data_lock:
            mqtt_status["connected"] = False


def on_disconnect(client, userdata, rc):
    print(f"[MQTT] Disconnected, rc={rc}")
    with data_lock:
        mqtt_status["connected"] = False


def on_message(client, userdata, msg):
    parsed = try_parse_payload(msg.payload)

    record = {
        "topic": msg.topic,
        "qos": msg.qos,
        "retain": msg.retain,
        "timestamp": time.time(),
        "payload_text": parsed["raw_text"],
        "payload_json": parsed["json"],
    }

    with data_lock:
        latest_messages[msg.topic] = record
        message_history.append(record)
        mqtt_status["last_message_time"] = record["timestamp"]


# =========================
# Recording helpers
# =========================
def start_recording(stream: str):
    if stream not in STREAM_SOURCES:
        return False, f"unknown stream: {stream}", None
    with record_lock:
        existing = recordings.get(stream)
        if existing and existing.is_running:
            # Stop current recording and start a fresh file to avoid collision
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

    # give the thread a moment to fail fast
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
    """Start/stop recording for all configured streams."""
    action = action.lower()
    results = []
    if action not in ("start", "stop"):
        return False, "unknown action", []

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

    overall_ok = all(r["ok"] for r in results)
    return overall_ok, "started" if action == "start" else "stopped", results


# =========================
# 启动 MQTT 客户端
# =========================
def start_mqtt():
    client = mqtt.Client()

    if MQTT_USERNAME is not None and MQTT_PASSWORD is not None:
        client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=10)

    print(f"[MQTT] Connecting to {MQTT_BROKER}:{MQTT_PORT} ...")
    client.connect(MQTT_BROKER, MQTT_PORT, MQTT_KEEPALIVE)
    client.loop_start()
    return client


# =========================
# Flask HTTP 接口
# =========================
@app.route("/")
def index():
    # 根路径直接返回页面，而不是 JSON 说明，避免前端和页面不同源。
    return app.send_static_file("index.html")


@app.route("/health")
def health():
    with data_lock:
        return jsonify({
            "ok": True,
            "mqtt_status": mqtt_status,
            "topic_count": len(latest_messages),
            "history_size": len(message_history),
        })


@app.route("/mqtt/topics")
def mqtt_topics():
    with data_lock:
        topics = list(latest_messages.keys())
    return jsonify({
        "count": len(topics),
        "topics": topics,
    })


@app.route("/mqtt/latest")
def mqtt_latest():
    topic = request.args.get("topic")

    with data_lock:
        if topic:
            if topic not in latest_messages:
                return jsonify({
                    "ok": False,
                    "error": f"No message found for topic: {topic}",
                }), 404

            return jsonify({
                "ok": True,
                "data": latest_messages[topic],
            })

        return jsonify({
            "ok": True,
            "count": len(latest_messages),
            "data": latest_messages,
        })


@app.route("/mqtt/history")
def mqtt_history():
    limit = request.args.get("limit", default=20, type=int)
    topic = request.args.get("topic")

    with data_lock:
        records = list(message_history)

    if topic:
        records = [r for r in records if r["topic"] == topic]

    if limit > 0:
        records = records[-limit:]

    return jsonify({
        "ok": True,
        "count": len(records),
        "data": records,
    })


@app.route("/record/<stream>/<action>", methods=["POST"])
def record(stream, action):
    stream = stream.lower()
    action = action.lower()
    if stream not in STREAM_SOURCES:
        return jsonify({"ok": False, "error": f"unknown stream: {stream}"}), 404

    if action == "start":
        ok, msg, path = start_recording(stream)
    elif action == "stop":
        ok, msg, path = stop_recording(stream)
    else:
        return jsonify({"ok": False, "error": f"unknown action: {action}"}), 400

    status = 200 if ok else 400
    return jsonify({
        "ok": ok,
        "message": msg,
        "path": str(path) if path else None,
        "stream": stream,
        "action": action,
    }), status


@app.route("/record/all/<action>", methods=["POST"])
def record_all_route(action):
    ok, msg, results = record_all(action)
    status = 200 if ok else 400
    return jsonify({
        "ok": ok,
        "message": msg,
        "results": results,
    }), status


@app.route("/cmd", methods=["POST"])
def publish_cmd():
    """接收前端控制指令并转发到 MQTT cmd 主题。"""
    global mqtt_client

    if mqtt_client is None:
        return jsonify({"ok": False, "error": "MQTT client not started"}), 503
    if not mqtt_status.get("connected"):
        return jsonify({"ok": False, "error": "MQTT not connected"}), 503

    payload = request.get_json(silent=True) or {}
    try:
        info = mqtt_client.publish(MQTT_CMD_TOPIC, json.dumps(payload), qos=0)
        if getattr(info, "rc", mqtt.MQTT_ERR_SUCCESS) != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"publish failed rc={info.rc}")
        return jsonify({"ok": True, "topic": MQTT_CMD_TOPIC, "payload": payload}), 200
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


if __name__ == "__main__":
    mqtt_client = start_mqtt()
    app.run(host="0.0.0.0", port=8090, debug=False, threaded=True)
