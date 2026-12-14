import datetime as dt
import json
import queue
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

from yaft import config
from yaft.app import App
from yaft.display.http import HttpDisplay, encode
from yaft.providers.http import FixtureHttp
from yaft.render.palette import BW, GREY8

F = Path(__file__).parent / "fixtures"
NOW = dt.datetime(2026, 12, 7, 20, 24, tzinfo=dt.timezone(dt.timedelta(hours=-5)))


def test_encode_bw_packs_msb_first_one_is_black():
    img = Image.new("RGB", (10, 2), (255, 255, 255))
    img.putpixel((0, 0), (0, 0, 0))
    img.putpixel((9, 1), (0, 0, 0))
    fmt, data = encode(img, BW)
    assert fmt == "bw1" and len(data) == 4  # 10 px -> 2 bytes per row
    assert data[0] == 0b1000_0000 and data[1] == 0 and data[2] == 0 and data[3] == 0b0100_0000


def test_encode_grey3_nibbles():
    img = Image.new("RGB", (3, 1))
    img.putpixel((0, 0), (0, 0, 0))
    img.putpixel((1, 0), (255, 255, 255))
    img.putpixel((2, 0), GREY8.rgb("grey4"))
    fmt, data = encode(img, GREY8)
    assert fmt == "grey3" and data == bytes([0x07, 0x40])


def test_server_serves_frames_and_commands():
    q = queue.Queue()
    disp = HttpDisplay(BW, "127.0.0.1", 0, q)
    try:
        base = f"http://127.0.0.1:{disp.port}"
        img = Image.new("RGB", (16, 8), (255, 255, 255))
        ImageDraw.Draw(img).rectangle((0, 0, 7, 7), fill=(0, 0, 0))
        disp.show(img, full=False)
        meta = json.load(urllib.request.urlopen(base + "/frame.json"))
        assert meta == {"id": 1, "full": False, "format": "bw1", "width": 16, "height": 8, "bytes": 16,
                            "quiet": False}
        assert urllib.request.urlopen(base + "/frame.bin").read() == bytes([0xFF, 0x00] * 8)
        assert urllib.request.urlopen(base + "/frame.png").read()[:4] == b"\x89PNG"
        req = urllib.request.Request(base + "/command", data=b"next", method="POST")
        assert urllib.request.urlopen(req).read() == b"ok\n"
        assert q.get_nowait() == "next"
        req = urllib.request.Request(base + "/command", data=b"refresh", method="POST")
        assert urllib.request.urlopen(req).read() == b"ok\n" and q.get_nowait() == "refresh"
        disp.show(img)
        assert json.load(urllib.request.urlopen(base + "/frame.json"))["id"] == 2
    finally:
        disp.close()


def test_partial_update_keeps_labels_and_notam():
    cfg = config.load(F / "config.toml", F / "secrets.toml", {"profile": "inkplate10_bw"})
    app = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW)
    first = app.gather(NOW)
    minor = app.gather(NOW, advance=False)
    assert minor.map.full == first.map.full and minor.map.radius_nm == first.map.radius_nm
    assert minor.panel.notam_page == first.panel.notam_page == 0
    nxt = app.gather(NOW)
    assert nxt.panel.notam_page == 1 and nxt.map.full != first.map.full
