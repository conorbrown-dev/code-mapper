"""The code-mapper command.

    code-mapper                        look at the code in this folder
    code-mapper --app 5000             put Dev mode on the app running at port 5000
    code-mapper path/to/repo --open    another folder, and open the browser
    code-mapper graph > graph.json     just print the shapes and arrows
"""
import argparse
import json
import os
import sys
import threading
import time
import webbrowser

from . import __version__
from .core import CodeMap, load_config


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["graph"]:
        return graph_cmd(argv[1:])
    p = argparse.ArgumentParser(
        prog="code-mapper",
        description="A developer mode for any web app: a diagram of how the code fits together, "
                    "with the real code in every box, and an IDE-style file view.")
    p.add_argument("root", nargs="?", default=".", help="the repo to read (default: this folder)")
    p.add_argument("--app", metavar="URL",
                   help="your running app, such as 5000 or http://127.0.0.1:5000. Code Mapper sits in front "
                        "of it and adds the Dev mode button to its pages")
    p.add_argument("--port", type=int, default=7700, help="port to listen on (default: 7700)")
    p.add_argument("--host", default="127.0.0.1",
                   help="address to listen on (default: 127.0.0.1, only this computer). "
                        "Use 0.0.0.0 to let other devices on your network see your code")
    p.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                   help="leave files out, such as 'docs/*' (can be given more than once)")
    p.add_argument("--config", metavar="FILE", help="settings file (default: code-mapper.json in the repo)")
    p.add_argument("--open", action="store_true", help="open it in your browser")
    p.add_argument("--verbose", "-v", action="store_true", help="print each request")
    p.add_argument("--version", action="version", version=f"code-mapper {__version__}")
    args = p.parse_args(argv)

    from .server import Server, normalize_app

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        p.error(f"{args.root} isn't a folder")
    try:
        config = load_config(root, args.config)
        app = normalize_app(args.app) if args.app else None
    except ValueError as e:
        p.error(str(e))
    cm = CodeMap(root, config=config, exclude=args.exclude)

    started = time.time()
    g = cm.graph()
    try:
        server = Server((args.host, args.port), cm, app=app, verbose=args.verbose)
    except OSError as e:
        p.error(f"can't listen on port {args.port} ({e.strerror}). Try another one with --port")

    shown_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    url = f"http://{shown_host}:{args.port}/"
    print(f"Code Mapper {__version__} read {len(cm.files.files)} files in {time.time() - started:.1f}s: "
          f"{len(g['nodes'])} shapes, {len(g['edges'])} arrows"
          + (f" ({', '.join(g['frameworks'])})" if g["frameworks"] else ""))
    if app:
        print(f"\n  Your app, with Dev mode:  {url}")
        print(f"  (sending everything on to {app})")
        print(f"  The code on its own:      {url}__codemap/\n")
        print("Open the first address instead of the app's own, then click Dev mode in the corner "
              "(or press the ` key).")
    else:
        print(f"\n  Open {url}\n")
        print("To put the Dev mode button on your app's own pages, start your app, then run:\n"
              f"  code-mapper --app http://127.0.0.1:YOUR_APP_PORT")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("\nNote: other devices on your network can open this and read your code.")
    print("\nPress Ctrl+C to stop.")
    sys.stdout.flush()

    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


def graph_cmd(argv):
    p = argparse.ArgumentParser(prog="code-mapper graph",
                                description="Print the diagram's shapes and arrows as JSON.")
    p.add_argument("root", nargs="?", default=".")
    p.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    p.add_argument("--config", metavar="FILE")
    p.add_argument("--summary", action="store_true", help="a short summary instead of the JSON")
    args = p.parse_args(argv)
    root = os.path.abspath(args.root)
    cm = CodeMap(root, config=load_config(root, args.config), exclude=args.exclude)
    g = cm.graph()
    if args.summary:
        from collections import Counter
        print(f"{g['name']}: {len(cm.files.files)} files, {len(g['nodes'])} shapes, {len(g['edges'])} arrows")
        print("frameworks:", ", ".join(g["frameworks"]) or "none found")
        print("languages: ", ", ".join(g["languages"]) or "none found")
        for layer, n in Counter(x["layer"] for x in g["nodes"]).most_common():
            print(f"  {layer:8} {n}")
        for key, page in sorted(g["pages"].items()):
            if page["routes"]:
                print(f"  page {key}: {len(page['pieces'])} pieces, route {page['route']}")
        return 0
    json.dump(g, sys.stdout, indent=1, default=list)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
