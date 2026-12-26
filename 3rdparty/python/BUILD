# requirements.txt is exported from uv.lock by `make pants-lock`; do not edit it by hand.
# psycopg loads psycopg_binary without importing it, so everything that imports psycopg gets both.
python_requirements(
    name="reqs",
    source="requirements.txt",
    overrides={"psycopg": {"dependencies": ["//3rdparty/python:reqs#psycopg-binary"]}},
)
