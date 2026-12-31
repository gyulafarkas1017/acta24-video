#!/usr/bin/env python3
"""acta24 napi videó: adatok (Supabase video-adat) -> hang (Gemini TTS, hang-gen) -> kép+animáció -> MP4 (ffmpeg)."""
import json, os, subprocess, sys, time, urllib.parse, urllib.request
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

BASE = os.environ.get('SUPABASE_URL', 'https://mibuplqwsuprtvoxbswk.supabase.co').rstrip('/')
TOKEN = os.environ['INGEST_TOKEN']
OUT = os.environ.get('OUT_DIR', 'out')
WORK = os.path.join(OUT, 'tmp')
_B = os.path.dirname(os.path.abspath(__file__))
FD = os.path.join(_B, 'fonts') if os.path.isdir(os.path.join(_B, 'fonts')) else _B
W, H, FPS = 1080, 1920, 30
YEL = (250, 204, 21); RED = (220, 38, 38); WH = (250, 250, 250); GR = (205, 205, 212)

os.makedirs(WORK, exist_ok=True)


def post(fn, payload, raw=False, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(f'{BASE}/functions/v1/{fn}', data=json.dumps(payload).encode(),
                                         headers={'x-token': TOKEN, 'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=120) as r:
                b = r.read()
            return b if raw else json.loads(b)
        except Exception as e:  # noqa
            last = e; time.sleep(4 * (i + 1))
    raise RuntimeError(f'{fn}: {last}')


# ---------- adatok ----------
payload = {'action': 'adat'}
if os.environ.get('DATUM'): payload['datum'] = os.environ['DATUM']
if os.environ.get('MIN_CIKK'): payload['min'] = int(os.environ['MIN_CIKK'])
adat = post('video-adat', payload)
if not adat.get('ok'):
    sys.exit('video-adat hiba: ' + str(adat))
if not adat.get('keszuljon'):
    print('Ma nem készül videó:', adat)
    open(os.path.join(OUT, 'skip'), 'w').write('skip')
    sys.exit(0)
cikkek = adat['cikkek']
print('Cikkek:', [c['id'] for c in cikkek], 'összes:', adat['osszes'])

# ---------- hang ----------
STYLE_INTRO = 'Beszélj magyarul természetesen, mint egy magabiztos, szimpatikus hírportál-műsorvezető: felnőtt, nyugodt, tiszta hangon, normál beszédtempóban, mérsékelt hangsúlyokkal. Ne legyen gyerekes, mesélős vagy túlzottan cuki a hanglejtés'
STYLE_NEWS = 'Olvasd fel magyarul tisztán, hitelesen, természetes hírolvasói hangon, közepes tempóban, mérsékelt hangsúlyokkal. Ne legyen gyerekes vagy mesélős a hanglejtés'
STYLE_OUTRO = 'Beszélj magyarul természetesen és barátságosan, de felnőttesen, normál beszédtempóban, mint egy hírműsor végén a műsorvezető. Ne legyen gyerekes vagy mesélős a hanglejtés'
import re as _re

_E = ['', 'egy', 'kettő', 'három', 'négy', 'öt', 'hat', 'hét', 'nyolc', 'kilenc']
_T = ['', 'tizen', 'huszon', 'harminc', 'negyven', 'ötven', 'hatvan', 'hetven', 'nyolcvan', 'kilencven']


def betuvel(n):
    if n <= 0 or n > 999: return str(n)
    r = n % 100; t = r // 10; e = r % 10; h = n // 100; o = ''
    if h: o += 'száz' if h == 1 else ('két' if h == 2 else _E[h]) + 'száz'
    if r == 10: o += 'tíz'
    elif r == 20: o += 'húsz'
    elif t: o += _T[t] + _E[e]
    else: o += _E[e]
    return o


# Egyszerű, rövid, gyakori szavak: a helyben futó magyar hang (Piper) ezeket ejti tisztán.
import datetime as _dt, zoneinfo as _zi
NAP = 'Ma' if adat['datum'] == _dt.datetime.now(_zi.ZoneInfo('Europe/Budapest')).strftime('%Y-%m-%d') else 'Tegnap'
adat['intro_szoveg'] = f"{NAP} {betuvel(int(adat['osszes']))} új szabály jelent meg a Magyar Közlönyben. Nézzük a három legfontosabbat."
adat['outro_szoveg'] = "Melyik hír érint téged a legjobban? Írj nekünk kommentben! Ha elsőként értesülnél a rád vonatkozó változásokról, iratkozz fel: akta huszonnégy pont hu."


def _kiejtes(x):
    return _re.sub(r'acta\s*24', 'akta huszonnégy', x, flags=_re.I)


texts = [(_kiejtes(adat['intro_szoveg']), STYLE_INTRO)] + [(_kiejtes(c['szoveg']), STYLE_NEWS) for c in cikkek] + [(_kiejtes(adat['outro_szoveg']), STYLE_OUTRO)]
TTS_ENGINE = os.environ.get('TTS_ENGINE', 'piper')
VOICE_DIR = os.environ.get('VOICE_DIR', 'voices')
_piper = {}


def _kerdes_emel(seg, rate, ms=550, fel=1.35):
    """Kérdő mondat vége: a hangmagasság emelkedik."""
    import numpy as _np
    x = _np.frombuffer(seg, dtype=_np.int16).astype(_np.float32)
    n = int(rate * ms / 1000)
    if len(x) < n * 2:
        return seg
    head, tail = x[:-n], x[-n:]
    r = _np.linspace(1.0, fel, n * 2)
    pos = _np.cumsum(r); pos = pos[pos < n - 1]
    out = _np.interp(pos, _np.arange(n), tail)
    out *= _np.linspace(1.0, 0.85, len(out))
    return _np.concatenate([head, out]).astype(_np.int16).tobytes()


def tts_piper(t):
    """Helyben futó Piper (magyar, Berta): nincs külső szolgáltatás, nincs napi keret.
    Mondatonként szintetizál (a hosszú, számos mondatot rosszul ejti), kicsit lassabban, rövid szünetekkel."""
    import io, wave
    if 'v' not in _piper:
        try:
            from piper_tts import PiperVoice, SynthesisConfig
        except ImportError:
            from piper import PiperVoice, SynthesisConfig
        _piper['v'] = PiperVoice.load(os.path.join(VOICE_DIR, 'hu_HU-imre-medium.onnx'))
        _piper['cfg'] = SynthesisConfig(length_scale=1.0, noise_scale=0.4, noise_w_scale=0.45, sentence_silence=0.0)
    v = _piper['v']; cfg = _piper['cfg']
    sents = [x.strip() for x in _re.split(r'(?<=[.!?])\s+', t.strip()) if x.strip()]
    pcm = b''; rate = None
    for sx in sents:
        b = io.BytesIO()
        with wave.open(b, 'wb') as wf:
            v.synthesize_wav(sx, wf, syn_config=cfg)
        b.seek(0)
        with wave.open(b, 'rb') as rf:
            rate = rf.getframerate(); seg = rf.readframes(rf.getnframes())
        if sx.rstrip().endswith('?'):
            seg = _kerdes_emel(seg, rate)
        pcm += seg
        pcm += b'\x00\x00' * int(rate * 0.22)
    out = io.BytesIO()
    with wave.open(out, 'wb') as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(rate); wf.writeframes(pcm)
    return out.getvalue()


def tts(t, st):
    if TTS_ENGINE == 'piper':
        try:
            return tts_piper(t)
        except Exception as e:
            print('Piper hiba, Gemini hang jön:', e, flush=True)
    time.sleep(22)  # Gemini ingyenes keret: max 3 hangkérés/perc
    for k in range(8):
        try:
            return post('hang-gen', {'text': t, 'style': st, 'voice': 'Aoede'}, raw=True)
        except Exception as e:
            print('TTS újra', k, e, flush=True); time.sleep(5 + 3 * k)
    raise RuntimeError('TTS sikertelen')


wavs = []
for i, (t, st) in enumerate(texts):
    p = os.path.join(WORK, f'a{i}.wav')
    open(p, 'wb').write(tts(t, st))
    wavs.append(p)


def dur_of(p):
    return float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', p]))


DUR = [dur_of(p) + 0.5 for p in wavs]

# ---------- képek ----------
def fetch_img(c, i):
    p = os.path.join(WORK, f'p{i}.jpg')
    u = c.get('kep_url')
    if u:
        try:
            pr = urllib.parse.urlparse(u); q = dict(urllib.parse.parse_qsl(pr.query))
            q.update({'fit': 'crop', 'w': '1300', 'h': '2300', 'q': '85', 'fm': 'jpg'})
            u2 = urllib.parse.urlunparse(pr._replace(query=urllib.parse.urlencode(q)))
            req = urllib.request.Request(u2, headers={'User-Agent': 'acta24-video/1.0'})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            if len(data) > 20000:
                open(p, 'wb').write(data); return p
        except Exception as e:  # noqa
            print('kép hiba', c['id'], e)
    # tartalék: sötét, finom színátmenetes háttér
    ys = np.linspace(0, 1, 2300, dtype=np.float32)[:, None, None]
    img = (np.array([40, 40, 48], np.float32)[None, None, :] * (1 - ys) + np.array([12, 12, 14], np.float32)[None, None, :] * ys) * np.ones((1, 1300, 1), np.float32)
    cv2.imwrite(p, cv2.cvtColor(img.astype(np.uint8), cv2.COLOR_RGB2BGR)); return p


imgs = [fetch_img(c, i) for i, c in enumerate(cikkek)]

# ---------- rajzolás ----------
F = lambda n, s: ImageFont.truetype(os.path.join(FD, n), s)
dd = ImageDraw.Draw(Image.new('RGB', (10, 10)))


def wrap(t, f, mw):
    out = []; cur = ''
    for w in t.split():
        c = (cur + ' ' + w).strip()
        if dd.textlength(c, font=f) <= mw: cur = c
        else: out.append(cur); cur = w
    out.append(cur); return out


def txt(lines, f, col, lh, shadow=True):
    im = Image.new('RGBA', (W, lh * len(lines) + 30), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    for i, l in enumerate(lines):
        if shadow: d.text((83, i * lh + 4), l, font=f, fill=(0, 0, 0, 150))
        d.text((80, i * lh), l, font=f, fill=col)
    return np.array(im)


def chip(label):
    im = Image.new('RGBA', (W, 80), (0, 0, 0, 0)); d = ImageDraw.Draw(im); f = F('Inter-Bold.otf', 40)
    tw = d.textlength(label.upper(), font=f)
    d.rounded_rectangle([80, 0, 80 + tw + 48, 68], radius=10, fill=YEL + (255,)); d.text((104, 10), label.upper(), font=f, fill=(20, 20, 20, 255))
    return np.array(im)


def logo():
    im = Image.new('RGBA', (W, 120), (0, 0, 0, 0)); d = ImageDraw.Draw(im); f = F('Inter-Bold.otf', 52)
    d.text((83, 3), 'acta24', font=f, fill=(0, 0, 0, 140)); d.text((80, 0), 'acta24', font=f, fill=WH + (255,))
    x = 80 + d.textlength('acta24', font=f) + 4; d.text((x, 12), '.hu', font=F('Inter-Bold.otf', 40), fill=YEL + (255,))
    return np.array(im)


def badge():
    f = F('Inter-Black.otf', 30); t = 'FRISS A KÖZLÖNYBEN'; tw = dd.textlength(t, font=f)
    im = Image.new('RGBA', (W, 70), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    x = W - 80 - int(tw) - 36; d.rounded_rectangle([x, 0, W - 80, 52], radius=8, fill=RED + (255,)); d.text((x + 18, 7), t, font=f, fill=WH + (255,))
    return np.array(im)


LOGO = logo(); BADGE = badge()


def ease(x):
    x = max(0., min(1., x)); return 1 - (1 - x) ** 3


def blend(fr, lay, y, p, slide=0):
    if p <= 0: return
    y = int(y + (1 - p) * slide); h = lay.shape[0]
    y0 = max(0, y); y1 = min(H, y + h)
    if y1 <= y0: return
    L = lay[y0 - y:y1 - y].astype(np.float32); a = (L[..., 3:4] / 255.0) * p
    reg = fr[y0:y1].astype(np.float32); fr[y0:y1] = (reg * (1 - a) + L[..., :3] * a).astype(np.uint8)


def blend_xy(fr, lay, x, y, p, scale=1.0):
    if scale != 1.0: lay = cv2.resize(lay, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    h, w = lay.shape[:2]; x0 = max(0, x); y0 = max(0, y); x1 = min(W, x + w); y1 = min(H, y + h)
    if x1 <= x0 or y1 <= y0 or p <= 0: return
    L = lay[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32); a = (L[..., 3:4] / 255.0) * p
    reg = fr[y0:y1, x0:x1].astype(np.float32); fr[y0:y1, x0:x1] = (reg * (1 - a) + L[..., :3] * a).astype(np.uint8)


ys_ = np.arange(H, dtype=np.float32)
MULT = ((1 - np.clip((ys_ - 640) / 620, 0, 1) * 0.9) * (1 - np.clip((260 - ys_) / 260, 0, 1) * 0.45))[:, None, None].astype(np.float32)


def load(p):
    return cv2.cvtColor(cv2.imread(p), cv2.COLOR_BGR2RGB)


def kb(img, t, dur, dirn=1, z1=0.12):
    h, w = img.shape[:2]; s0 = max(W / w, H / h); sc = s0 * (1 + z1 * (t / dur))
    cx = w / 2 + dirn * 28 * (t / dur - .5); cy = h / 2 + 60
    M = np.float32([[sc, 0, W / 2 - sc * cx], [0, sc, H / 2 - sc * cy]])
    return cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def fadeout(fr, t, dur):
    if t > dur - .3: fr[:] = (fr * (1 - (t - (dur - .3)) / .3)).astype(np.uint8)
    if t < .25: fr[:] = (fr * (t / .25)).astype(np.uint8)


def run(name, dur, fn):
    tmp = os.path.join(WORK, name + '.tmp.mp4')
    pr = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-',
                           '-c:v', 'libx264', '-crf', '19', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', tmp], stdin=subprocess.PIPE)
    for i in range(int(round(dur * FPS))):
        pr.stdin.write(fn(i / FPS, dur).tobytes())
    pr.stdin.close(); assert pr.wait() == 0
    os.rename(tmp, os.path.join(WORK, name + '.mp4'))


def _sig_pts():
    pts = []
    for k in range(240):
        u = k / 239
        x = 250 + 540 * u
        y = 320 - 44 * np.sin(u * 15) * (0.55 + 0.45 * np.sin(u * 3.2)) - 10 * np.sin(u * 40) * u
        pts.append((x, y))
    return pts


SIG = _sig_pts()


def _stamp_img():
    f = F('Inter-Black.otf', 70); t = 'MAGYAR KÖZLÖNY'
    tw = int(dd.textlength(t, font=f)); w, h = tw + 80, 150
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0)); d = ImageDraw.Draw(im); c = (200, 20, 30, 255)
    d.rounded_rectangle((4, 4, w - 5, h - 5), 18, outline=c, width=9); d.text((w / 2, h / 2 + 4), t, font=f, fill=c, anchor='mm')
    return im.rotate(12, expand=True, resample=Image.BICUBIC)


STAMP = _stamp_img()


def sign_layer(t):
    """Névtelen rajzfilmes kéz aláír egy iratot, majd MAGYAR KÖZLÖNY pecsét."""
    im = Image.new('RGBA', (W, 440), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.rounded_rectangle((140, 14, 940, 430), 22, fill=(250, 249, 244, 255))
    for i, wd in enumerate((560, 620, 480)):
        d.rounded_rectangle((200, 60 + i * 44, 200 + wd, 74 + i * 44), 7, fill=(205, 205, 200, 255))
    d.line((220, 340, 860, 340), fill=(160, 160, 155, 255), width=3); d.text((206, 322), '×', font=F('Inter-Bold.otf', 40), fill=(130, 130, 125, 255))
    p = min(1.0, max(0.0, (t - 3.0) / 2.6)); n = int(len(SIG) * p)
    if n >= 2: d.line(SIG[:n], fill=(20, 40, 120, 255), width=6, joint='curve')
    if 3.0 <= t < 5.75:
        tx, ty = SIG[max(0, n - 1)]; hx, hy = tx + 150, ty - 110
        d.polygon([(hx - 40, hy + 40), (hx + 10, hy - 55), (W, hy - 140), (W, hy + 30)], fill=(30, 41, 59, 255))
        d.line((tx, ty, hx - 20, hy + 10), fill=(24, 24, 27, 255), width=16); d.ellipse((tx - 4, ty - 4, tx + 6, ty + 6), fill=(20, 40, 120, 255))
        d.ellipse((hx - 50, hy - 55, hx + 50, hy + 55), fill=(240, 190, 150, 255), outline=(190, 140, 105, 255), width=3)
    if t >= 6.0:
        q = min(1.0, (t - 6.0) / 0.18); sc = 1.9 - 0.9 * ease(q); a = ease(q)
        st = STAMP.resize((int(STAMP.width * sc), int(STAMP.height * sc)), Image.BICUBIC)
        if a < 1: st.putalpha(st.getchannel('A').point(lambda v: int(v * a)))
        im.alpha_composite(st, (max(0, 540 - st.width // 2), max(0, 225 - st.height // 2)))
    return np.array(im)


def intro_scene(img, count):
    I = load(img); fN = F('Inter-Black.otf', 330)
    lab = txt(['új szabály jelent meg'], F('Inter-Bold.otf', 60), WH + (255,), 80); lab2 = txt(['a Közlönyben ' + NAP.lower()], F('Inter-Bold.otf', 60), WH + (255,), 80)
    sub = txt(['Ebből a 3 legfontosabb:'], F('Inter-Black.otf', 64), YEL + (255,), 80)

    def fn(t, dur):
        fr = (kb(I, t, dur, 1) * MULT * 0.5).astype(np.uint8)
        blend(fr, LOGO, 80, ease(t / .5)); blend(fr, BADGE, 92, ease((t - .3) / .6))
        n = int(round(count * ease((t - 1.0) / 4.0)))
        blend(fr, txt([str(n)], fN, YEL + (255,), 380), 640, ease((t - .8) / .4), 30)
        blend(fr, lab, 1010, ease((t - 1.2) / .5), 30); blend(fr, lab2, 1080, ease((t - 1.3) / .5), 30)
        blend(fr, sub, 1260, ease((t - 2.0) / .5), 30)

        fadeout(fr, t, dur); return fr
    return fn


def article(img, kat, title, sub, dirn):
    I = load(img); fT = F('Inter-Black.otf', 80); fS = F('Inter-Medium.otf', 44)
    tl = txt(wrap(title, fT, W - 160), fT, WH + (255,), 94); sl = txt(wrap(sub, fS, W - 160), fS, GR + (255,), 62); ch = chip(kat)

    def fn(t, dur):
        fr = (kb(I, t, dur, dirn) * MULT).astype(np.uint8)
        blend(fr, LOGO, 80, ease(t / .5)); blend(fr, BADGE, 92, ease((t - .2) / .4))
        yb = 1500 - tl.shape[0] - sl.shape[0] - 60
        blend(fr, ch, yb - 100, ease((t - .35) / .5), 30)
        blend(fr, tl, yb, ease((t - .6) / .7), 60)
        blend(fr, sl, yb + tl.shape[0] + 20, ease((t - 1.5) / .7), 40)
        fr[H - 190:H - 180, 80:80 + int((W - 160) * t / dur)] = RED
        fadeout(fr, t, dur); return fr
    return fn


def ctxt(lines, f, col, lh, shadow=True):
    im = Image.new('RGBA', (W, lh * len(lines) + 30), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    for i, l in enumerate(lines):
        if shadow: d.text((W / 2 + 3, i * lh + 4), l, font=f, fill=(0, 0, 0, 150), anchor='ma')
        d.text((W / 2, i * lh), l, font=f, fill=col, anchor='ma')
    return np.array(im)


def outro_scene():
    f1 = F('Inter-Black.otf', 118)
    q1 = ctxt(['Melyik hír', 'érint téged'], f1, WH + (255,), 135, False)
    q2 = ctxt(['a legjobban?'], f1, YEL + (255,), 135, False)
    # kommentmező
    bx, bw, bh = 90, W - 180, 124
    box = Image.new('RGBA', (W, bh + 20), (0, 0, 0, 0)); d = ImageDraw.Draw(box)
    d.rounded_rectangle([bx, 0, bx + bw, bh], radius=62, fill=(34, 34, 40, 255), outline=(78, 78, 88, 255), width=3)
    d.ellipse([bx + 22, 22, bx + 22 + 80, 22 + 80], fill=(90, 90, 104, 255))
    d.ellipse([bx + 48, 36, bx + 76, 64], fill=(190, 190, 200, 255)); d.pieslice([bx + 36, 66, bx + 88, 118], 180, 360, fill=(190, 190, 200, 255))
    d.ellipse([bx + bw - 104, 20, bx + bw - 20, 104], fill=YEL + (255,))
    d.polygon([(bx + bw - 77, 38), (bx + bw - 77, 86), (bx + bw - 37, 62)], fill=(20, 20, 20, 255))
    box = np.array(box); fT = F('Inter-Medium.otf', 46); msg = 'Írj nekünk kommentben...'
    f = F('Inter-Black.otf', 54); lbl = 'Feliratkozom a témáimra'; tw = int(dd.textlength(lbl, font=f))
    pill = Image.new('RGBA', (tw + 110, 120), (0, 0, 0, 0)); d = ImageDraw.Draw(pill); d.rounded_rectangle([0, 0, tw + 109, 119], radius=60, fill=YEL + (255,)); d.text((55, 30), lbl, font=f, fill=(20, 20, 20, 255)); pill = np.array(pill)
    ne = ctxt(['Értesülj elsőként a változásokról:'], F('Inter-Bold.otf', 50), GR + (255,), 70, False)
    u = ctxt(['acta24.hu'], F('Inter-Black.otf', 120), YEL + (255,), 140, False)
    ys = np.arange(H, dtype=np.float32)[:, None, None]; glow = np.clip(1 - ys / 900, 0, 1) * np.array([60, 10, 10], np.float32)[None, None, :]
    BG = (np.clip(np.array([12, 12, 14], np.float32)[None, None, :] + glow, 0, 255) * np.ones((1, W, 1), np.float32)).astype(np.uint8)

    def fn(t, dur):
        fr = BG.copy(); blend(fr, LOGO, 80, ease(t / .5))
        blend(fr, q1, 330, ease((t - .2) / .6), 50); blend(fr, q2, 330 + 135 * 2, ease((t - .5) / .6), 50)
        blend(fr, box, 900, ease((t - 2.3) / .5), 40)
        if t > 2.5:
            n = min(len(msg), int((t - 2.7) * 14)); caret = '|' if int(t * 2.5) % 2 == 0 else ''
            lay = Image.new('RGBA', (W, 80), (0, 0, 0, 0)); ImageDraw.Draw(lay).text((bx + 125, 12), msg[:max(n, 0)] + caret, font=fT, fill=(235, 235, 240, 255))
            blend(fr, np.array(lay), 900 + 22, ease((t - 2.5) / .3))
        blend(fr, ne, 1140, ease((t - 4.7) / .5), 30)
        p = ease((t - 5.0) / .5); sc = 1 + 0.04 * np.sin(max(0, t - 5.5) * 5.5)
        blend_xy(fr, pill, int(W / 2 - pill.shape[1] * sc / 2), int(1290 - pill.shape[0] * sc / 2), p, sc)
        blend(fr, u, 1420, ease((t - 5.8) / .6), 40)
        fadeout(fr, t, dur); return fr
    return fn


scenes = [('s0', DUR[0], intro_scene(imgs[0], adat['osszes']))]
for i, c in enumerate(cikkek):
    scenes.append((f's{i + 1}', DUR[i + 1], article(imgs[i], c['kategoria'].split('&')[0].strip(), c['cim'], c['alcim'], 1 if i % 2 == 0 else -1)))
scenes.append(('s4', DUR[4], outro_scene()))
for n, d, f in scenes:
    print('render', n, round(d, 1), 's', flush=True); run(n, d, f)

# ---------- összefűzés + hang ----------
fc = ''.join(f'[{i}:a]adelay=400|400,apad=whole_dur={DUR[i]:.3f},atrim=0:{DUR[i]:.3f},aresample=44100[x{i}];' for i in range(5))
fc += ''.join(f'[x{i}]' for i in range(5)) + 'concat=n=5:v=0:a=1[a]'
audio = os.path.join(WORK, 'audio.m4a')
subprocess.check_call(['ffmpeg', '-y', '-loglevel', 'error'] + sum([['-i', w] for w in wavs], []) + ['-filter_complex', fc, '-map', '[a]', '-c:a', 'aac', '-b:a', '160k', audio])
lst = os.path.join(WORK, 'l.txt')
open(lst, 'w').write(''.join(f"file '{os.path.abspath(os.path.join(WORK, n + '.mp4'))}'\n" for n, _, _ in scenes))
vid = os.path.join(WORK, 'v.mp4')
subprocess.check_call(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', lst, '-c', 'copy', vid])
final = os.path.join(OUT, f"acta24_napi_hirek_{adat['datum']}.mp4")
subprocess.check_call(['ffmpeg', '-y', '-loglevel', 'error', '-i', vid, '-i', audio, '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'copy', '-shortest', final])
print('KÉSZ', final, round(dur_of(final), 1), 's')
open(os.path.join(OUT, 'leiras.txt'), 'w').write(
    f"{NAP} {adat['osszes']} új szabály és változás jelent meg a Magyar Közlönyben. Ebből a 3 legfontosabb. Részletek érthetően: acta24.hu\n#magyarközlöny #hírek #acta24 #törvényváltozás\n")
