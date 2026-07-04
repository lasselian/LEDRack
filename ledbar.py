#!/usr/bin/env python3
import time
import math
import json
import os
import threading
import base64
import io
import paho.mqtt.client as mqtt
import board
import neopixel

# =====================
# KONFIGURASJON
# =====================
NUM_LEDS = 25
GPIO_PIN = board.D18
BRIGHTNESS = 0.25

# Anchor data files to the script directory so the service works
# regardless of the working directory it is started from (e.g. systemd)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Defaults (will be overwritten by secrets.txt)
MQTT_BROKER = "localhost"
MQTT_PORT = 1883
MQTT_USER = ""
MQTT_PASS = ""

def load_secrets():
    global MQTT_BROKER, MQTT_PORT, MQTT_USER, MQTT_PASS
    secrets_js = os.path.join(BASE_DIR, "secrets.js")
    secrets_txt = os.path.join(BASE_DIR, "secrets.txt")
    try:
        if os.path.exists(secrets_js):
            with open(secrets_js, "r") as f:
                for line in f:
                    if ":" in line:
                        # Simple parsing for JS object keys
                        # e.g: MQTT_BROKER: "192.168.50.115",
                        key, val = line.strip().split(":", 1)
                        key = key.strip()
                        val = val.strip().strip(",").strip('"').strip("'")
                        
                        if key == "MQTT_BROKER": MQTT_BROKER = val
                        elif key == "MQTT_PORT": MQTT_PORT = int(val)
                        elif key == "MQTT_USER": MQTT_USER = val
                        elif key == "MQTT_PASS": MQTT_PASS = val
            print(f"[SECRETS] Loaded from secrets.js (Broker: {MQTT_BROKER})")
        elif os.path.exists(secrets_txt):
             # Fallback to old format just in case
            with open(secrets_txt, "r") as f:
                for line in f:
                    if "=" in line:
                        key, val = line.strip().split("=", 1)
                        if key == "MQTT_BROKER": MQTT_BROKER = val
                        elif key == "MQTT_PORT": MQTT_PORT = int(val)
                        elif key == "MQTT_USER": MQTT_USER = val
                        elif key == "MQTT_PASS": MQTT_PASS = val
            print(f"[SECRETS] Loaded from secrets.txt (Broker: {MQTT_BROKER})")
        else:
            print("[SECRETS] secrets.js not found, using defaults")
    except Exception as e:
        print("[SECRETS] Error loading secrets:", e)

load_secrets()

# Topics
TOPIC_MODE = "ledstrip/mode"
TOPIC_PRESETS = "ledstrip/presets"
TOPIC_EDITOR = "ledstrip/editor"
TOPIC_SAVE = "ledstrip/save"
TOPIC_DELETE = "ledstrip/delete"
TOPIC_REQUEST_LOAD = "ledstrip/request_load"
TOPIC_LOAD_DATA = "ledstrip/load_data"
TOPIC_DISPLAY = "ledstrip/display_storage"

# E-Paper Topics
TOPIC_EP_PREVIEW = "ledstrip/epaper/preview"
TOPIC_EP_SAVE = "ledstrip/epaper/save"
TOPIC_EP_REQ_LIST = "ledstrip/epaper/req_list"
TOPIC_EP_LIST = "ledstrip/epaper/list"
TOPIC_EP_REQ_LOAD = "ledstrip/epaper/req_load"
TOPIC_EP_LOAD = "ledstrip/epaper/load"
TOPIC_EP_DELETE = "ledstrip/epaper/delete"
TOPIC_EP_SHOW = "ledstrip/epaper/show"

EDITOR_TIMEOUT = 1.0  # sek uten editor-data → fallback til mode

# Timeout
MQTT_TIMEOUT = 70 * 60 # 70 minutes
last_mqtt_time = time.monotonic()
timeout_triggered = False

TAU = math.tau

# =====================
# STATE
# =====================
target_mode = "idle"


saved_animations = {}
ANIM_FILE = os.path.join(BASE_DIR, "animations.json")
SCENES_FILE = os.path.join(BASE_DIR, "ep_scenes.json")

editor_layers = []
editor_last_update = 0.0
editor_active = False

START_TIME = time.monotonic()
CENTER = (NUM_LEDS - 1) / 2
ERROR_BLINK = 0.25

# =====================
# LED SETUP
# =====================
pixels = neopixel.NeoPixel(
    GPIO_PIN,
    NUM_LEDS,
    brightness=BRIGHTNESS,
    auto_write=False
)

# Optimization: Pre-allocate buffers to avoid GC pressure
GLOBAL_STATE = [[0.0, 0.0, 0.0] for _ in range(NUM_LEDS)]

# =====================
# E-PAPER DISPLAY
# =====================

