"""Things outside the app's own code that it talks to: the database server,
other websites, email, cloud services. Spotted from which libraries a file
imports. Each becomes one shape in the last column of the diagram."""

# id: (title, verb, explanation)
EXTERNALS = {
    "db":     ("The database", "connects to",
               "The database server or file where the tables live. The app opens a connection, sends SQL "
               "(or uses a library that writes the SQL for it) and gets rows back."),
    "web":    ("Other websites and APIs", "calls out to",
               "Requests that leave this app over the internet to another service, the same way a browser "
               "loads a page, but done by code."),
    "email":  ("Email", "sends email with", "Sending email through a mail server or an email service."),
    "aws":    ("Amazon Web Services", "uses", "Amazon's cloud: file storage, queues and other services."),
    "azure":  ("Microsoft Azure", "uses", "Microsoft's cloud services."),
    "gcp":    ("Google Cloud", "uses", "Google's cloud services."),
    "m365":   ("Microsoft 365 / SharePoint", "uses", "Microsoft's sign-in and file services (SharePoint, OneDrive)."),
    "stripe": ("Stripe payments", "charges through", "Stripe handles card payments so the app never stores card numbers."),
    "openai": ("OpenAI API", "asks", "An AI model run by OpenAI, reached over the internet."),
    "claude": ("Claude API", "asks", "An AI model run by Anthropic, reached over the internet."),
    "redis":  ("Redis", "uses", "A very fast in-memory store, often used for caches, queues and sessions."),
    "twilio": ("Twilio", "texts with", "Sends text messages and makes phone calls."),
    "mongo":  ("MongoDB", "stores in", "A document database: it stores JSON-like documents instead of table rows."),
    "files":  ("Files on disk", "reads and writes", "Files the app saves to or loads from the server's disk."),
    "env":    ("Settings from the environment", "reads",
               "Values the server is started with (environment variables), such as a database address or an "
               "API key. Code Mapper only lists their names. It never reads the values."),
}

# Python import prefix -> external id
PY_IMPORTS = {
    "sqlite3": "db", "psycopg": "db", "psycopg2": "db", "pymysql": "db", "MySQLdb": "db", "mysql": "db",
    "asyncpg": "db", "sqlalchemy": "db", "pyodbc": "db", "cx_Oracle": "db", "oracledb": "db", "duckdb": "db",
    "peewee": "db", "databases": "db",
    "requests": "web", "httpx": "web", "aiohttp": "web", "urllib.request": "web", "urllib3": "web",
    "smtplib": "email", "sendgrid": "email", "flask_mail": "email", "mailjet_rest": "email", "postmarker": "email",
    "boto3": "aws", "botocore": "aws", "azure": "azure", "google.cloud": "gcp",
    "msal": "m365", "office365": "m365", "O365": "m365",
    "stripe": "stripe", "openai": "openai", "anthropic": "claude", "redis": "redis", "twilio": "twilio",
    "pymongo": "mongo", "motor": "mongo", "mongoengine": "mongo",
}

# JavaScript package -> external id
JS_IMPORTS = {
    "pg": "db", "mysql": "db", "mysql2": "db", "sqlite3": "db", "better-sqlite3": "db", "knex": "db",
    "sequelize": "db", "typeorm": "db", "@prisma/client": "db", "drizzle-orm": "db", "postgres": "db",
    "@neondatabase/serverless": "db", "@vercel/postgres": "db", "kysely": "db",
    "axios": "web", "node-fetch": "web", "got": "web", "undici": "web",
    "nodemailer": "email", "@sendgrid/mail": "email", "resend": "email", "postmark": "email",
    "@aws-sdk": "aws", "aws-sdk": "aws", "@azure": "azure", "@google-cloud": "gcp",
    "stripe": "stripe", "openai": "openai", "@anthropic-ai/sdk": "claude",
    "redis": "redis", "ioredis": "redis", "twilio": "twilio", "mongoose": "mongo", "mongodb": "mongo",
}


def py_external(module):
    for prefix, ext in PY_IMPORTS.items():
        if module == prefix or module.startswith(prefix + "."):
            return ext
    return None


def js_external(package):
    for prefix, ext in JS_IMPORTS.items():
        if package == prefix or package.startswith(prefix + "/"):
            return ext
    return None


def ensure_node(builder, ext_id):
    nid = f"ext:{ext_id}"
    if nid not in builder.nodes:
        title, _verb, explain = EXTERNALS[ext_id]
        builder.add_node({"id": nid, "layer": "storage", "kind": "external", "name": ext_id,
                          "title": title, "explain": explain, "lang": "plaintext", "code": "",
                          "file": None, "start": None, "end": None, "details": set()})
    return nid


def link(builder, src, ext_id, detail=None):
    nid = ensure_node(builder, ext_id)
    if detail:
        builder.nodes[nid]["details"].add(detail)
    builder.edge(src, nid, EXTERNALS[ext_id][1])
