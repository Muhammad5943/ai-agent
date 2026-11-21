from flask import Flask

from catalog import get_category_names

app = Flask(__name__)


@app.get("/")
def index():
    return {"categories": get_category_names()}