HAS_EPD = False
# Serializes access to the e-paper display: updates are dispatched from
# multiple daemon threads and concurrent SPI access corrupts the panel.
EPD_LOCK = threading.Lock()
try:
    # Sticker says V4, so we prioritize V4!
    from waveshare_epd import epd2in13b_V4
    from PIL import Image, ImageDraw, ImageFont
    HAS_EPD = True
    EPD_MODULE = epd2in13b_V4
    print("[EPD] Libraries loaded (Driver: epd2in13b_V4 - CONFIRMED)")
except Exception:
    try:
         # Fallback to V3
         from waveshare_epd import epd2in13b_V3
         from PIL import Image, ImageDraw, ImageFont
         HAS_EPD = True
         EPD_MODULE = epd2in13b_V3
         print("[EPD] Libraries loaded (Driver: epd2in13b_V3 - FALLBACK)")
    except Exception as e:
         print(f"[EPD] Unavailable ({e}). Skipping display support.")

def update_storage_display(data):
    if not HAS_EPD:
        return

    EPD_LOCK.acquire()
    try:
        percent = float(data.get("percent", 0))
        containers = int(data.get("containers", 0))
        
        epd = EPD_MODULE.EPD()
        epd.init()
        
        # Dimensions (Landscape)
        # Note: We assume the display is used horizontally
        w, h = epd.height, epd.width 
        
        # Buffers (255 = White)
        img_black = Image.new('1', (w, h), 255) 
        draw_black = ImageDraw.Draw(img_black)
        img_red = Image.new('1', (w, h), 255)
        draw_red = ImageDraw.Draw(img_red)
        
        # Fonts
        try:
            # Try loading a nice system font
            font_header = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 14)
            font_label = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 10)
            font_val = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 10)
        except OSError:
            # Fallback
            font_header = ImageFont.load_default()
            font_label = font_header
            font_val = font_header

        # --- 1. HEADER (Black Bar) ---
        draw_black.rectangle((0, 0, w, 20), fill=0) # Black bg
        draw_black.text((5, 2), "NAS SERVER", font=font_header, fill=255) # White text
        
        # Uptime (Red Text, Transparent/Black background)
        uptime_text = str(data.get("uptime", "?d"))
        # Using Bold font (font_label is Bold 10, let's stick to that or use header font if space allows)
        # font_header is 14px (might be tight on 20px bar). font_label is 10px bold.
        # Let's use font_label (Bold 10) for safety and clarity.
        
        # Calculate width
        uptime_w = len(uptime_text) * 8 + 5
        
        box_x = w - uptime_w - 5
        # draw_black.rectangle... REMOVED (No white box)
        
        # Draw Bold White Text (Readable!)
        # Back to draw_black with fill=255 (White)
        draw_black.text((box_x, 4), uptime_text, font=font_label, fill=255)

        # --- 2. STORAGE (Red Bar) ---
        draw_black.text((5, 30), "DISK USAGE:", font=font_label, fill=0)
        
        bar_x, bar_y = 5, 45
        bar_w, bar_h = w - 45, 12 # Leave space for text
        
        # Outline
        draw_black.rectangle((bar_x, bar_y, bar_x + bar_w, bar_y + bar_h), outline=0)
        
        # Fill (Red)
        fill_w = int(bar_w * (percent / 100))
        if fill_w > 0:
            draw_red.rectangle((bar_x + 1, bar_y + 1, bar_x + fill_w, bar_y + bar_h - 1), fill=0) # 0 in red buffer = Red
            
        # Percentage text
        draw_black.text((w - 35, 44), f"{int(percent)}%", font=font_label, fill=0)

        # --- 3. APPS/CONTAINERS (Visual Dots) ---
        draw_black.text((5, 70), f"ACTIVE APPS: ({containers})", font=font_label, fill=0)
        
        dot_size = 8
        dot_gap = 4
        start_x, start_y = 5, 85
        
        # Draw a maximum of 18 dots to avoid overflow
        max_dots = 18
        for i in range(min(containers, max_dots)):
            x = start_x + (i * (dot_size + dot_gap))
            # Draw box in Black, maybe fill with Red?
            draw_black.rectangle((x, start_y, x + dot_size, start_y + dot_size), outline=0)
            draw_red.rectangle((x + 2, start_y + 2, x + dot_size - 2, start_y + dot_size - 2), fill=0)
            
        if containers > max_dots:
             draw_black.text((start_x + (max_dots * (dot_size + dot_gap)), start_y), "+", font=font_label, fill=0)

        # Update
        epd.display(epd.getbuffer(img_black), epd.getbuffer(img_red))
        epd.sleep()
        print(f"[EPD] System Storage Updated: {percent}%")
        
    except Exception as e:
        print(f"[EPD] Update failed: {e}")
    finally:
        EPD_LOCK.release()

