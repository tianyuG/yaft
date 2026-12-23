"""Command line: python -m yaft {run,render,prefetch,check-config}."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

from . import config as config_mod
from .config import ConfigError

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


def _load(args) -> config_mod.Config:
    over = {k: v for k in ("profile", "orientation") if (v := getattr(args, k, None))}
    if getattr(args, "fixtures", False):
        return config_mod.load(FIXTURES / "config.toml", FIXTURES / "secrets.toml", over)
    return config_mod.load(args.config, display_overrides=over)


def _fixture_app(cfg):
    from .app import App
    from .providers.http import FixtureHttp

    meta = json.loads((FIXTURES / "meta.json").read_text())
    frozen = dt.datetime.fromisoformat(meta["now"])
    return App(cfg, FixtureHttp(FIXTURES), cache_dir=FIXTURES / "cache", offline=True, clock=lambda: frozen), frozen


def _live_app(cfg):
    from .app import App
    from .providers.http import Http

    return App(cfg, Http(contact=cfg.config.contact))


def cmd_check(args) -> int:
    cfg = _load(args)
    for w in cfg.warnings:
        print("warning:", w)
    print(f"{args.config}: OK ({len(cfg.aerodromes.watch)} aerodrome(s); NOTAMs "
          f"{'from ' + cfg.secrets.faa_url if cfg.secrets.has_faa else 'off (no FAA key)'})")
    return 0


def cmd_notams(args) -> int:
    """Bring the NOTAM database up to date and list one airport's: also checks the credentials."""
    import sqlite3

    from .providers.http import FetchError, Http
    from .providers.notam import NotamDB, NotReady
    from .providers.notam_sync import DailyLimit, NotamSync

    cfg = _load(args)
    for w in cfg.warnings:
        print("warning:", w)
    s = cfg.secrets
    if not s.has_faa:
        print("no client_id and client_secret under [faa_notam] in secrets.toml", file=sys.stderr)
        return 1
    airport = args.airport.upper()
    failed = False
    try:
        NotamSync(Http(contact=cfg.config.contact), s.faa_url, s.faa_client_id, s.faa_client_secret,
                  cfg.notam_db_file, interval=cfg.config.notam_interval,
                  limit=DailyLimit(cfg.config.notam_daily_limit, cfg.notam_count_file)).run_once()
    except (FetchError, sqlite3.Error) as e:
        print(f"update failed: {e}", file=sys.stderr)
        failed = True
    with NotamDB(cfg.notam_db_file, s.faa_url) as db:
        try:
            notams = db.fetch(airport)
        except NotReady as e:
            print(f"{e}. A failed load is tried again after 30 minutes, 3 times a day at most.", file=sys.stderr)
            return 1
        as_of = dt.datetime.fromtimestamp(db.oldest_cover(), dt.timezone.utc)
    for n in notams:
        print(f"{n.number}  until {f'{n.end:%d %b %Y %H:%MZ}' if n.end else 'further notice'}\n  {n.text}")
    print(f"{airport}: {len(notams)} NOTAM(s) in effect, from {s.faa_url}, as of {as_of:%d %b %H:%MZ}")
    return int(failed)


def cmd_render(args) -> int:
    cfg = _load(args)
    if args.fixtures:
        app, frozen = _fixture_app(cfg)
    else:
        app, frozen = _live_app(cfg), None
    if args.stop:
        keys = [s.key for s in app.scheduler.stops]
        if args.stop.upper() not in keys:
            print(f"unknown stop {args.stop}; choose from {', '.join(keys)}", file=sys.stderr)
            return 2
        app.scheduler.index = keys.index(args.stop.upper())
    if app.notam_sync:
        try:
            app.notam_sync.run_once()
        except Exception as e:  # noqa: BLE001
            logging.warning("notams: %s", e)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for i in range(args.frames):
        clock = frozen or dt.datetime.now().astimezone()
        img = app.render_frame(clock)
        path = out if args.frames == 1 else out.with_name(f"{out.stem}-{i + 1}{out.suffix}")
        img.save(path)
        print(f"wrote {path}")
    return 0


def cmd_prefetch(args) -> int:
    cfg = _load(args)
    app = _live_app(cfg)
    for p in app.prefetch():
        print(f"wrote {p} ({p.stat().st_size // 1024} KB)")
    print(f"copy {cfg.cache_dir} to the Pi to skip these downloads there")
    return 0


def cmd_run(args) -> int:
    from .display import make_display

    from . import logs

    cfg = _load(args)
    lg = cfg.config.log
    log_file = args.log_file or lg.file
    if log_file:
        path = Path(log_file)
        if not path.is_absolute():
            path = cfg.base_dir / path
        path = logs.add_file(path, "debug" if args.verbose else lg.level, lg.max_kb, lg.keep)
        logging.info("logging to %s", path.resolve())
    for w in cfg.warnings:
        logging.warning(w)
    app = _live_app(cfg)
    display = make_display(cfg, args.display, commands=app.commands)
    try:
        app.run(display)
    except KeyboardInterrupt:
        pass
    return 0


def cmd_record(args) -> int:
    """Developer tool: record live responses into tests/fixtures for offline renders."""
    from .app import App
    from .providers.http import RecordingHttp

    cfg = config_mod.load(FIXTURES / "config.toml", FIXTURES / "secrets.toml")
    app = App(cfg, RecordingHttp(FIXTURES, contact=cfg.config.contact), cache_dir=FIXTURES / "cache")
    app.notams = None  # NOTAM fixtures are hand-made
    app.render_frame(dt.datetime.now().astimezone())
    (FIXTURES / "meta.json").write_text(json.dumps({"now": dt.datetime.now().astimezone().isoformat()}))
    print("recorded fixtures in", FIXTURES)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="yaft", description="Yet Another Flight Tracker")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("-c", "--config", default="config.toml", help="config file (default: config.toml)")

    sp = sub.add_parser("run", help="run continuously, redrawing the display")
    common(sp)
    sp.add_argument("--display", choices=["png", "http"], help="override [config.display] driver")
    sp.add_argument("--log-file", help="also write the log to this file (overrides [config.log] file)")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("render", help="render frame(s) to PNG and exit")
    common(sp)
    sp.add_argument("-o", "--out", default="out/yaft.png")
    sp.add_argument("-n", "--frames", type=int, default=1, help="render N successive frames (shows the rotation)")
    sp.add_argument("--stop", help="aerodrome identifier (or HOME) to start on")
    sp.add_argument("--fixtures", action="store_true", help="use recorded data in tests/fixtures (no network)")
    sp.add_argument("--profile", help="override [config.display] profile, e.g. inkplate10_grey")
    sp.add_argument("--orientation", choices=["landscape", "portrait"], help="override [config.display] orientation")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("prefetch", help="download airport data and map outlines into the cache")
    common(sp)
    sp.set_defaults(func=cmd_prefetch)

    sp = sub.add_parser("check-config", help="validate the config file")
    common(sp)
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("notams", help="list an airport's NOTAMs (checks the FAA credentials)")
    common(sp)
    sp.add_argument("airport", help="airport code, e.g. KROA")
    sp.set_defaults(func=cmd_notams)

    sp = sub.add_parser("record-fixtures", help="(developer) record live responses as test fixtures")
    sp.set_defaults(func=cmd_record)

    args = p.parse_args(argv)
    from . import logs

    logs.setup(verbose=args.verbose)
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"Problems in the config:\n{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
