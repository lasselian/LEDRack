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
    ```bash
    git clone https://github.com/yourusername/led-animator.git
    cd led-animator
    ```

2.  **Install Python Dependencies**
    ```bash
    sudo pip3 install rpi_ws281x adafruit-circuitpython-neopixel paho-mqtt
    ```
    *Note: You may need to run this in a virtual environment (`venv`) depending on your OS versions.*

3.  **Configuration**
    Create a `secrets.js` file for the frontend and backend config:
    ```javascript
    // secrets.js
    const MQTT_BROKER = "192.168.1.100"; // Your MQTT Broker IP
    const MQTT_PORT = 1883;
    const MQTT_USER = "user";
    const MQTT_PASS = "pass";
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

## 📄 License

MIT