def show_alert_screen():
    if not HAS_EPD:
        return

    EPD_LOCK.acquire()
    try:
        epd = EPD_MODULE.EPD()
        epd.init()
        # Full update needed for dramatic change
        epd.Clear() 
        
        w, h = epd.height, epd.width 
        
        # Buffers
        # Black Buffer: Fill 0 (All Black Background)
        img_black = Image.new('1', (w, h), 0) 
        draw_black = ImageDraw.Draw(img_black)
        
        # Red Buffer: Fill 255 (Transparent/White Background)
        img_red = Image.new('1', (w, h), 255)
        draw_red = ImageDraw.Draw(img_red)
        
        # Fonts (Large!)
        # Use helper to find best available system font
        # User requested 20% smaller than 70 -> ~56
        font_alert = get_font(56)

        text = "ALERT!"
        
        # Centering Logic using textbbox (newer Pillow) or getsize (older Pillow)
        try:
            # Pillow >= 9.2.0
            bbox = draw_black.textbbox((0, 0), text, font=font_alert)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
        except AttributeError:
            try:
                # Pillow < 9.2.0 (getsize is deprecated but works on old vers)
                text_w, text_h = font_alert.getsize(text)
            except AttributeError:
                # Ancient logic
                text_w = len(text) * 40 
                text_h = 56
            
        x = (w - text_w) // 2
        y = (h - text_h) // 2
        
        # Drawing Logic: "Red text with White stroke on Black background"
        
        # 1. Black Buffer (Background is 0=Black)
        # We need the TEXT shape to be White (255) so it stands out from the black bg.
        # AND we want a stroke around it.
        # Actually, user wants RED text. 
        # On e-Paper:
        # - Black Buffer controls Black/White pixels.
        # - Red Buffer controls Red/White pixels.
        # To get Red Text on Black BG with White Border:
        # -> Black Buffer: Draw the text shape as WHITE (255) with a thick stroke also WHITE (255).
        #    This creates a "hole" in the black background.
        # -> Red Buffer: Draw the text shape as RED (0) without stroke (or thinner stroke).
        #    This fills the "hole" with red.
        
        # Draw White Blob (Body + Stroke) on Black Buffer
        draw_black.text((x, y), text, font=font_alert, fill=255, stroke_width=3, stroke_fill=255)
        
        # Draw Red Body on Red Buffer
        draw_red.text((x, y), text, font=font_alert, fill=0)
        
        # Update
        epd.display(epd.getbuffer(img_black), epd.getbuffer(img_red))
        epd.sleep()
        print(f"[EPD] SHOWING ALERT SCREEN!")
        
    except Exception as e:
        print(f"[EPD] Alert failed: {e}")
    finally:
        EPD_LOCK.release()

def show_error_screen():
    if not HAS_EPD:
        return

    EPD_LOCK.acquire()
    try:
        epd = EPD_MODULE.EPD()
        epd.init()
        epd.Clear() 
        w, h = epd.height, epd.width 
        
        # Black BG
        img_black = Image.new('1', (w, h), 0) 
        draw_black = ImageDraw.Draw(img_black)
        img_red = Image.new('1', (w, h), 255)
        draw_red = ImageDraw.Draw(img_red)
        
        # Font size 40 for 2 lines
        font_err = get_font(40)
        
        lines = ["HA", "error"]
        
        # Calculate total height to center the block
        # Approximation for line height
        line_h = 45 
        total_h = len(lines) * line_h
        start_y = (h - total_h) // 2
        
        for i, line in enumerate(lines):
            # Center each line horizontally
            try:
                bbox = draw_black.textbbox((0, 0), line, font=font_err)
                lw = bbox[2] - bbox[0]
            except:
                lw = len(line) * 25
            
            lx = (w - lw) // 2
            ly = start_y + (i * line_h)
            
            # White Stroke
            draw_black.text((lx, ly), line, font=font_err, fill=255, stroke_width=3, stroke_fill=255)
            # Red Fill
            draw_red.text((lx, ly), line, font=font_err, fill=0)
            
        epd.display(epd.getbuffer(img_black), epd.getbuffer(img_red))
        epd.sleep()
        print(f"[EPD] SHOWING HA ERROR SCREEN!")
        
    except Exception as e:
        print(f"[EPD] Error screen failed: {e}")
    finally:
        EPD_LOCK.release()


# =====================
# HELPERS
# =====================
def clamp(v):
    return max(0, min(int(v), 255))

