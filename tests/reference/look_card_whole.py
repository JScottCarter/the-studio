"""SPDX-License-Identifier: GPL-3.0-or-later. Estimate: the whole look drawn on the graphics card. python look_card_whole.py clip.mp4 rvm.torchscript [frames]
Same kinds of steps and sizes as studio/look, not the same picture to the last level. Run with the engine's Python (torch)."""
import subprocess, sys, time
import numpy as np, torch, torch.nn.functional as F
clip, net, N = sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 600
W, H = 1920, 1080
dev = "cuda" if torch.cuda.is_available() else "cpu"; half = dev == "cuda"; T = torch.float16 if half else torch.float32
sync = torch.cuda.synchronize if half else (lambda: None)
torch.backends.cudnn.benchmark = True
m = torch.jit.load(net, map_location=dev).eval(); m = m.half() if half else m
lut = torch.rand(1, 3, 65, 65, 65, device=dev, dtype=torch.float32)
def gauss(s):
    n = int(3 * s + .5); x = torch.arange(-n, n + 1, device=dev, dtype=T); k = torch.exp(-x * x / (2 * s * s)); return k / k.sum()
def blur(x, k):
    c, n = x.shape[1], k.numel() // 2
    x = F.conv2d(F.pad(x, (n, n, 0, 0), "replicate"), k.view(1, 1, 1, -1).expand(c, 1, 1, -1), groups=c)
    return F.conv2d(F.pad(x, (0, 0, n, n), "replicate"), k.view(1, 1, -1, 1).expand(c, 1, -1, 1), groups=c)
def disc(r):
    n = int(np.ceil(r)); y, x = np.mgrid[-n:n + 1, -n:n + 1]; k = np.clip(r + .5 - np.hypot(x, y), 0, 1); return torch.tensor(k / k.sum(), device=dev, dtype=T)
size = lambda x, w, h, mode="bilinear": F.interpolate(x, size=(h, w), mode=mode, align_corners=False)
area = lambda x, w, h: F.interpolate(x, size=(h, w), mode="area")
g1, g10 = gauss(.67), gauss(2.5); discs = [disc(r * w / 1920) for r, w in ((17.5, 480), (8.75, 640), (4.4, 640))]
depth = torch.rand(1, 1, 9, 16, device=dev, dtype=T); vig = torch.rand(1, 1, H, W, device=dev, dtype=T); mem = [None] * 4; mean = None; age = None
def look(u8):
    global mem, mean, age
    x = u8.permute(2, 0, 1)[None].to(T).div(255).flip(1)
    who, = [None]
    r = m(size(x, 640, 360), *mem, downsample_ratio=.6); who, mem = r[1], list(r[2:6])
    if mean is None: mean, age = x, torch.ones(1, 1, 270, 480, device=dev, dtype=T)
    d = F.avg_pool2d(area((x - mean).abs(), 480, 270).amax(1, True), 3, 1, 1)
    moved = F.max_pool2d((d * 60 - 1.9).clamp(0, 1), 5, 1, 2); med = d[:, :, ::4, ::4].flatten().float().median()
    age = (age * (1 - moved) + 1).clamp(max=9); mean = x + (mean - x).clamp(-.03, .03) * size(1 - 1 / age, W, H); x = mean
    at = x.float().permute(0, 2, 3, 1)[:, None] * 2 - 1
    x = F.grid_sample(lut, at, align_corners=True)[:, :, 0].to(T)
    around = size(blur(area(x, 480, 270).pow(2.2), g10).pow(1 / 2.2), W, H); x = (x + .1 * (x - around)).clamp(0, 1)
    out = None; far = size(depth, 640, 360)
    for k, w in zip(discs, (480, 640, 640)):
        h = w * 9 // 16; room = (1 - area(who, w, h)).clamp(0, 1); room = -F.max_pool2d(-room, 3, 1, 1)
        l = torch.cat([area(x, w, h).pow(2.4) * room, room + 1e-3], 1); n = k.shape[0] // 2
        l = F.conv2d(F.pad(l, (n,) * 4, "replicate"), k[None, None].expand(4, 1, -1, -1), groups=4); l = l[:, :3] / l[:, 3:]
        out = l if out is None else torch.lerp(size(out, w, h), l, size(far, w, h))
    soft = size(out.clamp(0, 1).pow(1 / 2.4), W, H, "bicubic"); a = size(far, W, H) * (1 - size(who, W, H)); x = torch.lerp(x, soft, a)
    x = x * 1.2 - .2 * blur(x, g1); x = x * vig
    return (x.clamp(0, 1) * 255 + .5).to(torch.uint8)[0].flip(0).permute(1, 2, 0)
with torch.inference_mode():
    src = torch.randint(0, 255, (H, W, 3), dtype=torch.uint8)
    for _ in range(5): look(src.to(dev)).cpu()
    sync(); t = time.perf_counter(); n = 200 if half else 3
    for _ in range(n): look(src.to(dev)).cpu()
    print("CARD compute with copies: %.1f pictures a second on %s" % (n / (time.perf_counter() - t), torch.cuda.get_device_name() if half else "processor"), flush=True)
    x = torch.rand(1, 3, 360, 640, device=dev, dtype=T); s = [None] * 4
    for i in range(3 + n):
        if i == 3: sync(); t = time.perf_counter()
        r = m(x, *s, downsample_ratio=.6); s = list(r[2:6])
    sync(); print("CARD finding the person alone: %.1f ms a picture" % ((time.perf_counter() - t) / n * 1000), flush=True)
    if half:
        for enc in ("h264_nvenc -preset p4 -rc constqp -qp 16", "libx264 -preset veryfast -crf 16"):
            mem = [None] * 4; mean = None
            rd = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-i", clip, "-frames:v", str(N), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
            wr = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "1920x1080", "-r", "30", "-i", "-", "-pix_fmt", "yuv420p", "-c:v", *enc.split(), "card_out.mp4"], stdin=subprocess.PIPE)
            t = time.perf_counter(); k = 0
            while True:
                b = rd.stdout.read(W * H * 3)
                if len(b) < W * H * 3: break
                wr.stdin.write(look(torch.frombuffer(bytearray(b), dtype=torch.uint8).view(H, W, 3).to(dev)).cpu().contiguous().numpy().tobytes()); k += 1
            wr.stdin.close(); wr.wait(); rd.wait()
            print("CARD whole way with %s: %.1f pictures a second (%d)" % (enc.split()[0], k / (time.perf_counter() - t), k), flush=True)
