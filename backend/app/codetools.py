"""Developer tools that reach outside the engine: Python, R, Run Command and Download.

They run arbitrary code or touch the network ON THE SERVER, so every one is OFF until
the server's operator switches it on, and the code tools run only for administrators:

  VELOCITY_ALLOW_CODE=python,r,runcommand   which code tools may run at all
  VELOCITY_RUNCOMMAND_ALLOW=curl,gzip        executables Run Command may start (names only)
  VELOCITY_DOWNLOAD_HOSTS=api.example.com,*.example.org   hosts Download may fetch from
  VELOCITY_CODE_TIMEOUT=300                  seconds per tool run
  VELOCITY_CODE_PYTHON=/path/to/python        interpreter for the Python tool (default: the engine's own)

Each run gets a fresh temporary folder, a stripped environment (no database URL, no
secrets) and a timeout. Data goes in and out as files: parquet for Python (pandas reads
it natively), CSV for R and Run Command.
"""
from __future__ import annotations

import fnmatch
import ipaddress
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

CODE_TOOLS = {"velocity.python": "python", "velocity.r": "r", "velocity.runcommand": "runcommand"}


class ToolBlocked(Exception):
    """The server's policy does not allow this tool (or this user) to run it."""


def _env_list(name: str) -> list[str]:
    return [x.strip().lower() for x in os.environ.get(name, "").split(",") if x.strip()]


def check_allowed(tool_id: str, user: "dict | None") -> None:
    kind = CODE_TOOLS[tool_id]
    if kind not in _env_list("VELOCITY_ALLOW_CODE"):
        raise ToolBlocked(f"The {kind} tool is switched off on this server. An operator can enable it "
                          f"with VELOCITY_ALLOW_CODE={kind} (it runs code on the server).")
    if user is None or user.get("role") != "admin":
        raise ToolBlocked(f"Only administrators can run the {kind} tool: it runs code on the server.")


def _timeout() -> int:
    try:
        return max(1, int(os.environ.get("VELOCITY_CODE_TIMEOUT", "300")))
    except ValueError:
        return 300


def _clean_env(extra: dict) -> dict:
    keep = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    return {**keep, **extra}


def _messages(out: str, err: str, code: int, what: str) -> list[dict]:
    msgs = [{"level": "info", "text": line} for line in out.splitlines() if line.strip()][:200]
    msgs += [{"level": "warn", "text": line} for line in err.splitlines() if line.strip()][:200]
    if code != 0:
        tail = (err.strip().splitlines() or ["(no error text)"])[-1]
        msgs.append({"level": "error", "text": f"{what} exited with code {code}: {tail}"})
    return msgs


def _run(cmd: list[str], cwd: str, env: dict, what: str) -> list[dict]:
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=_timeout())
    except subprocess.TimeoutExpired:
        return [{"level": "error", "text": f"{what} was stopped after {_timeout()} seconds."}]
    except FileNotFoundError:
        return [{"level": "error", "text": f"{what}: '{cmd[0]}' is not installed on this server."}]
    return _messages(p.stdout, p.stderr, p.returncode, what)


# --------------------------------------------------------------- Python tool ---

AYX_SHIM = '''"""Velocity's stand-in for Designer's `ayx` package (Python tool)."""
import os, sys
import pandas as pd

_DIR = os.environ["AYX_DIR"]


class Alteryx:
    @staticmethod
    def getIncomingConnectionNames():
        return sorted("#" + f[:-8] for f in os.listdir(os.path.join(_DIR, "in")) if f.endswith(".parquet"))

    @staticmethod
    def read(name, *args, **kwargs):
        key = str(name).lstrip("#")
        path = os.path.join(_DIR, "in", key + ".parquet")
        if not os.path.exists(path):
            raise KeyError(f"No incoming connection named {name!r}; have {Alteryx.getIncomingConnectionNames()}")
        df = pd.read_parquet(path)
        print(f'SUCCESS: reading input data "{name}"')  # Designer's wording
        return df

    @staticmethod
    def readMetadata(name):
        df = Alteryx.read(name)
        return {c: {"name": c, "type": str(t)} for c, t in df.dtypes.items()}

    @staticmethod
    def write(df, anchor, metadata=None, *args, **kwargs):
        n = int(anchor)
        if not 1 <= n <= 5:
            raise ValueError("Output anchors are numbered 1 to 5")
        if not isinstance(df, pd.DataFrame):
            df = pd.DataFrame(df)
        df.columns = [str(c) for c in df.columns]
        df.to_parquet(os.path.join(_DIR, "out", f"{n}.parquet"), index=False)
        print(f"SUCCESS: writing outgoing connection data {n}")

    @staticmethod
    def help():
        print("Alteryx.read('#1') -> DataFrame; Alteryx.write(df, 1); Alteryx.getIncomingConnectionNames()")


class Package:
    @staticmethod
    def installPackages(*args, **kwargs):
        print("Package installation is disabled on this server; the script runs with what is installed.",
              file=sys.stderr)
'''


