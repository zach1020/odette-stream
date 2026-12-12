# Odette Stream — UI & Product Design Specification

> **Purpose:** Complete functional, visual, and technical specification for redesigning **Odette Stream** (an Apple Silicon macOS desktop app built with **Python + PySide6 / Qt 6**). Hand this file directly to a UI designer or Claude Designer so every real feature, toggle, live state, and workflow is accounted for—and legacy UI artifacts are cleaned up.

---

## 1. What Odette Stream Is

**Odette Stream** is a local-first AI stream co-host and production desk for **macOS (Apple Silicon)** built for **OBS Studio** and **Twitch** streamers.

- **Brand & Persona:** **Odette** — a warm, sharp, Swan-themed AI stream companion (not the streamer).
- **Local-First Architecture:**
  - **Voice In (STT):** Always-on local wake-word listener (`"Odette"` / `"Hey, Odette"`) powered by `faster-whisper` + Silero VAD + WebRTC VAD, plus global push-to-talk (`⌃ ⌥ Space`).
  - **Smart Address Detection:** Distinguishes talking *directly to* Odette vs. talking *about* Odette in third person while streaming.
  - **Voice Out (TTS):** High-fidelity local FP32 Kokoro voice (`kokoro-v1.0.onnx`) with live `0–200%` volume rocker (soft peak limiting above 100%) and instant mute/interrupt.
  - **Local Brain:** Auto-discovers local **Ollama** (`127.0.0.1:11439` / `11434`) with offline rule-based fallback.
  - **Smart Web & Live News:** Automatically knows when to fetch live **Google News** headlines (with PG-13 livestream filtering) or **Bing** web results without requiring `"search for"`.
  - **Voice vs. Chat Routing:** Spoken streamer commands, wake cues, Studio buttons, and Rehearsal stay **local** (never spam Twitch chat). Live Twitch chat messages reply **in Twitch chat** AND can be vocalized out loud (on by default, toggleable).
  - **Consent-Gated Viewer Memory:** Never stores viewer data unless a viewer opts in (`!rememberme`), inspectable (`!mymemory`), and wiped immediately on `!forgetme`.
  - **Odette Vault (Obsidian):** Syncs Odette's identity, daily session notes, consented viewer notes, permanent streamer notes, and daily logs to `~/Documents/Odette Vault`.
  - **OBS + Twitch Production Desk:** Soundcheck, break scene + mic mute/restore (`"Take a break"` / `"I'm back"`), local OBS Replay Buffer + live Twitch Clips (`"Clip that"`), viewer `!ask` question queue, and customizable live Twitch chat reminders.
  - **Menu Bar / Headless Mode:** Lives under a monochrome **Swan** icon in the macOS menu bar when closed or minimized.

---

## 2. Visual Direction & Platform Constraints

### Aesthetic Direction
- **Theme:** Apple-inspired **Obsidian Liquid Glass** (dark smoked glass, soft rose-pearl `#FF76C6` & aqua-mint `#70F8C6` refractive caustics, specular top-rim highlights, crisp typography, calm studio hierarchy).
- **Brand Assets Available:**
  - Portrait illustration: `Odette.png` (square avatar/portrait of Odette).
  - Menu bar icon: Vector monochrome **Swan** silhouette (`create_swan_icon()`).
- **Typography:**
  - Brand wordmark: Elegant serif italic (`Baskerville` / `Georgia` or refined display serif).
  - UI body: `-apple-system, 'SF Pro Text', 'Helvetica Neue', sans-serif`.
  - Status badges / shortcuts / logs: `'SF Mono', 'Menlo', monospace`.