def get_font(size):
    # Try multiple common paths for Raspberry Pi / Linux
    font_paths = [
        "/usr/share/fonts/truetype/piboto/Piboto-Bold.ttf",  # RPi OS default
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf", 
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    
    for path in font_paths:
        try:
            font = ImageFont.truetype(path, size)
            # print(f"[FONT] Loaded: {path}") # Debug
            return font
        except OSError:
            continue
            
    print(f"[FONT] WARNING: No TTF fonts found! Using tiny default.")
    return ImageFont.load_default()

def smoothstep(x):
    x = max(0.0, min(x, 1.0))
    return x * x * (3 - 2 * x)

def hex_to_rgb(h):
    # Layer colors arrive over MQTT/JSON; never let a bad value crash the renderer
    try:
        h = h.lstrip("#")
        if len(h) == 3:  # shorthand like "f00"
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))
    except (ValueError, AttributeError, IndexError):
        return (0, 0, 0)

# 1D Value Noise (Pseudo-random)
def fract(x): return x - math.floor(x)
def hash_noise(n): return fract(math.sin(n * 12.9898) * 43758.5453)
def noise(x):
    i = math.floor(x)
    f = fract(x)
    u = f * f * (3.0 - 2.0 * f)
    return hash_noise(i) * (1.0 - u) + hash_noise(i + 1.0) * u

def load_animations():
    global saved_animations
    if os.path.exists(ANIM_FILE):
        try:
            with open(ANIM_FILE, "r") as f:
                saved_animations = json.load(f)
            print(f"[DATA] Loaded {len(saved_animations)} animations")
        except Exception as e:
            print("[DATA] Load failed:", e)

def find_animation(name):
    # Exact match first, then case-insensitive fallback (mode payloads
    # were historically lowercased while preset names keep their case)
    if name in saved_animations:
        return saved_animations[name]
    lname = name.lower()
    for key, layers in saved_animations.items():
        if key.lower() == lname:
            return layers
    return None

def save_animations():
    try:
        with open(ANIM_FILE, "w") as f:
            json.dump(saved_animations, f)
        print("[DATA] Saved animations")
    except Exception as e:
        print("[DATA] Save failed:", e)
    publish_presets()

def publish_presets():
    try:
        if client:
            presets = list(saved_animations.keys())
            client.publish(TOPIC_PRESETS, json.dumps(presets), retain=True)
            print("[MQTT] Published presets:", presets)
    except Exception as e:
        print("[MQTT] Preset publish failed:", e)

def boot_animation():
    print("[BOOT] Playing boot animation...")
    color = (0, 255, 0)
    msg = (0, 0, 0)
    for _ in range(5):
        pixels.fill(color)
        pixels.show()
        time.sleep(0.2)
        pixels.fill(msg)
        pixels.show()
        time.sleep(0.2)
    print("[BOOT] Done")


# =====================
# E-PAPER STORAGE
# =====================
ep_scenes = {}

def load_ep_scenes():
    global ep_scenes
    if os.path.exists(SCENES_FILE):
        try:
            with open(SCENES_FILE, "r") as f:
                ep_scenes = json.load(f)
            print(f"[EP STORAGE] Loaded {len(ep_scenes)} scenes")
        except Exception as e:
            print("[EP STORAGE] Load error:", e)
            ep_scenes = {}
    else:
        ep_scenes = {}

def save_ep_scenes():
    try:
        with open(SCENES_FILE, "w") as f:
            json.dump(ep_scenes, f)
    except Exception as e:
        print("[EP STORAGE] Save error:", e)

# =====================
# MQTT
# =====================
def on_connect(client, userdata, flags, rc):
    print("[MQTT] connected")
    client.subscribe(TOPIC_MODE)

    client.subscribe(TOPIC_EDITOR)
    client.subscribe(TOPIC_SAVE)
    client.subscribe(TOPIC_REQUEST_LOAD)
    client.subscribe(TOPIC_DELETE)
    client.subscribe(TOPIC_DISPLAY)
    # EP
    client.subscribe(TOPIC_EP_PREVIEW)
    client.subscribe(TOPIC_EP_SAVE)
    client.subscribe(TOPIC_EP_REQ_LIST)
    client.subscribe(TOPIC_EP_REQ_LOAD)
    client.subscribe(TOPIC_EP_DELETE)
    client.subscribe(TOPIC_EP_SHOW)
    publish_presets()

