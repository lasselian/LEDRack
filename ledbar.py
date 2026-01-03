#!/usr/bin/env python3
import time
import math
import json
import copy
import os
import board
import neopixel
import paho.mqtt.client as mqtt

# =====================
# KONFIGURASJON
# =====================
NUM_LEDS = 25
GPIO_PIN = board.D18
BRIGHTNESS = 0.25

# Defaults (will be overwritten by secrets.txt)
MQTT_BROKER = "localhost"
MQTT_PORT = 1883
MQTT_USER = ""
MQTT_PASS = ""

def load_secrets():
    global MQTT_BROKER, MQTT_PORT, MQTT_USER, MQTT_PASS
    try:
        if os.path.exists("secrets.js"):
            with open("secrets.js", "r") as f:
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
        elif os.path.exists("secrets.txt"):
             # Fallback to old format just in case
            with open("secrets.txt", "r") as f:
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

TOPIC_MODE = "ledstrip/mode"

TOPIC_EDITOR = "ledstrip/editor"
TOPIC_SAVE = "ledstrip/save"
TOPIC_PRESETS = "ledstrip/presets"

EDITOR_TIMEOUT = 1.0  # sek uten editor-data → fallback til mode

TAU = math.tau

# =====================
# STATE
# =====================
target_mode = "idle"


saved_animations = {}
ANIM_FILE = "animations.json"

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

# =====================
# HELPERS
# =====================
def clamp(v):
    return max(0, min(int(v), 255))

def smoothstep(x):
    x = max(0.0, min(x, 1.0))
    return x * x * (3 - 2 * x)

def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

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
    publish_presets()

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
# MQTT
# =====================
def on_connect(client, userdata, flags, rc):
    print("[MQTT] connected")
    client.subscribe(TOPIC_MODE)

    client.subscribe(TOPIC_EDITOR)
    client.subscribe(TOPIC_SAVE)
    publish_presets()

def on_message(client, userdata, msg):
    global target_mode
    global editor_layers, editor_last_update, editor_active

    payload = msg.payload.decode(errors="ignore")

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
            if name and layers:
                saved_animations[name] = layers
                save_animations()
                print(f"[SAVE] Saved mode: {name}")
        except Exception as e:
            print("[SAVE] Error:", e)
        return

    if msg.topic == TOPIC_MODE:
        mode = payload.strip().lower()
        target_mode = mode
        print(f"[MODE] → {target_mode}")
        print(f"[MODE] → {target_mode}")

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
    state = [[0.0, 0.0, 0.0] for _ in range(NUM_LEDS)]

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
             noise_scroll = t * speed + phase * TAU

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
client = mqtt.Client()
client.username_pw_set(MQTT_USER, MQTT_PASS)
client.on_connect = on_connect
client.on_message = on_message
client.connect(MQTT_BROKER, MQTT_PORT, 60)
client.loop_start()

print("LED controller started (editor + idle + error)")

# =====================
# MAIN LOOP
# =====================

load_animations()
boot_animation()

try:
    while True:
        now = time.monotonic()

        if editor_active and now - editor_last_update > EDITOR_TIMEOUT:
            editor_active = False

        frame = [(0, 0, 0)] * NUM_LEDS

        if editor_active:
            render_layers(frame, editor_layers)
        else:
            if target_mode == "error":
                step_error(frame)
            elif target_mode == "idle":
                # Check if we have an overwritten 'idle', otherwise use hardcoded
                if "idle" in saved_animations:
                    render_layers(frame, saved_animations["idle"])
                else:
                    step_idle(frame)
            elif target_mode in saved_animations:
                render_layers(frame, saved_animations[target_mode])
            else:
                 # Fallback / Black
                 pass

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