### Technical Target (PySide6 / Qt 6 on macOS)
The final design will be implemented directly in **PySide6 (Qt 6 widgets + QSS + custom `QPainter`)**:
- **Window Dimensions:** Recommend a clean desktop footprint around **`820×780` to `960×780`** (resizable, minimum **`640×580`**) — either a sleek **left sidebar navigation** or **refined segmented top tabs** with a spacious 2-column Studio layout when wide enough!
- **Qt6 / QSS Friendly Styling:**
  - ✅ Gradients (`qlineargradient`, `qradialgradient`), translucent `rgba(...)` layered glass cards, crisp `1px` top-lit borders, rounded corners (`12–20px`), drop shadows/glows, custom vector icons via `QPainter`/SVG, pill toggles/segmented controls, badges, meters, collapsible cards.
  - ⚠️ Avoid relying on browser-only CSS `backdrop-filter: blur(...)` for legibility (Qt QSS doesn't natively blur behind arbitrary widgets; achieve the Liquid Glass feel via smoked translucent fills, subtle layered radial caustics on the canvas, and specular inner/top rim highlights).
- **Design Deliverable Requested:**
  - Interactive HTML/CSS/React prototype (or complete layout + component specs + design tokens: color palette, spacing scale, typography scale, border radii, hover/active/disabled states) covering all views below.

---

## 3. Global Window Chrome & Persistent Status Header

Always visible regardless of which view/tab is active:

| Element | Purpose & Live States |
| :--- | :--- |
| **Brand Block** | Odette portrait (`Odette.png`) + `Odette` wordmark |
| **Mic / Listening Status Pill** | Live states: `● LISTENING` (green), `MIC · PUSH TO TALK` (neutral), `MIC · PAUSED` (amber), `MIC · UNAVAILABLE` (red), `SPEAKING` (optional subtle pulse) |
| **Twitch Chat Status Pill** | Live states: `Chat connected · #<channel>` (green/purple), `Chat connecting · #<channel> (<error detail if any>)` (amber), `Chat paired · #<channel>` (neutral), `Chat offline` (muted) + delivery warning indicator if a send fails |
| **Voice Volume Control** | `−` / `Voice 85%` (or `Muted`) / `+` stepper in **5% increments (`0%–200%`)**, hold-to-repeat. Visual distinction when **boosted (`105%–200%`)** vs normal (`5%–100%`) vs `Muted (0%)` |
| **Instant Mute Button** | One-click `Mute` / `Unmute` — immediately stops active TTS playback and remembers last unmuted volume |
| **Status / Notice Strip** | Single clean live feedback line (or dismissible toast) for notices like `"Transcribing…"`, `"Replay saved."`, `"Custom chat reminder saved."`, `"Reconnecting to Twitch chat…"` |
| **Quick Window Action** | `Hide to menu bar` button (keeps Odette running under the Swan icon) |

---

## 4. Complete Views & Feature Inventory

You may organize these as a **sidebar navigation** or **segmented top nav** (`Studio`, `Connections`, `Rehearsal`, `Guide`, `Updates` — or group `Connections` cleanly into logical sub-cards). Every single control below maps to a real backend feature and **must be preserved**:

### View 1: **Studio** *(Primary Live Stream Desk)*

1. **Live Reply / Output Stage (Hero Card)**
   - Displays Odette's most recent spoken/chat answer cleanly (e.g., `"Say 'Hey, Odette, are we good?'"` initially, or `"@Maya: ..."` when replying to Twitch chat).
   - Clear visual distinction between Odette replying to **you (voice/local)** vs **Twitch chat**.
2. **Talk & Quick Input**
   - **Hold to talk (`⌃ ⌥ Space`)** prominent tactile button (`pressed` starts recording → `"Listening… release to send"`, `released` transcribes & executes).
   - **Text Command / Note Input** (`QLineEdit` + `Send` button / Enter): placeholder `"Ask Odette or say 'Remember for tonight, we're building…'"`.
3. **Voice & Intelligence Toggles (Grouped Cleanly — NOT a raw wall of 6 checkboxes!)**
   Group into two tidy mini-cards or a 2-column switch grid:
   - **Listening & Speech:**
     - `Listen for "Odette" / "Hey, Odette"` (`handsfree`, default: **ON**)
     - `Smart address detection` — ignore when talking *about* Odette (`smart_address`, default: **ON**)
     - `Speak streamer replies` — vocalize replies to you (`spoken`, default: **ON**)
     - `Speak Twitch chat replies` — vocalize replies to Twitch chat (`speak_chat`, default: **ON**)
   - **Search & Safety:**
     - `Smart web search` — auto-search live news & factual questions (`smart_search`, default: **ON**)
     - `PG-13 filter for web searches` — filters queries & news/web results for livestream safety (`search_pg13`, default: **ON**)
4. **Production Controls (2×3 or 3×2 Action Grid)**
   - `Soundcheck` (checks OBS scene, mic mute/signal, replay buffer)
   - `Clip that` (saves local OBS replay + creates live Twitch clip)
   - `Take a break` (switches to break scene + mutes OBS mic)
   - `Return to stream` (restores previous scene + previous mic mute state)
   - `Current scene` (reports OBS program scene)
   - `Next question` (pops next viewer `!ask` question from queue)
5. **Listened & Chat Log (Live Feed Card)**
   - Scrollable feed of up to 40 recent entries (`[HH:MM] Heard: …`, `[HH:MM] You: …`, `[HH:MM] @Viewer: …`, `[HH:MM] Odette: …`, including ignored third-person mentions).
   - Actions: `Open Odette Vault`, `Clear log`, `Hide to menu bar`.
6. **Tonight's Session Card**
   - Displays active status (`On break` badge if on break), tonight's saved facts (`"Remember for tonight..."`), queued viewer `!ask` questions, and saved replay filenames.
   - Actions: `Open latest replay` (reveals in Finder), `End session` (confirmation dialog to clear tonight's facts & queue while keeping replay files).

---

### View 2: **Connections** *(Audio, OBS, Twitch, Memory, Reminders, Bio, Vault)*

Group these cleanly into **distinct glass cards** (avoid one undifferentiated scrolling list!):

1. **Microphone Card**
   - Dropdown: `Streamer microphone` (`System default microphone` + detected macOS input devices).
2. **OBS Studio Card**
   - Short hint: Enable `Tools → WebSocket Server Settings` in OBS.
   - Button: `Find scenes and microphones`
   - Dropdowns: `Break scene`, `OBS microphone`
   - Button: `Prepare OBS replays`
3. **Twitch Account & Chat Card**
   - Password input: `Twitch application client ID` + `Get Client ID` button (opens `dev.twitch.tv/console/apps/create`).
   - Status line: paired accounts (`Channel @<login> · Bot @<login>` or `"Accounts awaiting pairing"` / device-code auth prompt).
   - Action row: `Pair broadcaster`, `Pair optional bot`, `Connect chat`.
   - Viewer capability toggles:
     - `Accept viewer questions (!ask)` (`viewer_questions`, default: **ON**)
     - `Allow viewer replay requests (!clip)` (`viewer_clips`, default: **OFF**)
4. **Viewer Memory (Consent-Gated) Card**
   - Toggle: `Remember viewers with their consent (!rememberme / !forgetme)` (`viewer_memory`, default: **ON**).
   - Live status summary: e.g., `"Consented viewers remembered (3): Maya, Alex, Sam"` or `"No viewers have opted in yet."`
   - Destructive/secondary button: `Clear viewer memories` (with confirmation dialog).
5. **Live Chat Reminders Card**
   - Toggle: `Remind viewers about Odette in chat while live` (`chat_reminders`, default: **ON**).
   - Cadence selector: `Every 15 minutes` / `Every 30 minutes` (default) / `Every 60 minutes`.
   - Multiline text area: `Custom chat reminder` — placeholder shows the smart informative default (`Hi! I'm Odette, this stream's AI co-host...`); supports `{mention}` placeholder.
   - Buttons: `Save reminder`, `Reset to default` (disabled when reminders toggle is off).
6. **Public Channel Bio Card**
   - Multiline text area: `Public channel bio` (explicitly labeled as **the streamer's** channel bio—Odette uses this to answer questions about the streamer without confusing it for her own name).
   - Buttons: `Save bio`, `Import from Twitch`.
7. **App & Obsidian Vault Card**
   - Toggle: `Start minimized in the menu bar (headless)` (`start_in_menubar`, default: **OFF**).
   - Vault path display (`~/Documents/Odette Vault`) + `Open Odette Vault` button.

---

### View 3: **Rehearsal** *(Local-Only Sandbox)*

Explicitly badge as **Local Preview — Never posts to live Twitch chat**.

1. **Try a Viewer Message Card**
   - Input: `Viewer` username (default `"Practice viewer"`).
   - Input: Message (default `"@Odette what are we doing tonight?"`) + quick-fill example chips (`!rememberme`, `@Odette what's in the news?`, `@Odette what do you remember about me?`, `!forgetme`, `@Odette what's your name?`).
   - Button: `Try text reply`
   - Output box: Displays Odette's local reply.
2. **Voice Check Card**
   - Button: `Hear Odette` (plays `"Hello, I'm Odette. Ready when you are."` locally—never posts to chat).
   - Tip: Headphones / OBS test recording / global shortcut `⌃ ⌥ Space`.

---

### View 4: **Guide** *(Refreshed Getting Started)*

Replace the old wall of text with clean **step cards** reflecting *all current features*:
1. **Talk to Odette** — Hands-free `"Hey, Odette"`, smart address detection (ignores talking *about* her), push-to-talk `⌃ ⌥ Space`, `0–200%` volume & instant mute (`"Odette, mute"`).
2. **Ask About News & Live Facts** — Just ask naturally (`"What's in the news?"`, `"When does GTA 6 come out?"`)—Smart Web Search handles Google News & Bing lookups automatically, with optional PG-13 filtering.
3. **Connect OBS & Save Moments** — WebSocket setup, break scene/mic restoration (`"Take a break"` / `"I'm back"`), and `"Clip that"` (local OBS replay + live Twitch clip).
4. **Connect Twitch & Chat Replies** — Public Client ID, broadcaster/optional bot pairing, `@Odette` chat replies (with optional vocalization on by default), customizable live reminders, and consent-gated viewer memory (`!rememberme` / `!mymemory` / `!forgetme`). Quick button: `Open Connections`.
5. **Odette Vault & Menu Bar** — Permanent notes (`"Odette, save to your vault…"`), daily sessions/logs synced to `~/Documents/Odette Vault`, and closing the window keeps Odette running under the Swan menu bar icon. Quick button: `Open Rehearsal`.

---

### View 5: **Updates**

- Displays `Installed build <short-sha>` (or `"Open the installed Mac app to check for updates."`).
- Single progressive primary button cycling through states:
  1. `Check for Updates` → `"Checking GitHub…"`
  2. `Download Update` (shows commit hash & MB size) → `"Downloading and verifying Odette…"`
  3. `Restart and Update` (verified & staged)
- Clear inline error/up-to-date state (`"You have the latest published release."`).

---

### Surface 6: **macOS Menu Bar (Swan Icon)** *(Reference Spec)*

Native `NSMenu` dropdown (persistent items updated in place):
- Disabled header: `Odette · ● LISTENING`
- Disabled subheader: `Chat connected · #<channel>`
- `Show Odette Window` / `Hide Odette Window`
- Checkable: `Mute Odette`
- Checkable: `Hands-Free Listening ("Odette")`
- Checkable: `Speak Streamer Replies`
- Checkable: `Speak Twitch Chat Replies`
- `Open Odette Vault`
- Section: `Listened & Chat Log` (last 10 entries, clicking any opens window + `Clear Log`)
- `Quit Odette Stream`

*(Also native app menu: `Window → Show Odette Window (⌘0)`, `Hide to Menu Bar`, `Quit Odette Stream (⌘Q)`.)*

---

## 5. Known Legacy UI "Artifacts" to Clean Up in the Redesign

Please explicitly address these rough edges from the current prototype:
1. **Unstructured Studio Checkbox Stack:** Six raw checkboxes stacked vertically in `Studio`—group into crisp toggle cards/switches with short subtitles.
2. **Inconsistent Card Wrapping:** Currently only `Listened & chat log` uses `#glassCard` while `Production controls`, `Session`, and all of `Connections` sit loose on the canvas. Give every logical group cohesive glass cards and consistent padding.
3. **Stacked Header Status Lines:** `Personal stream desk` (transient notice) and `Chat connected · #channel` sit as two plain text lines below the header—turn Twitch status into a real **pill badge** in the header/status bar, and turn notices into a clean compact status strip or toast.
4. **Giant Scrolling Connections Tab:** Break `Connections` into clean visual cards (or sub-tabs/sections: *Audio & OBS*, *Twitch & Chat*, *Memory & Reminders*, *App & Vault*) so settings are effortless to scan.
5. **Outdated Getting Started Copy:** Remove old references claiming spoken commands/clips post to Twitch chat or that you must say `"search for"` to search the web.
6. **Voice Volume Clarity:** Make `0%` (Muted), `5–100%` (Normal), and `105–200%` (Boosted with soft limiting) visually clear at a glance.
7. **Rehearsal UX:** Add clickable example prompt chips so streamers can test news, bio, and viewer memory in one click without typing.

---

## 6. Prompt Helper for Claude Designer

If pasting this file into Claude Designer, you can say:

> *"Design a refreshed, cohesive Apple-inspired Obsidian Liquid Glass macOS desktop UI for **Odette Stream** using `UI_SPEC.md`. Build an interactive clickable HTML/React preview showing all 5 views (`Studio`, `Connections`, `Rehearsal`, `Guide`, `Updates`) with realistic sample data, clean glass cards, toggle switches, status pills, and refined typography. Keep the styling cleanly translatable to PySide6 / Qt 6 (avoid relying on `backdrop-filter` blur for contrast), and include a concise design-token summary (colors, radii, spacing, typography) so it can be implemented directly in `neon.py` and `app.py`."*