def on_message(client, userdata, msg):
    global target_mode
    global editor_layers, editor_last_update, editor_active
    global last_mqtt_time, timeout_triggered

    # Reset timeout on ANY message
    last_mqtt_time = time.monotonic()
    timeout_triggered = False

    payload = msg.payload.decode(errors="ignore")

    if msg.topic == TOPIC_DELETE:
        try:
            data = json.loads(payload)
            name = data.get("name")
            if name and name in saved_animations:
                print(f"[DELETE] Deleting '{name}'")
                del saved_animations[name]
                save_animations()
        except Exception as e:
             print("[DELETE] Error:", e)
        return

    if msg.topic == TOPIC_REQUEST_LOAD:
        try:
            data = json.loads(payload)
            name = data.get("name")
            if name and name in saved_animations:
                print(f"[LOAD] Sending data for '{name}'")
                resp = {
                     "name": name,
                     "layers": saved_animations[name]
                }
                client.publish(TOPIC_LOAD_DATA, json.dumps(resp))
        except Exception as e:
             print("[LOAD] Error:", e)
        return

    if msg.topic == TOPIC_EDITOR:
        try:
            data = json.loads(payload)
            if data.get("mode") == "editor":
                editor_layers = data.get("layers", [])
                print("[EDITOR ORDER]", [l["type"] for l in editor_layers])
                editor_last_update = time.monotonic()
                editor_active = True
        except Exception as e:
            print("[EDITOR] parse error:", e)
        return

    if msg.topic == TOPIC_SAVE:
        try:
            data = json.loads(payload)
            name = data.get("name")
            layers = data.get("layers")
            if name and layers is not None:
                saved_animations[name] = layers
                save_animations()
                print(f"[SAVE] Saved mode: {name}")
        except Exception as e:
            print("[SAVE] Error:", e)
        return

    if msg.topic == TOPIC_DISPLAY:
        print(f"[DEBUG] Received storage payload: {msg.payload}")
        try:
            data = json.loads(msg.payload.decode())
            # Run in background thread like the other EPD updates: a panel
            # refresh takes ~15s and would block all other MQTT messages
            t = threading.Thread(target=update_storage_display, args=(data,))
            t.daemon = True
            t.start()
        except Exception as e:
            print(f"Error parsing display data: {e}")
        return

    if msg.topic == TOPIC_MODE:
        # Built-in modes are matched case-insensitively; the raw name is kept
        # so saved animations with mixed-case names still resolve
        raw_mode = payload.strip()
        mode = raw_mode.lower()

        if mode == "alert":
            print("[MODE] ALERT TRIGGERED!")
            target_mode = "alert" # Update LEDs immediately
            
            # Run e-Paper update in background thread to avoid blocking LEDs
            t = threading.Thread(target=show_alert_screen)
            t.daemon = True # Ensure thread doesn't block shutdown
            t.start()
            return
            
        if mode == "ha_error":
            print("[MODE] MANUAL HA ERROR TRIGGERED!")
            target_mode = "alert" # Use alert LED preset too?
            t = threading.Thread(target=show_error_screen)
            t.daemon = True
            t.start()
            return

        target_mode = mode if mode in ("error", "idle") else raw_mode
        print(f"[MODE] → {target_mode}")
        return

    # E-PAPER HANDLERS
    if msg.topic == TOPIC_EP_REQ_LIST:
        print("[EP] Request List")
        resp = list(ep_scenes.keys())
        client.publish(TOPIC_EP_LIST, json.dumps(resp))
        return

    if msg.topic == TOPIC_EP_SAVE:
        try:
            data = json.loads(payload)
            name = data.get("name")
            scene_data = data.get("data")
            image_data = data.get("image")
            
            if name and scene_data:
                # Store as dict, backward compatible if we check type on load
                ep_scenes[name] = {
                    "data": scene_data,
                    "image": image_data
                }
                save_ep_scenes()
                print(f"[EP] Saved scene: {name}")
                # Broadcast update
                resp = list(ep_scenes.keys())
                client.publish(TOPIC_EP_LIST, json.dumps(resp))
        except Exception as e:
            print("[EP] Save error:", e)
        return

    if msg.topic == TOPIC_EP_DELETE:
        try:
            data = json.loads(payload)
            name = data.get("name")
            if name in ep_scenes:
                del ep_scenes[name]
                save_ep_scenes()
                print(f"[EP] Deleted: {name}")
                # Broadcast update
                resp = list(ep_scenes.keys())
                client.publish(TOPIC_EP_LIST, json.dumps(resp))
        except Exception as e:
            print("[EP] Delete error:", e)
            
    if msg.topic == TOPIC_EP_REQ_LOAD:
        try:
            data = json.loads(payload)
            name = data.get("name")
            if name in ep_scenes:
                print(f"[EP] Loading: {name}")
                entry = ep_scenes[name]
                
                # Handle new dict format vs old string format
                scene_json = entry
                if isinstance(entry, dict) and "data" in entry:
                    scene_json = entry["data"]
                    
                resp = {"name": name, "data": scene_json}
                client.publish(TOPIC_EP_LOAD, json.dumps(resp))
        except Exception as e:
             print("[EP] Load error:", e)
             
    if msg.topic == TOPIC_EP_PREVIEW:
        print("[EP] Preview Received")
        try:
            data = json.loads(payload)
            b64 = data.get("image")
            if b64:
                # Threading ensures we don't block
                t = threading.Thread(target=render_ep_preview, args=(b64,))
                t.daemon = True
                t.start()
        except Exception as e:
            print("[EP] Preview error:", e)

    if msg.topic == TOPIC_EP_SHOW:
        try:
             name = payload.strip() # Default to raw string
             try:
                 # Try parsing as JSON object
                 data = json.loads(payload)
                 if isinstance(data, dict) and "name" in data:
                     name = data["name"]
                 elif isinstance(data, str):
                     name = data # Handle JSON string "name"
             except:
                 pass # Keep raw string
                 
             if name in ep_scenes:
                 entry = ep_scenes[name]
                 if isinstance(entry, dict) and "image" in entry and entry["image"]:
                     # Render it
                     t = threading.Thread(target=render_ep_preview, args=(entry["image"],))
                     t.daemon = True
                     t.start()
                     print(f"[EP] Showing saved scene: {name}")
                 else:
                     print(f"[EP] Scene '{name}' has no image data (save it again to generate)")
             else:
                 print(f"[EP] Scene '{name}' not found")
        except Exception as e:
            print("[EP] Show error:", e)


