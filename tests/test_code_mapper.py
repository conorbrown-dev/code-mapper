"""Run with:  python -m unittest discover tests"""
import http.client
import json
import os
import shutil
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from code_mapper.core import CodeMap
from code_mapper.files import FileIndex
from code_mapper.server import Server, normalize_app
from code_mapper.wsgi import CodeMapMiddleware

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
FIXTURE = os.path.join(FIXTURES, "shop")
SECRET = "do-not-show"


def make_repo():
    """A copy of the example shop, plus files Code Mapper must never show."""
    root = tempfile.mkdtemp(prefix="codemap-")
    repo = os.path.join(root, "shop")
    shutil.copytree(FIXTURE, repo)
    for name in (".env", ".env.production", "credentials.json", "id_rsa", "server.key", "shop.db"):
        with open(os.path.join(repo, name), "w") as f:
            f.write(SECRET + "\n")
    with open(os.path.join(root, "outside.txt"), "w") as f:
        f.write(SECRET + "\n")
    os.makedirs(os.path.join(repo, "node_modules", "lib"))
    with open(os.path.join(repo, "node_modules", "lib", "index.js"), "w") as f:
        f.write("module.exports = 1;\n")
    return root, repo


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.repo = make_repo()
        self.cm = CodeMap(self.repo, config={})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class FileSafety(RepoTest):
    def test_only_source_files_are_listed(self):
        files = set(FileIndex(self.repo).files)
        self.assertEqual(files, {".gitignore", "app.py", "schema.sql", "templates/home.html", "static/shop.js"})

    def test_hidden_files_cannot_be_opened(self):
        for path in (".env", ".env.production", "credentials.json", "id_rsa", "server.key", "shop.db",
                     "../outside.txt", "/etc/passwd", "node_modules/lib/index.js", "templates/../.env"):
            status, _, body, _ = self.cm.handle("/__codemap/api/file", "path=" + path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(SECRET.encode(), body)

    def test_no_secret_anywhere_in_the_graph_or_tree(self):
        for api in ("graph", "tree"):
            _, _, body, _ = self.cm.handle(f"/__codemap/api/{api}")
            self.assertNotIn(SECRET.encode(), body)
            self.assertNotIn(b"/secret/place.db", body)

    def test_environment_variable_names_but_not_values(self):
        os.environ["SHOP_DB"] = "/secret/place.db"
        try:
            g = self.cm.graph()
        finally:
            del os.environ["SHOP_DB"]
        env = next(n for n in g["nodes"] if n["id"] == "ext:env")
        self.assertIn("SHOP_DB", env["code"])
        self.assertNotIn("/secret/place.db", json.dumps(g))


class Analysis(RepoTest):
    def setUp(self):
        super().setUp()
        self.g = self.cm.graph()
        self.edges = {(e["from"], e["kind"], e["to"]) for e in self.g["edges"]}
        self.nodes = {n["id"]: n for n in self.g["nodes"]}

    def has(self, a, kind, b):
        self.assertIn((a, kind, b), self.edges)

    def test_framework_and_languages(self):
        self.assertEqual(self.g["frameworks"], ["Flask"])
        self.assertEqual(self.g["languages"], ["HTML templates", "JavaScript", "Python", "SQL"])

    def test_routes(self):
        routes = {r["id"]: r for r in self.g["routes"]}
        self.assertEqual(routes["py:app.py:home"]["route"], "/")
        self.assertEqual(routes["py:app.py:create_product"]["methods"], ["POST"])

    def test_tables_and_foreign_keys(self):
        self.assertEqual(self.nodes["table:products"]["columns"], ["id", "name", "price"])
        self.has("table:orders", "points to", "table:products")

    def test_a_click_can_be_followed_from_the_page_to_the_database(self):
        self.has("piece:templates/home.html#add-form", "submits to", "py:app.py:create_product")
        self.has("py:app.py:create_product", "calls", "py:app.py:add_product")
        self.has("py:app.py:add_product", "writes", "table:products")
        self.has("py:app.py:list_products", "reads", "table:products")
        self.has("py:app.py:home", "renders", "piece:templates/home.html#frame")
        self.has("piece:templates/home.html#products", "gets its data from", "py:app.py:home")

    def test_browser_code(self):
        self.has("piece:templates/home.html#add-form", "calls", "js:static/shop.js:checkPrice")
        self.has("piece:templates/home.html#script-tags", "loads", "js:static/shop.js:<file>")

    def test_layers(self):
        self.assertEqual(self.nodes["py:app.py:home"]["layer"], "route")
        self.assertEqual(self.nodes["py:app.py:add_product"]["layer"], "data")
        self.assertEqual(self.nodes["py:app.py:format_price"]["layer"], "logic")
        self.assertEqual(self.nodes["js:static/shop.js:checkPrice"]["layer"], "browser")

    def test_page_pieces_point_at_the_real_page(self):
        page = self.g["pages"]["templates/home.html"]
        self.assertEqual(page["title"], "Corner Shop")
        self.assertEqual(page["route"], "py:app.py:home")
        self.assertEqual(self.nodes["piece:templates/home.html#add-form"]["selector"], "#add-form")
        self.assertEqual(self.nodes["piece:templates/home.html#products"]["selector"], "#products")

    def test_every_box_has_code_and_an_explanation(self):
        for n in self.g["nodes"]:
            self.assertTrue(n.get("code"), n["id"])
            self.assertTrue(n.get("explain"), n["id"])

    def test_config_explain_and_name(self):
        cm = CodeMap(self.repo, config={"name": "Corner Shop", "explain": {"app.py:home": "The front page."}})
        g = cm.graph()
        self.assertEqual(g["name"], "Corner Shop")
        self.assertEqual(next(n for n in g["nodes"] if n["id"] == "py:app.py:home")["explain"], "The front page.")

    def test_graph_is_rebuilt_when_a_file_changes(self):
        cm = self.cm
        with open(os.path.join(self.repo, "extra.py"), "w") as f:
            f.write("def helper():\n    return 1\n")
        cm._checked = 0
        ids = {n["id"] for n in cm.graph()["nodes"]}
        self.assertIn("py:extra.py:helper", ids)


class Serving(RepoTest):
    def test_viewer_pages_and_files(self):
        for path, kind in (("/__codemap/", "text/html"), ("/__codemap/window", "text/html"),
                           ("/__codemap/code-mapper.js", "javascript"), ("/__codemap/code-mapper.css", "text/css")):
            status, ctype, body, _ = self.cm.handle(path)
            self.assertEqual(status, 200, path)
            self.assertIn(kind, ctype)
        self.assertIsNone(self.cm.handle("/products"))

    def test_inject_before_body_end_once(self):
        page = b"<html><body><p>Hi</p></body></html>"
        out = self.cm.inject(page)
        self.assertIn(b"/__codemap/code-mapper.js", out)
        self.assertTrue(out.endswith(b"</body></html>"))
        self.assertEqual(self.cm.inject(out), out)

    def test_wsgi_middleware(self):
        def app(environ, start_response):
            if environ["PATH_INFO"] == "/data":
                start_response("200 OK", [("Content-Type", "application/json")])
                return [b'{"ok": true}']
            start_response("200 OK", [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", "36")])
            return [b"<html><body>", b"<p>Shop</p></body></html>"]

        mw = CodeMapMiddleware(app, root=self.repo, config={})
        got = {}

        def call(path):
            def sr(status, headers, exc_info=None):
                got["status"], got["headers"] = status, dict(headers)
            body = b"".join(mw({"PATH_INFO": path, "REQUEST_METHOD": "GET", "SCRIPT_NAME": "/shop", "QUERY_STRING": ""}, sr))
            return body

        page = call("/")
        self.assertIn(b"/shop/__codemap/code-mapper.js", page)
        self.assertEqual(got["headers"]["Content-Length"], str(len(page)))
        self.assertEqual(call("/data"), b'{"ok": true}')
        self.assertIn(b'"nodes"', call("/__codemap/api/graph"))
        off = CodeMapMiddleware(app, enabled=False)
        self.assertIs(off.app, app)

    def test_normalize_app(self):
        self.assertEqual(normalize_app("5000"), "http://127.0.0.1:5000")
        self.assertEqual(normalize_app("localhost:8000/"), "http://localhost:8000")
        self.assertEqual(normalize_app("https://example.com/x"), "https://example.com")
        with self.assertRaises(ValueError):
            normalize_app("ftp://x")


class AppHandler(BaseHTTPRequestHandler):
    """A stand-in for someone's web app."""
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/old":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/style.css":
            body, ctype = b"body { color: red }", "text/css"
        else:
            body, ctype = b"<!DOCTYPE html><html><body><h1>Corner Shop</h1></body></html>", "text/html"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", "script-src 'none'")
        self.send_header("Set-Cookie", "session=abc; Secure; HttpOnly; Path=/")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = b"got " + self.rfile.read(n)
        self.send_response(201)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Proxy(RepoTest):
    def setUp(self):
        super().setUp()
        self.app = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        threading.Thread(target=self.app.serve_forever, daemon=True).start()
        self.proxy = Server(("127.0.0.1", 0), self.cm, app=f"http://127.0.0.1:{self.app.server_port}")
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()

    def tearDown(self):
        self.proxy.shutdown()
        self.app.shutdown()
        self.proxy.server_close()
        self.app.server_close()
        super().tearDown()

    def get(self, path, method="GET", body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=10)
        c.request(method, path, body=body)
        r = c.getresponse()
        return r, r.read()

    def test_pages_get_the_dev_mode_button(self):
        r, body = self.get("/")
        self.assertEqual(r.status, 200)
        self.assertIn(b"<h1>Corner Shop</h1>", body)
        self.assertIn(b'<script src="/__codemap/code-mapper.js" defer>', body)
        self.assertEqual(int(r.getheader("Content-Length")), len(body))
        self.assertIsNone(r.getheader("Content-Security-Policy"))
        self.assertNotIn("Secure", r.getheader("Set-Cookie"))

    def test_other_files_pass_through_untouched(self):
        r, body = self.get("/style.css")
        self.assertEqual(body, b"body { color: red }")

    def test_posts_and_redirects(self):
        r, body = self.get("/products", "POST", b"name=tea")
        self.assertEqual((r.status, body), (201, b"got name=tea"))
        r, _ = self.get("/old")
        self.assertEqual(r.getheader("Location"), "/")

    def test_viewer_answers_itself(self):
        r, body = self.get("/__codemap/api/tree")
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(body)["name"], "shop")

    def test_websockets_pass_through(self):
        """A dev server's live reload: the Upgrade request reaches the app with
        the app's own Host and Origin, and bytes then flow both ways."""
        seen = {}
        ws = socket.socket()
        ws.bind(("127.0.0.1", 0))
        ws.listen(1)

        def app_side():
            conn, _ = ws.accept()
            req = b""
            while b"\r\n\r\n" not in req:
                req += conn.recv(1024)
            seen["request"] = req.decode()
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
            data = conn.recv(1024)
            conn.sendall(b"echo:" + data)
            conn.close()
        threading.Thread(target=app_side, daemon=True).start()
        proxy = Server(("127.0.0.1", 0), self.cm, app=f"http://127.0.0.1:{ws.getsockname()[1]}")
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        try:
            c = socket.create_connection(("127.0.0.1", proxy.server_port), timeout=10)
            host = f"127.0.0.1:{proxy.server_port}"
            c.sendall(f"GET /hmr HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\nUpgrade: websocket\r\n"
                      "Connection: Upgrade\r\nSec-WebSocket-Key: abc\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
            head = b""
            while b"\r\n\r\n" not in head:
                head += c.recv(1024)
            self.assertTrue(head.startswith(b"HTTP/1.1 101"))
            c.sendall(b"ping")
            self.assertEqual(c.recv(1024), b"echo:ping")
            c.close()
            app = f"127.0.0.1:{ws.getsockname()[1]}"
            self.assertIn(f"Host: {app}", seen["request"])
            self.assertIn(f"Origin: http://{app}", seen["request"])
            self.assertIn("Sec-WebSocket-Key: abc", seen["request"])
        finally:
            proxy.shutdown()
            proxy.server_close()
            ws.close()


def react_graph(name):
    return CodeMap(os.path.join(FIXTURES, name), config={}).graph()


class React(unittest.TestCase):
    def test_react_router_screens(self):
        g = react_graph("react-app")
        self.assertIn("React Router", g["frameworks"])
        screens = {n["route"]: n["name"] for n in g["nodes"] if n.get("client")}
        self.assertEqual(screens, {"/": "Home", "/reports/:id": "ReportPage", "/*": "NotFound"})
        page = g["pages"]["screen:/reports/:id"]
        names = {i.split(":")[-1] for i in page["pieces"]}
        # the screen, the layouts around it and what they draw, but not the other screens
        self.assertEqual(names, {"ReportPage", "ReportChart", "Layout", "NavBar", "App"})

    def test_react_arrows(self):
        g = react_graph("react-app")
        edges = {(e["from"].split(":")[-1], e["kind"], e["to"].split(":")[-1]) for e in g["edges"]}
        for want in [("NavBar", "links to", "Home"), ("NavBar", "links to", "ReportPage"),
                     ("ReportList", "links to", "ReportPage"), ("ReportPage", "goes to", "Home"),
                     ("Home", "calls", "listReports"), ("listReports", "requests", "listReports"),
                     ("Layout", "renders", "NavBar"), ("<file>", "renders", "App")]:
            self.assertIn(want, edges)
        # fetch() goes to the server, never to a screen
        self.assertFalse(any(k == "requests" and t in ("Home", "ReportPage", "NotFound") for _f, k, t in edges))

    def test_jsx_text_does_not_confuse_the_reader(self):
        from code_mapper.lang_js import mask
        src = "function A() {\n  return (<p>Don't {a} / it's <i/></p>);\n}\nconst B = 1;\n"
        masked = mask(src)
        self.assertEqual(masked.count("{"), src.count("{"))
        self.assertIn("const B = 1;", masked)
        names = {n["name"] for n in react_graph("react-app")["nodes"] if n.get("kind") == "component"}
        self.assertTrue({"NavBar", "ReportList", "NotFound"} <= names)

    def test_route_objects(self):
        g = react_graph("react-objects")
        screens = {n["route"]: n["name"] for n in g["nodes"] if n.get("client")}
        self.assertEqual(screens, {"/": "Products", "/products/:id": "ProductDetail", "/settings": "Settings"})
        self.assertIn("js:src/main.tsx:Shell", g["pages"]["screen:/settings"]["pieces"])

    def test_next_pages(self):
        g = react_graph("next-app")
        screens = {n["route"]: n["file"] for n in g["nodes"] if n.get("client")}
        self.assertEqual(screens, {"/": "app/page.tsx", "/about": "app/(marketing)/about/page.tsx",
                                   "/reports/:id": "app/reports/[id]/page.tsx"})
        self.assertIn("components/Header.tsx", {i.split(":")[1] for i in g["pages"]["screen:/about"]["pieces"]})
        api = [r for r in g["routes"] if not r["client"]]
        self.assertEqual([r["route"] for r in api], ["/api/reports"])


if __name__ == "__main__":
    unittest.main()


class DotNet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cm = CodeMap(os.path.join(FIXTURES, "dotnet-app"), config={})
        cls.g = cls.cm.graph()
        def short(i):
            return i.split(":")[-1].split("/")[-1]
        cls.edges = {(short(e["from"]), e["kind"], short(e["to"])) for e in cls.g["edges"]}

    def test_frameworks(self):
        for fw in ("ASP.NET Core", "ASP.NET Core MVC", "Razor Pages", "Blazor", "Entity Framework Core"):
            self.assertIn(fw, self.g["frameworks"])
        self.assertIn("C#", self.g["languages"])

    def test_routes(self):
        routes = {(r["route"], tuple(r["methods"])) for r in self.g["routes"]}
        for want in [("/api/thrusters/{id:int}", ("DELETE",)),        # attribute routes on a controller
                     ("/", ("GET",)), ("/Reports/Details/{id?}", ("GET",)),   # {controller}/{action}/{id?}
                     ("/Reports/Create", ("POST",)),
                     ("/api/reports/{id}/archive", ("POST",)),          # MapGroup + method group
                     ("/health", ("GET",)), ("/api/stats", ("GET",)),   # minimal API lambdas
                     ("/Thrusters", ("POST",)),                         # Razor Pages handler
                     ("/dashboard", ("GET",))]:                         # Blazor @page
            self.assertIn(want, routes)

    def test_routes_ignore_case(self):
        import re

        def matches(path):
            return any(re.match(r["regex"], path) for r in self.g["routes"])
        self.assertTrue(all(r["regex"].startswith("(?i)") for r in self.g["routes"] if not r.get("client")))
        self.assertTrue(matches("/reports/details/7"))
        self.assertTrue(matches("/THRUSTERS"))

    def test_views_and_handlers(self):
        for want in [("ReportsController.Details", "renders", "Details.cshtml#frame"),
                     ("Index.cshtml#reports", "includes", "_ReportRow.cshtml#frame"),
                     ("Create.cshtml#frame", "extends", "_Layout.cshtml#frame"),
                     ("Create.cshtml#h1", "submits to", "ReportsController.Create"),
                     ("_ReportRow.cshtml#tr", "links to", "ReportsController.Details"),
                     ("Index.cshtml#h1", "submits to", "IndexModel.OnPostDeleteAsync"),
                     ("HomeController.Index", "redirects to", "ReportsController.Index")]:
            self.assertIn(want, self.edges)

    def test_calls_tables_and_services(self):
        for want in [("ReportsController.Index", "calls", "ReportService.AllAsync"),   # through IReportService
                     ("ReportService.AddAsync", "calls", "ReportService.Normalize"),
                     ("<program>", "calls", "ReportEndpoints.MapReportEndpoints"),    # extension method
                     ("stats@22", "calls", "ReportService.CountAsync"),
                     ("ReportService.AddAsync", "writes", "reports"),
                     ("IndexModel.OnPostDeleteAsync", "reads & writes", "thrusters"),  # ToTable("thrusters")
                     ("ReportEndpoints.Archive", "writes", "reports"),                # Dapper SQL
                     ("ThrustersApiController.Delete", "calls out to", "web")]:
            self.assertIn(want, self.edges)

    def test_blazor(self):
        page = self.g["pages"]["screen:/dashboard"]
        names = {p.split("/")[-1] for p in page["pieces"]}
        self.assertTrue({"Dashboard.razor", "MainLayout.razor", "NavMenu.razor", "ReportCard.razor"} <= names)
        self.assertIn(("Dashboard.razor", "calls", "ReportService.AllAsync"), self.edges)
        self.assertIn(("NavMenu.razor", "links to", "Dashboard.razor"), self.edges)

    def test_settings_stay_hidden(self):
        files = set(self.cm.files.files)
        self.assertNotIn("appsettings.json", files)
        self.assertNotIn("Properties/launchSettings.json", files)
        self.assertFalse(any(f.startswith("bin/") for f in files))
        self.assertFalse(any("Migrations/" in (n.get("file") or "") for n in self.g["nodes"]))
        self.assertNotIn("do-not-show", json.dumps(self.g))
        env = next(n for n in self.g["nodes"] if n["id"] == "ext:env")
        self.assertIn("ConnectionStrings:Default", env["code"])
        status, _ctype, _body, _h = self.cm.handle("/__codemap/api/file", "path=appsettings.json")
        self.assertEqual(status, 404)

    def test_generic_methods_and_pragmas(self):
        from code_mapper.lang_csharp import CSharpAnalyzer, CsFile
        src = ("namespace A;\npublic class Http {\n  public async Task<T> GetJson<T>(string u) { return default; }\n"
               "#pragma warning disable CS8618\n  private Http() {}\n}\n")

        class B:  # just enough of a Builder for reading members
            config, nodes = {}, {}
        an = CSharpAnalyzer.__new__(CSharpAnalyzer)
        CSharpAnalyzer.__init__(an, B())
        cs = CsFile("a.cs", src)
        an.find_types(cs)
        names = []
        an.add_method = lambda cs, t, name, *a, **k: names.append(name)
        an.collect_members(cs)
        self.assertEqual(names, ["GetJson"])

    def test_https_dev_certificate_only_for_localhost(self):
        import ssl
        from urllib.parse import urlsplit
        from code_mapper.server import _tls
        self.assertEqual(_tls(urlsplit("https://localhost:7001")).verify_mode, ssl.CERT_NONE)
        self.assertEqual(_tls(urlsplit("https://example.com")).verify_mode, ssl.CERT_REQUIRED)


class Java(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cm = CodeMap(os.path.join(FIXTURES, "spring-app"), config={})
        cls.g = cls.cm.graph()

        def short(i):
            return i.split(":")[-1].split("/")[-1]
        cls.edges = {(short(e["from"]), e["kind"], short(e["to"])) for e in cls.g["edges"]}
        cls.names = {short(n["id"]) for n in cls.g["nodes"] if n.get("lang") == "java"}

    def test_frameworks(self):
        for fw in ("Spring Boot", "Spring MVC", "Spring Data", "JPA", "JAX-RS", "Thymeleaf"):
            self.assertIn(fw, self.g["frameworks"])
        self.assertIn("Java", self.g["languages"])

    def test_routes(self):
        routes = {(r["route"], tuple(r["methods"]), r["id"].split(":")[-1]) for r in self.g["routes"]}
        for want in [("/reports", ("GET",), "ReportController.list"),            # class prefix + bare @GetMapping
                     ("/reports/new", ("POST",), "ReportController.create"),
                     ("/reports/{id}/archive", ("POST",), "ReportController.archive"),
                     ("/api/thrusters/{id}", ("GET",), "ThrusterApi.one"),        # {id:\d+} pattern dropped
                     ("/api/thrusters/{id}", ("DELETE",), "ThrusterApi.delete"),  # path = "..."
                     ("/api/stats", ("GET",), "StatsResource.stats")]:            # JAX-RS
            self.assertIn(want, routes)

    def test_views_and_links(self):
        for want in [("ReportController.list", "renders", "list.html#frame"),
                     ("ReportController.detail", "renders", "detail.html#frame"),  # ModelAndView
                     ("ReportController.newForm", "renders", "form.html#frame"),   # a constant
                     ("HomeController.home", "redirects to", "ReportController.list"),
                     ("ReportController.create", "redirects to", "ReportController.detail"),
                     ("list.html#frame", "extends", "layout.html#frame"),
                     ("form.html#h1", "includes", "field.html#frame"),
                     ("form.html#h1", "submits to", "ReportController.create"),    # form posts back to itself
                     ("list.html#h1", "submits to", "ReportController.archive"),   # @{/reports/__${r.id}__/archive}
                     ("list.html#h1", "links to", "ReportController.detail"),
                     ("list.html#h1", "gets its data from", "ReportController.list")]:
            self.assertIn(want, self.edges)

    def test_calls_tables_and_services(self):
        for want in [("ReportController.list", "calls", "ReportServiceImpl.all"),   # through the interface
                     ("ReportServiceImpl.add", "calls", "ReportServiceImpl.normalize"),
                     ("ReportServiceImpl.add", "writes", "reports"),               # Spring Data save
                     ("ReportServiceImpl.archive", "writes", "reports"),           # @Modifying @Query
                     ("ReportServiceImpl.count", "reads", "reports"),              # JdbcTemplate SQL
                     ("ThrusterApi.delete", "writes", "thruster"),
                     ("ReportServiceImpl.archive", "calls out to", "web"),         # RestTemplate field
                     ("ThrusterApplication.main", "connects to", "db"),
                     ("reports", "points to", "thruster")]:
            self.assertIn(want, self.edges)
        tables = {n["id"]: n.get("columns") for n in self.g["nodes"] if n["id"].startswith("table:")}
        self.assertEqual(tables["table:reports"], ["id", "report_title", "test_date", "archived", "thruster_id"])
        self.assertEqual(tables["table:thruster"], ["id", "model_name", "rated_thrust"])

    def test_skips_getters_and_tests(self):
        self.assertIn("Report.label", self.names)
        self.assertFalse({"Report.getTitle", "Report.setTitle", "BaseEntity.getId"} & self.names)
        self.assertFalse(any("src/test/" in (n.get("file") or "") for n in self.g["nodes"]))
        main = next(n for n in self.g["nodes"] if n["id"].endswith("ThrusterApplication.main"))
        self.assertEqual(main["kind"], "startup")
        self.assertIn("SpringApplication.run", main["explain"])
        label = next(n for n in self.g["nodes"] if n["id"].endswith("Report.label"))
        self.assertIn("short label", label["explain"])

    def test_settings_stay_hidden(self):
        files = set(self.cm.files.files)
        self.assertNotIn("src/main/resources/application.properties", files)
        self.assertNotIn("do-not-show", json.dumps(self.g))
        env = next(n for n in self.g["nodes"] if n["id"] == "ext:env")
        self.assertIn("webhooks.deleted", env["code"])
        self.assertIn("AUDIT_CHANNEL", env["code"])
        self.assertNotIn("example.com/hook", env["code"])
        status, _ctype, _body, _h = self.cm.handle("/__codemap/api/file",
                                                   "path=src/main/resources/application.properties")
        self.assertEqual(status, 404)
        from code_mapper.files import looks_secret
        for name in ("application-prod.yml", "bootstrap.yaml", "gradle.properties"):
            self.assertTrue(looks_secret(name), name)
        for name in ("messages.properties", "Application.java"):
            self.assertFalse(looks_secret(name), name)
