/* MacAmbient UI Internationalization (EN default / PL from original commit ed21fe7) */
(function () {
  "use strict";

  const STORAGE_KEY = "mac_ambient.ui_lang";
  const I18N_PL = {
  "+ Add Rule": "+ Dodaj regułę",
  "+ Add Rule (Band → Light → Color)": "+ Dodaj regułę (Pasmo → Lampa → Kolor)",
  "+ Import from HA": "+ Importuj z HA",
  "+ New Scene": "+ Nowa scena",
  "0 found": "Znaleziono: 0",
  "0 rules": "0 reguł",
  "0 tracks": "0 utworów",
  "1 · Lights": "1 · Światła",
  "16:9 · FULL FRAME": "16:9 · PEŁNY KADR",
  "2 lights": "2 lampy",
  "2.5D Room Map": "Edytor stref ekranu",
  "Screen Zone Editor": "Edytor stref ekranu",
  "Screen Zone Editor (16:9)": "Edytor stref ekranu (16:9)",
  "Select a light, then drag on the 16:9 screen to assign its sampling zone": "Wybierz światło, a następnie przeciągnij na ekranie 16:9, aby przypisać strefę",
  "Choose a light below, then click and drag on the screen preview to assign its zone": "Wybierz światło poniżej, a następnie kliknij i przeciągnij na podglądzie ekranu, aby ustawić strefę",
  "Select a light first": "Najpierw wybierz światło",
  "Full Screen": "Pełny ekran",
  "3 lights": "3 lampy",
  "3 · Music Sync": "3 · Muzyka Sync",
  "4 · Tracking & Automations": "4 · Śledzenie i automatyzacje",
  "Location & Map": "Lokalizacja i mapa",
  "Live phone location on Google Maps": "Lokalizacja telefonu na żywo w Google Maps",
  "Phone Location (Google Maps)": "Lokalizacja telefonu (Google Maps)",
  "Real-time device position from Home Assistant": "Pozycja urządzenia na żywo z Home Assistant",
  "Open in Google Maps ↗": "Otwórz w Google Maps ↗",
  "Automations": "Automatyzacje",
  "Home Assistant automations control and triggers": "Zarządzanie i uruchamianie automatyzacji Home Assistant",
  "Home Assistant Automations": "Automatyzacje Home Assistant",
  "Enable, disable, or trigger automations synced from Home Assistant": "Włączaj, wyłączaj lub uruchamiaj automatyzacje z Home Assistant",
  "Run ▶": "Uruchom ▶",
  "3×3 Spatial Coherence Filter": "Filtr spójności przestrzennej 3×3",
  "4 Primary Scene Colors": "4 główne kolory sceny",
  "5 lights": "5 lamp",
  "5 zones": "5 stref",
  "68% output": "68% mocy",
  "ACTIVE": "AKTYWNY",
  "AUDIO LIVE · LIGHTS PAUSED": "AUDIO LIVE · PAUZA LAMP",
  "Accent": "Motyw",
  "Accent 0.0%": "Akcent 0.0%",
  "Accent OKLCH": "Motyw OKLCH",
  "Accent Parameters": "Parametry motywu",
  "Activate Accent Mode": "Aktywuj tryb Motyw",
  "Activate Ambient Mode": "Aktywuj tryb Ambient",
  "Activate Bias Mode": "Aktywuj tryb Bias",
  "Activate Music Mode": "Aktywuj tryb Music",
  "Activate Scenes Mode": "Aktywuj tryb Sceny",
  "Ambient Mode Active ✓": "Tryb Ambient aktywny ✓",
  "Music Mode Active ✓": "Tryb Music aktywny ✓",
  "Deactivate": "Wyłącz aktywację",
  "Deactivate and return to Screen Ambient": "Wyłącz aktywację i wróć do trybu Ambient ekranu",
  "Active Lights": "Aktywne lampy",
  "Active Music Sync mode": "Aktywny tryb Music Sync",
  "Active mode": "Aktywny tryb",
  "Add New Rule": "Dodaj nową regułę",
  "Advanced ▾": "Zaawansowane ▾",
  "Alert (Red)": "Alarm (Czerwony)",
  "Alert Color": "Kolor alertu",
  "All Home Assistant lights are already imported": "Wszystkie lampy z Home Assistant są już zaimportowane",
  "All Lights": "Wszystkie światła",
  "All OFF": "Wszystkie WYŁ",
  "All ON": "Wszystkie WŁ",
  "All active lights": "Wszystkie aktywne lampy",
  "All lights": "Wszystkie lampy",
  "Ambient Light Overview": "Ambient Light — Przegląd",
  "Ambient Parameters": "Parametry Ambient",
  "Ambient Presets": "Presety Ambient",
  "Ambient Settings": "Ustawienia Ambient",
  "Analogous (+38° OKLCH)": "Analogiczny (+38° OKLCH)",
  "Animation Speed": "Prędkość animacji",
  "App Auto-Profiles": "Auto-Profile aplikacji",
  "App Names (comma-separated)": "Nazwy aplikacji (po przecinku)",
  "Application Settings": "Ustawienia aplikacji",
  "Applies after restart": "Wymaga restartu",
  "Audio & Effects Settings": "Ustawienia audio i efektów",
  "Audio Sensitivity (AGC)": "Czułość audio (AGC)",
  "Aurora": "Zorza",
  "Auto-Profiles": "Auto-Profile",
  "Auto-Strobe on Drops": "Auto-stroboskop na dropach",
  "Auto-crop black bars (21:9 / 4:3)": "Auto-przycinanie czarnych pasów (21:9 / 4:3)",
  "Auto-profiles enabled": "Auto-profile włączone",
  "Auto-start sync on app launch": "Auto-start synchronizacji przy uruchomieniu",
  "Average Brightness": "Średnia jasność",
  "Back / Top": "Tył / Góra",
  "Back Lamp": "Lampka tylna",
  "Background Brightness": "Jasność tła",
  "Band Analyzer": "Analizator pasm",
  "Bars": "Słupki",
  "Bars: none": "Pasy: brak",
  "Base Brightness (Dark Background)": "Bazowa jasność (ciemne tło)",
  "Bass / Kick": "Bass / Stopa",
  "Bass Punch (Kick / 808)": "Bass Punch (Stopa/808)",
  "Beat 1/8": "Bit 1/8",
  "Behavior & Manual Override": "Zachowanie i ręczne przejęcie",
  "Bias Lighting Settings": "Ustawienia Bias Lighting",
  "Bind Host": "Adres nasłuchu (Host)",
  "Blackout": "Wygaszenie",
  "Blue Channel (B)": "Kanał niebieski (B)",
  "Break duration (min)": "Czas przerwy (min)",
  "Breathe (gentle wave)": "Breathe (łagodny oddech)",
  "Brightness": "Jasność",
  "Brightness Scale (Ambient / Bias)": "Skala jasności (Ambient / Bias)",
  "Bundle IDs (comma-separated)": "Bundle IDs (po przecinku)",
  "CONNECTED": "POŁĄCZONO",
  "Calibration": "Kalibracja",
  "Capture Rate (FPS)": "Częstotliwość próbkowania (FPS)",
  "Capture macOS System Audio (Stereo)": "Przechwytuj dźwięk systemowy macOS (Stereo)",
  "Changes auto-save — click to force immediate save": "Zmiany zapisują się automatycznie — wymuś natychmiastowy zapis",
  "Chill / Smooth": "Chill / Płynnie",
  "Cinema Accent": "Kino Akcent",
  "Cinema Bass Boost (Audio Hybrid)": "Podbicie basu w kinie (Audio Hybrid)",
  "Circadian adaptation (6500K day → 2900K night)": "Adaptacja dobowa (6500K dzień → 2900K noc)",
  "Clean Mode — turn off all effects": "Tryb czysty — wyłącz wszystkie efekty",
  "Clear Override": "Zdejmij Override",
  "Clear Token": "Usuń token",
  "Click any light node to adjust its Z height, calibration, or screen zone.": "Kliknij punkt światła, aby zmienić jego wysokość Z, kalibrację lub strefę ekranu.",
  "Close ✕": "Zamknij ✕",
  "Club / Strobe": "Klub / Stroboskop",
  "Color": "Kolor",
  "Color Change Interval": "Zmiana koloru co X bitów",
  "Color Saturation": "Nasycenie barw",
  "Color Scenes": "Sceny kolorystyczne",
  "Color ↻": "Kolor ↻",
  "Complementary / Split (+155° OKLCH)": "Kontrastowy / Split (+155° OKLCH)",
  "Concert / Stereo": "Koncert / Stereo",
  "Confirm delete?": "Potwierdzić usunięcie?",
  "Connected": "Połączono",
  "Connecting...": "Łączenie...",
  "Cover Palette": "Paleta okładki",
  "Cover Palette ✓": "Paleta okładki ✓",
  "Custom Color Scene Editor": "Edytor własnej sceny kolorystycznej",
  "Custom Zone": "Własna strefa",
  "Cycles: 0": "Cykle: 0",
  "DISCONNECTED": "ROZŁĄCZONO",
  "Dark-Scene Mood Scaling": "Skalowanie nastroju ciemnych scen",
  "Daylight · 6500K": "Dzienny · 6500K",
  "Deadband (Change Threshold)": "Deadband (próg zmiany)",
  "Default HA Transition (seconds)": "Domyślne przejście HA (sekundy)",
  "Defaults": "Domyślne",
  "Delete": "Usuń",
  "Delete Profile": "Usuń profil",
  "Detect Open macOS Apps ↻": "Wykryj otwarte aplikacje macOS ↻",
  "Detected Colors": "Wykryte kolory",
  "Direct color, white temperature, and brightness control": "Sterowanie kolorami, bielą i jasnością lamp",
  "Dominant Accent": "Motyw Wiodący",
  "Dominant screen colors": "Wiodące kolory ekranu",
  "Double Blink (two-pulse signal)": "Double Blink (podwójny sygnał)",
  "Dual Frame (Primary + 2nd Peak)": "Dwukolorowy z kadru (Primary + 2. pik)",
  "Dynamic Contrast": "Kontrast dynamiki",
  "Edge Zone Width (L/R)": "Szerokość strefy krawędzi L/R",
  "Edit": "Edytuj",
  "Enable / disable rule": "Włącz / wyłącz regułę",
  "Enable Music Sync": "Włącz tryb Music Sync",
  "Enable global macOS hotkeys": "Włącz globalne skróty klawiszowe macOS",
  "End Hour (0–23)": "Godzina zakończenia (0–23)",
  "Engine Rate": "Prędkość silnika",
  "Evening · 4200K": "Wieczór · 4200K",
  "Every 16 beats (phrase)": "Co 16 bitów (fraza)",
  "Every 4 beats (1 bar)": "Co 4 bity (1 takt)",
  "Every 8 beats (2 bars)": "Co 8 bitów (2 takty)",
  "Exclude Bottom (Dock %)": "Wyklucz dół (Dock %)",
  "Exclude Top (Menu Bar %)": "Wyklucz górę (pasek menu %)",
  "Failed to load running apps list.": "Nie udało się pobrać listy aplikacji.",
  "Fetching open macOS apps...": "Pobieranie listy otwartych aplikacji macOS...",
  "Fill White": "Wypełnij bielą",
  "Filter Home Assistant lights by name or entity_id...": "Filtruj lampy Home Assistant po nazwie lub entity_id...",
  "Fireplace": "Kominek",
  "Flash (sharp transient hit)": "Flash (ostry błysk na uderzenie)",
  "Flash Pattern": "Wzór błysku",
  "Focus duration (min)": "Czas pracy (min)",
  "Freeze Color": "Zamroź kolor",
  "Full Dashboard ↗": "Pełny panel ↗",
  "Fullscreen (Esc to exit)": "Pełny ekran (Esc aby wyjść)",
  "Game": "Gra",
  "Glow (smooth threshold glow)": "Glow (płynne świecenie przy progu)",
  "Gray Cutoff Threshold (Chroma Gate)": "Próg odcięcia szarości (Chroma Gate)",
  "Grayscale image or below Chroma Gate": "Obraz czarno-biały lub poniżej Chroma Gate",
  "Green Channel (G)": "Kanał zielony (G)",
  "HTML Preview": "Podgląd HTML",
  "Harmony Color (Room Lights)": "Kolor harmonii (Lampy pokoju)",
  "Harmony Mode": "Tryb harmonii (5 lamp)",
  "Hi-Hat / Snare (Highs)": "Hi-Hat / Werbel (Góra)",
  "Hide": "Ukryj",
  "Hide Advanced ▴": "Ukryj zaawansowane ▴",
  "Hold Strobe": "Przytrzymaj Strobe",
  "Home Assistant Connection": "Połączenie z Home Assistant",
  "Home Assistant URL": "Adres URL Home Assistant",
  "Home Assistant token cleared from .env": "Usunięto token Home Assistant z .env",
  "Identify": "Mignij",
  "Identify Light": "Mignij (Identify)",
  "Identify light": "Mignij lampą",
  "Ignore HUD Corners (12%)": "Ignoruj rogi HUD (12%)",
  "Import Lights from Home Assistant": "Importuj lampy z Home Assistant",
  "Import Selected (0)": "Importuj wybrane (0)",
  "In Strobe and Ping-Pong roles, rapidly toggle power ON/OFF without changing colors": "W trybach Strobe i Ping-Pong tylko szybko włącza i wyłącza lampę bez zmiany kolorów",
  "Interactive 2.5D room floor plan": "Interaktywny plan pokoju 2.5D",
  "Interface Language": "Język interfejsu",
  "Kick · Mid · Hi-Hat · Stereo L/R": "Kick · Mid · Hi-Hat · Stereo L/P",
  "L · R · Side · Back · Mood": "L · P · Okno · Nocna · Mood",
  "L · R · Side · Back · Moodlight": "L · P · Okno · Nocna · Moodlight",
  "LED Calibration": "Kalibracja LED",
  "LED White Point Multiplier Preview": "Podgląd mnożnika bieli (LED White Point)",
  "Language": "Język",
  "Left / Kick": "Lewa / Kick",
  "Light Assignments": "Przypisanie lamp",
  "Light placement and 16:9 screen zones": "Rozmieszczenie lamp i strefy ekranu 16:9",
  "Light removed": "Usunięto lampę",
  "Lighting Dynamics": "Dynamika oświetlenia",
  "Light Notifications": "Powiadomienia świetlne",
  "Emerald Forest": "Szmaragdowy las",
  "Lush moss greens with warm sunbeams filtering through leaves": "Głębokie odcienie mchu i leśnej zieleni z ciepłymi przebłyskami słońca",
  "Golden Sunset": "Złoty zachód słońca",
  "Warm coral, peach, and deep twilight plum horizon": "Ciepły koral, brzoskwinia i głęboki purpurowy zmierzch",
  "Deep Cosmos": "Głęboki kosmos",
  "Indigo nebulae drifting with violet and starlight shimmer": "Mgławice indygo dryfujące z fioletem i gwiezdnym blaskiem",
  "Sakura Breeze": "Kwiat wiśni",
  "Soft cherry blossom pink, warm ivory, and gentle lavender": "Delikatny róż kwiatu wiśni, ciepła biel i subtelna lawenda",
  "Volcanic Lava": "Wulkaniczna lawa",
  "Slow-flowing molten crimson, ember orange, and deep glow": "Powoli płynący żar magmy, karmazyn i ognisty bursztyn",
  "Arctic Ice": "Arktyczny lód",
  "Crisp glacier cyan, frost mint, and cool polar cobalt": "Krystaliczny błękit lodowca, mroźna mięta i polarny kobalt",
  "Prism Spectrum": "Spektrum pryzmatu",
  "Silky full-spectrum OKLCH color wave gliding across the room": "Jedwabista fala kolorów OKLCH płynąca przez cały pokój",
  "Candlelight": "Światło świec",
  "Calm intimate warm glow with gentle organic flame sway": "Spokojny, przytulny blask świec z delikatnym drganiem płomienia",
  "Lighting Scenes": "Sceny świetlne",
  "Lighting animations, Pomodoro timer, and notifications": "Animacje świetlne, Pomodoro i powiadomienia",
  "Lighting overview and zone telemetry": "Przegląd oświetlenia i telemetria stref",
  "Lights": "Światła",
  "Lights Hub": "Centrum Świateł",
  "Lights and Zones": "Lampy i strefy",
  "Live": "Na żywo",
  "Live trigger activity": "Aktywność na żywo",
  "Load": "Wczytaj",
  "Loading MacAmbient": "Ładowanie MacAmbient",
  "Loading lights from Home Assistant...": "Wczytywanie lamp z Home Assistant...",
  "Long-Lived Access Token (stored in .env)": "Long-Lived Access Token (zapisywany w .env)",
  "Low-Brightness Red Cut": "Redukcja czerwieni w cieniach",
  "MA": "PS",
  "Mac Ambient — Mini Controller": "Mac Ambient — Mini Kontroler",
  "MacAmbient": "macambient",
  "App CPU": "Obciążenie CPU",
  "Main navigation": "Nawigacja główna",
  "Manage Zones →": "Zarządzaj strefami →",
  "Manual Color Temperature (K)": "Ręczna temperatura barwowa (K)",
  "Manual Override Timeout (minutes)": "Czas ręcznego przejęcia (minuty)",
  "Manual override active": "Sterowanie ręczne aktywne",
  "Max Brightness": "Maks. jasność",
  "Min Brightness": "Min. jasność",
  "Max Night Brightness": "Maks. jasność w nocy",
  "Maximum Brightness": "Maksymalna jasność",
  "Melody (Vocals / Mid)": "Melody (Wokal/Środek)",
  "Min. Object Area (%)": "Min. powierzchnia obiektu (%)",
  "Minimum Brightness": "Minimalna jasność",
  "Mode": "Tryb",
  "Mode Select Entity (optional)": "Encja wyboru trybu (opcjonalnie)",
  "Monitor Left": "Monitor Lewa",
  "Monitor Right": "Monitor Prawa",
  "Monitor Zone": "Strefa Monitora",
  "Mounting Height (Z)": "Wysokość montażu (Z)",
  "Music": "Muzyka",
  "Music Mode Inactive": "Tryb Music nieaktywny",
  "Music Sync FX": "Muzyka Sync FX",
  "Music Sync Settings": "Ustawienia Music Sync",
  "Native white LEDs (color_temp_kelvin)": "Natywne białe diody LED (color_temp_kelvin)",
  "Natural": "Wierny",
  "New Custom Color Scene": "Nowa własna scena kolorystyczna",
  "Next Color ↻": "Następny kolor ↻",
  "Next track": "Następny utwór",
  "Night Brightness Cap": "Nocny limit jasności",
  "Night Cap Enabled": "Nocny limit włączony",
  "Night · 2900K": "Noc · 2900K",
  "No Accent data from backend": "Brak danych Motywu z backendu",
  "No Effects": "Bez efektów",
  "No active lights in show": "Brak aktywnych świateł w pokazie",
  "No app rules defined yet.": "Brak zdefiniowanych reguł aplikacji.",
  "No custom rules yet — lights follow choreography and the active scene. Add a rule below (e.g. Bass → Light 5 → color).": "Brak reguł — lampy grają według choreografii i aktywnej sceny. Dodaj regułę poniżej, np. Bass → Lampa 5 → wybrany kolor.",
  "No distinct color accent detected": "Brak wyraźnego akcentu barwnego",
  "No matching Home Assistant lights": "Brak pasujących lamp z Home Assistant",
  "No recent searches": "Brak ostatnich wyszukiwań",
  "No saved track profiles yet.": "Brak zapisanych profili.",
  "No signal": "Brak sygnału",
  "No-FX ON": "Bez efektów: WŁ.",
  "Nothing Playing": "Brak odtwarzania",
  "Now Playing": "Teraz odtwarzane",
  "OFF": "WYŁ.",
  "OKLCH Saturation": "Nasycenie OKLCH",
  "OKLCH Scenes": "Sceny OKLCH",
  "OKLCH Transition Smoothing (EMA)": "Płynność przejść OKLCH (EMA)",
  "ON": "WŁ.",
  "Oklab EMA · Smooth Interpolation": "Oklab EMA · Płynna interpolacja",
  "Open Lights Panel →": "Otwórz panel Światła →",
  "Open Music Sync →": "Otwórz Music Sync →",
  "Open Settings": "Otwórz ustawienia",
  "Open compact controller": "Otwórz kompaktowy kontroler",
  "Optional fixed color for this light": "Opcjonalny stały kolor tej lampy",
  "Optional: assign fixed colors to specific lights in this scene": "Opcjonalnie: przypisz stały kolor konkretnym lampom w tej scenie",
  "Override active": "Override aktywny",
  "PAUSED": "WSTRZYMANY",
  "PRIMARY": "GŁÓWNY",
  "Pages": "Podstrony",
  "Paste new token to update...": "Wklej nowy token, aby zaktualizować...",
  "Pause": "Pauza",
  "Peak White Boost on Drops": "Rozbłysk bieli na dropach",
  "Per-light brightness scale and response speed": "Jasność i szybkość reakcji per lampa",
  "Pick any RGB color": "Wybierz dowolny kolor RGB",
  "Ping-Pong Left": "Ping-Pong Lewa",
  "Ping-Pong R": "Ping-Pong P",
  "Ping-Pong Right": "Ping-Pong Prawa",
  "Play / Pause": "Odtwarzaj / Pauza",
  "Playback controls": "Sterowanie odtwarzaczem",
  "Pomodoro & Alert": "Pomodoro i Alerty",
  "Pomodoro & Light Notifications": "Pomodoro i powiadomienia świetlne",
  "Preferences saved": "Zapisano preferencje",
  "Preset (optional)": "Preset (opcjonalnie)",
  "Preset Select Entity (optional)": "Encja wyboru presetu (opcjonalnie)",
  "Previous track": "Poprzedni utwór",
  "Primary Color (Monitor L + R)": "Kolor główny (Monitor L + P)",
  "Primary left / right edge lights": "Główne lampy krawędziowe lewa / prawa",
  "Procedural OKLCH Scenes": "Sceny proceduralne OKLCH",
  "Procedural Scenes and Focus": "Sceny proceduralne i Fokus",
  "Profile: --": "Profil: --",
  "Pulse (dynamic band impulse)": "Pulse (dynamiczny impuls z pasmem)",
  "Pulse (quick flash + fade)": "Pulse (szybki błysk + wygaszanie)",
  "RGB white balance and test patterns": "Balans bieli RGB i wzorce testowe",
  "Rate Limit (Hz)": "Limit Hz",
  "Ready": "Gotowy",
  "Real-time audio lighting synchronization": "Synchronizacja świateł z muzyką",
  "Recent searches": "Ostatnio wyszukiwane",
  "Red Channel (R)": "Kanał czerwony (R)",
  "Reference D65 · 6500K": "Referencja D65 · 6500K",
  "Refresh artwork and track": "Odśwież okładkę i utwór",
  "Refresh ↻": "Odśwież ↻",
  "Relax": "Relaks",
  "Remove from Show": "Wyłącz z pokazu",
  "Remove from history": "Usuń z historii",
  "Reset Global": "Reset globalny",
  "Reset to scene palette": "Wróć do kolorów sceny",
  "Response": "Reakcja",
  "Response Style": "Styl reakcji",
  "Restart main.py if this message persists": "Zrestartuj main.py, jeśli komunikat nie znika",
  "Restore light state on stop (Snapshot)": "Przywróć stan lamp po zatrzymaniu (Snapshot)",
  "Restore lights when stopping sync": "Przywróć stan lamp po zatrzymaniu synchronizacji",
  "Resume": "Przejmij",
  "Resume Sync": "Wróć do synchronizacji",
  "Return to Active Mode": "Wróć do aktywnego trybu",
  "Right / Vocals": "Prawa / Wokal",
  "Room Chase (Wave)": "Room Chase (Fala)",
  "Room Floor Plan": "Plan pokoju",
  "Room Lighting": "Oświetlenie pokoju",
  "Room Map": "Mapa pokoju",
  "Room Wave": "Fala w pokoju",
  "Rule Name": "Nazwa reguły",
  "SECONDARY": "DRUGI",
  "SILENCE / PAUSED": "CISZA / PAUZA",
  "SYNC": "SYNK",
  "Save": "Zapisz",
  "Saved ✓": "Zapisano ✓",
  "Connecting...": "Łączenie...",
  "No matching lights": "Brak pasujących lamp",
  "Try another name, zone, or entity ID.": "Spróbuj innej nazwy, strefy lub identyfikatora encji.",
  "Clear search": "Wyczyść wyszukiwanie",
  "Save & Activate Scene": "Zapisz scenę i aktywuj",
  "Save & Reconnect": "Zapisz i połącz ponownie",
  "Save Connection": "Zapisz połączenie",
  "Save Preferences": "Zapisz preferencje",
  "Saved Home Assistant settings": "Zapisano ustawienia Home Assistant",
  "Saved Home Assistant settings — reconnecting...": "Zapisano ustawienia Home Assistant — ponowne łączenie...",
  "Saved to config.yaml": "Zapisano w config.yaml",
  "Scene Brightness": "Jasność sceny",
  "Scene Name": "Nazwa sceny",
  "Scene stable": "Scena stabilna",
  "Scene-Cut Threshold": "Próg cięcia sceny (Scene-Cut)",
  "Scenes": "Sceny",
  "Scenes & Focus": "Sceny i Fokus",
  "Response Speed (Smoothing)": "Szybkość reakcji (Wygładzanie)",
  "Sync Lights Timing": "Wyrównaj czas lamp",
  "Choose a preset or tune response speed and brightness": "Wybierz preset lub dostosuj szybkość reakcji i jasność",
  "All lights timing synchronized": "Zsynchronizowano czas reakcji wszystkich lamp",
  "Screen Ambient": "Ambient Ekranu",
  "Screen L": "Ekran L",
  "Screen R": "Ekran P",
  "Screen Stream Smoothness": "Płynność strumienia ekranu",
  "Screen Zone Editor (16:9)": "Edytor stref ekranu (16:9)",
  "Screen edge sampling and shadow control": "Próbkowanie krawędzi ekranu i kontrola cieni",
  "Search lights...": "Szukaj lampy...",
  "Select Available": "Zaznacz dostępne",
  "Select a light on the floor plan": "Wybierz lampę na planie",
  "Select a light on the map above": "Wybierz lampę na mapie powyżej",
  "Send Test Alert ⚡": "Wyślij alert testowy ⚡",
  "Send alert pulse": "Wyślij puls alertu",
  "Settings": "Ustawienia",
  "Shadow Brightness Curve (Gamma)": "Krzywa jasności cieni (Gamma)",
  "Shadow Gray Neutralization": "Neutralizacja szarości w cieniach",
  "Show": "Pokaż",
  "Show Lights": "Lampy w pokazie",
  "Show or hide token": "Pokaż lub ukryj token",
  "Side Lamp": "Lampa boczna",
  "Side R": "Bok P",
  "Small-Accent Sensitivity (γ Chroma)": "Czułość na małe akcenty (γ Chroma)",
  "Smart Manual Override detection": "Inteligentne wykrywanie ręcznej zmiany",
  "Snare / Hi-Hat": "Werbel / Hi-Hat",
  "Stability / Hysteresis": "Stabilność / Histereza",
  "Start Hour (0–23)": "Godzina rozpoczęcia (0–23)",
  "Start Sync": "Uruchom Sync",
  "Steady background light adapted to time of day": "Stałe światło tła dopasowane do pory dnia",
  "Stereo L / R": "Stereo L / P",
  "Stereo Left Channel": "Stereo Lewy Kanał",
  "Stereo Right Channel": "Stereo Prawy Kanał",
  "Storm": "Burza",
  "Strobe (rapid flash above threshold)": "Strobe (szybki błysk powyżej progu)",
  "Strobe Trigger Threshold": "Próg wyzwalania Strobe",
  "Success (Green)": "Sukces (Zielony)",
  "Sun: --°": "Słońce: --°",
  "Sunrise": "Wschód",
  "Switch modes automatically based on the active app": "Przełączanie trybu na podstawie aktywnej aplikacji",
  "Switch visualizer style": "Zmień styl visualizera",
  "Sync Paused": "Synchronizacja wstrzymana",
  "Sync Switch Entity (optional)": "Encja przełącznika Sync (opcjonalnie)",
  "Sync is paused — lights are not receiving live updates": "Synchronizacja wstrzymana — lampy nie otrzymują aktualizacji na żywo",
  "Sync: OFF": "Sync: WYŁ.",
  "Sync: ON": "Sync: WŁ.",
  "Target Color": "Kolor docelowy",
  "Target Light": "Które światło",
  "Target Lights": "Wybrane lampy",
  "Test Mode": "Tryb testowy",
  "Test Patterns": "Wzorce testowe",
  "Test: Dark Blue": "Test: Ciemny niebieski",
  "Test: Dark Gray": "Test: Ciemnoszary",
  "Test: Pure Blue": "Test: Czysty niebieski",
  "Test: Reference White": "Test: Biel referencyjna",
  "Toggle Monitor Left": "Włącz lub wyłącz Monitor Lewa",
  "Toggle Monitor Right": "Włącz lub wyłącz Monitor Prawa",
  "Toggle No Effects mode": "Przełącz tryb Bez efektów",
  "Token: Not set": "Token: Brak",
  "Track Profiles": "Profile utworów",
  "Track progress": "Postęp utworu",
  "Transition Smoothing": "Wygładzanie przejść",
  "Trigger Rules": "Reguły wyzwalaczy",
  "Trigger Source (Band / Event)": "Co wyzwala (Pasmo / Zdarzenie)",
  "Trigger Threshold": "Próg wyzwolenia",
  "Turn Off All": "Wyłącz wszystkie",
  "Turn On All": "Włącz wszystkie",
  "Unfreeze Color ✕": "Odmroź kolor ✕",
  "Unfreeze ✕": "Odmroź ✕",
  "Uniform (Single Color)": "Jednolity (1 kolor)",
  "Unlock Drag & Drop": "Odblokuj przeciąganie",
  "Vocals / Mid": "Wokal / Środek",
  "Warm · 2700K": "Ciepły · 2700K",
  "Warning (Amber)": "Uwaga (Bursztyn)",
  "Wash (Background / Smooth)": "Wash (Tło / Płynna)",
  "Wash (steady color + brightness modulation)": "Wash (stały kolor + modulacja jasności)",
  "Web Interface": "Interfejs Web",
  "Appearance & Theme": "Wygląd i motyw",
  "Instant": "Natychmiast",
  "Theme Style": "Styl motywu",
  "Glass": "Glass",
  "Minimalist": "Minimalistyczny",
  "Active": "Aktywny",
  "Translucent glassmorphism, ambient backdrop glow, and gradients": "Półprzezroczysty glassmorphism, poświata tła i gradienty",
  "Flat black & white interface with crisp borders and zero blur": "Płaski czarno-biały interfejs z wyraźnymi ramkami i bez rozmycia",
  "Accent Color": "Kolor akcentu",
  "Custom": "Własny",
  "Reset": "Resetuj",
  "Spotify Web API": "Spotify Web API",
  "NOT CONNECTED": "NIEPOŁĄCZONO",
  "READY TO CONNECT": "GOTOWE DO POŁĄCZENIA",
  "Redirect URI (paste into Spotify Developer Dashboard)": "Redirect URI (wklej w Spotify Developer Dashboard)",
  "Spotify Client ID": "Spotify Client ID",
  "Spotify Client Secret": "Spotify Client Secret",
  "Paste Client ID...": "Wklej Client ID...",
  "Paste Client Secret...": "Wklej Client Secret...",
  "Save Credentials": "Zapisz dane",
  "Connect Spotify": "Połącz ze Spotify",
  "Disconnect": "Rozłącz",
  "Saved Spotify credentials to .env": "Zapisano dane Spotify w .env",
  "Disconnected Spotify Web API": "Rozłączono Spotify Web API",
  "Spotify Web API connected!": "Połączono ze Spotify Web API!",
  "Spotify authorization failed — verify Client ID, Secret & Redirect URI": "Błąd autoryzacji Spotify — sprawdź Client ID, Secret i Redirect URI",
  "Up Next": "Następne w kolejce",
  "♡ Like": "♡ Polub",
  "♥ Liked": "♥ Polubiono",
  "♥ Like": "♥ Polub",
  "Like track": "Polub utwór",
  "⇄ Shuffle": "⇄ Losowo",
  "Shuffle": "Losowo",
  "Repeat": "Powtarzanie",
  "↻ Off": "↻ Wył.",
  "↻ All": "↻ Wszystko",
  "↻ One": "↻ Jeden",
  "Vol": "Głośn.",
  "No active devices": "Brak aktywnych urządzeń",
  "White (Kelvin)": "Biel (Kelvin)",
  "White Balance (LED Gain)": "Balans bieli (LED Gain)",
  "Work end → green breathe · Back to focus → cyan double blink": "Koniec pracy → zielony „breathe” · Powrót do pracy → cyjanowy „double blink”",
  "Work · 4200K": "Praca · 4200K",
  "Zone & Band Energy": "Rozkład energii stref & pasm",
  "Zone Status": "Status stref",
  "Zones & Response": "Strefy i reakcja",
  "e.g. My Concert Scene": "np. Moja Scena Koncertowa",
  "e.g. Spotify / Cinema": "np. Spotify / Kino",
  "macOS Global Hotkeys": "Skróty klawiszowe macOS",
  "— unchanged —": "— bez zmian —"
};

  const I18N_PL_PATTERNS = [
    [/^Import Selected \((\d+)\)$/, "Importuj wybrane ($1)"],
    [/^(\d+) found$/, "Znaleziono: $1"],
    [/^Imported (\d+) lights? from Home Assistant$/, "Zaimportowano $1 lamp z Home Assistant"],
    [/^Token: Set \((.+)\)$/, "Token: Ustawiony ($1)"],
    [/^Individual Calibration \((custom|global)\)$/, function (_, m) {
      return "Kalibracja indywidualna (" + (m === "custom" ? "własna" : "globalna") + ")";
    }],
    [/^Position: X (.+) cm · Y (.+) cm · Z (.+)%$/, "Pozycja: X $1 cm · Y $2 cm · Z $3%"],
    [/^Toggle (.+)$/, "Włącz lub wyłącz $1"],
    [/^thr (\d+)%$/, "próg $1%"],
    [/^Bars: none$/, "Pasy: brak"],
    [/^Test: (.+)$/, "Test: $1"],
    [/^Audio capture paused: no active display available \(retrying\.\.\.\)$/, "Przechwytywanie audio wstrzymane: brak aktywnego ekranu (ponawianie...)"],
    [/^(\d+) of (\d+) lights active$/, "Aktywne lampy: $1 z $2"],
    [/^(\d+) active$/, "Aktywne: $1"],
    [/^(\d+) available$/, "Dostępne: $1"],
    [/^(\d+) offline$/, "Offline: $1"]
  ];

  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "CODE", "PRE", "TEXTAREA"]);
  const ATTRS = ["placeholder", "title", "aria-label"];
  const origText = new WeakMap();
  const origTitle = document.title;

  let currentLang = "en";
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "pl" || saved === "en") currentLang = saved;
  } catch (_) {}

  let busy = false;
  let observer = null;

  function translateCore(trimmed) {
    if (!trimmed) return trimmed;
    if (Object.prototype.hasOwnProperty.call(I18N_PL, trimmed)) {
      return I18N_PL[trimmed];
    }
    for (let i = 0; i < I18N_PL_PATTERNS.length; i++) {
      const [re, rep] = I18N_PL_PATTERNS[i];
      if (re.test(trimmed)) {
        return trimmed.replace(re, rep);
      }
    }
    return trimmed;
  }

  function translatePreservingSpace(raw) {
    const m = /^(\s*)([\s\S]*?)(\s*)$/.exec(raw);
    if (!m || !m[2]) return raw;
    const translated = translateCore(m[2]);
    return translated === m[2] ? raw : m[1] + translated + m[3];
  }

  function isSkippedElement(el) {
    if (!el || el.nodeType !== 1) return false;
    if (SKIP_TAGS.has(el.tagName)) return true;
    if (el.id === "flashCurlSnippet" || el.id === "sidebarStatus") return true;
    if (el.hasAttribute("data-no-i18n")) return true;
    return false;
  }

  function processTextNode(node) {
    const parent = node.parentElement;
    if (!parent || isSkippedElement(parent)) return;
    if (parent.closest && parent.closest("[data-no-i18n], #flashCurlSnippet, code, pre")) return;
    const cur = node.nodeValue || "";
    if (!cur.trim()) return;

    if (!origText.has(node)) {
      origText.set(node, cur);
    } else if (currentLang === "pl") {
      // If app JS updated this text node to a new English string, refresh its cached EN baseline
      const prevOrig = origText.get(node);
      if (cur !== translatePreservingSpace(prevOrig) && cur !== prevOrig) {
        origText.set(node, cur);
      }
    }

    const base = origText.get(node);
    const target = currentLang === "pl" ? translatePreservingSpace(base) : base;
    if (node.nodeValue !== target) {
      node.nodeValue = target;
    }
  }

  function processElementAttrs(el) {
    if (!el || el.nodeType !== 1 || isSkippedElement(el)) return;
    for (let i = 0; i < ATTRS.length; i++) {
      const attr = ATTRS[i];
      if (!el.hasAttribute(attr)) continue;
      const key = "i18nOrig" + attr.replace(/(^|-)([a-z])/g, function (_, __, c) { return c.toUpperCase(); });
      const cur = el.getAttribute(attr) || "";
      if (el.dataset[key] === undefined) {
        el.dataset[key] = cur;
      } else if (currentLang === "pl") {
        const prev = el.dataset[key];
        if (cur !== translatePreservingSpace(prev) && cur !== prev) {
          el.dataset[key] = cur;
        }
      }
      const base = el.dataset[key];
      const target = currentLang === "pl" ? translatePreservingSpace(base) : base;
      if (cur !== target) {
        el.setAttribute(attr, target);
      }
    }
  }

  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) {
      processTextNode(root);
      return;
    }
    if (root.nodeType !== 1 && root.nodeType !== 11) return;
    if (root.nodeType === 1) {
      if (isSkippedElement(root)) return;
      processElementAttrs(root);
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    let n = walker.nextNode();
    while (n) {
      if (n.nodeType === 3) {
        processTextNode(n);
      } else if (n.nodeType === 1) {
        processElementAttrs(n);
      }
      n = walker.nextNode();
    }
  }

  function apply(root) {
    if (busy) return;
    busy = true;
    try {
      document.documentElement.lang = currentLang;
      document.title = currentLang === "pl" ? translatePreservingSpace(origTitle) : origTitle;
      walk(root || document.body);
      const sel = document.getElementById("cfg_webui_language");
      if (sel && sel.value !== currentLang) sel.value = currentLang;
    } finally {
      busy = false;
    }
  }

  function setLang(lang, opts) {
    const next = lang === "pl" ? "pl" : "en";
    const changed = next !== currentLang;
    currentLang = next;
    if (!opts || opts.persistLocal !== false) {
      try { localStorage.setItem(STORAGE_KEY, currentLang); } catch (_) {}
    }
    apply(document.body);
    if (currentLang === "pl") {
      startObserver();
    } else if (observer) {
      observer.disconnect();
      observer = null;
    }
    return changed;
  }

  function startObserver() {
    if (observer || !document.body || currentLang !== "pl") return;
    observer = new MutationObserver(function (mutations) {
      if (busy || currentLang !== "pl") return;
      busy = true;
      try {
        for (let i = 0; i < mutations.length; i++) {
          const m = mutations[i];
          if (m.type === "characterData" && m.target) {
            processTextNode(m.target);
          } else if (m.type === "childList") {
            for (let j = 0; j < m.addedNodes.length; j++) {
              walk(m.addedNodes[j]);
            }
          }
        }
      } finally {
        busy = false;
      }
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  }

  function init() {
    startObserver();
    if (currentLang === "pl") apply(document.body);
    const sel = document.getElementById("cfg_webui_language");
    if (sel) sel.value = currentLang;
  }

  window.MacAmbientI18n = {
    getLang: function () { return currentLang; },
    setLang: setLang,
    apply: apply,
    t: function (text) { return currentLang === "pl" ? translatePreservingSpace(String(text || "")) : String(text || ""); }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