def render_ep_preview(b64_string):
    if not HAS_EPD:
        return

    EPD_LOCK.acquire()
    try:
        # Decode
        img_data = base64.b64decode(b64_string)
        src_img = Image.open(io.BytesIO(img_data)).convert("RGB")
        
        epd = EPD_MODULE.EPD()
        epd.init()
        
        w, h = epd.height, epd.width  # 250, 122 typically
        
        # Source might be different size, resize
        src_img = src_img.resize((w, h))
        
        # Prepare buffers (1 = White, 0 = Color)
        img_black = Image.new('1', (w, h), 255)
        img_red = Image.new('1', (w, h), 255)
        
        pixels = src_img.load()
        
        # First pass: Extract red pixels into separate buffer
        red_mask = [[False] * w for _ in range(h)]
        for y in range(h):
            for x in range(w):
                r, g, b = pixels[x, y]
                # Detect red-ish pixels
                if r > 150 and g < 100 and b < 100:
                    red_mask[y][x] = True
                    img_red.putpixel((x, y), 0)
        
        # Second pass: Floyd-Steinberg dithering for grayscale (non-red pixels)
        # Convert to grayscale as float array
        gray = [[0.0] * w for _ in range(h)]
        for y in range(h):
            for x in range(w):
                if not red_mask[y][x]:
                    r, g, b = pixels[x, y]
                    # Luminance formula
                    gray[y][x] = 0.299 * r + 0.587 * g + 0.114 * b
                else:
                    gray[y][x] = 255  # Red pixels are white in black channel
        
        # Floyd-Steinberg dithering
        for y in range(h):
            for x in range(w):
                if red_mask[y][x]:
                    continue  # Skip red pixels
                    
                old_pixel = gray[y][x]
                new_pixel = 255 if old_pixel > 127 else 0
                
                # Set pixel
                if new_pixel == 0:
                    img_black.putpixel((x, y), 0)  # Black
                
                # Calculate error
                error = old_pixel - new_pixel
                
                # Distribute error to neighbors (Floyd-Steinberg coefficients)
                if x + 1 < w:
                    gray[y][x + 1] += error * 7 / 16
                if y + 1 < h:
                    if x > 0:
                        gray[y + 1][x - 1] += error * 3 / 16
                    gray[y + 1][x] += error * 5 / 16
                    if x + 1 < w:
                        gray[y + 1][x + 1] += error * 1 / 16
                    
        epd.display(epd.getbuffer(img_black), epd.getbuffer(img_red))
        epd.sleep()
        print("[EP] Preview Updated (with dithering)")
        
    except Exception as e:
        print(f"[EP] Render failed: {e}")
    finally:
        EPD_LOCK.release()


# =====================
# MODE: IDLE
# =====================
def step_idle(buf):
    t = time.monotonic() - START_TIME
    num_leds = len(buf)

    for i in range(num_leds):
        x = i / (num_leds - 1)
        r, g, b = 0.0, 0.0, 0.0

        # Layer 0: wave
        p = (t * 1 + 0.000) % 2
        pos = p if p < 1 else 2 - p
        e = math.exp(-((x - pos)**2) / (2 * 0.15**2)) * 1
        lr, lg, lb = 255 * e, 255 * e, 255 * e
        r, g, b = lr, lg, lb

        # Layer 1: wave
        p = (t * 1 + 1.068) % 2
        pos = p if p < 1 else 2 - p
        e = math.exp(-((x - pos)**2) / (2 * 0.15**2)) * 1
        lr, lg, lb = 255 * e, 255 * e, 255 * e
        r = lr + r * (1 - min(1, e))
        g = lg + g * (1 - min(1, e))
        b = lb + b * (1 - min(1, e))

        buf[i] = (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))


