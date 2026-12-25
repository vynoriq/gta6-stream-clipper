# 🎬 GTA 6 AI Stream Clipper — by Vynoriq

> 🌐 **More free tools and Windows software at [vynoriq.com](https://vynoriq.com)**: [Free tools](https://vynoriq.com/tools/) · [Toolbox](https://vynoriq.com/tools/all/) · [Software](https://vynoriq.com/software/)

## In short

- **What it does:** Watches your GTA 6 (or any OBS game) live stream and auto-clips the best moments, on a shout, a chat spike or a hotkey, into vertical Shorts with captions, an AI title and YouTube upload.
- **Why use it:** Grow your channel between streams without hours of scrubbing VODs. Free and open source.
- **Price:** Free. More free tools and software at [vynoriq.com](https://vynoriq.com).


**Tum khelo. Clipper dekhta hai. Moment aaya → Short ready.**

A free, open-source, **local** AI clipper for **GTA 6 live streams** (and Valorant, BGMI on PC, Minecraft — any game in OBS).
Auto-clip your best GTA 6 moments into YouTube Shorts, Instagram Reels and TikToks while you stream.
While you stream, it listens for the moment — your shout, your chat exploding, or one hotkey — and turns it into a
**vertical 1080×1920 Short** with **word-by-word captions**, an **AI title + viral score**, and a **one-click YouTube upload**.
No editor. No monthly fee. Your files never leave your PC (except the upload you approve).

![layout](docs/layout.png)

## ✨ What it does

| | |
|---|---|
| 🎙️ **Shout trigger** | Learns *your* normal voice, fires when you suddenly go ~12 dB louder. Quiet room or loud streamer — it adapts. |
| 💬 **Chat trigger** | Counts live chat in 10-second windows. 2.5× faster than the last 3 minutes = moment. "clip", "LOL", "OMG", 😂 count double. YouTube & Twitch, no API key. |
| ⌨️ **Hotkey + big red button** | Press **F8** (or the *Clip that!* button on the dashboard). Simplest and most reliable. |
| ⏪ **OBS Replay Buffer** | Grabs the moment *after* it happened: ~38 s before + ~14 s after (story **and** reaction). |
| 📱 **Vertical edit** | Gameplay on top, facecam below, 1080×1920, 30 fps, ready for Shorts / Reels / TikTok. |
| 🔤 **Word-by-word captions** | faster-whisper (GPU if you have NVIDIA), the spoken word lights up. Hindi / Urdu / Hinglish / English. |
| 🤖 **AI title, score, hashtags** | Gemini (your own free key) reads the transcript and rates the moment 1–10. Best clips float to the top. |
| 🖥️ **Live dashboard** | `http://127.0.0.1:8765` — watch clips appear, edit the title, **Approve & upload**, or delete. |
| ⬆️ **YouTube upload** | One click, or automatic for clips above a score you choose. Uploads gently so your stream doesn't lag. |
| 🛡️ **Never touches your stream** | Runs beside OBS; every heavy job is in a background queue. Works on the stream PC or a second PC on the same network. |

## 🚀 Quick start (Windows)

1. **OBS** → *Settings → Output → Replay Buffer*: enable, **Maximum Replay Time = 90 s**.
   *Tools → WebSocket Server Settings*: enable, port **4455**, set a password. Click **Start Replay Buffer**.
2. Install **Python 3.10+** and **FFmpeg** (`winget install Gyan.FFmpeg`).
3. Download this folder, copy `.env.example` → `.env` and fill in:
   ```
   OBS_PASSWORD=your-obs-websocket-password
   GEMINI_API_KEY=your-key-from-aistudio.google.com   (optional, for AI titles)
   ```
4. Open `config.json` (created on first run from `config.example.json`) and set your **facecam box** —
   the `[x, y, width, height]` of your camera on the OBS canvas. No facecam? set `"face_box": null` for a full-screen game layout.
5. Double-click **`run.bat`**. First run installs everything (a few minutes), then the dashboard opens.

Try it without OBS first:
```
run.bat --test "C:\path\to\any-recording.mp4" --at 120
```
makes one clip around 2:00 of that video.

## ⚙️ Settings you'll actually change (`config.json`)

| Key | Default | Meaning |
|---|---|---|
| `clip.pre_seconds` / `post_seconds` | 38 / 14 | How much before / after the moment. Longer clips with the build-up usually perform better. |
| `clip.cooldown_seconds` | 30 | Ignore new triggers for this long after a clip. |
| `triggers.shout.jump_db` | 12 | How much louder than normal counts as a shout (10–13 works for most). |
| `triggers.chat.url` | — | Your live stream URL (YouTube watch link or Twitch channel). |
| `captions.model` | small | `tiny`/`base` for slow PCs, `medium`/`large-v3` for best accuracy on an NVIDIA GPU. |
| `captions.language` | auto | `hi`, `ur`, `en` — or leave `null` to auto-detect. |
| `youtube.auto_upload_min_score` | 0 (off) | e.g. `8` = auto-upload every clip the AI rates 8+/10 (as `private`). |
| `youtube.privacy` | private | `private`, `unlisted` or `public`. |

## ⬆️ YouTube upload setup (once)

1. [Google Cloud Console](https://console.cloud.google.com/) → new project → enable **YouTube Data API v3**.
2. *OAuth consent screen* → External → add yourself as a test user.
3. *Credentials* → **Create OAuth client ID → Desktop app** → download JSON → save as `client_secret.json` next to `clipper.py`.
4. First **Approve & upload** opens a Google sign-in once; after that it's automatic (`youtube_token.json`, stays on your PC).

## 🧠 How it works

```
OBS Replay Buffer (last 90 s in RAM)
        ▲ save
Triggers ──► wait 14 s ──► SaveReplayBuffer ──► queue ──► cut 52 s ──► faster-whisper words
 shout / chat / hotkey                                                     │
                                         1080×1920 (game top, face bottom) + captions (ffmpeg)
                                                                           │
                                           Gemini: title · score · hashtags ─► dashboard ─► YouTube
```

## 💡 Tips

- Replay Buffer uses RAM. 1440p60 → 90 s is fine; if the PC feels slow, use 60 s.
- Two PCs? Run the clipper on the second one, set `obs.host` to the stream PC's IP, and save OBS replays to a shared folder.
- Gemini's free daily limit runs out fast on long streams — turn on billing or set `"ai": {"enabled": false}`.
- Shout trigger uses your **default microphone**. Pick another with `triggers.shout.device` (name or number).

## 🔒 Privacy

Everything runs on your computer. Keys live only in your local `.env`. Nothing is sent anywhere except
the transcript text to Gemini (if you enable AI) and the clips you choose to upload to your own YouTube channel.

## 📄 License

MIT © 2026 Vynoriq — free for personal and commercial use. Made in Pakistan 🇵🇰 · [vynoriq.com](https://vynoriq.com)

---
<sub>Keywords: GTA 6 clipper, GTA VI stream clips, auto clip Twitch YouTube live, AI shorts maker, OBS replay buffer clipper, Hinglish captions, Urdu captions. GTA and Grand Theft Auto are trademarks of Take-Two Interactive; this project is not affiliated with or endorsed by them.</sub>

## More from Vynoriq

🌐 **Visit [vynoriq.com](https://vynoriq.com)** for more free tools and software, all free to start and with no sign-up:

- **[Free browser tools](https://vynoriq.com/tools/)**: PDF, images, video, Urdu, construction calculators. Everything runs in your browser and nothing is uploaded.
- **[Toolbox](https://vynoriq.com/tools/all/)**: hundreds of small tools in one place.
- **[Windows software](https://vynoriq.com/software/)**: Planner Pro, Commercial, DocControl, ShowMe, Dub, Enhance and more.
