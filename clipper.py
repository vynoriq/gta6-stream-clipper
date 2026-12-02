"""Vynoriq Stream Clipper - live-stream moments to vertical Shorts, automatically.

Triggers (any one fires a clip):
  * hotkey  - press a key when something good happens
  * shout   - your voice jumps well above your own normal level
  * chat    - live chat suddenly speeds up (YouTube / Twitch)

Then: OBS Replay Buffer is saved -> the moment is cut -> 1080x1920 vertical video
(gameplay on top, facecam below) -> word-by-word captions (faster-whisper) ->
optional AI title / score / hashtags (Gemini, your own key) -> review page.

Runs next to your stream and never touches the stream itself.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import html
import json
import os
import queue
import shutil
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULTS = {
    "obs": {"host": "localhost", "port": 4455},
    "output_dir": "clips",
    "clip": {"pre_seconds": 38, "post_seconds": 14, "cooldown_seconds": 30},
    "layout": {
        "canvas": [1920, 1080],
        "game_box": [0, 0, 1920, 1080],
        "face_box": None,
        "game_height": 1100,
    },
    "triggers": {
        "hotkey": {"enabled": True, "key": "<f8>"},
        "shout": {"enabled": True, "device": None, "learn_seconds": 120,
                  "jump_db": 12, "min_seconds": 0.3},
        "chat": {"enabled": False, "url": "", "window_seconds": 10,
                 "baseline_seconds": 180, "multiplier": 2.5, "min_messages": 5,
                 "keywords": ["clip", "lol", "omg", "wtf", "haha", "\U0001F602", "🔥"]},
    },
    "captions": {"enabled": True, "model": "small", "language": None, "device": "auto",
                 "words_per_line": 3},
    "ai": {"enabled": True, "model": "gemini-2.5-flash", "language_hint": "Hinglish / Roman Urdu"},
    "youtube": {"auto_upload_min_score": 0, "privacy": "private", "description": "",
                "pause_between_chunks": 0.5},
    "dashboard": {"enabled": True, "port": 8765, "open_browser": True},
}


# ----------------------------------------------------------------- helpers
def log(msg: str) -> None:
    line = f"[{dt.datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with open(HERE / "clipper.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: Path) -> dict:
    cfg = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return merge(DEFAULTS, cfg)


def load_env(path: Path) -> None:
    """Tiny .env reader (KEY=value). Values are never printed."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def need(tool: str) -> str:
    exe = shutil.which(tool)
    if not exe:
        sys.exit(f"'{tool}' not found. Install FFmpeg and add it to PATH (see README).")
    return exe


def duration(video: Path) -> float:
    out = subprocess.run([need("ffprobe"), "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nk=1:nw=1", str(video)], capture_output=True, text=True)
    return float(out.stdout.strip() or 0)


def video_size(video: Path) -> tuple[int, int]:
    out = subprocess.run([need("ffprobe"), "-v", "error", "-select_streams", "v:0",
                          "-show_entries", "stream=width,height", "-of", "csv=p=0", str(video)],
                         capture_output=True, text=True)
    try:
        w, h = out.stdout.strip().split(",")[:2]
        return int(w), int(h)
    except ValueError:
        return 1920, 1080


# ----------------------------------------------------------------- captions
_WHISPER: dict = {}          # loaded once, reused for every clip


def transcribe(audio: Path, cfg: dict) -> list[dict]:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        log("faster-whisper not installed - clip made without captions.")
        return []
    c = cfg["captions"]
    device = c["device"]
    if device == "auto":
        try:
            import ctranslate2
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:
            device = "cpu"
    import wave
    import numpy as np
    with wave.open(str(audio), "rb") as w:     # our own 16 kHz mono wav -> no PyAV needed
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    samples = pcm.astype(np.float32) / 32768.0

    def run(dev: str) -> list[dict]:
        key = (c["model"], dev)
        if key not in _WHISPER:
            _WHISPER[key] = WhisperModel(c["model"], device=dev,
                                         compute_type="float16" if dev == "cuda" else "int8")
        segs, _ = _WHISPER[key].transcribe(samples, language=c["language"],
                                           word_timestamps=True, vad_filter=True)
        return [{"start": w.start, "end": w.end, "text": w.word.strip()}
                for s in segs for w in (s.words or []) if w.word.strip()]

    try:
        return run(device)
    except Exception as e:
        if device == "cpu":
            log(f"Captions failed ({e}) - clip made without captions.")
            return []
        log("GPU captions not available (CUDA libraries missing) - using CPU from now on.")
        c["device"] = "cpu"
        try:
            return run("cpu")
        except Exception as e2:
            log(f"Captions failed ({e2}) - clip made without captions.")
            return []


def ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def write_ass(words: list[dict], path: Path, y: int, per_line: int) -> None:
    head = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, "
        "Bold, Outline, Shadow, Alignment, MarginL, MarginR, MarginV\n"
        "Style: Cap,Arial Black,78,&H00FFFFFF,&H00000000,&H64000000,1,6,2,5,60,60,0\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Text\n"
    )
    lines = []
    for i in range(0, len(words), per_line):
        chunk = words[i:i + per_line]
        end = chunk[-1]["end"]
        for j, w in enumerate(chunk):          # highlight the word being spoken
            ws = w["start"]
            we = chunk[j + 1]["start"] if j + 1 < len(chunk) else end
            txt = " ".join(("{\\c&H00E5FF&}" + x["text"].upper() + "{\\c&HFFFFFF&}") if k == j
                           else x["text"].upper() for k, x in enumerate(chunk))
            lines.append(f"Dialogue: 0,{ass_time(ws)},{ass_time(max(we, ws + 0.05))},Cap,"
                         f"{{\\pos(540,{y})}}{txt}")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


# ----------------------------------------------------------------- AI title / score
def ai_meta(transcript: str, reason: str, cfg: dict) -> dict:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not cfg["ai"]["enabled"] or not key or not transcript.strip():
        return {}
    prompt = (
        "You rate live-stream gaming moments for YouTube Shorts.\n"
        f"Trigger: {reason}. Streamer speaks {cfg['ai']['language_hint']}.\n"
        f"Transcript (may include game characters' voices):\n{transcript[:4000]}\n\n"
        'Reply JSON only: {"title": "<max 60 chars, catchy, same language as streamer>", '
        '"score": <1-10 how viral>, "hashtags": ["#..", "#.."], "why": "<one line>"}'
    )
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"responseMimeType": "application/json"}}).encode()
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{cfg['ai']['model']}:generateContent")
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.loads(r.read())
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    except Exception as e:  # never break the clipper because of AI
        log(f"AI title skipped ({type(e).__name__}).")
        return {}


