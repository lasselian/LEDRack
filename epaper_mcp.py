#!/usr/bin/env python3
"""
MCP stdio server for taking over the LEDRack 250x122 tri-color (Black/White/Red)
e-paper display from an AI agent (e.g. Hermes, Claude, T3 Code).

Communicates with ledbar.py over MQTT using the same secrets.js config, so there
is zero SPI contention with the running LED/e-paper controller.

Zero extra MCP dependencies — only Pillow and paho-mqtt (already used by ledbar.py).
"""

import base64
import io
import json
import os
import sys
import threading
import time

from PIL import Image, ImageDraw, ImageFont

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

WIDTH = 250
HEIGHT = 122

TOPIC_EP_AI_SHOW = "ledstrip/epaper/ai/show"
TOPIC_EP_AI_RELEASE = "ledstrip/epaper/ai/release"
TOPIC_EP_AI_CLEAR = "ledstrip/epaper/ai/clear"
TOPIC_EP_AI_STATUS = "ledstrip/epaper/ai/status"

COLORS = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "k": (0, 0, 0),
    "w": (255, 255, 255),
    "r": (255, 0, 0),
    "#000": (0, 0, 0),
    "#000000": (0, 0, 0),
    "#fff": (255, 255, 255),
    "#ffffff": (255, 255, 255),
    "#f00": (255, 0, 0),
    "#ff0000": (255, 0, 0),
}


def log(msg):
    sys.stderr.write(f"[epaper-mcp] {msg}\n")
    sys.stderr.flush()


def parse_color(value, default=(0, 0, 0)):
    if value is None:
        return default
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return tuple(max(0, min(255, int(c))) for c in value)
    s = str(value).strip().lower()
    if s in COLORS:
        return COLORS[s]
    if s.startswith("#") and len(s) == 7:
        try:
            return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))
        except ValueError:
            pass
    return default


def load_mqtt_config():
    cfg = {
        "broker": "localhost",
        "port": 1883,
        "user": "",
        "pass": "",
    }
    secrets_js = os.path.join(BASE_DIR, "secrets.js")
    secrets_txt = os.path.join(BASE_DIR, "secrets.txt")
    try:
        if os.path.exists(secrets_js):
            with open(secrets_js, "r") as f:
                for line in f:
                    if ":" in line:
                        key, val = line.strip().split(":", 1)
                        key = key.strip()
                        val = val.strip().strip(",").strip('"').strip("'")
                        if key == "MQTT_BROKER":
                            cfg["broker"] = val
                        elif key == "MQTT_PORT":
                            cfg["port"] = int(val)
                        elif key == "MQTT_USER":
                            cfg["user"] = val
                        elif key == "MQTT_PASS":
                            cfg["pass"] = val
        elif os.path.exists(secrets_txt):
            with open(secrets_txt, "r") as f:
                for line in f:
                    if "=" in line:
                        key, val = line.strip().split("=", 1)
                        key, val = key.strip(), val.strip()
                        if key == "MQTT_BROKER":
                            cfg["broker"] = val
                        elif key == "MQTT_PORT":
                            cfg["port"] = int(val)
                        elif key == "MQTT_USER":
                            cfg["user"] = val
                        elif key == "MQTT_PASS":
                            cfg["pass"] = val
    except Exception as e:
        log(f"Warning loading secrets: {e}")

    # Environment variable overrides (handy for Hermes MCP config)
    if os.environ.get("MQTT_BROKER"):
        cfg["broker"] = os.environ["MQTT_BROKER"]
    if os.environ.get("MQTT_PORT"):
        cfg["port"] = int(os.environ["MQTT_PORT"])
    if os.environ.get("MQTT_USER"):
        cfg["user"] = os.environ["MQTT_USER"]
    if os.environ.get("MQTT_PASS"):
        cfg["pass"] = os.environ["MQTT_PASS"]
    return cfg


