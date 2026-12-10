# Mac Ambient Light

Native **macOS** application integrating real-time screen and system audio capture (`ScreenCaptureKit`) with **Home Assistant** and **WLED / DDP (UDP)** LED strips. Controlled through a glassmorphic web dashboard, macOS menu bar (`rumps`), global hotkeys, and a local REST API.

## Key Features

- **Lights (Smart Hub)** — Direct manual control over every light (power, RGB color, brightness, Kelvin white temperature, quick moods, unavailable HA entity detection, and automatic external manual-override detection).
- **Ambient Light** — Real-time screen sampling in perceptual **Oklab / OKLCH** color space:
  - Per-zone screen sync with automatic black-bar detection (*letterbox / pillarbox*),
  - **Dominant Accent (OKLCH)** mode with live accent radar and color freeze,
  - **Bias Lighting** adapting color temperature to time of day / sun elevation,
  - **Dynamic Scenes** (Aurora, Fireplace, Ocean, Storm, Forest),
  - **2.5D Room Map** with automatic 16:9 screen-zone projection,
  - **Auto-Profiles** switching lighting modes based on the active macOS app.
- **Music Sync** — Real-time stereo **FFT** system audio analysis (`ScreenCaptureKit`, no virtual audio drivers required):
  - Centered player with **Spotify / Apple Music** album artwork, hover playback controls, seekable progress bar, and live cover-art palette extraction,
  - 3-sided real multi-band FFT visualizer around the album cover (*Bars*, *Wave*, *Aura* styles + fullscreen mode),
  - 10 built-in color scenes + custom scene editor and custom trigger rules (*Bass / Sub-Bass / Vocals / Snare / Hi-Hat / Drop* → any light and color),
  - Automatic per-song lighting profiles saved and restored in the background,
  - Pure `ON/OFF` toggle mode for fixtures in *Strobe* and *Ping-Pong* roles.
- **Extras**: UDP transport (**WLED DRGB** & **DDP**), Pomodoro timer, visual notification alerts via REST API (`/api/flash`), and compact `/mini` view.

## Requirements

- **macOS 13+** (Ventura or newer — required by `ScreenCaptureKit` for audio/screen capture)
- **Python 3.12+**
- **Home Assistant** with a **Long-Lived Access Token** (optional if using UDP WLED/DDP lights only)

## Installation & Setup

```bash
git clone https://github.com/skawiskawi/macambient.git
cd macambient

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 1. Configure Home Assistant Token

```bash
cp .env.example .env
```

Paste your Home Assistant *Long-Lived Access Token* into `.env`:

```env
HA_TOKEN=your_home_assistant_long_lived_access_token
```

### 2. Configure Lights & Home Assistant URL

```bash
cp config/config.example.yaml config.yaml
```

Edit `config.yaml` and set `home_assistant.url` along with your light entity IDs under `lights`.

### 3. Run the Application

```bash
python main.py
```

Once started, open the web interface:
- **Main Dashboard**: `http://127.0.0.1:8765`
- **Compact Mini View**: `http://127.0.0.1:8765/mini`

## Required macOS Permissions

On first launch, grant your terminal / Python runtime permissions under **System Settings → Privacy & Security**:
1. **Screen & System Audio Recording** — required for *Ambient Light* and *Music Sync*.
2. **Automation** (Spotify / Music) — optional, used for album artwork, track metadata, and playback controls in *Music Sync*.

## Home Assistant Performance Optimization (Recommended)

Real-time **Ambient Light** and **Music Sync** send rapid color and brightness updates. By default, Home Assistant records every state change to its SQLite database (`recorder`) and `logbook`, which can slow down HA and fill up disk space.

Add the following to your Home Assistant `configuration.yaml` (replace the entity IDs with your own lights) and restart Home Assistant:

```yaml
recorder:
  exclude:
    entities:
      - light.desk_left
      - light.desk_right
      - light.room_lamp
      - light.night_lamp
      - light.moodlight

logbook:
  exclude:
    entities:
      - light.desk_left
      - light.desk_right
      - light.room_lamp
      - light.night_lamp
      - light.moodlight

logger:
  default: warning
  logs:
    custom_components.tuya_local: error
```

### Rate-Limit & Hardware Tips

- **Tuya Local Wi-Fi bulbs:** Most Tuya ESP/Beken bulbs stably handle **5–8 updates/sec** over TCP. Keep **Max Hz** in *Music Sync → Advanced* around `5–8 Hz` to avoid socket drops (`unavailable` / `Network Error: 901`).
- **30–60 FPS without Home Assistant limits:** Use **WLED** LED strips over **UDP (`udp_wled` / `udp_ddp`)** directly on your LAN, bypassing Home Assistant's WebSocket and TCP layers completely.

## REST API Examples

Trigger a visual alert flash on your lights:

```bash
curl -X POST http://127.0.0.1:8765/api/flash \
  -H "Content-Type: application/json" \
  -d '{"color":"#00c2ff","pattern":"breathe","duration_ms":1600}'
```

Switch lighting mode (`ambient`, `accent`, `bias`, `music`, `scenes`):

```bash
curl -X POST http://127.0.0.1:8765/api/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"music"}'
```

## Development & Tests

```bash
pip install -r requirements-dev.txt
ruff check .
mypy .
pytest
```

## License

Released under the [MIT License](LICENSE).
