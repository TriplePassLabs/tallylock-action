"""Two timestamp services on this machine, for tests with the action's own defaults. Those ask TallyLock's two public
services, so these tests get a TallyLock of their own, whose default services and trusted root are made here. It asks
nobody outside: its requests to the OpenTimestamps calendars are written to a file, and fail.
"""
import contextlib
import http.server
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402
import pulls  # noqa: E402

CONFIG = """[req]
distinguished_name = name
prompt = no
[name]
CN = A timestamp service for the tests
[stamp]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,timeStamping
[here]
serial = FOLDER/serial
signer_cert = FOLDER/signer.pem
signer_key = FOLDER/signer.key
signer_digest = sha256
ess_cert_id_alg = sha256
default_policy = 1.2.3.4
digests = sha256
"""
PUBLIC = 'DEFAULT_TSAS = ("https://freetsa.org/tsr", "http://timestamp.digicert.com")'
CALENDAR = "def _call(origin, commitment, *, upgrading, deadline, cancel=None):\n"


def change(path, old, new):
    text = path.read_text()
    if text.count(old) != 1:
        raise RuntimeError(f"{path.name} of TallyLock is not what services.py knows")
    path.write_text(text.replace(old, new))


class Services:
    """asked holds the host of every request. The next `refuse` requests get HTTP 404. TallyLock does not repeat a
    request after that answer, so one request for each service is one try. A host in `silent` gets no answer, and waited
    holds the seconds until TallyLock hung up."""

    def __init__(self, folder, version=None):
        self.folder, self.asked, self.refuse, self.lock = Path(folder), [], 0, threading.Lock()
        self.silent, self.waited = set(), []
        self.folder.mkdir(parents=True)
        self.config = self.folder/"services.cnf"
        self.config.write_text(CONFIG.replace("FOLDER", str(self.folder)))
        h.sh(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "2", "-config", self.config,
              "-extensions", "stamp", "-keyout", self.folder/"signer.key", "-out", self.folder/"signer.pem"])
        services = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                query = self.rfile.read(int(self.headers["Content-Length"]))
                host = self.headers["Host"].partition(":")[0]
                if host in services.silent:
                    services.asked.append(host)
                    started = time.monotonic()
                    with contextlib.suppress(OSError):
                        self.connection.recv(1)
                    services.waited.append(time.monotonic() - started)
                    self.close_connection = True
                    return
                answer = services.answer(host, query)
                self.send_response(200 if answer else 404)
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.urls = tuple(f"http://{host}:{server.server_port}/" for host in ("127.0.0.1", "localhost"))
        self.venv = pulls.make_venv(self.folder, version)
        package = next((self.venv/"lib").glob("python3*/site-packages/tallylock"))
        change(package/"rfc3161.py", PUBLIC, f"DEFAULT_TSAS = {self.urls!r}")
        change(package/"transport.py", CALENDAR, CALENDAR
               + f"    with open({str(self.folder/'calendars.txt')!r}, 'a') as asked:\n"
               "        asked.write(origin + '\\n')\n"
               "    raise TallyLockError('the tests have no calendar', code=5)\n")
        (package/"data"/"tsa"/"tests.pem").write_bytes((self.folder/"signer.pem").read_bytes())
        # The action checks that no file of the install changes during a job, so nothing may be compiled then.
        h.sh([self.venv/"bin"/"python", "-m", "compileall", "-q", package])

    def answer(self, host, query):
        """The service's reply to one request, made by openssl; empty when it refuses."""
        with self.lock:
            self.asked.append(host)
            if self.refuse:
                self.refuse -= 1
                return b""
            asked, reply = self.folder/"request.tsq", self.folder/"reply.tsr"
            asked.write_bytes(query)
            subprocess.run(["openssl", "ts", "-reply", "-config", str(self.config), "-section", "here", "-queryfile",
                            str(asked), "-out", str(reply)], check=True, capture_output=True)
            return reply.read_bytes()

    def calendars(self):
        """The OpenTimestamps calendars that TallyLock wanted to ask."""
        path = self.folder/"calendars.txt"
        return path.read_text().split() if path.exists() else []