# =====================
# MODE: ERROR
# =====================
def step_error(buf):
    for i in range(NUM_LEDS):
        buf[i] = (0, 0, 0)

    if int(time.monotonic() / ERROR_BLINK) % 2 == 0:
        buf[NUM_LEDS // 2] = (200, 0, 0)

# =====================
# RENDERER
# =====================
def apply_modulators(layer, t):
    # Returns a flattened/modulated params dict (merging layer root and params)
    # We create a clean dict with all scalable properties
    
    # Base properties
    res = {
        "speed": layer.get("params", {}).get("speed", 1.0),
        "width": layer.get("params", {}).get("width", 0.15),
        "radius": layer.get("params", {}).get("radius", 0.35),
        "density": layer.get("params", {}).get("density", 0.1),
        "intensity": layer.get("params", {}).get("intensity", 1.0),
        "brightness": layer.get("brightness", 1.0),
        "phase": layer.get("phase", 0.0)
    }
    
    modulators = layer.get("modulators", [])
    if not modulators:
        return res
        
    for mod in modulators:
        target = mod.get("target")
        if target not in res:
            continue
            
        rate = mod.get("rate", 1.0)
        amp = mod.get("amp", 0.0)
        phase = mod.get("phase", 0.0)
        m_type = mod.get("type", "sine")
        
        # Eval LFO
        p = (t * rate + phase) % 1.0
        osc = 0.0
        
        if m_type == "sine":
            osc = math.sin(p * TAU)
        elif m_type == "square":
            osc = 1.0 if p < 0.5 else -1.0
        elif m_type == "tri":
            osc = (4 * p - 1) if p < 0.5 else (3 - 4 * p)
        # saw / noise could be added here
        
        res[target] += osc * amp
        
    return res

def render_layers(buf, layers):
    t = time.monotonic()
    
    # Reuse global buffer, clear it manually
    for i in range(NUM_LEDS):
        GLOBAL_STATE[i][0] = 0.0
        GLOBAL_STATE[i][1] = 0.0
        GLOBAL_STATE[i][2] = 0.0
        
    state = GLOBAL_STATE

    for layer in layers:
        if not layer.get("enabled", True):
            continue

        typ = layer.get("type")
        raw_params = layer.get("params", {})
        
        # modulation
        # This returns a flat dict of "speed", "width", "brightness" etc with LFO applied
        # Note: "color", "blend", "waveType" are NOT modulated yet (strings)
        mods = apply_modulators(layer, t)
        
        # Extract modulated values
        speed = mods["speed"]
        width = mods["width"]
        brightness = max(0.0, mods["brightness"])
        phase = mods["phase"]
        
        gamma = layer.get("gamma", 1.0)
        blend = layer.get("blend", "over")
        color_hex = layer.get("color", "#000000")
        cr, cg, cb = hex_to_rgb(color_hex)
        
        # Noise Specific
        noise_scale = 10.0
        noise_scroll = 0.0
        if typ == "noise":
             # Width = Scale, Speed = Scroll
             if width > 0: noise_scale = 1.0 / width
             
             spd = speed
             if raw_params.get("waveType") == "right":
                 spd = -spd
                 
             noise_scroll = t * spd + phase * TAU

        # Strobe Specific
        strobe_on = True
        if typ == "strobe":
             # Speed = Hz (approx x4 mapping from slider 0-1 range to be useful), Width = Duty
             freq = speed * 4 if speed > 0 else 0
             duty = max(0.01, min(0.99, width * 2))
             
             if freq > 0:
                 period = 1.0 / freq
                 phase_t = (t + phase) % period
                 if phase_t >= period * duty:
                     strobe_on = False
             else:
                 strobe_on = False # 0 frequency = off? or always on? let's say off
        
        # Wave specific
        wave_pos = 0.0
        wave_type = raw_params.get("waveType", "bounce")
        if typ == "wave":
             if wave_type == "left":
                range_val = 1 + 4 * width
                offset = 2 * width
                wave_pos = ((1 - ((t * speed + phase * TAU) % 1)) * range_val) - offset
             elif wave_type == "right":
                range_val = 1 + 4 * width
                offset = 2 * width
                wave_pos = (((t * speed + phase * TAU) % 1) * range_val) - offset
             else:
                p = (t * speed + phase * TAU) % 2
                wave_pos = p if p < 1 else 2 - p
        
        # Pre-calc denom for exp
        two_w_sq = 2 * width * width if width > 0.001 else 0.001
        
        # Sparkles specific
        s_density = mods["density"]
        s_intensity = mods["intensity"]
        
        # Center specific
        c_radius = mods["radius"]
        c_pulse = 0.0
        c_r0 = 0.0
        if typ == "center":
            c_pulse = smoothstep(0.5 + 0.5 * math.sin(t * speed + phase * TAU))
            c_r0 = 0.02 + c_pulse * c_radius
            two_w_sq = 2 * c_r0 * c_r0 # override for center
            if two_w_sq < 0.0001: two_w_sq = 0.0001
        
        # APPLY LAYER TO ALL PIXELS
        for i in range(NUM_LEDS):
             x = i / (NUM_LEDS - 1)
             e = 0.0
             
             if typ == "background":
                 e = 0.25
                 
             elif typ == "strobe":
                 if strobe_on: e = 1.0
             
             elif typ == "noise":
                 e = noise(x * noise_scale + noise_scroll)
             
             elif typ == "wave":
                 e = math.exp(-((x - wave_pos)**2) / two_w_sq)
                 
             elif typ == "center":
                 d = abs(x - 0.5)
                 e = math.exp(-(d*d) / two_w_sq)
                 
             elif typ == "sparkles":
                 # Hash function (must stay per pixel)
                 seed = math.sin((x * 37.7 + math.floor((t + phase) * speed)) * 12.9898) * 43758.5453
                 rnd = seed - math.floor(seed)
                 if rnd > 1 - s_density:
                     life = ((t + phase) * speed + rnd * 10) % 1
                     e = math.sin(life * math.pi) * s_intensity
             
             # Apply brightness & gamma
             e = (max(0.0, min(1.0, e)) * brightness) ** gamma
             
             # Blend logic using 'state' buffer
             sr, sg, sb = state[i]
             
             if blend == "over":
                a = min(1.0, e)
                nr = cr * a + sr * (1 - a)
                ng = cg * a + sg * (1 - a)
                nb = cb * a + sb * (1 - a)
             elif blend == "add":
                nr = sr + cr * e
                ng = sg + cg * e
                nb = sb + cb * e
             elif blend == "multiply":
                nr = sr * (cr * e) / 255
                ng = sg * (cg * e) / 255
                nb = sb * (cb * e) / 255
             else: # max
                nr = max(sr, cr * e)
                ng = max(sg, cg * e)
                nb = max(sb, cb * e)
             
             state[i] = [nr, ng, nb]

    # Write back to output buffer with clamping
    for i in range(NUM_LEDS):
        r, g, b = state[i]
        buf[i] = (clamp(r), clamp(g), clamp(b))

# =====================
# MQTT CLIENT
# =====================
try:
    # paho-mqtt >= 2.0 requires an explicit callback API version;
    # VERSION1 keeps the existing callback signatures valid
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1)
except AttributeError:
    client = mqtt.Client()  # paho-mqtt 1.x
