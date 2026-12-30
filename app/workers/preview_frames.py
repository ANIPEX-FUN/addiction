"""Sample only trusted media ranges or individual clear HLS segments. FFmpeg sees local bytes."""

import math
import time
from io import BytesIO
from urllib.parse import urljoin, urlsplit

import av
import httpx
import m3u8
from PIL import Image, ImageFilter, ImageOps, ImageStat

CDNS = ("libria.fun", "aniliberty.top", "solodcdn.com", "cdnlibs.org", "imglib.info", "aser.pro", "dreamerscast.com")


def trusted(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    return (
        parsed.scheme == "https"
        and parsed.port in (None, 443)
        and not parsed.username
        and any(host == domain or host.endswith("." + domain) for domain in CDNS)
    )


def download(client, url, limit, headers=None, byte_range=None):
    headers = {k: v for k, v in (headers or {}).items() if k.lower() in ("referer", "user-agent", "origin")}
    if byte_range:
        headers["Range"] = byte_range
    for _ in range(4):
        if not trusted(url):
            raise ValueError("Untrusted media host")
        with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            response.raise_for_status()
            if byte_range and response.status_code != 206:
                raise ValueError("Server does not support seeking")
            data = bytearray()
            for chunk in response.iter_bytes(65536):
                data.extend(chunk)
                if len(data) > limit:
                    raise ValueError("Unexpected media response size")
            return bytes(data), url, response.headers
    raise ValueError("Too many redirects")


class RemoteMP4:
    """Seekable reader with one cached range. Do not download an entire movie."""

    block = 1024 * 1024

    def __init__(self, client, url, headers):
        self.client, self.url, self.headers = client, url, headers
        self.pos = self.start = self.requests = 0
        self.data = b""
        self.size = None
        self.deadline = time.monotonic() + 35
        self.read(1)
        self.pos = 0

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = (0, self.pos, self.size)[whence] + offset
        if self.pos < 0:
            raise ValueError("Negative seek")
        return self.pos

    def read(self, count):
        if self.size is not None and self.pos >= self.size:
            return b""
        if not self.start <= self.pos < self.start + len(self.data):
            self.requests += 1
            if self.requests > 32 or time.monotonic() > self.deadline:
                raise TimeoutError("MP4 sample budget exceeded")
            self.start = self.pos
            self.data, self.url, headers = download(
                self.client, self.url, self.block, self.headers, f"bytes={self.start}-{self.start + self.block - 1}"
            )
            self.size = int(headers["content-range"].split("/")[-1])
        offset = self.pos - self.start
        result = self.data[offset : offset + count]
        self.pos += len(result)
        return result


def times(duration, codes):
    if not math.isfinite(duration) or duration <= 0:
        return []

    def allowed(t):
        for name in ("opening", "ending", "recap"):
            span = codes.get(name)
            if isinstance(span, dict) and span.get("stop") is not None:
                if float(span.get("start") or 0) - 2 <= t <= float(span["stop"]) + 2:
                    return False
        return True

    return [duration * k / 100 for k in (16, 24, 31, 11, 20, 28, 36, 41, 46) if allowed(duration * k / 100)][:4]


def score(image):
    gray = image.convert("L").resize((320, 180)).crop((12, 16, 308, 164))
    stat = ImageStat.Stat(gray)
    edges = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES).crop((2, 2, 294, 146))).mean[0]
    if not 28 <= stat.mean[0] <= 232 or stat.stddev[0] < 15 or edges < 4:
        return -1
    return edges + stat.stddev[0] * 0.25 - abs(125 - stat.mean[0]) * 0.09


def webp(image):
    out = BytesIO()
    ImageOps.pad(image.convert("RGB"), (640, 360), method=Image.Resampling.LANCZOS).save(out, "WEBP", quality=85)
    return out.getvalue()


def ready_image(client, url):
    data, _, _ = download(client, url, 16 * 1024 * 1024)
    with Image.open(BytesIO(data), formats=["JPEG", "WEBP", "PNG"]) as image:
        if min(image.size) < 48:
            return None
        return webp(ImageOps.exif_transpose(image))


def frame_image(frame):
    return frame.reformat(width=640, height=max(1, round(640 * frame.height / frame.width)), format="rgb24").to_image()


def mp4_frames(client, video, codes):
    reader = RemoteMP4(client, video.url, video.headers)
    with av.open(reader, format="mov", options={"protocol_whitelist": "pipe"}) as container:
        stream = container.streams.video[0]
        stream.thread_count = 1
        duration = float(container.duration or 0) / av.time_base
        for target in times(duration, codes):
            container.seek(int(target * av.time_base))
            for i, frame in enumerate(container.decode(stream)):
                if frame.time is not None and frame.time >= target:
                    yield frame_image(frame)
                    break
                if i > 360:
                    break


def hls_frames(client, video, codes):
    url = video.url
    for _ in range(3):
        raw, base, _ = download(client, url, 2 * 1024 * 1024, video.headers)
        playlist = m3u8.loads(raw.decode("utf-8-sig"), uri=base)
        if not playlist.is_variant:
            break
        url = min(playlist.playlists, key=lambda v: abs((v.stream_info.resolution or (0, 480))[1] - 480)).absolute_uri
    duration = sum(s.duration for s in playlist.segments)
    targets = times(duration, codes)
    start = 0
    for segment in playlist.segments:
        end = start + segment.duration
        target = next((t for t in targets if start <= t < end), None)
        offset = target - start if target is not None else None
        start = end
        if offset is None or segment.byterange or (segment.key and segment.key.method != "NONE"):
            continue
        data, _, _ = download(client, segment.absolute_uri, 16 * 1024 * 1024, video.headers)
        if segment.init_section:
            init, _, _ = download(client, segment.init_section.absolute_uri, 1024 * 1024, video.headers)
            data = init + data
        with av.open(
            BytesIO(data), format="mov" if segment.init_section else "mpegts", options={"protocol_whitelist": "pipe"}
        ) as container:
            stream = container.streams.video[0]
            stream.thread_count = 1
            first = None
            for i, frame in enumerate(container.decode(stream)):
                if first is None:
                    first = frame.time or 0
                if (frame.time or 0) - first >= offset:
                    yield frame_image(frame)
                    break
                if i >= 350:
                    break


def extract(client, video, info):
    codes = {**(video.timecodes or {}), **{k: info[k] for k in ("opening", "ending", "recap") if info.get(k)}}
    frames = hls_frames if video.kind == "hls" else mp4_frames
    best = None
    quality = -1
    try:
        for image in frames(client, video, codes):
            value = score(image)
            if value > quality:
                best, quality = image, value
    except (httpx.HTTPError, OSError, ValueError, av.error.FFmpegError):
        if best is None:
            raise
    return webp(best) if best is not None else None