# ----------------------------------------------------------------- the edit
def make_clip(src: Path, reason: str, cfg: dict, at_end: bool = True,
              moment: float | None = None) -> Path:
    ffmpeg = need("ffmpeg")
    src = Path(src).resolve()
    out_dir = (HERE / cfg["output_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pre, post = cfg["clip"]["pre_seconds"], cfg["clip"]["post_seconds"]
    total = duration(src)
    m = total - post if at_end or moment is None else moment
    start = max(0.0, m - pre)
    length = min(pre + post, total - start)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"clip_{stamp}"
    work = out_dir / f".{name}"
    work.mkdir(exist_ok=True)

    # 1) audio for captions
    words: list[dict] = []
    if cfg["captions"]["enabled"]:
        wav = work / "a.wav"
        subprocess.run([ffmpeg, "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{length:.2f}",
                        "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)], check=True)
        words = transcribe(wav, cfg)

    # 2) vertical layout
    L = cfg["layout"]
    sw, sh = video_size(src)
    cw, ch = L["canvas"]
    gx, gy, gw, gh = L["game_box"]
    face = L.get("face_box")
    if sh > sw:                       # OBS already records vertical -> keep it as it is
        cw, ch, gx, gy, gw, gh, face = sw, sh, 0, 0, sw, sh, None
    game_h = int(L["game_height"]) if face else 1920
    face_h = 1920 - game_h

    def box(b, h, label):
        x, y, w, hh = b
        return (f"[0:v]scale={cw}:{ch},crop={w}:{hh}:{x}:{y},"
                f"scale=1080:{h}:force_original_aspect_ratio=increase,crop=1080:{h},setsar=1[{label}]")

    parts = [box((gx, gy, gw, gh), game_h, "g")]
    if face:
        parts.append(box(face, face_h, "f"))
        parts.append("[g][f]vstack=inputs=2[v]")
    else:
        parts.append("[g]null[v]")
    last = "v"
    if words:
        write_ass(words, work / "cap.ass", game_h if face else 1500,
                  int(cfg["captions"]["words_per_line"]))
        parts.append("[v]ass=cap.ass[c]")
        last = "c"
    out = out_dir / f"{name}.mp4"
    cmd = [ffmpeg, "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{length:.2f}",
           "-i", str(src), "-filter_complex", ";".join(parts), "-map", f"[{last}]",
           "-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
           "-r", "30", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True, cwd=str(work))   # cwd so the .ass path needs no escaping

    # 3) AI meta + sidecar
    transcript = " ".join(w["text"] for w in words)
    meta = {"file": out.name, "source": str(src), "reason": reason, "created": stamp,
            "start": round(start, 2), "length": round(length, 2), "transcript": transcript}
    meta.update(ai_meta(transcript, reason, cfg))
    (out_dir / f"{name}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    write_review_page(out_dir)
    log(f"Clip ready: {out.name}  (score {meta.get('score', '-')}, {reason})")
    return out


def read_clips(out_dir: Path) -> list[dict]:
    items = []
    for j in out_dir.glob("clip_*.json"):
        try:
            items.append(json.loads(j.read_text(encoding="utf-8")))
        except Exception:
            pass
    items.sort(key=lambda m: (-(m.get("score") or 0), m.get("created", "")))
    return items


def write_review_page(out_dir: Path) -> None:
    """Static fallback page (works without the dashboard)."""
    cards = []
    for m in read_clips(out_dir):
        cards.append(
            f'<div class="c"><video src="{html.escape(m["file"])}" controls preload="metadata"></video>'
            f'<b>{html.escape(m.get("title") or m["file"])}</b>'
            f'<span>Score {m.get("score", "-")} · {html.escape(m["reason"])}</span></div>')
    page = ("<!doctype html><meta charset=utf-8><title>Clips</title><style>"
            "body{background:#0b0f17;color:#e8edf5;font:15px system-ui;margin:24px}"
            ".g{display:flex;flex-wrap:wrap;gap:16px}.c{width:240px;background:#141b27;"
            "border-radius:14px;padding:10px;display:flex;flex-direction:column;gap:6px}"
            "video{width:100%;aspect-ratio:9/16;background:#000;border-radius:10px}"
            "span{color:#9aa7bb}</style>"
            f"<h1>Clips</h1><div class=g>{''.join(cards)}</div>")
    (out_dir / "review.html").write_text(page, encoding="utf-8")


# ----------------------------------------------------------------- YouTube upload
def youtube_upload(out_dir: Path, meta: dict, cfg: dict) -> str:
    """Upload one clip as a Short. Needs client_secret.json (Google Cloud OAuth, desktop app)."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    scopes = ["https://www.googleapis.com/auth/youtube.upload"]
    tok = HERE / "youtube_token.json"
    creds = Credentials.from_authorized_user_file(str(tok), scopes) if tok.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            sec = HERE / "client_secret.json"
            if not sec.exists():
                raise RuntimeError("client_secret.json missing (see README: YouTube upload)")
            creds = InstalledAppFlow.from_client_secrets_file(str(sec), scopes).run_local_server(port=0)
        tok.write_text(creds.to_json(), encoding="utf-8")
    yt = cfg["youtube"]
    title = (meta.get("title") or "Live moment")[:90]
    tags = " ".join(meta.get("hashtags") or [])
    body = {
        "snippet": {"title": f"{title} #Shorts"[:100],
                    "description": f"{yt['description']}\n\n{tags} #Shorts".strip(),
                    "categoryId": "20"},
        "status": {"privacyStatus": yt["privacy"], "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(str(out_dir / meta["file"]), chunksize=4 * 1024 * 1024, resumable=True)
    req = build("youtube", "v3", credentials=creds).videos().insert(
        part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
        time.sleep(yt["pause_between_chunks"])        # keep upload gentle for the stream
    vid = resp["id"]
    meta["youtube"] = f"https://youtube.com/shorts/{vid}"
    (out_dir / meta["file"].replace(".mp4", ".json")).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Uploaded to YouTube ({yt['privacy']}): {meta['youtube']}")
    return meta["youtube"]


# ----------------------------------------------------------------- dashboard
DASH = r"""<!doctype html><html><head><meta charset="utf-8"><title>Vynoriq Clipper</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#070a12;--card:#111827;--line:#1f2a3d;--txt:#e8edf5;--mut:#8b97ab;--acc:#2ff3ec;--hot:#ff3d6e}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(1200px 600px at 10% -10%,#10324a55,transparent),var(--bg);color:var(--txt);font:15px/1.45 Inter,system-ui,sans-serif}
header{display:flex;align-items:center;gap:14px;padding:18px 26px;border-bottom:1px solid var(--line);position:sticky;top:0;background:#070a12cc;backdrop-filter:blur(10px);z-index:2}
h1{font-size:19px;margin:0;letter-spacing:.3px}h1 b{color:var(--acc)}
.pill{padding:4px 10px;border-radius:99px;border:1px solid var(--line);color:var(--mut);font-size:12px}
.live{color:#38f59a;border-color:#38f59a55}.sp{flex:1}
.big{background:linear-gradient(135deg,var(--hot),#ff8a3d);border:0;color:#fff;font-weight:800;padding:12px 22px;border-radius:14px;cursor:pointer;font-size:15px;box-shadow:0 10px 30px #ff3d6e44}
.big:active{transform:scale(.97)}
.stats{display:flex;gap:12px;padding:18px 26px;flex-wrap:wrap}
.st{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 16px;min-width:150px}
.st small{color:var(--mut);display:block;font-size:12px}.st b{font-size:24px}
.feed{padding:0 26px 8px;color:var(--mut);font-size:13px;max-height:120px;overflow:auto;white-space:pre-line}
.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:18px;padding:10px 26px 40px}
.c{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:10px;display:flex;flex-direction:column;gap:8px;position:relative}
.c video{width:100%;aspect-ratio:9/16;background:#000;border-radius:12px;object-fit:cover}
.sc{position:absolute;top:18px;left:18px;background:#000c;padding:4px 10px;border-radius:99px;font-weight:800}
.sc.hi{color:#38f59a}.sc.mid{color:#ffd23d}.sc.lo{color:#ff8a8a}
.t{font-weight:700}.m{color:var(--mut);font-size:12.5px}
.row{display:flex;gap:8px}.row button,.row a{flex:1;text-align:center;padding:9px;border-radius:10px;border:1px solid var(--line);background:#0b1220;color:var(--txt);cursor:pointer;font-weight:600;text-decoration:none;font-size:13px}
.ok{background:#12352b!important;border-color:#38f59a66!important;color:#7dffc0!important}
.del:hover{border-color:var(--hot)!important;color:var(--hot)!important}
input.ti{background:#0b1220;border:1px solid var(--line);color:var(--txt);border-radius:8px;padding:6px 8px;font-weight:700}
.empty{color:var(--mut);padding:40px 26px}
</style></head><body>
<header><h1>Vynoriq <b>Clipper</b></h1><span id="st" class="pill">…</span><span class="sp"></span>
<button class="big" onclick="clipNow()">🎬 Clip that!</button></header>
<div class="stats" id="stats"></div><div class="feed" id="feed"></div>
<div class="g" id="g"></div>
<script>
const q=(u,o)=>fetch(u,o).then(r=>r.json());
function cls(s){return s>=8?'hi':s>=5?'mid':'lo'}
async function clipNow(){await q('/api/clip',{method:'POST'});load()}
async function act(a,f){const t=document.getElementById('t_'+f);await q('/api/'+a,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({file:f,title:t?t.value:''})});load()}
async function load(){
 const d=await q('/api/state');
 document.getElementById('st').textContent=d.running?'● LIVE · listening: '+d.triggers.join(', '):'test mode';
 document.getElementById('st').className='pill'+(d.running?' live':'');
 const up=d.clips.filter(c=>c.youtube).length,best=Math.max(0,...d.clips.map(c=>c.score||0));
 document.getElementById('stats').innerHTML=[['Clips',d.clips.length],['Uploaded',up],['Best score',best||'-'],['Queue',d.queue]].map(([k,v])=>`<div class=st><small>${k}</small><b>${v}</b></div>`).join('');
 document.getElementById('feed').textContent=d.log.join('\n');
 const g=document.getElementById('g');
 if(!d.clips.length){g.innerHTML='<div class=empty>Abhi koi clip nahi. Khelte raho — chillao, chat phate, ya "Clip that!" dabao.</div>';return}
 g.innerHTML=d.clips.map(c=>`<div class=c><video src="/clips/${encodeURIComponent(c.file)}" controls preload=metadata></video>
 <span class="sc ${cls(c.score||0)}">${c.score??'–'}/10</span>
 <input class=ti id="t_${c.file}" value="${(c.title||'').replace(/"/g,'&quot;')}" placeholder="Title">
 <div class=m>${c.reason} · ${c.created}${c.why?'<br>'+c.why:''}</div><div class=m>${(c.hashtags||[]).join(' ')}</div>
 <div class=row>${c.youtube?`<a class=ok href="${c.youtube}" target=_blank>▶ On YouTube</a>`:`<button class=ok onclick="act('approve','${c.file}')">⬆ Approve & upload</button>`}
 <button class=del onclick="act('delete','${c.file}')">🗑</button></div></div>`).join('');
}
load();setInterval(load,4000);
</script></body></html>"""


def start_dashboard(app: "Clipper | None", cfg: dict) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    out_dir = (HERE / cfg["output_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                return self._send(200, DASH, "text/html; charset=utf-8")
            if self.path == "/api/state":
                tail = []
                try:
                    tail = (HERE / "clipper.log").read_text(encoding="utf-8").splitlines()[-6:][::-1]
                except OSError:
                    pass
                return self._send(200, json.dumps({
                    "running": app is not None, "triggers": app.active if app else [],
                    "queue": app.jobs.qsize() if app else 0, "clips": read_clips(out_dir),
                    "log": tail}, ensure_ascii=False))
            if self.path.startswith("/clips/"):
                name = Path(urllib.request.url2pathname(self.path[7:])).name
                f = out_dir / name
                if f.suffix == ".mp4" and f.exists():
                    return self._send(200, f.read_bytes(), "video/mp4")
            self._send(404, "{}")

        def do_POST(self):
            if self.headers.get("Origin", "").split("//")[-1] not in ("", self.headers.get("Host")):
                return self._send(403, "{}")            # only our own page may press buttons
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            if self.path == "/api/clip" and app:
                app.fire("button (dashboard)", force=True)
                return self._send(200, "{}")
            name = Path(str(body.get("file", ""))).name
            js = out_dir / name.replace(".mp4", ".json")
            if not name.startswith("clip_") or not js.exists():
                return self._send(404, "{}")
            meta = json.loads(js.read_text(encoding="utf-8"))
            if body.get("title"):
                meta["title"] = body["title"][:90]
                js.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            if self.path == "/api/delete":
                trash = out_dir / "_deleted"
                trash.mkdir(exist_ok=True)
                for p in (out_dir / name, js):
                    if p.exists():
                        p.replace(trash / p.name)
                return self._send(200, "{}")
            if self.path == "/api/approve":
                threading.Thread(target=_safe_upload, args=(out_dir, meta, cfg), daemon=True).start()
                return self._send(200, "{}")
            self._send(404, "{}")

    port = int(cfg["dashboard"]["port"])
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"Dashboard: http://127.0.0.1:{port}")
    if cfg["dashboard"]["open_browser"]:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{port}")


def _safe_upload(out_dir: Path, meta: dict, cfg: dict) -> None:
    try:
        youtube_upload(out_dir, meta, cfg)
    except Exception as e:
        log(f"Upload failed: {e}")


# ----------------------------------------------------------------- triggers
class Clipper:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.jobs: queue.Queue = queue.Queue()
        self.last_fire = 0.0
        self.lock = threading.Lock()
        self.obs = None
        self.active: list[str] = []

    def connect_obs(self) -> None:
        import obsws_python as obs
        o = self.cfg["obs"]
        self.obs = obs.ReqClient(host=o["host"], port=int(o["port"]),
                                 password=os.environ.get("OBS_PASSWORD", ""), timeout=5)
        st = self.obs.get_replay_buffer_status()
        if not st.output_active:
            log("Replay Buffer is OFF in OBS - starting it.")
            self.obs.start_replay_buffer()
        log("Connected to OBS.")

    def fire(self, reason: str, force: bool = False) -> None:
        with self.lock:
            now = time.time()
            if not force and now - self.last_fire < self.cfg["clip"]["cooldown_seconds"]:
                return
            self.last_fire = now
        log(f"Moment! ({reason}) - saving in {self.cfg['clip']['post_seconds']} s")
        threading.Timer(self.cfg["clip"]["post_seconds"], self._save, args=(reason,)).start()

    def _save(self, reason: str) -> None:
        try:
            before = self._last_path()
            self.obs.save_replay_buffer()
            for _ in range(40):                      # wait for OBS to finish writing
                time.sleep(0.5)
                path = self._last_path()
                if path and path != before and Path(path).exists():
                    time.sleep(1.0)
                    self.jobs.put((Path(path), reason))
                    return
            log("OBS did not report a new replay file.")
        except Exception as e:
            log(f"Save failed: {e}")

    def _last_path(self) -> str | None:
        try:
            return self.obs.get_last_replay_buffer_replay().saved_replay_path
        except Exception:
            return None

    def worker(self) -> None:
        while True:
            src, reason = self.jobs.get()
            try:
                out = make_clip(src, reason, self.cfg)
                need_score = self.cfg["youtube"]["auto_upload_min_score"]
                if need_score:
                    meta = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
                    if (meta.get("score") or 0) >= need_score:
                        _safe_upload(out.parent, meta, self.cfg)
            except Exception as e:
                log(f"Clip failed: {e}")

    # -- hotkey
    def start_hotkey(self) -> None:
        from pynput import keyboard
        key = self.cfg["triggers"]["hotkey"]["key"]
        keyboard.GlobalHotKeys({key: lambda: self.fire("hotkey")}).start()
        log(f"Hotkey ready: {key}")

    # -- shout
    def start_shout(self) -> None:
        import numpy as np
        import sounddevice as sd
        t = self.cfg["triggers"]["shout"]
        block = 0.05
        hist: collections.deque = collections.deque(maxlen=int(t["learn_seconds"] / block))
        state = {"loud": 0.0, "t0": time.time()}

        def cb(indata, frames, _time, _status):
            rms = float(np.sqrt(np.mean(np.square(indata, dtype=np.float64)))) + 1e-9
            db = 20 * np.log10(rms)
            if db > -60:                       # ignore silence when learning "normal"
                hist.append(db)
            if time.time() - state["t0"] < min(30, t["learn_seconds"]) or len(hist) < 50:
                return
            normal = statistics.median(hist)
            if db > normal + t["jump_db"]:
                state["loud"] += block
                if state["loud"] >= t["min_seconds"]:
                    state["loud"] = 0.0
                    self.fire(f"shout (+{db - normal:.0f} dB)")
            else:
                state["loud"] = 0.0

        stream = sd.InputStream(device=t["device"], channels=1, samplerate=16000,
                                blocksize=int(16000 * block), callback=cb)
        stream.start()
        self._mic = stream
        log("Shout trigger listening (learning your normal voice first).")

    # -- chat
    def start_chat(self) -> None:
        t = self.cfg["triggers"]["chat"]
        if not t["url"]:
            log("Chat trigger on, but no stream URL in config - skipped.")
            return

        def run():
            from chat_downloader import ChatDownloader
            win = t["window_seconds"]
            windows: collections.deque = collections.deque(maxlen=int(t["baseline_seconds"] / win))
            cur, cur_start = 0.0, time.time()
            kw = [k.lower() for k in t["keywords"]]
            for msg in ChatDownloader().get_chat(t["url"]):
                text = (msg.get("message") or "").lower()
                cur += 2 if any(k in text for k in kw) else 1
                if time.time() - cur_start >= win:
                    base = statistics.mean(windows) if windows else 0
                    if len(windows) >= 6 and cur >= t["min_messages"] and cur > base * t["multiplier"]:
                        self.fire(f"chat ({cur:.0f} msgs/{win}s vs {base:.1f})")
                    windows.append(cur)
                    cur, cur_start = 0.0, time.time()

        threading.Thread(target=run, daemon=True).start()
        log("Chat trigger watching live chat.")

    def run(self) -> None:
        self.connect_obs()
        threading.Thread(target=self.worker, daemon=True).start()
        tr = self.cfg["triggers"]
        for name, start in (("hotkey", self.start_hotkey), ("shout", self.start_shout),
                            ("chat", self.start_chat)):
            if tr[name]["enabled"]:
                try:
                    start()
                    self.active.append(name)
                except Exception as e:
                    log(f"{name} trigger not started: {e}")
        if self.cfg["dashboard"]["enabled"]:
            start_dashboard(self, self.cfg)
        log("Running. Press Ctrl+C to stop.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            log("Stopped.")


# ----------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description="Vynoriq Stream Clipper")
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--test", metavar="VIDEO", help="make one clip from a recorded video (no OBS)")
    ap.add_argument("--at", type=float, help="with --test: moment time in seconds (default: end)")
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--review", action="store_true", help="only open the dashboard for old clips")
    a = ap.parse_args()
    load_env(HERE / ".env")
    cfg = load_config(Path(a.config))
    if a.no_captions:
        cfg["captions"]["enabled"] = False
    if a.no_ai:
        cfg["ai"]["enabled"] = False
    if a.test:
        make_clip(Path(a.test), "test", cfg, at_end=a.at is None, moment=a.at)
        return
    if a.review:
        start_dashboard(None, cfg)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return
    Clipper(cfg).run()


if __name__ == "__main__":
    main()
