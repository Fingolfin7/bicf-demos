"""Records narrated walkthroughs of the real screens on a throwaway copy of the local database.

While narration plays the screen is still, so the recorder only runs the actions in real time and
adds the pauses to a virtual clock. A one minute video takes about twenty seconds to record.
Needs: the project's .venv with Playwright, ffmpeg on PATH, and Windows for the narration voice.
"""
import base64, io, hashlib, json, os, shutil, subprocess, sys, time, urllib.request, wave
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
WORK = Path(os.environ.get("BICF_WALKTHROUGH_WORK", ROOT / ".test-output" / "walkthroughs"))
PASSWORD = "walkthrough-demo-1"  # local throwaway accounts only
W, H, BAR = 1280, 720, 96
FILM = {"DJANGO_SETTINGS_MODULE": "film", "PYTHONPATH": str(HERE)}  # nothing real is ever sent, see film.py

CURSOR = """(() => {
  if (window.top !== window) return;
  const start = () => {
    if (document.getElementById('wt-cursor')) return;
    const c = document.createElement('div'); c.id = 'wt-cursor';
    c.innerHTML = '<svg width="30" height="30" viewBox="0 0 24 24"><path d="M4 2l15 11.5-6.6.9 3.8 6.9-3 1.6-3.7-7L4 20z" fill="#111" stroke="#fff" stroke-width="1.6"/></svg>';
    Object.assign(c.style, {position:'fixed',left:0,top:0,zIndex:2147483647,pointerEvents:'none',transition:'transform .45s cubic-bezier(.3,.1,.2,1)'});
    const [x,y] = JSON.parse(sessionStorage.getItem('wt-pos') || '[640,360]');
    c.style.transform = `translate(${x}px,${y}px)`; document.documentElement.append(c);
  };
  window.wtMove = (x,y) => { start(); sessionStorage.setItem('wt-pos', JSON.stringify([x,y]));
    document.getElementById('wt-cursor').style.transform = `translate(${x}px,${y}px)`; };
  window.wtRing = (x,y,w,h) => { const r = document.createElement('div');
    Object.assign(r.style, {position:'fixed',left:x-6+'px',top:y-6+'px',width:w+12+'px',height:h+12+'px',border:'4px solid #ff7a00',borderRadius:'10px',zIndex:2147483646,pointerEvents:'none',boxSizing:'border-box'});
    r.className='wt-ring'; document.documentElement.append(r); };
  window.wtClear = () => document.querySelectorAll('.wt-ring').forEach(r => r.remove());
  document.addEventListener('DOMContentLoaded', start);
})()"""

SCREENCAST = {"format": "jpeg", "quality": 92, "everyNthFrame": 1}
CARD = """<meta name="viewport" content="width=device-width"><body style="margin:0;height:100vh;display:grid;place-items:center;background:#0f2338;color:#fff;font-family:'Segoe UI',sans-serif">
<div style="max-width:86%;text-align:center"><div style="width:90px;height:6px;background:#1583cf;margin:0 auto 28px"></div>
<h1 style="font-size:{size}px;margin:0 0 16px;line-height:1.15">{title}</h1><p style="font-size:{sub}px;margin:0;color:#c9dcec;line-height:1.4">{text}</p></div></body>"""


