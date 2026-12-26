# One recursive target per kind: Pants still tracks each file and its imports on its own.
# `dependencies` below are only the ones no import statement shows.
python_sources(
    name="src",
    sources=["**/*.py"],
    overrides={
        "domain/skills/source.py": {"dependencies": [":skills"]},
        "domain/characters/configs.py": {"dependencies": [":characters"]},
        "infra/files/file_parser.py": {"dependencies": ["//src/infra/files/file_text.py:../../src"]},
        # zoneinfo reads the tzdata package without importing it.
        "shared/cron.py": {"dependencies": ["//3rdparty/python:reqs#tzdata"]},
        "domain/pr_reminders/limits.py": {"dependencies": ["//3rdparty/python:reqs#tzdata"]},
        "scheduler/app.py": {"dependencies": ["//3rdparty/python:reqs#tzdata"]},
    },
)

resources(name="skills", sources=["resources/skills/*.md"])
resources(name="characters", sources=["resources/characters/*.md"])
resources(name="migrations", sources=["infra/db/migrations/*.sql"])
