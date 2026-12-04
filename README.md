A powerful, layer-based LED strip animator and editor that runs on Raspberry Pi. Design complex lighting patterns in a web-based editor with real-time preview, then sync them instantly to your physical LED strip.

## ✨ Features

*   **Layer-Based Engine**: Stack multiple effects (Waves, Sparkles, Noise, Strobe) with blending modes (Over, Add, Multiply, Max).
*   **Real-Time Web Editor**:
    *   **Live Preview**: See your design in the browser before deploying.
    *   **LFO Modulation**: Modulate *any* parameter (Speed, Width, Color, etc.) with Sine, Square, or Triangle waves. ∿
    *   **Drag & Drop**: Reorder layers easily.
*   **Generative Effects**:
    *   **Noise**: Organic, flowing 1D clouds/fire.
    *   **Strobe**: High-frequency flashing with adjustable usage cycle.
    *   **Sparkles**: Random twinkling effects.
*   **Sync & Save**:
    *   **MQTT**: Instant synchronization between Editor (JS) and Driver (Python).
    *   **Persistance**: Save and load your favorite presets.

## 🛠️ Hardware Requirements

*   **Raspberry Pi** (Zero, 3, 4, or 5)
*   **WS2812B / NeoPixel LED Strip**
*   **Power Supply** (Suitable for your number of LEDs)

### Wiring
| LED Strip | Raspberry Pi |
|-----------|--------------|
| **Data**  | GPIO 18 (PCM CLK) |
| **GND**   | GND          |
| **5V**    | External PSU 5V (+) |

*(Don't forget to connect the PSU Ground to the Pi Ground!)*

## 📦 Installation

1.  **Clone the repo**

2.  **Install Python Dependencies**
    ```bash
    sudo pip3 install rpi_ws281x adafruit-circuitpython-neopixel paho-mqtt pillow
    ```
    *Note: You may need to run this in a virtual environment (`venv`) depending on your OS versions. Optional e-paper support also requires `waveshare_epd`.*

3.  **Configuration**
    Copy `secrets.example.js` to `secrets.js` and fill in your broker details:
    ```javascript
    // secrets.js
    const SECRETS = {
        MQTT_BROKER: "192.168.1.100",
        MQTT_PORT: 1883,
        MQTT_WS_PORT: 1884,
        MQTT_USER: "user",
        MQTT_PASS: "pass"
    };
    ```
    *The Python backend `ledbar.py` will automatically read this file.*

## 🚀 Usage

1.  **Start the Backend (Root required for PWM)**
    ```bash
    sudo python3 ledbar.py
    ```

2.  **Open the Editor**
    Simply open `index.html` in any modern web browser.
    *   Ensure configuration in `index.html` (or `secrets.js`) points to your MQTT broker **WebSocket** port if using browser directly, or standard port if using a bridge.
    *   *Note: The current setup assumes a direct MQTT connection or a local bridge.*

## 🎛️ Creating Animations

1.  **Add Layer**: Click `+` to add a layer.
2.  **Select Type**: Choose typically `Background`, `Wave`, `Center` (Pulse), `Noise`, etc.
3.  **Tweak Params**: Adjust Color, Speed, Width.
4.  **Add LFO**: Click the Wave Icon (∿) next to any slider to animate that parameter automatically!
5.  **Save**: Name your preset and hit "Save" to store it on the Pi.

## 🤖 AI E-Paper Takeover (MCP Server)

`epaper_mcp.py` is a zero-extra-dependency stdio MCP server (uses only `pillow` and `paho-mqtt`, same as `ledbar.py`) that lets an AI agent such as **Hermes** take over the 250×122 tri-color (Black/White/Red) e-paper display at any time over MQTT — with zero SPI contention against `ledbar.py`.

While AI takeover is active (`hold: true`), incoming Home Assistant `display_storage` updates are cached in the background and automatically restored when the AI calls `epaper_release` or the optional `ttl_seconds` expires.

### Available MCP Tools
*   `epaper_write_text` — Render a word-wrapped text card (`title`, `body`, `theme`: `light`/`dark`/`alert`, `align`, `font_size`, `ttl_seconds`, `hold`).
*   `epaper_draw` — Draw `rect`, `circle`, `ellipse`, `line`, `polygon`, `text`, `pixel`, and ASCII `bitmap` pixel art on the 250×122 canvas.
*   `epaper_show_image` — Show an image file or base64 PNG (auto-fitted and dithered to B/W/Red).
*   `epaper_release` — Release AI takeover and restore the latest normal screen (e.g. NAS stats).
*   `epaper_clear` — Clear the display to blank white.
*   `epaper_status` — Inspect display dimensions, colors, and live takeover status.

### Hermes / MCP Client Configuration
Add `ledrack-epaper` to your Hermes MCP config (e.g. `~/.hermes/config.yaml` under `mcp_servers:`):
```yaml
mcp_servers:
  ledrack-epaper:
    command: python3
    args: ["/path/to/LEDRack/epaper_mcp.py"]
    # Optional env overrides (defaults to secrets.js in the repo folder):
    # env:
    #   MQTT_BROKER: "127.0.0.1"
    #   MQTT_PORT: "1883"
```

## 📄 License

MIT
