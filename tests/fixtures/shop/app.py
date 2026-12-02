"""A tiny shop, used by Code Mapper's tests. It's only read, never run."""
import os
import sqlite3

from flask import Flask, redirect, render_template, request, url_for

app = Flask(__name__)
DB_PATH = os.environ.get("SHOP_DB", "shop.db")


def get_db():
    return sqlite3.connect(DB_PATH)


def list_products():
    """Every product, cheapest first."""
    with get_db() as db:
        return db.execute("SELECT id, name, price FROM products ORDER BY price").fetchall()


def add_product(name, price):
    with get_db() as db:
        db.execute("INSERT INTO products (name, price) VALUES (?, ?)", (name, price))


def format_price(price):
    return f"${price:,.2f}"


@app.route("/")
def home():
    products = [(p[0], p[1], format_price(p[2])) for p in list_products()]
    return render_template("home.html", products=products)


@app.post("/products")
def create_product():
    add_product(request.form["name"], float(request.form["price"]))
    return redirect(url_for("home"))