def run_python(script: str, inputs: dict, workdir: "str | None" = None) -> tuple[dict, list[dict]]:
    """inputs: {"#1": pyarrow.Table}. Returns ({1: pyarrow.Table, ...}, messages)."""
    import pyarrow.parquet as pq
    tmp = workdir or tempfile.mkdtemp(prefix="velocity_py_")
    try:
        for sub in ("in", "out", "shim/ayx"):
            os.makedirs(os.path.join(tmp, sub), exist_ok=True)
        open(os.path.join(tmp, "shim", "ayx", "__init__.py"), "w", encoding="utf-8").write(AYX_SHIM)
        for name, table in inputs.items():
            pq.write_table(table, os.path.join(tmp, "in", f"{str(name).lstrip('#')}.parquet"))
        open(os.path.join(tmp, "script.py"), "w", encoding="utf-8").write(script or "")
        env = _clean_env({"AYX_DIR": tmp, "PYTHONPATH": os.path.join(tmp, "shim"), "HOME": tmp,
                          "PYTHONIOENCODING": "utf-8", "MPLBACKEND": "Agg"})
        # A launcher puts the ayx stand-in first: embedded interpreters ignore PYTHONPATH.
        open(os.path.join(tmp, "run.py"), "w", encoding="utf-8").write(
            "import runpy, sys\nsys.path.insert(0, %r)\nrunpy.run_path(%r, run_name='__main__')\n"
            % (os.path.join(tmp, "shim"), os.path.join(tmp, "script.py")))
        py = os.environ.get("VELOCITY_CODE_PYTHON") or sys.executable  # interpreter with pandas + pyarrow
        msgs = _run([py, os.path.join(tmp, "run.py")], tmp, env, "The Python script")
        outs = {}
        for f in os.listdir(os.path.join(tmp, "out")):
            if f.endswith(".parquet"):
                outs[int(f[:-8])] = pq.read_table(os.path.join(tmp, "out", f))
        return outs, msgs
    finally:
        if workdir is None:
            shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------- R tool ---

R_PREAMBLE = r'''
AlteryxFullUpdate <- FALSE
.ayx_dir <- Sys.getenv("AYX_DIR")
msg.consts <- list(INFO = 1, WARNING = 2, FIELD_CONVERSION_ERROR = 3, ERROR = 4)
priority.consts <- list(LOW = 1, MEDIUM = 2, HIGH = 3)
read.Alteryx <- function(name, nrows = -1, mode = "data.frame", ...) {
  f <- file.path(.ayx_dir, "in", paste0(sub("^#", "", name), ".csv"))
  read.csv(f, stringsAsFactors = FALSE, check.names = FALSE, nrows = nrows)
}
read.AlteryxMetaInfo <- function(name) {
  d <- read.Alteryx(name, nrows = 1)
  data.frame(Name = names(d), Type = sapply(d, function(x) class(x)[1]), Size = NA, Scale = NA,
             Source = "", Description = "", stringsAsFactors = FALSE)
}
write.Alteryx <- function(data, nOutput = 1, ...) {
  write.csv(as.data.frame(data), file.path(.ayx_dir, "out", paste0(nOutput, ".csv")), row.names = FALSE, na = "")
}
AlteryxMessage <- function(msg, iType = 1, iPriority = 1, ...) {
  if (iType >= 4) message("ERROR: ", msg) else if (iType >= 2) message(msg) else cat(msg, "\n")
}
AlteryxProgress <- function(...) invisible(NULL)
'''