client.username_pw_set(MQTT_USER, MQTT_PASS)
client.on_connect = on_connect
client.on_message = on_message

print("LED controller started (editor + idle + error)")

# =====================
# MAIN LOOP
# =====================

load_animations()
load_ep_scenes()
boot_animation()

# Start MQTT only after boot animation so the MQTT background thread
# does not interfere with neopixel DMA timing during the boot sequence.
# connect_async + loop_start retries in the background, so the LED loop
# runs even if the broker is unreachable at startup.
client.connect_async(MQTT_BROKER, MQTT_PORT, 60)
client.loop_start()

last_render_error = None

try:
    while True:
        now = time.monotonic()
        
        # Check MQTT Timeout
        if not timeout_triggered and (now - last_mqtt_time > MQTT_TIMEOUT):
            print(f"[TIMEOUT] No MQTT messages for {MQTT_TIMEOUT}s. Triggering HA Error.")
            timeout_triggered = True
            # Optional: Set LEDs to something? User didn't specify, maybe keep current or go red?
            # Let's just update screen for now.
            t = threading.Thread(target=show_error_screen)
            t.daemon = True
            t.start()
            
        if editor_active and now - editor_last_update > EDITOR_TIMEOUT:
            editor_active = False

        frame = [(0, 0, 0)] * NUM_LEDS

        # Layer data comes from MQTT/JSON, so a malformed layer must not
        # kill the process — fall back to the error blink instead
        try:
            if editor_active:
                render_layers(frame, editor_layers)
            else:
                if target_mode == "error":
                    step_error(frame)
                # elif target_mode == "alert": # Removed hardcoded alert
                #    step_alert(frame)
                elif target_mode == "idle":
                    # Check if we have an overwritten 'idle', otherwise use hardcoded
                    if "idle" in saved_animations:
                        render_layers(frame, saved_animations["idle"])
                    else:
                        step_idle(frame)
                else:
                    layers = find_animation(target_mode)
                    if layers is not None:
                        render_layers(frame, layers)
                    # else: Fallback / Black
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            if err != last_render_error:
                print(f"[RENDER] Failed ({err}), showing error blink")
                last_render_error = err
            step_error(frame)

        pixels[:] = frame
        pixels.show()
        time.sleep(0.02)

except KeyboardInterrupt:
    pass
finally:
    pixels.fill((0, 0, 0))
    pixels.show()
    client.loop_stop()
    client.disconnect()
