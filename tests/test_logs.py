"""Local logging: the rotating file and GET /log."""

import logging
import urllib.request

from yaft import logs
from yaft.display.http import HttpDisplay, log_text
from yaft.render.palette import BW


def test_recent_lines_and_log_endpoint():
    logs.setup()
    logging.getLogger("yaft.test").warning("aircraft: 429 Too Many Requests")
    logging.getLogger("yaft.test").info("something else")
    assert "429" in log_text({"q": ["aircraft"]}) and "something else" not in log_text({"q": ["aircraft"]})
    assert log_text({"lines": ["1"]}).count("\n") == 1
    disp = HttpDisplay(BW, "127.0.0.1", 0)
    try:
        body = urllib.request.urlopen(f"http://127.0.0.1:{disp.port}/log?q=aircraft", timeout=5).read().decode()
        assert "429 Too Many Requests" in body
    finally:
        disp.close()


def test_log_file_rotates(tmp_path):
    logs.setup()
    path = logs.add_file(tmp_path / "logs" / "yaft.log", max_kb=16, keep=2)
    log = logging.getLogger("yaft.test")
    for i in range(400):
        log.info("line %d %s", i, "x" * 80)
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "baseFilename", None) == str(path):
            h.close()
            root.removeHandler(h)
    assert path.exists() and (tmp_path / "logs" / "yaft.log.1").exists()
    assert not (tmp_path / "logs" / "yaft.log.3").exists()
    assert "line 399" in path.read_text()
