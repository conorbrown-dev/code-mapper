# Code Mapper

A developer mode for any web app. Click **Dev mode** on a page and a side pane opens with:

- **Diagram:** a box for every piece of the page you're looking at, every function behind it, every script and every database table, each with its real, highlighted code inside. Arrows point from code to the code it uses, so reading left to right follows a click from the page, through the routes and helpers, down to the database.
- **Files & code:** a classic IDE view of the repo, with the folder tree on the left and the file on the right.

It was built for learning: open a real app, point at something on the page, and step through the code behind it one box at a time.

It needs nothing but Python 3.9 or newer. It reads your code and never changes it.

## Install

```
pipx install git+https://github.com/conorbrown-dev/code-mapper
```

`pip install git+https://github.com/conorbrown-dev/code-mapper` works too. Or skip installing and run a copy of this repo directly with `python path/to/code-mapper`.

## Run it

From the root of the app's repo:

**1. In front of your running app (any language)**

```
code-mapper --app 5000
```

Start your app as usual (here on port 5000), then open **http://127.0.0.1:7700** instead of the app's own address. Everything goes through to your app untouched, and each page comes back with a **Dev mode** button in the bottom-right corner (or press the <kbd>`</kbd> key). This works for Flask, FastAPI, Django, Express, Next.js, ASP.NET Core, Spring Boot or anything else that serves web pages, with no change to the app.

For a React app, point it at the dev server, such as `code-mapper --app 5173` for Vite or `code-mapper --app 3000` for Next.js. Live reload keeps working through Code Mapper.

For an ASP.NET Core app, point it at the app's https address, such as `code-mapper --app https://localhost:7001` (the address `dotnet run` prints). Using the https one matters, because apps that redirect http to https would otherwise send the browser past Code Mapper. The development certificate is accepted for `localhost` only.

For a Spring Boot app, start it with `./mvnw spring-boot:run` (or `./gradlew bootRun`), then run `code-mapper --app 8080`.

**2. Just the code, no app**

```
code-mapper
```

Open **http://127.0.0.1:7700** and pick a page from the list at the top left, or look at the whole app at once.

**3. Built into a Python app, so it's there whenever the app runs**

```python
# Flask
from code_mapper.wsgi import init_app
init_app(app)

# Django, in wsgi.py
from code_mapper.wsgi import CodeMapMiddleware
application = CodeMapMiddleware(get_wsgi_application(), root=BASE_DIR)
```

This shows your source code to anyone who can open the app, so only turn it on where that's fine, for example behind a setting:

```python
if os.getenv("CODE_MAPPER") == "1":
    init_app(app)
```

If the app sends a Content-Security-Policy header, allow scripts from `cdnjs.cloudflare.com` (for syntax highlighting) and your own site. The `--app` way removes that header for you.

### Options

