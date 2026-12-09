# Mac Ambient Light

Natywna aplikacja dla **macOS** integrująca przechwytywanie ekranu i dźwięku systemowego (`ScreenCaptureKit`) z **Home Assistant** oraz taśmami LED **WLED / DDP (UDP)**. Sterowanie odbywa się przez nowoczesny panel WWW (glassmorphism), pasek menu macOS (`rumps`) oraz skróty klawiszowe i REST API.

## Główne możliwości

- **Światła (Smart Hub)** — ręczne sterowanie wszystkimi lampami (włącz/wyłącz, kolor RGB, jasność, temperatura barwowa Kelvin, szybkie nastroje, detekcja niedostępnych encji HA oraz automatyczne wykrywanie ręcznych zmian z zewnątrz).
- **Ambient Light** — przechwytywanie ekranu w czasie rzeczywistym w przestrzeni kolorów **Oklab / OKLCH**:
  - tryb strefowy ekranu z automatycznym przycinaniem czarnych pasów (*letterbox / pillarbox*),
  - **Motyw wiodący (Accent OKLCH)** z radarem dominujących akcentów i zamrażaniem barwy,
  - **Bias Lighting** adaptujący temperaturę barwową do pory dnia / wysokości słońca,
  - **Sceny dynamiczne** (Aurora, Kominek, Ocean, Burza, Las),
  - **Mapa pokoju 2.5D** z automatyczną projekcją stref ekranu 16:9,
  - **Auto-Profile** przełączające tryb w zależności od aktywnej aplikacji na macOS.
- **Music Sync** — analiza stereo **FFT** dźwięku systemowego na żywo (`ScreenCaptureKit`, bez potrzeby instalacji wirtualnych kart audio):
  - centralny odtwarzacz z okładką ze **Spotify / Apple Music**, sterowaniem odtwarzaniem, paskiem postępu i automatyczną paletą barw z okładki,
  - 3-stronny wizualizer widma FFT wokół okładki (style: *Słupki*, *Fala*, *Aura* + tryb pełnoekranowy),
  - 10 scen kolorystycznych + edytor własnych scen oraz reguły wyzwalaczy (*Bass / Sub-Bass / Wokal / Werbel / Hi-Hat / Drop* → dowolna lampa i kolor),
  - automatyczne profile ustawień zapamiętywane osobno dla każdego utworu,
  - tryb czystego przełączania `WŁ/WYŁ` dla lamp w efektach *Strobe* i *Ping-Pong*.
- **Dodatki**: wsparcie transportu UDP (**WLED DRGB** i **DDP**), timer Pomodoro, powiadomienia świetlne przez REST API (`/api/flash`), widok kompaktowy `/mini`.

## Wymagania

- **macOS 13+** (Ventura lub nowszy — wymagany przez `ScreenCaptureKit` dla przechwytywania audio/ekranu)
- **Python 3.12+**
- **Home Assistant** z wygenerowanym tokenem **Long-Lived Access Token** (opcjonalnie same lampy WLED/DDP po UDP)

## Instalacja i uruchomienie

```bash
git clone https://github.com/skawiskawi/macambient.git
cd macambient

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 1. Skonfiguruj token Home Assistant

```bash
cp .env.example .env
```

Wklej swój *Long-Lived Access Token* do `.env`:

```env
HA_TOKEN=twoj_token_z_home_assistant
```

### 2. Skonfiguruj lampy i adres Home Assistant

```bash
cp config.example.yaml config.yaml
```

Otwórz `config.yaml` i uzupełnij `home_assistant.url` oraz listę swoich encji w sekcji `lights`.

### 3. Uruchom aplikację

```bash
python main.py
```

Po starcie panel WWW dostępny jest domyślnie pod adresem:
- **Panel główny**: `http://127.0.0.1:8765`
- **Widok kompaktowy**: `http://127.0.0.1:8765/mini`

## Wymagane uprawnienia macOS

Przy pierwszym uruchomieniu nadaj terminalowi / Pythonowi uprawnienia w **Ustawienia systemowe → Prywatność i ochrona**:
1. **Nagrywanie ekranu i dźwięku systemowego** — wymagane dla trybów *Ambient Light* oraz *Music Sync*.
2. **Automatyzacja** (Spotify / Music) — opcjonalne, używane do pobierania okładki, tytułu i sterowania odtwarzaczem w *Music Sync*.

## REST API (przykłady)

Wywołanie błysku powiadomienia na lampach:

```bash
curl -X POST http://127.0.0.1:8765/api/flash \
  -H "Content-Type: application/json" \
  -d '{"color":"#00c2ff","pattern":"breathe","duration_ms":1600}'
```

Zmiana trybu pracy (`ambient`, `accent`, `bias`, `music`, `scenes`):

```bash
curl -X POST http://127.0.0.1:8765/api/mode \
  -H "Content-Type: application/json" \
  -d '{"mode":"music"}'
```

## Rozwój i testy

```bash
pip install -r requirements-dev.txt
ruff check .
mypy .
pytest
```

## Licencja

Projekt udostępniany na licencji [MIT](LICENSE).