def run_r(script: str, inputs: dict) -> tuple[dict, list[dict]]:
    """inputs: {"#1": pyarrow.Table}. Returns ({1: pyarrow.Table, ...}, messages)."""
    import pyarrow.csv as pc
    rscript = shutil.which("Rscript")
    if not rscript:
        return {}, [{"level": "error", "text": "The R tool needs R, which is not installed on this server "
                                               "(rebuild the engine image with R to use it)."}]
    tmp = tempfile.mkdtemp(prefix="velocity_r_")
    try:
        for sub in ("in", "out"):
            os.makedirs(os.path.join(tmp, sub))
        for name, table in inputs.items():
            pc.write_csv(table, os.path.join(tmp, "in", f"{str(name).lstrip('#')}.csv"))
        open(os.path.join(tmp, "script.R"), "w", encoding="utf-8").write(R_PREAMBLE + "\n" + (script or ""))
        msgs = _run([rscript, "--vanilla", os.path.join(tmp, "script.R")], tmp,
                    _clean_env({"AYX_DIR": tmp, "HOME": tmp}), "The R script")
        outs = {}
        for f in os.listdir(os.path.join(tmp, "out")):
            if f.endswith(".csv"):
                outs[int(f[:-4])] = pc.read_csv(os.path.join(tmp, "out", f))
        return outs, msgs
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- Run Command ---

def run_command(cfg: dict, source) -> tuple[dict, list[dict]]:
    """Write Source (CSV) -> run an allowlisted program -> Read Results (CSV).
    `source` is the incoming pyarrow.Table or None. Returns ({1: table}, messages)."""
    import pyarrow.csv as pc
    exe = (cfg.get("command") or "").strip().strip('"')
    name = os.path.splitext(os.path.basename(exe))[0].lower()
    if not exe:
        return {}, [{"level": "error", "text": "Run Command: no command is configured."}]
    if name not in _env_list("VELOCITY_RUNCOMMAND_ALLOW"):
        return {}, [{"level": "error", "text": f"Run Command: '{name}' is not on this server's allowlist "
                                               f"(VELOCITY_RUNCOMMAND_ALLOW)."}]
    path = shutil.which(name)
    if not path:
        return {}, [{"level": "error", "text": f"Run Command: '{name}' is not installed on this server."}]
    tmp = tempfile.mkdtemp(prefix="velocity_cmd_")
    try:
        def local(p: str) -> str:  # every file stays inside the run's folder
            base = os.path.basename(str(p).replace("\\", "/")) if p else ""
            return os.path.join(tmp, base) if base else ""
        write_to, read_from = local(cfg.get("writeSource") or ""), local(cfg.get("readResults") or "")
        if source is not None and write_to:
            pc.write_csv(source, write_to)
        args = [a.replace("%temp%", tmp).replace("%TEMP%", tmp) for a in shlex.split(cfg.get("arguments") or "",
                                                                                     posix=True)]
        # arguments that name a file are kept inside the run folder too
        args = [local(a) if ("\\" in a or "/" in a) and not a.startswith("-") else a for a in args]
        msgs = _run([path] + args, tmp, _clean_env({"HOME": tmp}), f"Run Command ({name})")
        outs = {}
        if read_from:
            if os.path.exists(read_from):
                outs[1] = pc.read_csv(read_from)
            else:
                msgs.append({"level": "error", "text": f"Run Command: the program did not write "
                                                       f"{os.path.basename(read_from)}."})
        return outs, msgs
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ Download ---

def _host_allowed(host: str) -> bool:
    pats = _env_list("VELOCITY_DOWNLOAD_HOSTS")
    return any(fnmatch.fnmatch(host.lower(), p) for p in pats)


