python_tests(
    name="tests",
    sources=["**/test_*.py"],
    overrides={
        # These read files by path, which dependency inference cannot see.
        ("domain/access_control/test_request_review.py", "domain/access_control/test_ticket_review.py"): {"dependencies": ["src:skills"]},
        "migrations/test_*.py": {"dependencies": ["src:migrations"]},
    },
)

python_test_utils(name="utils", sources=["**/conftest.py", "**/__init__.py", "support/**/*.py"])
