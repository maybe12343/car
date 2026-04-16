import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Dict, Any, Optional

import cv2
import numpy as np
import paho.mqtt.client as mqtt
from PIL import Image, ImageDraw, ImageFont
from ultralytics import YOLO
# ----------------------------------------------------------------------
# mjpeg_streamer 依赖 netifaces（需要 VS 工具链）。提供兼容 shim，并优先加载本地解压版本。
# ----------------------------------------------------------------------
try:
    import netifaces  # type: ignore
except ImportError:  # pragma: no cover
    import socket

    class _NetIfacesShim:
        AF_INET = socket.AF_INET

        @staticmethod
        def interfaces():
            return ["127.0.0.1"]

        @staticmethod
        def ifaddresses(_iface):
            return {
                _NetIfacesShim.AF_INET: [
                    {"addr": "127.0.0.1", "netmask": "255.0.0.0", "broadcast": "127.255.255.255"}
                ]
            }

    netifaces = _NetIfacesShim()  # type: ignore
    sys.modules["netifaces"] = netifaces

LOCAL_MJPEG = Path(__file__).parent / "tmp_download" / "mjpeg_pkg"
if LOCAL_MJPEG.exists():
    sys.path.insert(0, str(LOCAL_MJPEG))

from mjpeg_streamer import MjpegServer, Stream


# -----------------------------
# 这里改显示名字
# 支持两种 key：
# 1) class id，例如 0、2
# 2) 原始类别名，例如 "person"、"car"
#
# 优先级：id > 原始类别名 > 模型默认名字
# -----------------------------
CLASS_NAME_MAP: Dict[Any, str] = {
    0: "人",
    2: "汽车",
    "bicycle": "自行车",
    "motorcycle": "摩托车",
    "bus": "公交车",
    "truck": "卡车",
    "dog": "狗",
    "cat": "猫",
}



CONFIG = {
    "source": "http://192.168.50.142:8080/stream?topic=/camera/rgb/image_raw",
    "model": "yolov8s-seg.pt",
    "host": "0.0.0.0",
    "port": 8081,
    "stream_name": "yolo",
    "conf": 0.25,
    "imgsz": 640,
    "device": "cpu",
    "fps": 15,
    "quality": 80,
    "skip_frames": 0,
    "retry_seconds": 2.0,
    "backend": "ffmpeg",
    "font": "C:/Windows/Fonts/msyh.ttc",   # Windows 示例：微软雅黑
    # "font": "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",  # Linux 常见示例
    "show_conf": True,
    "log_level": "INFO",
    # MQTT 用于前端下拉展示 YOLO 识别结果
    "mqtt_host": "192.168.50.2",
    "mqtt_port": 1883,
    "mqtt_topic": "yolo/detections",
}

# 将模型路径调整为绝对路径，避免工作目录不同导致加载失败
CONFIG["model"] = str((Path(__file__).parent / CONFIG["model"]).resolve())


def resolve_display_name(class_id: int, model_name: str, name_map: Dict[Any, str]) -> str:
    if class_id in name_map:
        return str(name_map[class_id])
    if model_name in name_map:
        return str(name_map[model_name])
    return model_name


def open_capture(source: str, backend: str = "ffmpeg") -> cv2.VideoCapture:
    if backend == "ffmpeg" and hasattr(cv2, "CAP_FFMPEG"):
        cap = cv2.VideoCapture(source, cv2.CAP_FFMPEG)
    elif backend == "gstreamer" and hasattr(cv2, "CAP_GSTREAMER"):
        cap = cv2.VideoCapture(source, cv2.CAP_GSTREAMER)
    else:
        cap = cv2.VideoCapture(source)

    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass

    return cap


def draw_boxes_cv2(
    frame: np.ndarray,
    detections,
    font_scale: float = 0.6,
    thickness: int = 2,
) -> np.ndarray:
    out = frame.copy()

    for det in detections:
        x1, y1, x2, y2 = det["box"]
        label = det["label"]

        cv2.rectangle(out, (x1, y1), (x2, y2), (0, 255, 0), thickness)

        (tw, th), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, thickness)
        text_y1 = max(0, y1 - th - baseline - 6)
        text_y2 = text_y1 + th + baseline + 6
        text_x2 = min(out.shape[1], x1 + tw + 8)

        cv2.rectangle(out, (x1, text_y1), (text_x2, text_y2), (0, 255, 0), -1)
        cv2.putText(
            out,
            label,
            (x1 + 4, text_y2 - baseline - 2),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (0, 0, 0),
            thickness=1,
            lineType=cv2.LINE_AA,
        )

    return out


