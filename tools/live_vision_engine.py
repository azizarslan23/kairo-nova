"""Real-time Multimodal Vision & Computer Vision Engine for K.A.I.R.O. / NOVA AI.

Combines 4 technologies cleanly for 8 GB RAM Windows 11:
1. OpenCV (cv2): Webcam capture, RGB/dominant color analysis, motion score, edge density, Haar face detection.
2. MediaPipe (tasks API, 0.10.x): Hand/Face/Pose landmarker hooks when local .task models exist in data/vision_models/.
3. Ultralytics YOLO (optional): Lazy-loaded object detection (yolo11n.pt) with graceful fallback when not installed.
4. Live VLM WebUI pipeline (NVIDIA live-vlm-webui inspired): Real-time frame + structured CV detections -> Multimodal LLM answer.
"""
from __future__ import annotations

import base64
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_MODELS_DIR = Path("data") / "vision_models"

# Turkish color reference centroids (RGB)
_COLOR_PALETTE_TR: list[tuple[str, tuple[int, int, int]]] = [
    ("Kırmızı", (220, 45, 45)),
    ("Turuncu", (235, 130, 35)),
    ("Sarı", (235, 210, 55)),
    ("Yeşil", (50, 175, 75)),
    ("Turkuaz", (45, 185, 190)),
    ("Mavi", (45, 105, 220)),
    ("Mor", (145, 65, 200)),
    ("Pembe", (230, 100, 165)),
    ("Kahverengi", (130, 80, 45)),
    ("Beyaz", (240, 240, 240)),
    ("Gri", (135, 135, 135)),
    ("Siyah", (25, 25, 25)),
]


