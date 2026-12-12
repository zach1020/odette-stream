# Odette Stream · Mac preview

[Visit the Odette website](https://odettelol.vercel.app/) · [Download for Apple Silicon Macs](https://github.com/zach1020/odette-stream/releases/latest/download/Odette-Stream-arm64.zip)

Open **Getting Started** in Odette Stream for the setup walkthrough. **Rehearsal** lets you hear her voice or try a viewer message. Speech recognition and synthesis are bundled for Apple Silicon. Odette listens continuously on the local default microphone while the app is open. Say **Odette** or **Hey, Odette**, then a command, or pause after her name for a follow-up. Only the local microphone enters wake recognition. You can also hold **Control–Option–Space** globally or the **Hold to talk** button in Studio. Allow microphone access when prompted. Desktop sound output follows the Mac's output device. Use headphones and check an OBS test recording before going live.

Use the **− / +** rocker beside Odette’s name to change her voice volume in 5% steps, even during a reply. Hold a button for continuous adjustment. Zero mutes her voice. 100% is the original full volume. At 200%, quiet speech gets twice the gain (about +6 dB) and loud peaks are gently limited.

Say **Odette, what's in the news?**, **Odette, when does GTA 6 come out?**, **Odette, search the web for capybara habitat**, or ask naturally in chat with **@Odette**. **Studio → Smart web search** (on by default) automatically decides when to fetch live Google News headlines or Bing web search results—no need to say "search for". **Studio → PG-13 filter for web searches** is on by default for voice and Twitch. It enables strict search and screens the query and result using the local model. Turning it off uses unfiltered search and can return a sourced result even if the local model is unavailable.

## Connect OBS

Start OBS Studio 28 or newer on this Mac. Under **Tools → WebSocket Server Settings**, enable the server and keep authentication enabled. In Odette, choose **Connections → Find scenes and microphones** and select the break scene and OBS mic. Odette reads the local OBS pairing settings and remembers the selections. Soundcheck reports the current program scene, mute state, a short microphone-level sample and replay readiness.

Say **I need a minute** and **I'm back** to rehearse scene and mute restoration. For **clip that**, choose **Prepare OBS replays** in Connections before streaming and pair your broadcaster with Twitch clip permission. Say **Clip that** on its own or **Odette, clip that** to request both a local OBS replay and a shareable Twitch clip. Odette reports each outcome independently. An OBS buffer must already be running to save earlier footage. A Twitch clip requires a live channel with clipping enabled. **Save replay** and the opt-in viewer **!clip** only request a local replay. The most recent confirmed local replay can be revealed in Finder from Studio.

## Connect Twitch

A single broadcaster account supports chat and bio replies. You can use Rehearsal without Twitch accounts. For a live test:

1. Register an application in the [Twitch developer console](https://dev.twitch.tv/console/apps) with client type **Public**. Supply the registered **client ID** in Connections. The device-code flow does not use a client secret. For a pilot with several testers, the publisher registers once and supplies that same public client ID.
2. Click **Pair broadcaster** and approve the channel account on Twitch. Its public description appears in **Public channel bio**. Edit and save the preview if needed.
3. Choose **Connect chat**, then send **@Odette What other name does the streamer go by in their bio?** in the channel. Replies appear under the broadcaster’s username with an **Odette:** prefix. Previously paired read-only accounts need to approve the updated broadcaster grant once.
4. For a separate chat identity, optionally pair a bot before connecting. Viewers can tag either **@Odette** or the bot’s @handle. A queued **!ask** stays in text until the streamer chooses **Next question**. Viewer **!clip** is opt-in.

### Viewer memory (consent-gated)

Odette does not save anything about Twitch viewers without their explicit permission. Viewers can opt in anytime with **!rememberme** (or **@Odette remember me**), after which Odette remembers who she is talking to, what they say in recent chats, and any personal notes they ask her to remember (**@Odette remember that …**). Viewers can check what she remembers with **!mymemory** (or **@Odette what do you remember about me?**) and erase everything immediately with **!forgetme** (or **@Odette forget me**). Streamers can also toggle or clear viewer memories in **Connections**.

### Menu bar & headless mode

Odette Stream uses a Liquid Glass interface and runs with a **Swan** icon in the macOS menu bar. Closing the window keeps Odette running in the menu bar—listening for your voice and chatting on Twitch—with a live **Listened & Chat Log** available in both the menu bar dropdown and the Studio window. Enable **Connections → Start minimized in the menu bar** or launch with `--headless` / `--menu-bar` to start straight in the menu bar.

While the channel is live and chat is connected, Odette periodically introduces herself as the stream's AI co-host and tells viewers how to talk to her (`@Odette`, search, `!ask`, `!rememberme`/`!forgetme`, `!odette`). Connections lets you turn reminders off, choose 15, 30 (default), or 60 minutes, or write a custom reminder message (with `{mention}` for her `@handle`).

Answers to viewer mentions use only the saved channel bio, tonight’s notes, the incoming message, and (only for opted-in viewers) that viewer’s own consented memory. Odette automatically connects to a local Ollama server on port `11439` or `11434` and uses `qwen3:4b-instruct` or another installed local chat model. The bundled fallback answers from matching public facts, consented viewer notes, greetings, and help. The application stores the configuration, viewer memory, and Twitch credentials in a private directory under the current Mac account. Revoke access in Twitch Connections to disconnect an account.

## Session notes

Say **Remember for tonight, we're building a Game Boy emulator**. Test **@Odette what are we building?** in Rehearsal. Odette clears tonight’s questions and notes when she observes the OBS broadcast end. **End session** also clears them after an offline rehearsal. Spoken streamer commands, wake acknowledgments, Studio buttons, and Rehearsal stay local—Odette only posts to Twitch chat when replying to a Twitch chat message. **Studio → Speak streamer replies** and **Speak Twitch chat replies** (both on by default, and also toggleable from the Swan menu bar) independently control whether Odette speaks streamer answers and Twitch chat answers out loud. The chat indicator shows the channel connection and any delivery issue. Rehearsal works locally when Twitch is unpaired. Streamer commands and viewer text have separate handlers.

## Update the Mac app

The **Build Mac update** workflow builds pushes to `main` and publishes the verified Mac ZIP on success. Both the website and the in-app updater use the release GitHub marks **Latest**. While a new build is running, both offer the previous published release. To install the preview, unzip it and move Odette Stream to your Applications folder. This build uses an ad-hoc signature and has not been notarized by Apple.

In Odette, open **Updates → Check for Updates**. Choose **Download Update** to stage the verified build while you keep using the app. Choose **Restart and Update** between streams. Odette reopens in place and keeps its Twitch pairing, preferences and session data. If a new push is still building, check back after the workflow finishes.

## Build and verify

The source entry point is app.py. Build on an Apple Silicon Mac with Python 3.11, curl and Xcode command-line tools. The setup script downloads pinned Kokoro and faster-whisper assets into models/ and verifies their SHA-256 hashes. For conversational answers and PG-13 searches, install Ollama with Homebrew and use the --chat flag. Omit the flag for speech and basic channel replies only.

```sh
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/setup_models.py --chat
swiftc Hotkey.swift -o odette-hotkey
swiftc UpdateInstaller.swift -o odette-install
.venv/bin/python -m unittest -v
.venv/bin/pyinstaller -y Odette.spec
"dist/Odette Stream.app/Contents/MacOS/Odette Stream" --self-test
```

The self-test synthesizes and transcribes a command and checks the question handoff without opening the microphone, OBS or Twitch. The preview has a local ad-hoc signature. A commercial release still needs publisher signing, notarization, third-party redistribution notices and a Twitch pairing design for a publisher-owned bot identity.