def _public(host: str) -> bool:
    """Refuse loopback, private, link-local and metadata addresses (no SSRF into the server's network)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


class _NoRedirectToPrivate(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        host = urllib.parse.urlsplit(newurl).hostname or ""
        if not (_host_allowed(host) and _public(host)):
            raise urllib.error.URLError(f"redirect to {host} is not allowed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, method="GET", body=None, headers_json=None, as_blob=False, encode=True, compose_json=None,
             timeout=None):
    """One Download request -> {"data": text | None, "blob": bytes | None, "headers": text, "error": text}.
    compose_json: name/value pairs sent as the query string (GET, HEAD, DELETE) or as a
    form-encoded body (POST, PUT, custom verbs) — Designer's 'Compose Query String/Body'."""
    if url is None:
        return {"data": None, "blob": None, "headers": None, "error": None}
    raw = str(url)
    u = urllib.parse.quote(raw, safe=":/?#[]@!$&'()*+,;=%") if encode else raw
    if compose_json:
        form = urllib.parse.urlencode(json.loads(compose_json))
        if method in ("GET", "HEAD", "DELETE"):
            u += ("&" if "?" in u else "?") + form
        else:
            body = form
            headers_json = json.dumps({"Content-Type": "application/x-www-form-urlencoded",
                                       **(json.loads(headers_json) if headers_json else {})})
    parts = urllib.parse.urlsplit(u)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https"):
        return {"data": None, "blob": None, "headers": None, "error": f"Only http(s) URLs can be downloaded: {raw}"}
    if not _host_allowed(host):
        return {"data": None, "blob": None, "headers": None,
                "error": f"{host} is not on this server's download allowlist (VELOCITY_DOWNLOAD_HOSTS)."}
    if not _public(host):
        return {"data": None, "blob": None, "headers": None, "error": f"{host} is not a public address."}
    hdrs = json.loads(headers_json) if headers_json else {}
    data = body.encode("utf-8") if isinstance(body, str) else body
    req = urllib.request.Request(u, data=data if method not in ("GET", "HEAD") else None,
                                 headers=hdrs, method=method)
    opener = urllib.request.build_opener(_NoRedirectToPrivate)
    try:
        with opener.open(req, timeout=timeout or _timeout()) as r:
            content = r.read(256 * 1024 * 1024)
            head = f"HTTP/1.1 {r.status} {r.reason}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in r.headers.items())
            charset = r.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as e:
        content = e.read()
        head = f"HTTP/1.1 {e.code} {e.reason}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in e.headers.items())
        charset = "utf-8"
    except Exception as e:  # noqa: BLE001 - one bad URL must not stop the others
        return {"data": None, "blob": None, "headers": None, "error": f"{raw}: {e}"}
    if as_blob:
        return {"data": None, "blob": content, "headers": head, "error": None}
    return {"data": content.decode(charset, errors="replace"), "blob": None, "headers": head, "error": None}


def register(c) -> None:
    """ayx_download(url, method, body, headers_json, as_blob, encode, compose_json) on a DuckDB connection."""
    ret = "STRUCT(data VARCHAR, blob BLOB, headers VARCHAR, error VARCHAR)"
    try:
        c.create_function("ayx_download",
                          lambda u, m, b, h, ab, en, cj: download(u, m or "GET", b, h, bool(ab), bool(en), cj),
                          ["VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR", "BOOLEAN", "BOOLEAN", "VARCHAR"], ret,
                          null_handling="special", side_effects=True)
    except Exception:  # noqa: BLE001 - already registered on this connection
        pass


if __name__ == "__main__":
    # self-check: the Python tool round-trips a table through the ayx shim
    import pyarrow as pa
    outs, msgs = run_python("from ayx import Alteryx\ndf = Alteryx.read('#1')\ndf['c'] = df['a'] * 2\n"
                            "Alteryx.write(df, 1)\nprint('done')", {"#1": pa.table({"a": [1, 2]})})
    assert outs[1].column("c").to_pylist() == [2, 4], outs
    assert [m["text"] for m in msgs] == ['SUCCESS: reading input data "#1"', "SUCCESS: writing outgoing connection data 1",
                                       "done"], msgs
    os.environ["VELOCITY_DOWNLOAD_HOSTS"] = "example.com"
    assert "allowlist" in download("http://169.254.169.254/latest")["error"]
    print("codetools self-check ok")