def _closest_color_name_tr(rgb: tuple[int, int, int]) -> str:
    r, g, b = rgb
    best_name = "Bilinmiyor"
    best_dist = 10**9
    for name, (cr, cg, cb) in _COLOR_PALETTE_TR:
        d = (r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2
        if d < best_dist:
            best_dist = d
            best_name = name
    return best_name


def check_vision_dependencies() -> dict[str, Any]:
    """Report installed CV/VLM dependencies and local model readiness."""
    status: dict[str, Any] = {
        "opencv": {"installed": False, "version": None},
        "mediapipe": {"installed": False, "version": None, "api": None, "models": {}},
        "ultralytics": {"installed": False, "version": None, "install_hint": "pip install ultralytics"},
        "pillow": {"installed": False, "version": None},
        "models_dir": str(_MODELS_DIR.resolve()),
    }
    try:
        import cv2  # type: ignore

        status["opencv"] = {"installed": True, "version": getattr(cv2, "__version__", "unknown")}
    except Exception as exc:
        status["opencv"]["error"] = str(exc)

    try:
        import mediapipe as mp  # type: ignore

        api = "tasks" if hasattr(mp, "tasks") else ("solutions" if hasattr(mp, "solutions") else "unknown")
        model_files = {
            "hand_landmarker": (_MODELS_DIR / "hand_landmarker.task").exists(),
            "face_detector": (_MODELS_DIR / "blaze_face_short_range.task").exists(),
            "pose_landmarker": (_MODELS_DIR / "pose_landmarker_lite.task").exists(),
        }
        status["mediapipe"] = {
            "installed": True,
            "version": getattr(mp, "__version__", "unknown"),
            "api": api,
            "models": model_files,
            "models_ready": any(model_files.values()),
        }
    except Exception as exc:
        status["mediapipe"]["error"] = str(exc)

    try:
        import ultralytics  # type: ignore

        status["ultralytics"] = {
            "installed": True,
            "version": getattr(ultralytics, "__version__", "unknown"),
            "model_default": "yolo11n.pt",
        }
    except Exception:
        pass

    try:
        import PIL  # type: ignore

        status["pillow"] = {"installed": True, "version": getattr(PIL, "__version__", "unknown")}
    except Exception:
        pass

    return status


class LiveVisionEngine:
    """Thread-safe OpenCV + MediaPipe Tasks + optional YOLO + Multimodal VLM engine."""

    def __init__(self, settings: Any | None = None) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._prev_gray: np.ndarray | None = None
        self._yolo_model: Any | None = None
        self._yolo_tried = False
        self._face_cascade: Any | None = None
        self._mp_hand_landmarker: Any | None = None
        self._mp_face_detector: Any | None = None
        self._mp_init_tried = False
        self._memory: list[dict[str, Any]] = []
        self._watch_targets: list[str] = []
        self._last_vlm_ts: float = 0.0
        self.vlm_min_interval_seconds: float = 1.0

    def set_watch_targets(self, targets: list[str]) -> None:
        self._watch_targets = [t.strip().lower() for t in targets if t.strip()][:20]

    def get_watch_targets(self) -> list[str]:
        return list(self._watch_targets)

    def _record_memory(self, summary: str, labels: list[str], source: str = "cv") -> None:
        self._memory.append({
            "ts": time.strftime("%H:%M:%S"),
            "source": source,
            "summary": summary[:220],
            "labels": labels[:8],
        })
        if len(self._memory) > 8:
            self._memory = self._memory[-8:]

    def get_recent_memory(self, limit: int = 5) -> list[dict[str, Any]]:
        return list(reversed(self._memory[-max(1, min(limit, 8)):]))

    def _get_face_cascade(self) -> Any | None:
        if self._face_cascade is not None:
            return self._face_cascade
        try:
            import cv2  # type: ignore

            cascade_dir = getattr(getattr(cv2, "data", None), "haarcascades", "")
            xml_path = os.path.join(cascade_dir, "haarcascade_frontalface_default.xml") if cascade_dir else ""
            if xml_path and os.path.exists(xml_path):
                clf = cv2.CascadeClassifier(xml_path)
                if not clf.empty():
                    self._face_cascade = clf
        except Exception as exc:
            logger.debug("Haar face cascade init skipped: %s", exc)
        return self._face_cascade

    def _get_yolo(self) -> Any | None:
        if self._yolo_tried:
            return self._yolo_model
        self._yolo_tried = True
        try:
            from ultralytics import YOLO  # type: ignore

            model_name = os.getenv("KAIRO_YOLO_MODEL", "yolo11n.pt")
            self._yolo_model = YOLO(model_name)
            logger.info("Ultralytics YOLO loaded: %s", model_name)
        except Exception as exc:
            logger.info("Ultralytics YOLO unavailable (optional): %s", exc)
            self._yolo_model = None
        return self._yolo_model

    def _init_mediapipe_tasks(self) -> None:
        if self._mp_init_tried:
            return
        self._mp_init_tried = True
        try:
            import mediapipe as mp  # type: ignore
            from mediapipe.tasks import python as mp_python  # type: ignore
            from mediapipe.tasks.python import vision as mp_vision  # type: ignore

            hand_path = _MODELS_DIR / "hand_landmarker.task"
            if hand_path.exists():
                base_opts = mp_python.BaseOptions(model_asset_path=str(hand_path))
                opts = mp_vision.HandLandmarkerOptions(base_options=base_opts, num_hands=2)
                self._mp_hand_landmarker = mp_vision.HandLandmarker.create_from_options(opts)
                logger.info("MediaPipe HandLandmarker loaded from %s", hand_path)

            face_path = _MODELS_DIR / "blaze_face_short_range.task"
            if face_path.exists():
                base_opts = mp_python.BaseOptions(model_asset_path=str(face_path))
                opts = mp_vision.FaceDetectorOptions(base_options=base_opts)
                self._mp_face_detector = mp_vision.FaceDetector.create_from_options(opts)
                logger.info("MediaPipe FaceDetector loaded from %s", face_path)
        except Exception as exc:
            logger.debug("MediaPipe Tasks init skipped: %s", exc)

    def capture_webcam_frame(self, camera_index: int = 0, max_width: int = 640) -> tuple[bytes | None, str | None]:
        """Capture a single frame from local webcam into RAM as JPEG bytes."""
        try:
            import cv2  # type: ignore
        except Exception as exc:
            return None, f"OpenCV kurulu değil: {exc}"

        with self._lock:
            cap = None
            try:
                backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
                cap = cv2.VideoCapture(camera_index, backend)
                if not cap.isOpened():
                    cap.release()
                    cap = cv2.VideoCapture(camera_index)
                if not cap.isOpened():
                    return None, f"Kamera (index={camera_index}) açılamadı. Başka bir uygulama kullanıyor olabilir veya bağlı değil."
                # Warm up 2 frames for auto-exposure
                ok, frame = False, None
                for _ in range(3):
                    ok, frame = cap.read()
                if not ok or frame is None:
                    return None, "Kameradan görüntü karesi okunamadı."
                h, w = frame.shape[:2]
                if max_width > 0 and w > max_width:
                    scale = max_width / float(w)
                    frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
                ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
                if not ok_enc:
                    return None, "Görüntü JPEG olarak kodlanamadı."
                return buf.tobytes(), None
            except Exception as exc:
                return None, f"Kamera yakalama hatası: {exc}"
            finally:
                if cap is not None:
                    cap.release()

    def _decode_image_bgr(self, image_bytes: bytes) -> tuple[np.ndarray | None, str | None]:
        try:
            import cv2  # type: ignore

            arr = np.frombuffer(image_bytes, dtype=np.uint8)
            frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if frame is None:
                return None, "Görüntü çözümlenemedi."
            return frame, None
        except Exception as exc:
            return None, f"OpenCV decode hatası: {exc}"

    def analyze_frame_cv(
        self,
        image_bytes: bytes,
        *,
        run_yolo: bool = True,
        run_mediapipe: bool = True,
        draw_overlay: bool = True,
    ) -> dict[str, Any]:
        """Run fast zero-LLM OpenCV + optional MediaPipe/YOLO analysis on a JPEG/PNG frame."""
        t0 = time.perf_counter()
        try:
            import cv2  # type: ignore
        except Exception as exc:
            return {"ok": False, "error": f"OpenCV kurulu değil: {exc}"}

        frame, err = self._decode_image_bgr(image_bytes)
        if err or frame is None:
            return {"ok": False, "error": err or "Geçersiz görüntü."}

        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # 1. Brightness, edge density, and RGB dominant colors
        brightness = float(np.mean(gray))
        edges = cv2.Canny(gray, 80, 180)
        edge_density = float(np.count_nonzero(edges)) / float(edges.size) * 100.0

        # Motion score compared to previous analyzed frame
        motion_pct = 0.0
        if self._prev_gray is not None and self._prev_gray.shape == gray.shape:
            diff = cv2.absdiff(self._prev_gray, gray)
            motion_pct = float(np.count_nonzero(diff > 25)) / float(diff.size) * 100.0
        self._prev_gray = gray.copy()

        # Center ROI RGB average (represents object held near camera center)
        ch1, ch2 = int(h * 0.25), int(h * 0.75)
        cw1, cw2 = int(w * 0.25), int(w * 0.75)
        center_bgr = frame[ch1:ch2, cw1:cw2]
        mean_bgr = np.mean(center_bgr.reshape(-1, 3), axis=0)
        center_rgb = (int(mean_bgr[2]), int(mean_bgr[1]), int(mean_bgr[0]))
        center_color_name = _closest_color_name_tr(center_rgb)

        # Overall dominant colors via simple quantized buckets on a tiny thumbnail
        small = cv2.resize(frame, (64, 48), interpolation=cv2.INTER_AREA)
        small_rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).reshape(-1, 3)
        buckets: dict[str, int] = {}
        for px in small_rgb[::3]:
            cname = _closest_color_name_tr((int(px[0]), int(px[1]), int(px[2])))
            buckets[cname] = buckets.get(cname, 0) + 1
        dominant_colors = [k for k, _ in sorted(buckets.items(), key=lambda kv: kv[1], reverse=True)[:3]]

        detections: list[dict[str, Any]] = []
        annotated = frame.copy() if draw_overlay else frame

        # 2. OpenCV Haar face detection (built-in, zero model download)
        face_count = 0
        clf = self._get_face_cascade()
        if clf is not None:
            faces = clf.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(40, 40))
            for (fx, fy, fw, fh) in faces:
                face_count += 1
                detections.append({
                    "source": "opencv_haar",
                    "label": "yüz",
                    "confidence": 0.80,
                    "bbox": [int(fx), int(fy), int(fx + fw), int(fy + fh)],
                })
                if draw_overlay:
                    cv2.rectangle(annotated, (fx, fy), (fx + fw, fy + fh), (56, 189, 248), 2)
                    cv2.putText(annotated, "Yuz", (fx, max(18, fy - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (56, 189, 248), 2)

        # 3. MediaPipe Tasks (if .task models exist in data/vision_models/)
        hands_detected = 0
        mp_used = False
        if run_mediapipe:
            self._init_mediapipe_tasks()
            if self._mp_hand_landmarker is not None:
                try:
                    import mediapipe as mp  # type: ignore

                    mp_used = True
                    rgb_full = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_full)
                    res = self._mp_hand_landmarker.detect(mp_img)
                    hands_detected = len(res.hand_landmarks or [])
                    if hands_detected:
                        detections.append({
                            "source": "mediapipe_tasks",
                            "label": f"el ({hands_detected})",
                            "confidence": 0.90,
                            "bbox": [],
                        })
                        if draw_overlay:
                            for lm_list in res.hand_landmarks:
                                for lm in lm_list:
                                    px, py = int(lm.x * w), int(lm.y * h)
                                    cv2.circle(annotated, (px, py), 3, (16, 185, 129), -1)
                except Exception as exc:
                    logger.debug("MediaPipe HandLandmarker error: %s", exc)

        # 4. Ultralytics YOLO (optional, lazy-loaded)
        yolo_used = False
        yolo_objects: list[str] = []
        if run_yolo:
            model = self._get_yolo()
            if model is not None:
                try:
                    yolo_used = True
                    results = model.predict(source=frame, conf=0.35, verbose=False)
                    for r in results:
                        names = getattr(r, "names", {})
                        for box in getattr(r, "boxes", []):
                            cls_id = int(box.cls[0].item())
                            conf = float(box.conf[0].item())
                            label = str(names.get(cls_id, f"obj_{cls_id}"))
                            x1, y1, x2, y2 = [int(v) for v in box.xyxy[0].tolist()]
                            yolo_objects.append(f"{label} ({conf:.0%})")
                            detections.append({
                                "source": "ultralytics_yolo",
                                "label": label,
                                "confidence": round(conf, 3),
                                "bbox": [x1, y1, x2, y2],
                            })
                            if draw_overlay:
                                cv2.rectangle(annotated, (x1, y1), (x2, y2), (34, 197, 94), 2)
                                cv2.putText(
                                    annotated,
                                    f"{label} {conf:.0%}",
                                    (x1, max(18, y1 - 6)),
                                    cv2.FONT_HERSHEY_SIMPLEX,
                                    0.55,
                                    (34, 197, 94),
                                    2,
                                )
                except Exception as exc:
                    logger.debug("YOLO inference error: %s", exc)

        annotated_b64 = None
        if draw_overlay:
            ok_enc, buf = cv2.imencode(".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok_enc:
                annotated_b64 = "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        # Approximate horizontal position for detected bounding boxes (sol / orta / sağ)
        det_labels: list[str] = [center_color_name.lower()] + [c.lower() for c in dominant_colors]
        for det in detections:
            lbl = str(det.get("label", "")).lower()
            if lbl:
                det_labels.append(lbl)
            bbox = det.get("bbox")
            if isinstance(bbox, list) and len(bbox) == 4 and w > 0:
                cx = (bbox[0] + bbox[2]) / 2.0
                ratio = cx / float(w)
                det["position"] = "sol" if ratio < 0.35 else ("sağ" if ratio > 0.65 else "orta")

        matched_alerts: list[str] = []
        if self._watch_targets:
            hay = " ".join(det_labels)
            for t in self._watch_targets:
                if t in hay:
                    matched_alerts.append(t)

        summary_parts = [
            f"Çözünürlük: {w}x{h}px",
            f"Parlaklık: {brightness:.0f}/255",
            f"Hareket: %{motion_pct:.1f}",
            f"Merkez baskın renk: {center_color_name} (RGB {center_rgb[0]},{center_rgb[1]},{center_rgb[2]})",
            f"Genel renkler: {', '.join(dominant_colors)}",
            f"Kenar yoğunluğu: %{edge_density:.1f}",
            f"Yüz sayısı (OpenCV): {face_count}",
        ]
        if mp_used:
            summary_parts.append(f"El sayısı (MediaPipe): {hands_detected}")
        if yolo_objects:
            summary_parts.append(f"Nesneler (YOLO): {', '.join(yolo_objects[:8])}")

        summary_str = " | ".join(summary_parts)
        self._record_memory(
            f"Renk:{center_color_name}, Yüz:{face_count}, Hareket:%{motion_pct:.1f}"
            + (f", YOLO:{','.join(yolo_objects[:3])}" if yolo_objects else ""),
            labels=list(dict.fromkeys(det_labels)),
            source="cv",
        )

        return {
            "ok": True,
            "size": [w, h],
            "brightness": round(brightness, 1),
            "motion_pct": round(motion_pct, 2),
            "edge_density_pct": round(edge_density, 2),
            "center_rgb": list(center_rgb),
            "center_color": center_color_name,
            "dominant_colors": dominant_colors,
            "face_count": face_count,
            "hands_detected": hands_detected,
            "mediapipe_active": mp_used,
            "yolo_active": yolo_used,
            "detections": detections,
            "matched_alerts": matched_alerts,
            "summary": summary_str,
            "elapsed_ms": elapsed_ms,
            "annotated_image": annotated_b64,
        }

    async def ask_vlm(
        self,
        image_bytes: bytes,
        question: str = "Bu kamera görüntüsünde ne görüyorsun? Kısa, net ve doğal Türkçe ile anlat.",
        cv_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send frame + optional CV detection context to the configured multimodal LLM."""
        now = time.time()
        if (now - self._last_vlm_ts) < self.vlm_min_interval_seconds:
            return {
                "ok": False,
                "error": f"Hız/kota koruması: VLM çağrıları arası en az {self.vlm_min_interval_seconds:.1f}s bekleniyor.",
            }
        self._last_vlm_ts = now

        if self.settings is None:
            return {"ok": False, "error": "Model ayarları (settings) bağlı değil."}

        api_key = getattr(self.settings, "active_api_key", None) or getattr(self.settings, "openai_api_key", "") or os.getenv("GEMINI_API_KEY", "") or os.getenv("OPENAI_API_KEY", "")
        base_url = getattr(self.settings, "active_base_url", None) or getattr(self.settings, "openai_base_url", "") or os.getenv("OPENAI_BASE_URL", "")
        model = getattr(self.settings, "active_model", None) or getattr(self.settings, "fast_model", None) or getattr(self.settings, "openai_model", "") or os.getenv("OPENAI_MODEL", "gemini-2.5-flash")

        # Optional local Ollama Qwen3-VL override (zero API cost)
        if os.getenv("KAIRO_USE_OLLAMA_VISION", "").strip() in ("1", "true", "yes"):
            model = os.getenv("KAIRO_OLLAMA_VISION_MODEL", "qwen3-vl").strip() or "qwen3-vl"
            base_url = os.getenv("OLLAMA_BASE_URL", "").strip() or "http://localhost:11434/v1"
            api_key = api_key or "ollama"

        if not api_key:
            return {"ok": False, "error": "Multimodal LLM API anahtarı bulunamadı."}

        b64 = base64.b64encode(image_bytes).decode("ascii")
        data_url = f"data:image/jpeg;base64,{b64}"
        cv_hint = ""
        if cv_result and cv_result.get("ok"):
            cv_hint = f"\n\nBilgisayarlı Görü (OpenCV/MediaPipe/YOLO) ön tespiti:\n{cv_result.get('summary', '')}"

        prompt_text = (
            f"{question.strip() or 'Bu görüntüde ne görüyorsun?'}{cv_hint}\n"
            "Emin olmadığın nesneler için olasılık belirterek dürüst yanıt ver."
        )

        try:
            from openai import AsyncOpenAI  # type: ignore

            kwargs: dict[str, Any] = {"api_key": api_key}
            if base_url:
                kwargs["base_url"] = base_url
            client = AsyncOpenAI(**kwargs)
            resp = await client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": "Sen NOVA / K.A.I.R.O. masaüstü asistanının gerçek zamanlı kamera görme modülüsün. Türkçe, kısa, net ve gözleme dayalı yanıt ver.",
                    },
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt_text},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    },
                ],
                max_tokens=300,
                temperature=0.3,
            )
            answer = (resp.choices[0].message.content or "").strip()
            return {"ok": True, "answer": answer, "model": model}
        except Exception as exc:
            return {"ok": False, "error": f"Multimodal VLM hatası: {exc}"}


def register_live_vision_tools(registry: ToolRegistry, settings: Any | None = None) -> LiveVisionEngine:
    """Register camera & multimodal vision tools into K.A.I.R.O. ToolRegistry."""
    engine = LiveVisionEngine(settings=settings)

    async def _tool_camera_status() -> dict[str, Any]:
        return {"ok": True, **check_vision_dependencies()}

    async def _tool_camera_color_and_motion(camera_index: int = 0) -> dict[str, Any]:
        cam_idx = int(camera_index or 0)
        img, err = engine.capture_webcam_frame(camera_index=cam_idx)
        if err or not img:
            return {"ok": False, "error": err or "Kamera görüntüsü alınamadı."}
        return engine.analyze_frame_cv(img, run_yolo=False, run_mediapipe=False, draw_overlay=False)

    async def _tool_camera_detect_objects(camera_index: int = 0) -> dict[str, Any]:
        cam_idx = int(camera_index or 0)
        img, err = engine.capture_webcam_frame(camera_index=cam_idx)
        if err or not img:
            return {"ok": False, "error": err or "Kamera görüntüsü alınamadı."}
        res = engine.analyze_frame_cv(img, run_yolo=True, run_mediapipe=True, draw_overlay=False)
        res.pop("annotated_image", None)
        return res

    async def _tool_camera_ask_vlm(
        question: str = "Elimde veya kamerada ne görüyorsun?",
        camera_index: int = 0,
    ) -> dict[str, Any]:
        q = str(question or "Elimde veya kamerada ne görüyorsun?").strip()
        cam_idx = int(camera_index or 0)
        img, err = engine.capture_webcam_frame(camera_index=cam_idx)
        if err or not img:
            return {"ok": False, "error": err or "Kamera görüntüsü alınamadı."}
        cv_res = engine.analyze_frame_cv(img, run_yolo=True, run_mediapipe=True, draw_overlay=False)
        vlm_res = await engine.ask_vlm(img, question=q, cv_result=cv_res)
        return {
            "ok": bool(vlm_res.get("ok")),
            "question": q,
            "answer": vlm_res.get("answer"),
            "error": vlm_res.get("error"),
            "cv_summary": cv_res.get("summary"),
            "detections": cv_res.get("detections", []),
        }

    async def _tool_camera_capture_and_analyze(
        question: str = "",
        use_vlm: bool | None = None,
        camera_index: int = 0,
    ) -> dict[str, Any]:
        q = str(question or "").strip()
        cam_idx = int(camera_index or 0)
        do_vlm = bool(q) if use_vlm is None else bool(use_vlm)
        img, err = engine.capture_webcam_frame(camera_index=cam_idx)
        if err or not img:
            return {"ok": False, "error": err or "Kamera görüntüsü alınamadı."}
        cv_res = engine.analyze_frame_cv(img, run_yolo=True, run_mediapipe=True, draw_overlay=False)
        out: dict[str, Any] = {
            "ok": cv_res.get("ok", False),
            "cv_summary": cv_res.get("summary"),
            "detections": cv_res.get("detections", []),
            "center_color": cv_res.get("center_color"),
            "motion_pct": cv_res.get("motion_pct"),
            "face_count": cv_res.get("face_count"),
        }
        if do_vlm:
            vlm_res = await engine.ask_vlm(
                img,
                question=q or "Bu kamera görüntüsünde ne görüyorsun?",
                cv_result=cv_res,
            )
            out["vlm_answer"] = vlm_res.get("answer")
            if not vlm_res.get("ok"):
                out["vlm_error"] = vlm_res.get("error")
        return out

    registry.register(
        name="camera_status",
        description="Kamera ve bilgisayarlı görü kütüphanelerinin (OpenCV, MediaPipe Tasks, Ultralytics YOLO) durumunu raporlar.",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_tool_camera_status,
    )
    registry.register(
        name="camera_color_and_motion",
        description="Kameradan tek kare alıp 0 LLM token ile OpenCV kullanarak baskın RGB renkleri, parlaklık, kenar ve hareket skorunu ölçer.",
        parameters={
            "type": "object",
            "properties": {"camera_index": {"type": "integer", "description": "Kamera indeksi (varsayılan 0)"}},
            "required": [],
        },
        handler=_tool_camera_color_and_motion,
    )
    registry.register(
        name="camera_detect_objects",
        description="Kameradan görüntü alıp OpenCV yüz tespiti, MediaPipe el tespiti ve (kuruluysa) Ultralytics YOLO nesne tespiti yapar.",
        parameters={
            "type": "object",
            "properties": {"camera_index": {"type": "integer", "description": "Kamera indeksi (varsayılan 0)"}},
            "required": [],
        },
        handler=_tool_camera_detect_objects,
    )
    registry.register(
        name="camera_ask_vlm",
        description="Kameradan görüntü yakalayıp kullanıcının sorusunu (ör. 'Elimde ne var?') multimodal yapay zekâ (VLM) ile Türkçe yanıtlar.",
        parameters={
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Kamera görüntüsü hakkında sorulacak soru"},
                "camera_index": {"type": "integer", "description": "Kamera indeksi (varsayılan 0)"},
            },
            "required": ["question"],
        },
        handler=_tool_camera_ask_vlm,
    )
    registry.register(
        name="camera_capture_and_analyze",
        description="Canlı kameradan kare yakalayıp OpenCV/MediaPipe/YOLO analizi ve isteğe bağlı Multimodal LLM yorumlaması yapar.",
        parameters={
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "İsteğe bağlı VLM sorusu"},
                "use_vlm": {"type": "boolean", "description": "Multimodal LLM yorumlaması yapılsın mı"},
                "camera_index": {"type": "integer", "description": "Kamera indeksi (varsayılan 0)"},
            },
            "required": [],
        },
        handler=_tool_camera_capture_and_analyze,
    )

    return engine