def get_font(size, bold=False):
    if bold:
        paths = [
            "/usr/share/fonts/truetype/piboto/Piboto-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
        ]
    else:
        paths = [
            "/usr/share/fonts/truetype/piboto/Piboto-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def text_size(draw, text, font):
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        return bbox[2] - bbox[0], bbox[3] - bbox[1]
    except AttributeError:
        return draw.textsize(text, font=font)


def wrap_text(draw, text, font, max_width):
    lines = []
    for paragraph in str(text).splitlines() or [""]:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            w, _ = text_size(draw, candidate, font)
            if w <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def encode_png_b64(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def render_text_card(
    body,
    title=None,
    theme="light",
    align="left",
    font_size=None,
):
    theme = (theme or "light").lower()
    if theme == "dark":
        bg = (0, 0, 0)
        fg = (255, 255, 255)
        hdr_bg = (255, 0, 0)
        hdr_fg = (255, 255, 255)
    elif theme == "alert":
        bg = (0, 0, 0)
        fg = (255, 0, 0)
        hdr_bg = (255, 0, 0)
        hdr_fg = (255, 255, 255)
    else:  # light
        bg = (255, 255, 255)
        fg = (0, 0, 0)
        hdr_bg = (255, 0, 0)
        hdr_fg = (255, 255, 255)

    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    pad_x = 8
    top_y = 6

    if title:
        hdr_h = 22
        draw.rectangle((0, 0, WIDTH, hdr_h), fill=hdr_bg)
        hdr_font = get_font(13, bold=True)
        tw, th = text_size(draw, title, hdr_font)
        tx = (WIDTH - tw) // 2 if align == "center" else pad_x
        ty = max(1, (hdr_h - th) // 2 - 1)
        draw.text((tx, ty), str(title), font=hdr_font, fill=hdr_fg)
        top_y = hdr_h + 6

    avail_w = WIDTH - (pad_x * 2)
    avail_h = HEIGHT - top_y - 6

    # Pick font size: explicit or auto-fit from 24 down to 10
    sizes = [int(font_size)] if font_size else [24, 20, 17, 15, 13, 11, 10]
    chosen_font = get_font(sizes[-1], bold=(theme == "alert"))
    chosen_lines = wrap_text(draw, body, chosen_font, avail_w)
    chosen_lh = 14

    for sz in sizes:
        f = get_font(sz, bold=(theme == "alert"))
        lines = wrap_text(draw, body, f, avail_w)
        _, sample_h = text_size(draw, "Ag", f)
        lh = max(sample_h + 3, sz + 3)
        if len(lines) * lh <= avail_h:
            chosen_font = f
            chosen_lines = lines
            chosen_lh = lh
            break

    total_h = len(chosen_lines) * chosen_lh
    y = top_y + max(0, (avail_h - total_h) // 2) if align == "center" else top_y

    for line in chosen_lines:
        if y + chosen_lh > HEIGHT + 2:
            break
        lw, _ = text_size(draw, line, chosen_font)
        x = max(pad_x, (WIDTH - lw) // 2) if align == "center" else pad_x
        draw.text((x, y), line, font=chosen_font, fill=fg)
        y += chosen_lh

    return img


def render_draw_ops(ops, background="white"):
    img = Image.new("RGB", (WIDTH, HEIGHT), parse_color(background, (255, 255, 255)))
    draw = ImageDraw.Draw(img)
    count = 0

    for item in ops or []:
        if not isinstance(item, dict):
            continue
        op = str(item.get("op", "")).lower()

        if op == "rect":
            x = int(item.get("x", 0))
            y = int(item.get("y", 0))
            w = int(item.get("w", 10))
            h = int(item.get("h", 10))
            fill = parse_color(item["fill"]) if item.get("fill") else None
            outline = parse_color(item["outline"]) if item.get("outline") else None
            width = int(item.get("width", 1))
            draw.rectangle((x, y, x + w, y + h), fill=fill, outline=outline, width=width)
            count += 1

        elif op == "circle":
            cx = int(item.get("cx", 0))
            cy = int(item.get("cy", 0))
            r = int(item.get("r", 5))
            fill = parse_color(item["fill"]) if item.get("fill") else None
            outline = parse_color(item["outline"]) if item.get("outline") else None
            width = int(item.get("width", 1))
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill, outline=outline, width=width)
            count += 1

        elif op == "ellipse":
            x = int(item.get("x", 0))
            y = int(item.get("y", 0))
            w = int(item.get("w", 10))
            h = int(item.get("h", 10))
            fill = parse_color(item["fill"]) if item.get("fill") else None
            outline = parse_color(item["outline"]) if item.get("outline") else None
            width = int(item.get("width", 1))
            draw.ellipse((x, y, x + w, y + h), fill=fill, outline=outline, width=width)
            count += 1

        elif op == "line":
            x1 = int(item.get("x1", 0))
            y1 = int(item.get("y1", 0))
            x2 = int(item.get("x2", 0))
            y2 = int(item.get("y2", 0))
            color = parse_color(item.get("color", "black"))
            width = int(item.get("width", 1))
            draw.line((x1, y1, x2, y2), fill=color, width=width)
            count += 1

        elif op == "polygon":
            pts = [tuple(int(v) for v in p) for p in item.get("points", []) if len(p) == 2]
            if len(pts) >= 3:
                fill = parse_color(item["fill"]) if item.get("fill") else None
                outline = parse_color(item["outline"]) if item.get("outline") else None
                draw.polygon(pts, fill=fill, outline=outline)
                count += 1

        elif op == "text":
            x = int(item.get("x", 0))
            y = int(item.get("y", 0))
            txt = str(item.get("text", ""))
            size = int(item.get("size", 14))
            bold = bool(item.get("bold", False))
            color = parse_color(item.get("color", "black"))
            font = get_font(size, bold=bold)
            anchor = item.get("anchor")
            if anchor:
                draw.text((x, y), txt, font=font, fill=color, anchor=anchor)
            else:
                draw.text((x, y), txt, font=font, fill=color)
            count += 1

        elif op == "pixel":
            x = int(item.get("x", 0))
            y = int(item.get("y", 0))
            color = parse_color(item.get("color", "black"))
            if 0 <= x < WIDTH and 0 <= y < HEIGHT:
                img.putpixel((x, y), color)
                count += 1

        elif op == "bitmap":
            ox = int(item.get("x", 0))
            oy = int(item.get("y", 0))
            scale = max(1, int(item.get("scale", 1)))
            default_col = parse_color(item.get("color", "black"))
            rows = item.get("rows", [])
            for ry, row in enumerate(rows):
                for rx, ch in enumerate(str(row)):
                    if ch in (".", " "):
                        continue
                    if ch in ("R", "r"):
                        col = (255, 0, 0)
                    elif ch in ("W", "w"):
                        col = (255, 255, 255)
                    elif ch in ("B", "b", "K", "k"):
                        col = (0, 0, 0)
                    else:
                        col = default_col
                    px = ox + rx * scale
                    py = oy + ry * scale
                    if scale == 1:
                        if 0 <= px < WIDTH and 0 <= py < HEIGHT:
                            img.putpixel((px, py), col)
                    else:
                        draw.rectangle((px, py, px + scale - 1, py + scale - 1), fill=col)
            count += 1

    return img, count


def load_and_fit_image(path=None, base64_png=None, fit="contain", background="white"):
    if path:
        src = Image.open(path).convert("RGB")
    elif base64_png:
        raw = base64.b64decode(base64_png)
        src = Image.open(io.BytesIO(raw)).convert("RGB")
    else:
        raise ValueError("Provide either 'path' or 'base64_png'")

    fit = (fit or "contain").lower()
    if fit == "stretch":
        return src.resize((WIDTH, HEIGHT))

    sw, sh = src.size
    if fit == "cover":
        scale = max(WIDTH / sw, HEIGHT / sh)
        nw, nh = max(1, int(sw * scale)), max(1, int(sh * scale))
        resized = src.resize((nw, nh))
        left = (nw - WIDTH) // 2
        top = (nh - HEIGHT) // 2
        return resized.crop((left, top, left + WIDTH, top + HEIGHT))

    # Default: contain
    scale = min(WIDTH / sw, HEIGHT / sh)
    nw, nh = max(1, int(sw * scale)), max(1, int(sh * scale))
    resized = src.resize((nw, nh))
    canvas = Image.new("RGB", (WIDTH, HEIGHT), parse_color(background, (255, 255, 255)))
    canvas.paste(resized, ((WIDTH - nw) // 2, (HEIGHT - nh) // 2))
    return canvas


class MQTTBridge:
    def __init__(self):
        self.cfg = load_mqtt_config()
        self.dry_run = os.environ.get("EPAPER_MCP_DRY_RUN", "").lower() in ("1", "true", "yes")
        self.client = None
        self.connected = threading.Event()
        self.last_status = None
        self.lock = threading.Lock()

    def _ensure_connected(self):
        if self.dry_run:
            return
        if mqtt is None:
            raise RuntimeError("paho-mqtt is not installed. Run: pip install paho-mqtt")

        with self.lock:
            if self.client is None:
                try:
                    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1)
                except AttributeError:
                    c = mqtt.Client()

                if self.cfg["user"]:
                    c.username_pw_set(self.cfg["user"], self.cfg["pass"])

                def on_connect(client, userdata, flags, rc):
                    if rc == 0:
                        client.subscribe(TOPIC_EP_AI_STATUS)
                        self.connected.set()
                    else:
                        log(f"MQTT connect failed rc={rc}")

                def on_message(client, userdata, msg):
                    if msg.topic == TOPIC_EP_AI_STATUS:
                        try:
                            self.last_status = json.loads(msg.payload.decode(errors="ignore"))
                        except Exception:
                            pass

                c.on_connect = on_connect
                c.on_message = on_message
                c.connect(self.cfg["broker"], self.cfg["port"], 60)
                c.loop_start()
                self.client = c

        if not self.connected.wait(timeout=5.0):
            raise RuntimeError(
                f"Timed out connecting to MQTT broker {self.cfg['broker']}:{self.cfg['port']}"
            )

    def publish(self, topic, payload_obj):
        payload = json.dumps(payload_obj)
        if self.dry_run:
            log(f"[DRY-RUN] publish {topic} ({len(payload)} bytes)")
            return
        self._ensure_connected()
        info = self.client.publish(topic, payload, qos=1)
        info.wait_for_publish(timeout=5.0)

    def get_status(self):
        if not self.dry_run and mqtt is not None:
            try:
                self._ensure_connected()
                # Brief wait for retained status message on first connect
                if self.last_status is None:
                    time.sleep(0.2)
            except Exception as e:
                return {
                    "connected": False,
                    "error": str(e),
                    "broker": self.cfg["broker"],
                    "port": self.cfg["port"],
                    "width": WIDTH,
                    "height": HEIGHT,
                    "colors": ["black", "white", "red"],
                }
        return {
            "connected": not self.dry_run,
            "dry_run": self.dry_run,
            "broker": self.cfg["broker"],
            "port": self.cfg["port"],
            "width": WIDTH,
            "height": HEIGHT,
            "colors": ["black", "white", "red"],
            "device_status": self.last_status,
        }


BRIDGE = MQTTBridge()

TOOLS = [
    {
        "name": "epaper_write_text",
        "description": (
            "Take over the 250x122 tri-color (black/white/red) e-paper display and render a "
            "word-wrapped text card with an optional header title. By default holds the display "
            "so Home Assistant NAS storage updates do not overwrite it until released or TTL expires."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "body": {"type": "string", "description": "Main text content (supports newlines and auto-wraps)."},
                "title": {"type": "string", "description": "Optional header bar title."},
                "theme": {
                    "type": "string",
                    "enum": ["light", "dark", "alert"],
                    "default": "light",
                    "description": "Color theme: light (white bg), dark (black bg), or alert (red on black).",
                },
                "align": {
                    "type": "string",
                    "enum": ["left", "center"],
                    "default": "left",
                },
                "font_size": {"type": "integer", "minimum": 8, "maximum": 48, "description": "Optional fixed font size; auto-fits if omitted."},
                "ttl_seconds": {"type": "number", "minimum": 1, "description": "Optional auto-release timer in seconds; omit to hold until epaper_release."},
                "hold": {"type": "boolean", "default": True, "description": "If true, prevents HA storage updates from overwriting the display."},
                "preview_path": {"type": "string", "description": "Optional local path to also save the rendered PNG."},
            },
            "required": ["body"],
        },
    },
    {
        "name": "epaper_draw",
        "description": (
            "Draw vector shapes, text, pixels, or ASCII pixel-art bitmaps on the 250x122 tri-color "
            "(black/white/red) e-paper display and show the result."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "background": {
                    "type": "string",
                    "enum": ["white", "black", "red"],
                    "default": "white",
                },
                "ops": {
                    "type": "array",
                    "description": (
                        "Ordered drawing operations on a 250x122 canvas. Each op has 'op': "
                        "'rect' (x,y,w,h,fill,outline,width), 'circle' (cx,cy,r,fill,outline,width), "
                        "'ellipse' (x,y,w,h,fill,outline,width), 'line' (x1,y1,x2,y2,color,width), "
                        "'polygon' (points,fill,outline), 'text' (x,y,text,size,bold,color,anchor), "
                        "'pixel' (x,y,color), or 'bitmap' (x,y,scale,rows,color; '.'=transparent, '#'=color, 'R'=red, 'W'=white, 'B'=black)."
                    ),
                    "items": {"type": "object"},
                },
                "ttl_seconds": {"type": "number", "minimum": 1},
                "hold": {"type": "boolean", "default": True},
                "preview_path": {"type": "string", "description": "Optional local path to also save the rendered PNG."},
            },
            "required": ["ops"],
        },
    },
    {
        "name": "epaper_show_image",
        "description": (
            "Display an image file (or base64 PNG) on the 250x122 tri-color e-paper display. "
            "Automatically resized and Floyd-Steinberg dithered on the device."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to an image file on disk."},
                "base64_png": {"type": "string", "description": "Base64-encoded image bytes (alternative to path)."},
                "fit": {"type": "string", "enum": ["contain", "cover", "stretch"], "default": "contain"},
                "background": {"type": "string", "enum": ["white", "black", "red"], "default": "white"},
                "ttl_seconds": {"type": "number", "minimum": 1},
                "hold": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "epaper_release",
        "description": "Release AI takeover of the e-paper display and immediately restore the previous normal screen (e.g. Home Assistant NAS stats).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "epaper_clear",
        "description": "Clear the e-paper display to blank white.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hold": {"type": "boolean", "default": False, "description": "If true, keep screen blank until released or TTL expires."},
                "ttl_seconds": {"type": "number", "minimum": 1},
            },
        },
    },
    {
        "name": "epaper_status",
        "description": "Get e-paper display specs (250x122, black/white/red) and live takeover status from ledbar.py.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def call_tool(name, args):
    args = args or {}

    if name == "epaper_write_text":
        img = render_text_card(
            body=args["body"],
            title=args.get("title"),
            theme=args.get("theme", "light"),
            align=args.get("align", "left"),
            font_size=args.get("font_size"),
        )
        if args.get("preview_path"):
            img.save(args["preview_path"])
        hold = bool(args.get("hold", True))
        ttl = args.get("ttl_seconds")
        BRIDGE.publish(TOPIC_EP_AI_SHOW, {"image": encode_png_b64(img), "hold": hold, "ttl": ttl})
        return {"ok": True, "width": WIDTH, "height": HEIGHT, "hold": hold, "ttl_seconds": ttl}

    if name == "epaper_draw":
        img, count = render_draw_ops(args.get("ops", []), background=args.get("background", "white"))
        if args.get("preview_path"):
            img.save(args["preview_path"])
        hold = bool(args.get("hold", True))
        ttl = args.get("ttl_seconds")
        BRIDGE.publish(TOPIC_EP_AI_SHOW, {"image": encode_png_b64(img), "hold": hold, "ttl": ttl})
        return {
            "ok": True,
            "width": WIDTH,
            "height": HEIGHT,
            "ops_rendered": count,
            "hold": hold,
            "ttl_seconds": ttl,
        }

    if name == "epaper_show_image":
        img = load_and_fit_image(
            path=args.get("path"),
            base64_png=args.get("base64_png"),
            fit=args.get("fit", "contain"),
            background=args.get("background", "white"),
        )
        hold = bool(args.get("hold", True))
        ttl = args.get("ttl_seconds")
        BRIDGE.publish(TOPIC_EP_AI_SHOW, {"image": encode_png_b64(img), "hold": hold, "ttl": ttl})
        return {"ok": True, "width": WIDTH, "height": HEIGHT, "hold": hold, "ttl_seconds": ttl}

    if name == "epaper_release":
        BRIDGE.publish(TOPIC_EP_AI_RELEASE, {"release": True})
        return {"ok": True, "released": True}

    if name == "epaper_clear":
        hold = bool(args.get("hold", False))
        ttl = args.get("ttl_seconds")
        BRIDGE.publish(TOPIC_EP_AI_CLEAR, {"hold": hold, "ttl": ttl})
        return {"ok": True, "cleared": True, "hold": hold, "ttl_seconds": ttl}

    if name == "epaper_status":
        return BRIDGE.get_status()

    raise ValueError(f"Unknown tool: {name}")


def send_response(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def handle_request(req):
    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    if method == "notifications/initialized" or req_id is None:
        return

    if method == "initialize":
        send_response({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "ledrack-epaper", "version": "1.0.0"},
            },
        })
        return

    if method == "ping":
        send_response({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        send_response({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        return

    if method == "tools/call":
        tool_name = params.get("name")
        tool_args = params.get("arguments") or {}
        try:
            result = call_tool(tool_name, tool_args)
            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result)}],
                    "isError": False,
                },
            })
        except Exception as e:
            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {e}"}],
                    "isError": True,
                },
            })
        return

    send_response({
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    })


def main():
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            log(f"Invalid JSON: {e}")
            continue
        handle_request(req)


if __name__ == "__main__":
    main()
