import io
import json
import os
import pathlib
import py_compile
import sys
import tokenize

PY_FILES = ["engine.py", "post_bsky.py", "verify.py"]
REQUIRED_DOCS = ["docs/index.html", "docs/digest.html", "docs/data.json"]


def check_py_compile():
    for f in PY_FILES:
        if os.path.exists(f):
            py_compile.compile(f, doraise=True)


def check_zero_comments():
    for f in PY_FILES:
        if not os.path.exists(f):
            continue
        src = pathlib.Path(f).read_text(encoding="utf-8")
        comments = [
            t.string
            for t in tokenize.generate_tokens(io.StringIO(src).readline)
            if t.type == tokenize.COMMENT
        ]
        if comments:
            raise AssertionError(f"{f} contains comments: {comments[:3]}")


def check_docs():
    for p in REQUIRED_DOCS:
        if not os.path.exists(p) or os.path.getsize(p) == 0:
            raise AssertionError(f"Missing or empty: {p}")
    with open("docs/data.json", "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise AssertionError("docs/data.json must be a JSON list")


def main():
    check_py_compile()
    check_zero_comments()
    check_docs()
    print("VERIFY_PASS: py_compile + zero_comments + docs OK")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"VERIFY_FAIL: {exc}")
        sys.exit(1)
