from io import BytesIO

import httpx
import pytest
from PIL import Image, ImageFilter

from app.workers.preview_frames import RemoteMP4, download, score, times, webp


def test_sample_quality_and_intervals():
    codes = {
        "recap": {"start": 0, "stop": 116},
        "opening": {"start": 130, "stop": 190},
        "ending": {"start": 300, "stop": 400},
    }
    samples = times(1000, codes)
    assert samples and all(118 < t < 128 or 192 < t < 298 or t > 402 for t in samples)
    source = Image.effect_noise((640, 360), 70)
    assert score(Image.new("RGB", (640, 360))) < 0
    assert score(source) > score(source.filter(ImageFilter.GaussianBlur(9)))
    assert Image.open(BytesIO(webp(source))).size == (640, 360)


def test_redirects_and_mp4_ranges():
    calls = []

    def fetch(request):
        calls.append(request)
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/media"})
        return httpx.Response(206, headers={"Content-Range": "bytes 0-5/6"}, content=b"abcdef")

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        with pytest.raises(ValueError):
            download(client, "https://cache-rfn.libria.fun/redirect", 100)
        assert len(calls) == 1
        reader = RemoteMP4(client, "https://video1.cdnlibs.org/movie.mp4", {})
        assert reader.read(2) == b"ab"
        reader.seek(-2, 2)
        assert reader.read(2) == b"ef"
        assert len(calls) == 2 and calls[-1].headers["Range"].startswith("bytes=0-")