def draw_boxes_pil(frame, detections, font_path, font_size=20, line_width=2):
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(font_path, font_size)

    for det in detections:
        x1, y1, x2, y2 = det["box"]
        label = det["label"]

        draw.rectangle((x1, y1, x2, y2), outline=(0, 255, 0), width=line_width)

        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]

        bg_x1 = x1
        bg_y1 = max(0, y1 - th - 8)
        bg_x2 = min(img.width, x1 + tw + 10)
        bg_y2 = bg_y1 + th + 8

        draw.rectangle((bg_x1, bg_y1, bg_x2, bg_y2), fill=(0, 255, 0))
        draw.text((bg_x1 + 5, bg_y1 + 2), label, font=font, fill=(0, 0, 0))

    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def parse_detections(result, name_map: Dict[Any, str], show_conf: bool = True):
    detections = []

    if result.boxes is None or len(result.boxes) == 0:
        return detections

    result = result.cpu()

    xyxy = result.boxes.xyxy.tolist()
    confs = result.boxes.conf.tolist()
    class_ids = result.boxes.cls.tolist()

    for box, conf, cls_id_f in zip(xyxy, confs, class_ids):
        cls_id = int(cls_id_f)
        x1, y1, x2, y2 = map(int, box)

        model_name = result.names.get(cls_id, str(cls_id))
        display_name = resolve_display_name(cls_id, model_name, name_map)

        if show_conf:
            label = f"{display_name} {conf:.2f}"
        else:
            label = display_name

        detections.append(
            {
                "class_id": cls_id,
                "model_name": model_name,
                "display_name": display_name,
                "confidence": float(conf),
                "box": (x1, y1, x2, y2),
                "label": label,
            }
        )

    return detections



def main():
    logging.basicConfig(
        level=getattr(logging, CONFIG["log_level"].upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    # 连接 MQTT，失败则继续跑流媒体但前端下拉不会更新
    mqtt_client = mqtt.Client()
    try:
        mqtt_client.connect(CONFIG["mqtt_host"], CONFIG["mqtt_port"], keepalive=30)
        mqtt_client.loop_start()
        logging.info(
            "mqtt connected: %s:%s topic=%s",
            CONFIG["mqtt_host"],
            CONFIG["mqtt_port"],
            CONFIG["mqtt_topic"],
        )
    except Exception as e:
        mqtt_client = None
        logging.warning("mqtt connect failed: %s", e)

    model = YOLO(CONFIG["model"])

    stream = Stream(
        CONFIG["stream_name"],
        size=None,
        quality=CONFIG["quality"],
        fps=CONFIG["fps"],
    )

    server = MjpegServer(CONFIG["host"], CONFIG["port"])
    server.add_stream(stream)
    server.start()

    logging.info(
        "mjpeg_streamer started: http://%s:%d/%s",
        CONFIG["host"],
        CONFIG["port"],
        CONFIG["stream_name"],
    )

    frame_index = 0
    cap = None

    try:
        while True:
            if cap is None or not cap.isOpened():
                logging.info("opening source: %s", CONFIG["source"])
                cap = open_capture(CONFIG["source"], CONFIG["backend"])
                if not cap.isOpened():
                    logging.error(
                        "open source failed, retry after %.1fs",
                        CONFIG["retry_seconds"],
                    )
                    time.sleep(CONFIG["retry_seconds"])
                    continue

            ok, frame = cap.read()
            if not ok or frame is None:
                logging.warning("read frame failed, reconnecting...")
                try:
                    cap.release()
                except Exception:
                    pass
                cap = None
                time.sleep(CONFIG["retry_seconds"])
                continue

            frame_index += 1
            if CONFIG["skip_frames"] > 0 and (frame_index % (CONFIG["skip_frames"] + 1)) != 1:
                continue

            results = model.predict(
                source=frame,
                conf=CONFIG["conf"],
                imgsz=CONFIG["imgsz"],
                device=CONFIG["device"],
                verbose=False,
            )
            result = results[0]

            detections = parse_detections(
                result,
                CLASS_NAME_MAP,
                show_conf=CONFIG["show_conf"],
            )

            if CONFIG["font"]:
                annotated = draw_boxes_pil(
                    frame,
                    detections,
                    font_path=CONFIG["font"],
                )
            else:
                annotated = draw_boxes_cv2(frame, detections)

            stream.set_frame(annotated)

            # 发布识别结果列表供前端下拉展示
            if mqtt_client is not None:
                try:
                    payload = {
                        "ts": time.time(),
                        "labels": [
                            {
                                "name": det["display_name"],
                                "conf": round(det["confidence"], 3),
                            }
                            for det in detections
                        ],
                    }
                    mqtt_client.publish(
                        CONFIG["mqtt_topic"], json.dumps(payload), qos=0, retain=True
                    )
                except Exception as e:
                    logging.debug("mqtt publish failed: %s", e)

    except KeyboardInterrupt:
        logging.info("stopped by user")
    finally:
        if mqtt_client is not None:
            try:
                mqtt_client.loop_stop()
                mqtt_client.disconnect()
            except Exception:
                pass
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass
        server.stop()


if __name__ == "__main__":
    main()