| Command | What it does |
|---|---|
| `code-mapper path/to/repo` | read another folder (default: the current one) |
| `--app URL` | your running app: `5000`, `localhost:8000` or a full `http://...` address |
| `--port 7700` | the port Code Mapper listens on |
| `--open` | open it in your browser |
| `--exclude 'docs/*'` | leave files out (can be given more than once) |
| `--host 0.0.0.0` | let other devices on your network open it (they'll see your code) |
| `code-mapper graph --summary` | print what it found, without starting a server |
| `code-mapper graph > map.json` | the whole diagram as JSON |

## Using the pane

- **This page / Whole app** at the top left picks what the diagram shows. "This page" starts from the pieces of the page you're on and follows every arrow from there.
- **Point at the page**, then click anything on the page, to jump to the box with its code.
- **Click a box** to light up its arrows. The **Uses →** and **← Used by** buttons inside it step to the next box, and the trail along the top remembers your path so you can go back.
- **{ } View code** opens the box's file in the Files & code tab with its lines highlighted, and **Back to it in the diagram** returns.
- **⧉ Pop out** moves the pane into its own window, which follows the app window as you click around. Handy on a second screen.
- Drag the pane's left edge to resize it. Drag the diagram to move around, and use Ctrl + scroll (or the + and − buttons) to zoom.

A page can open the pane from its own code with `CodeMapper.toggle()`, and can put the Dev mode button somewhere other than the corner by marking an element with `data-codemap-toggle`.

## What it understands

| Language | What it finds |
|---|---|
| Python | functions, classes and the calls between them; Flask, FastAPI and Django routes; SQLAlchemy, SQLModel and Django models |
| JavaScript and TypeScript | functions, classes, imports, `fetch` and `axios` calls; Express and Next.js API routes; Prisma |
| React | components and which components each one draws; screens from React Router (`<Route>` tags, `createBrowserRouter` and `useRoutes`, nested layouts included) and Next.js page files (`app/**/page.tsx`, `pages/*.tsx`, with their layouts); `<Link>`, `navigate()` and `router.push()` between screens |
| C# and .NET | classes, methods and the calls between them, including through interfaces registered for dependency injection; ASP.NET Core controllers (attribute routes and `{controller}/{action}/{id?}`), minimal APIs (`MapGet`, `MapGroup`), Razor Pages with their `OnGet`/`OnPost` handlers, MVC views, layouts and partials, and tag helpers like `asp-action`; Blazor components and their `@page` screens; Entity Framework Core `DbSet`s as tables, and SQL in Dapper or ADO.NET calls |
| Java and Spring | classes, methods and the calls between them, including through interfaces with one implementation; Spring MVC and REST controllers (`@GetMapping`, `@RequestMapping` with a class prefix), JAX-RS `@Path` resources, views returned by name, `ModelAndView` and `redirect:`; JPA `@Entity` classes as tables (with `@Table`, `@Column` and `@JoinColumn`), Spring Data repositories and `@Query`, and SQL in `JdbcTemplate` calls. Plain getters and setters are left out so the diagram stays readable, and so are tests |
| HTML templates | Jinja, Django, Nunjucks, EJS, Handlebars, Razor (`.cshtml`), Thymeleaf (`th:href`, `th:action`, `th:replace`) and plain HTML, split into pieces (header, forms, tables, cards...) with links, forms and scripts traced to the code they reach |
| SQL | tables and columns from `CREATE TABLE` and `ALTER TABLE ... ADD COLUMN`, in `.sql` files or inside code; foreign keys; which functions read or write each table |
| Outside services | databases, email, web APIs, cloud storage, Stripe, OpenAI, Claude and more, found from imports |

### React apps

Each screen counts as a page, so **This page** shows the screen you're on, the layouts around it and every component and API call behind them. While the app runs, Code Mapper also reads React's own record of what it drew, so **Point at the page** lands on the exact component behind anything you click, and clicking a component's box outlines it on the page. That part needs the development build (`npm run dev`), because a production build shortens the component names.

It reads the code rather than running it. So anything decided only while the app runs, such as a function picked from a dictionary or an address built from pieces, may be missing an arrow.

## What it never shows

Only the repo's own source files are listed or served. It skips anything in `.gitignore`, `node_modules`, virtual environments, build folders and dot-folders, and any file that looks private: `.env` files, keys and certificates (`.pem`, `.key`, `id_rsa`), files named like `secret` or `credentials`, .NET settings files (`appsettings*.json`, `launchSettings.json`, `web.config`, publish profiles), Spring and Gradle settings files (`application*.properties`, `application*.yml`, `bootstrap*.yml`, `gradle.properties`, `settings.xml`), databases (`.db`, `.sqlite`) and logs. For environment variables it shows only their names, never their values. It never connects to your database: tables come from the code that creates them.

By default it listens only on `127.0.0.1`, so only your own computer can open it.

## Settings (optional)

Put a `code-mapper.json` at the repo root:

```json
{
  "name": "Rocket Report",
  "exclude": ["docs/*", "scripts/*"],
  "diagram_exclude": ["migrations/*"],
  "explain": {
    "app.py:home": "The front page. It loads every report and the totals for the cards at the top.",
    "table:reports": "One row per test report."
  }
}
```

- `exclude` leaves files out completely. `diagram_exclude` keeps them in the file tree but out of the diagram.
- `explain` replaces the text under a box's title. Name a box by `file:function` (such as `app.py:home`), by `file:title`, or by its id as `code-mapper graph` prints it.

## How it works

`code_mapper/files.py` decides which files can be seen. The readers (`lang_python.py`, `lang_js.py`, `lang_csharp.py`, `lang_java.py`, `lang_templates.py`, `lang_sql.py`) each add boxes, plus notes such as "this form submits to /products". `graph.py` turns those notes into arrows once every file has been read, and reads the repo again when a file changes. `server.py` serves the viewer (`web/code-mapper.js` and `.css`, plain JavaScript with no build step) and, with `--app`, passes everything else on to your app, adding the viewer to each HTML page. Syntax highlighting is [highlight.js](https://highlightjs.org/), loaded from a CDN when the pane opens.

Tests: `python -m unittest discover tests`

