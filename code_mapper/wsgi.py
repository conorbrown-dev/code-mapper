"""Code Mapper inside a Python web app (Flask, Django, Bottle, Pyramid...).

    # Flask
    from code_mapper.wsgi import CodeMapMiddleware
    app.wsgi_app = CodeMapMiddleware(app.wsgi_app, root=".")

    # Django (wsgi.py)
    application = CodeMapMiddleware(get_wsgi_application(), root=BASE_DIR)

Every HTML page the app sends gets the Dev mode button, and the viewer's
requests under /__codemap are answered here before they reach the app.

It shows the repo's source code to anyone who can open the app, so only turn
it on where that's fine (your own computer, or a teaching copy). The
``enabled`` argument makes that easy to tie to a setting:

    app.wsgi_app = CodeMapMiddleware(app.wsgi_app, enabled=os.getenv("CODE_MAPPER") == "1")
"""
from .core import PREFIX, CodeMap


class CodeMapMiddleware:
    def __init__(self, app, root=".", config=None, exclude=(), prefix=PREFIX, enabled=True, inject=True):
        self.app = app
        self.enabled = enabled
        self.inject = inject
        self.codemap = CodeMap(root, config=config, exclude=exclude, prefix=prefix) if enabled else None

    def __call__(self, environ, start_response):
        if not self.enabled:
            return self.app(environ, start_response)
        root = environ.get("SCRIPT_NAME", "")
        if environ.get("REQUEST_METHOD", "GET") in ("GET", "HEAD"):
            res = self.codemap.handle(environ.get("PATH_INFO", ""), environ.get("QUERY_STRING", ""), root)
            if res:
                status, ctype, body, headers = res
                start_response(f"{status} {_REASONS.get(status, 'OK')}",
                               [("Content-Type", ctype), ("Content-Length", str(len(body)))] + list(headers.items()))
                return [] if environ.get("REQUEST_METHOD") == "HEAD" else [body]
        if not self.inject:
            return self.app(environ, start_response)
        return self._wrapped(environ, start_response, root)

    def _wrapped(self, environ, start_response, root):
        state = {}

        def capture(status, headers, exc_info=None):
            ctype = next((v for k, v in headers if k.lower() == "content-type"), "")
            coded = any(k.lower() == "content-encoding" for k, v in headers)
            if "text/html" in ctype.lower() and not coded and environ.get("REQUEST_METHOD") != "HEAD":
                # Hold the page back until we've added the viewer to it.
                state["held"] = (status, [(k, v) for k, v in headers
                                          if k.lower() not in ("content-length", "content-security-policy")], exc_info)
                return lambda data: state.setdefault("early", []).append(data)
            return start_response(status, headers, exc_info) if exc_info else start_response(status, headers)

        result = self.app(environ, capture)
        if "held" not in state:
            return result
        try:
            body = b"".join(state.get("early", [])) + b"".join(result)
        finally:
            if hasattr(result, "close"):
                result.close()
        body = self.codemap.inject(body, root)
        status, headers, exc_info = state["held"]
        headers.append(("Content-Length", str(len(body))))
        if exc_info:
            start_response(status, headers, exc_info)
        else:
            start_response(status, headers)
        return [body]


def init_app(app, **kwargs):
    """Flask shortcut: code_mapper.wsgi.init_app(app)."""
    kwargs.setdefault("root", getattr(app, "root_path", "."))
    app.wsgi_app = CodeMapMiddleware(app.wsgi_app, **kwargs)
    return app


_REASONS = {200: "OK", 404: "Not Found", 500: "Internal Server Error"}
