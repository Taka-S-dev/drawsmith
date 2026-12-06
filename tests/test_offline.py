"""Nothing a diagram names may be fetched: a server on this machine must see no request."""

import http.server
import socket
import threading
import unittest

from helpers import TempDirCase

from drawsmith import render_many
from drawsmith.adapters.mermaid import MermaidAdapter
from drawsmith.adapters.plantuml import PlantUmlAdapter


def _lan_address() -> str | None:
    # Picks the interface a packet would leave from; a UDP connect sends nothing.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            address = s.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") else address


class _Recorder(http.server.BaseHTTPRequestHandler):
    hits: list[str]

    def do_GET(self):  # noqa: N802 - name required by BaseHTTPRequestHandler
        self.hits.append(self.path)
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):
        pass


class OfflineTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.hits: list[str] = []
        handler = type("Handler", (_Recorder,), {"hits": self.hits})
        self.servers = []
        self.urls = []
        for host in filter(None, ["127.0.0.1", _lan_address()]):
            server = http.server.ThreadingHTTPServer((host, 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.servers.append(server)
            self.urls.append(f"http://{host}:{server.server_address[1]}")

    def tearDown(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        super().tearDown()

    def assert_no_requests(self):
        self.assertEqual(self.hits, [], "a diagram made the engine fetch a URL")

    @unittest.skipIf(MermaidAdapter().missing(), "mermaid-cli がない")
    def test_mermaid(self):
        files = []
        for i, url in enumerate(self.urls):
            files.append(self.write(f"shape{i}.mmd", f'flowchart TD\n  A@{{ img: "{url}/shape.png", label: "x", pos: "t", w: 60, h: 60 }}\n'))
            files.append(self.write(f"html{i}.mmd", f"flowchart TD\n  A[\"<img src='{url}/html.png'>\"] --> B\n"))
        results = render_many(files, formats=["svg", "png"])
        self.assert_no_requests()
        # The image shape cannot be drawn without its picture, and says why.
        self.assertIn("外の画像は読めない", results[0].errors[0].message)

    @unittest.skipIf(PlantUmlAdapter().missing(), "PlantUML がない")
    def test_plantuml(self):
        files = []
        for i, url in enumerate(self.urls):
            files.append(self.write(f"img{i}.puml", f"@startuml\nAlice -> Bob : <img:{url}/img.png>\n@enduml\n"))
            files.append(self.write(f"inc{i}.puml", f"@startuml\n!include {url}/inc.txt\nA -> B\n@enduml\n"))
            files.append(self.write(f"incurl{i}.puml", f"@startuml\n!includeurl {url}/incurl.txt\nA -> B\n@enduml\n"))
        render_many(files, formats=["svg", "png"])
        self.assert_no_requests()


class BrowserFlagsTest(unittest.TestCase):
    def test_network_blocked_without_hanging_flag(self):
        from drawsmith.environment import OFFLINE_BROWSER_ARGS

        self.assertIn("--proxy-server=http://127.0.0.1:9", OFFLINE_BROWSER_ARGS)
        self.assertIn("--host-resolver-rules=MAP * ~NOTFOUND", OFFLINE_BROWSER_ARGS)
        # With the network blocked, --disable-sync makes headless Chrome hang on exit.
        self.assertNotIn("--disable-sync", OFFLINE_BROWSER_ARGS)


if __name__ == "__main__":
    unittest.main()
