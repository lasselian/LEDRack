#!/usr/bin/env python3
import time
import math
import board
import neopixel
import paho.mqtt.client as mqtt
import copy

# =====================
# KONFIGURASJON
# =====================
NUM_LEDS = 25
GPIO_PIN = board.D18
BRIGHTNESS = 0.25

MQTT_BROKER = "192.168.50.115"
MQTT_PORT = 1883
MQTT_USER = "nas"
MQTT_PASS = "nas"

TOPIC_MODE = "ledstrip/mode"
TRANSITION_TIME = 2.0

# =====================
# GLOBAL STATE
# =====================
target_mode = "idle"
transition_active = False
transition_start = 0.0
frame_from = [(0, 0, 0)] * NUM_LEDS

CENTER = (NUM_LEDS - 1) / 2
START_TIME = time.monotonic()
ERROR_BLINK_ON = 0.2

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
# HJELPERE
# =====================
def smoothstep(x):
    x = max(0.0, min(x, 1.0))
    return x * x * (3 - 2 * x)

def clamp(v):
    return max(0, min(int(v), 255))

def lerp(a, b, t):
    return a + (b - a) * t

def blend(a, b, t):
    out = []
    for i in range(NUM_LEDS):
        out.append((
            clamp(lerp(a[i][0], b[i][0], t)),
            clamp(lerp(a[i][1], b[i][1], t)),
            clamp(lerp(a[i][2], b[i][2], t)),
        ))
    return out

# =====================
# MQTT
# =====================
def on_connect(client, userdata, flags, rc):
    print("MQTT connected")
    client.subscribe(TOPIC_MODE)

def on_message(client, userdata, msg):
    global target_mode, transition_active, transition_start, frame_from
    new_mode = msg.payload.decode().strip().lower()
    if new_mode == target_mode:
        return
    print(f"[MQTT] mode → {new_mode}")
    frame_from = copy.deepcopy(pixels[:])
    transition_active = True
    transition_start = time.monotonic()
    target_mode = new_mode

# =====================
# ANIMASJONER
# =====================
def step_off(buf):
    for i in range(NUM_LEDS):
        buf[i] = (0, 0, 0)

# ---------------------
# IDLE – EMBER CORE
# ---------------------
def step_idle(buf):
    t = time.monotonic() - START_TIME
    breathe = smoothstep(0.5 - 0.5 * math.cos(t * 0.32)) ** 1.8
    radius = 0.35 + (NUM_LEDS / 2.1 - 0.35) * breathe

    for i in range(NUM_LEDS):
        d = abs(i - CENTER)
        core = math.exp(-(d**2) / (2 * 0.18**2))
        field = math.exp(-(d**2) / (2 * radius**2))

        r = 6 + 220 * core * (1 - breathe) + 120 * field * breathe
        g = 1 + 60  * core * (1 - breathe) + 45  * field * breathe

        buf[i] = (clamp(r), clamp(g), 0)

# ---------------------
# STREAMING – AURORA
# ---------------------
def step_streaming(buf):
    t = time.monotonic() - START_TIME
    curtain = t * 0.045
    drift = 0.5 - 0.5 * math.sin(t * 0.18)
    osc = 0.08 * math.sin(t * 0.9 + 2.3)
    wave_pos = drift + osc

    for i in range(NUM_LEDS):
        x = i / (NUM_LEDS - 1)
        a = (
            math.sin(2 * math.pi * (x * 0.45 + curtain)) * 0.55 +
            math.sin(2 * math.pi * (x * 1.6 + curtain * 1.9 + 1.3)) * 0.30 +
            math.sin(2 * math.pi * (x * 3.8 - curtain * 3.5)) * 0.15
        )
        aurora = smoothstep(0.5 + 0.5 * a)
        wave = math.exp(-(abs(x - wave_pos)**2) / (2 * 0.055**2))
        intensity = min(0.25 + 0.65 * aurora + 0.9 * wave, 1.0)

        r = (15 + 25 * aurora + 60 * wave) * intensity
        g = (40 + 140 * aurora + 255 * wave) * intensity
        b = (35 + 90 * aurora + 35 * wave) * intensity

        buf[i] = (clamp(r), clamp(g), clamp(b))

# ---------------------
# DOWNLOADING – VERDANT FLOW
# ---------------------
def step_downloading(buf):
    t = time.monotonic() - START_TIME
    slow = smoothstep(0.5 + 0.5 * math.sin(t * 0.35))
    flow = t * 0.26

    for i in range(NUM_LEDS):
        x = i / (NUM_LEDS - 1)
        l1 = smoothstep(0.5 + 0.5 * math.sin(2 * math.pi * (x * 1.1 - flow)))
        l2 = smoothstep(0.5 + 0.5 * math.sin(2 * math.pi * (x * 3.2 - flow * 1.7 + 1.4)))
        pulse = 0.5 + 0.5 * math.sin(2 * math.pi * (x * 0.55 + t * 0.8))

        e = (l1 * 0.6 + l2 * 0.25 + pulse * 0.15)
        e = (e * (0.5 + 0.8 * slow)) ** 1.8

        buf[i] = (
            clamp(5  + 25  * e),
            clamp(20 + 235 * e),
            clamp(6  + 30  * e),
        )

# ---------------------
# NIGHTRIDER – BLACKOUT SCAN (HIGH CONTRAST, NO BLINK)
# ---------------------
def step_nightrider(buf):
    t = time.monotonic() - START_TIME

    # tregere, tyngre bevegelse
    speed = 0.38
    pos = (t * speed) % 2.0
    if pos > 1.0:
        pos = 2.0 - pos

    center = pos * (NUM_LEDS - 1)

    for i in range(NUM_LEDS):
        d = abs(i - center)

        # ekstremt lys kjerne
        core = math.exp(-(d**2) / (2 * 0.16**2))

        # veldig svak halo – kun for diffuser
        halo = math.exp(-(d**2) / (2 * 1.40**2))

        # nesten helt svart bakgrunn
        r = (255 * core) + (35 * halo)

        buf[i] = (clamp(r), 0, 0)


# ---------------------
# ERROR – HA OFFLINE
# ---------------------
def step_error_ha(buf):
    step_off(buf)
    if int(time.monotonic() / ERROR_BLINK_ON) % 2 == 0:
        buf[NUM_LEDS // 2] = (180, 0, 0)

# =====================
# MQTT CLIENT
# =====================
client = mqtt.Client()
client.username_pw_set(MQTT_USER, MQTT_PASS)
client.on_connect = on_connect
client.on_message = on_message
client.connect(MQTT_BROKER, MQTT_PORT, 60)
client.loop_start()

# =====================
# MAIN LOOP
# =====================
print("LED controller started")

try:
    while True:
        frame_current = [(0, 0, 0)] * NUM_LEDS

        if target_mode == "idle":
            step_idle(frame_current)
        elif target_mode == "streaming":
            step_streaming(frame_current)
        elif target_mode == "downloading":
            step_downloading(frame_current)
        elif target_mode == "nightrider":
            step_nightrider(frame_current)
        elif target_mode == "error_ha":
            step_error_ha(frame_current)
        elif target_mode == "off":
            step_off(frame_current)

        if transition_active:
            t = (time.monotonic() - transition_start) / TRANSITION_TIME
            if t >= 1.0:
                transition_active = False
                frame = frame_current
            else:
                frame = blend(frame_from, frame_current, smoothstep(t))
        else:
            frame = frame_current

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
