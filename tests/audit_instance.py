# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The audit's own Radio Lab server: ui_audit drives every knob, and on a shared server (the demo on 8093, the public
tier on 8095) those settings would stay for every viewer after it ends. ``own`` starts a private instance on a free
port with a throwaway cache and stops it when the audit ends; ``check_url`` refuses a shared server unless asked.
Not a pytest file (test_audit_instance.py tests it)."""
import atexit, json, os, shutil, signal, socket, subprocess, sys, tempfile, time, urllib.parse, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SHARED_PORTS = {8093: "radiolab-demo", 8095: "radiolab-public"}   # the systemd --user services viewers watch
DATA = Path(os.environ.get("RADIOLAB_DATA") or Path(__file__).resolve().parents[1] / "data")   # the recorded RTL gallery and board run (RADIOLAB_DATA, as radiolab.desktop reads it)
PUBLIC = {"gallery": DATA / "rtl_gallery.json", "board": DATA / "board_run3.views"}
RESULTS = Path(os.environ.get("RADIOLAB_RESULTS") or REPO / "results")   # where an audit writes its runs (ui_sweep/<time>)
KINDS = ("demo", "public")
AUDIT_BOUND_S = 6 * 3600.0   # the private public instance's session and stream-idle bounds
AUDIT_MAX_SETS = 1000        # and its change limit per 10 s


def updates_file(tmp: Path) -> Path:
    """The private instance's update source: a patch of the running series and a newer series, its title holding markup."""
    sys.path.insert(0, str(REPO))
    from radiolab import release as R
    have = R.current()
    a, b, c = R.number(have["version"])
    new = {"date": "2099-01-01", "harness": "0" * 40, "rtl_pins": {}, "references": {}, "changes": ["a change"]}
    out = tmp / "releases.json"
    out.write_text(json.dumps([new | {"version": f"{a}.{b + 1}.0", "title": "<img src=x> a new series", "breaking": ["a hook"]},
                               new | {"version": f"{a}.{b}.{c + 1}", "title": "a patch", "breaking": []}]))
    return out


def check_url(url: str, shared: bool = False) -> str:
    """The URL, unless it is a shared service's and ``shared`` was not given: then a SystemExit naming the fix."""
    port = urllib.parse.urlsplit(url).port
    if port in SHARED_PORTS and not shared:
        raise SystemExit(f"refused: {url} is the shared {SHARED_PORTS[port]} service; the audit's knob changes would "
                         f"stay for every viewer. Use --own demo|public (a private instance), or --shared to insist.")
    return url


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def instance_env() -> dict:
    """The instance's environment: this process's, with ``RADIOLAB_RX`` passed through explicitly so the audit runs the
    receiver it names (``RADIOLAB_RX=open ui_audit.py --own demo`` audits the open receiver); a value the demo would
    refuse stops the audit as could-not-run before any instance starts."""
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from radiolab.models import private
    env = dict(os.environ)
    rx = env.get(private.RX_ENV)
    if rx and rx not in private.RX_MODES:
        raise SystemExit(f"could not run: {private.RX_ENV}={rx!r} is not one of {private.RX_MODES}")
    if rx:
        env[private.RX_ENV] = rx
    return env


def own(kind: str, timeout: float = 90.0, max_visitors: int = 4):
    """Start a private ``kind`` instance (demo: the math model only, no gateway; public: the recorded gallery and board
    run, as the public service serves them, at most ``max_visitors`` at once). Returns (url, stop); stop is also run
    at exit."""
    if kind not in KINDS:
        raise SystemExit(f"--own takes one of {KINDS}, not {kind!r}")
    port, tmp = _free_port(), Path(tempfile.mkdtemp(prefix=f"radiolab-audit-{kind}-"))
    if kind == "demo":
        cmd = [sys.executable, "-m", "radiolab.demos.wifi", "--serve", "--port", str(port),
               "--cache", str(tmp / "cache"), "--report", str(tmp / "throughput.json")]
    else:
        cmd = [sys.executable, "-m", "radiolab.demos.wifi_public", "serve", "--port", str(port),
               "--cache", str(tmp / "visitors"), "--max-visitors", str(max_visitors),
               # the audit is one visitor driving every knob faster than the change limit, for longer than a session's
               # lifetime, pausing past the idle bound: its private instance alone takes wider bounds (the deployed
               # defaults are unchanged)
               "--session-lifetime", str(AUDIT_BOUND_S), "--stream-idle-s", str(AUDIT_BOUND_S), "--max-sets", str(AUDIT_MAX_SETS)]
        cmd += [a for k, p in PUBLIC.items() if p.is_file() for a in (f"--{k}", str(p))]
    cmd += ["--updates-from", str(updates_file(tmp))]
    log = open(tmp / "server.log", "wb")
    proc = subprocess.Popen(cmd, cwd=REPO, env=instance_env(), stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True)

    def stop():
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(10)
        log.close()
        shutil.rmtree(tmp, ignore_errors=True)
    atexit.register(stop)
    url, end = f"http://127.0.0.1:{port}/", time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            text = (tmp / "server.log").read_text(errors="replace")[-2000:]
            stop()
            raise SystemExit(f"could not run: the {kind} instance exited ({proc.returncode}):\n{text}")
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return url, stop
        except OSError:
            time.sleep(0.3)
    stop()
    raise SystemExit(f"could not run: the {kind} instance did not answer on {url} within {timeout:.0f} s")