def speak(lines):
    """Narrate each line once. Returns {text: (wav path, seconds)}."""
    folder = WORK / "voice"; folder.mkdir(parents=True, exist_ok=True)
    files = {t: folder / (hashlib.sha1(t.encode()).hexdigest()[:16] + ".wav") for t in lines}
    todo = [{"text": t.replace("BICF", "B I C F"), "file": str(f)} for t, f in files.items() if not f.exists()]
    if todo:
        job = folder / f"job-{os.getpid()}.json"; job.write_text(json.dumps(todo), encoding="utf-8")
        script = ("Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                  "$s.SelectVoice('Microsoft Hazel Desktop'); $s.Rate=1;"
                  "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(22050,'Sixteen','Mono');"
                  f"foreach($j in (Get-Content -Raw -Encoding UTF8 '{job}' | ConvertFrom-Json)){{$s.SetOutputToWaveFile($j.file,$f);$s.Speak($j.text)}};$s.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)
        job.unlink()
    out = {}
    for t, f in files.items():
        with wave.open(str(f)) as w:
            out[t] = (f, w.getnframes() / w.getframerate())
    return out


class Server:
    """The local site on its own copy of a prepared database."""

    def __init__(self, name, port, source):
        self.port, self.db = port, WORK / f"{name}.sqlite3"
        shutil.copy(source, self.db)
        self.env = {**os.environ, **FILM, "DATABASE_URL": f"sqlite:///{self.db.as_posix()}", "DEBUG": "1",
                    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}

    def __enter__(self):
        self.log = open(self.db.with_suffix(".log"), "w")
        self.proc = subprocess.Popen([sys.executable, "manage.py", "runserver", "--noreload", f"127.0.0.1:{self.port}"],
                                     cwd=ROOT, env=self.env, stdout=self.log, stderr=self.log)
        for _ in range(120):
            try:
                urllib.request.urlopen(f"http://localhost:{self.port}/healthz/", timeout=2).read(); return self
            except OSError:
                time.sleep(.25)
        raise RuntimeError("The local site did not start; see " + self.log.name)

    def __exit__(self, *_):
        self.proc.terminate(); self.proc.wait(); self.log.close()


class Recorder:
    def __init__(self, page, base, voice, phone=False):
        self.page, self.base, self.voice, self.phone = page, base, voice, phone
        self.frames, self.captions, self.offset, self.t0 = [], [], 0.0, None
        self.arrived, self.problems = 0.0, []
        page.set_default_timeout(30000)

    # ---- clock
    def now(self):
        return time.time() - self.t0 + self.offset

    async def hold(self, seconds):
        await self.refresh()
        await self.page.wait_for_timeout(180)  # let the last paint arrive
        self.offset += max(seconds - .18, 0)

    # ---- capture
    async def begin(self):
        self.cdp = await self.page.context.new_cdp_session(self.page)
        async def frame(e):
            # Chrome's own frame clock can be seconds away from ours, so time frames on arrival.
            self.frames.append((self.now(), base64.b64decode(e["data"])))
            self.arrived = time.time()
            try:
                await self.cdp.send("Page.screencastFrameAck", {"sessionId": e["sessionId"]})
            except Exception:
                pass  # the page was closing or changing; refresh() recovers if pictures stop
        self.cdp.on("Page.screencastFrame", frame)
        self.t0 = time.time()
        await self.cdp.send("Page.startScreencast", SCREENCAST)

    async def refresh(self):
        """Chrome sometimes stops sending pictures. Starting again always sends the current one."""
        if time.time() - self.arrived > .5:
            await self.cdp.send("Page.stopScreencast")
            await self.cdp.send("Page.startScreencast", SCREENCAST)

    async def check(self, line):
        """Compare what was filmed with a real screenshot, so a frozen picture is reported."""
        began, filmed = time.time(), self.frames[-1][1]
        real = await self.page.screenshot(type="jpeg", scale="css")
        small = [Image.open(io.BytesIO(data)).convert("L").resize((160, 90)) for data in (filmed, real)]
        difference = ImageStat.Stat(ImageChops.difference(*small)).mean[0]
        if difference > 4:
            self.problems.append(f"{difference:.0f} at {self.now():.0f}s: {line[:50]}")
        self.offset -= time.time() - began  # the check takes no time in the film

    async def card(self, title, text, line):
        await self.page.set_content(CARD.format(title=title, text=text, size=34 if self.phone else 58, sub=18 if self.phone else 26))
        # Start the film on the card: nudge Chrome until it sends a picture of it, and forget what came before.
        await self.page.wait_for_timeout(250)
        for i in range(50):
            seen = len(self.frames)
            await self.page.evaluate("i => { document.body.style.paddingBottom = (i % 2) + 'px' }", i)
            await self.page.wait_for_timeout(100)
            if len(self.frames) > seen:
                break
        else:
            raise RuntimeError("No picture of the title card")
        self.t0, self.offset, self.frames = time.time(), 0.0, [(0.0, self.frames[-1][1])]
        await self.say(line, caption=False)

    async def say(self, line, *actions, caption=True):
        path, length = self.voice[line]
        begin = self.now()
        for action in actions:
            await action
        await self.hold(max(length + .45 - (self.now() - begin), .3))
        self.captions.append((begin, self.now(), line if caption else "", path))
        await self.check(line)
        await self.clear()

    # ---- things a person does
    async def login(self, who):
        await self.page.goto(self.base + "/review/")
        await self.page.fill("[name=username]", f"{who}@example.test")
        await self.page.fill("[name=password]", PASSWORD)
        await self.page.get_by_role("button", name="Sign in").click()
        await self.page.wait_for_load_state()

    def skip_wait(self, began):
        """Several videos record at once, so pages load slowly. Show at most half a second of waiting."""
        excess = self.now() - began - .5
        if excess > 0:
            waiting = [data for at, data in self.frames if at > began + .5]
            self.frames = [frame for frame in self.frames if frame[0] <= began + .5]
            if waiting:
                self.frames.append((began + .5, waiting[-1]))
            self.offset -= excess

    async def goto(self, path):
        began = self.now()
        await self.page.goto(self.base + path)
        self.skip_wait(began)
        await self.page.wait_for_timeout(350)

    async def move(self, target, ring=False):
        await target.scroll_into_view_if_needed()
        await self.page.wait_for_timeout(120)
        # Fixed bars at the top and bottom can cover what we point at.
        await target.evaluate("""e => { const b = e.getBoundingClientRect(),
          top = document.elementFromPoint(b.x + Math.min(b.width / 2, 200), b.y + Math.min(b.height / 2, 40));
          if (top && !e.contains(top) && !top.contains(e)) e.scrollIntoView({block: 'center'}); }""")
        await self.page.wait_for_timeout(80)
        box = await target.bounding_box()
        x, y = box["x"] + min(box["width"] / 2, 260), box["y"] + min(box["height"] / 2, 40)
        await self.page.evaluate("([x,y]) => wtMove(x,y)", [x, y])
        if ring:
            await self.page.evaluate("([x,y,w,h]) => wtRing(x,y,w,h)", [box["x"], box["y"], box["width"], box["height"]])
        await self.page.wait_for_timeout(500)

    async def show(self, target):
        await self.move(target, ring=True)

    async def clear(self):
        try:
            await self.page.evaluate("window.wtClear && wtClear()")
        except Exception:
            pass

    async def click(self, target, ring=True):
        await self.move(target, ring)
        await target.click()
        await self.page.wait_for_timeout(350)
        await self.clear()

    async def go(self, target):
        await self.move(target, True)
        await self.page.evaluate("window.wtOld = true")
        await target.click()
        began = self.now()
        for _ in range(200):  # until the next page is there
            await self.page.wait_for_timeout(50)
            try:
                if not await self.page.evaluate("window.wtOld"):
                    break
            except Exception:
                pass  # between two pages
        await self.page.wait_for_load_state()
        self.skip_wait(began)
        await self.page.wait_for_timeout(450)

    async def write(self, target, text):
        await self.click(target, ring=False)
        await target.press_sequentially(text, delay=16)

    async def put(self, target, value):
        """Dates and numbers: show the pointer, then fill in one go."""
        await self.move(target, True)
        await target.fill(value)
        await self.page.wait_for_timeout(250)

    async def scroll(self, y):
        await self.page.evaluate("y => { const m = [...document.querySelectorAll('*')].find(e => e.scrollHeight > e.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(e).overflowY) && e.clientHeight > 400); (m || window).scrollBy({top:y,behavior:'smooth'}) }", y)
        await self.page.wait_for_timeout(700)

    # ---- output
    def save(self, name):
        folder = WORK / name
        shutil.rmtree(folder, ignore_errors=True); folder.mkdir(parents=True)
        # One picture per 1/25 s at most: ffmpeg stretches anything shorter, and the picture then falls behind the voice.
        tick = 1 / 25
        end = round((self.now() + .4) / tick) * tick
        frames = [(slot * tick, data) for slot, data in sorted({int(at / tick): data for at, data in sorted(self.frames, key=lambda f: f[0])}.items())]
        listing = ["ffconcat version 1.0"]
        for i, (at, data) in enumerate(frames):
            (folder / f"{i:05}.jpg").write_bytes(data)
            following = frames[i + 1][0] if i + 1 < len(frames) else end
            listing += [f"file {i:05}.jpg", f"duration {max(following - at, tick):.4f}"]
        listing.append(f"file {len(frames) - 1:05}.jpg")
        (folder / "frames.txt").write_text("\n".join(listing))
        stamp = lambda s: f"{int(s // 3600)}:{int(s // 60 % 60):02}:{s % 60:05.2f}"
        events = "\n".join(f"Dialogue: 0,{stamp(a)},{stamp(b)},C,,0,0,0,,{t}" for a, b, t, _ in self.captions if t)
        (folder / "captions.ass").write_text(
            f"[Script Info]\nPlayResX: {W}\nPlayResY: {H + BAR}\nWrapStyle: 0\n[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,"
            "OutlineColour,BackColour,Bold,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
            "Style: C,Segoe UI,30,&H00FFFFFF,&H00000000,&H00000000,0,0,0,2,50,50,12,1\n[Events]\n"
            f"Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n{events}\n", encoding="utf-8")
        with wave.open(str(folder / "voice.wav"), "wb") as out:
            out.setnchannels(1); out.setsampwidth(2); out.setframerate(22050)
            sound = bytearray(int(end * 22050) * 2)
            for begin, _, _, path in self.captions:
                with wave.open(str(path)) as w:
                    data = w.readframes(w.getnframes())
                at = int(begin * 22050) * 2
                sound[at:at + len(data)] = data
            out.writeframes(bytes(sound))
        target = HERE.parent / "videos" / f"{name}.mp4"; target.parent.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-safe", "0", "-i", "frames.txt", "-i", "voice.wav",
                        "-vf", f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0xdfe7ee,"
                               f"pad={W}:{H + BAR}:0:0:color=0x0f2338,fps=25,ass=captions.ass,format=yuv420p",
                        "-c:v", "libx264", "-preset", "fast", "-crf", "25", "-tune", "stillimage", "-c:a", "aac", "-b:a", "80k",
                        "-movflags", "+faststart", "-t", f"{end:.2f}", str(target)], cwd=folder, check=True)
        shutil.rmtree(folder)
        return target, end
