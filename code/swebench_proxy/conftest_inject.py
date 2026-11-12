"""conftest.py injected into the repo's tests/ dir before grading.

Mirrors what tests/runtests.py setup() does (django's own test runner):
register ALWAYS_INSTALLED_APPS, then every tests/<dir> package that pytest
is collecting. Without this, pytest resolves test modules as top-level
('queries.models') and django raises "doesn't declare an explicit
app_label" at collection - the official SWE-bench harness sidesteps this
because it runs the repo's own runner which does this registration.
"""
import os
from pathlib import Path

import django
from django.apps import apps
from django.conf import settings

ALWAYS_INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sites",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.admin.apps.SimpleAdminConfig",
    "django.contrib.staticfiles",
]


def pytest_configure():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "test_sqlite")
    settings.INSTALLED_APPS = list(ALWAYS_INSTALLED_APPS)
    settings.ROOT_URLCONF = "urls"
    settings.STATIC_URL = "/static/"
    settings.TEMPLATES = [{
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [Path(__file__).parent / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": [
            "django.template.context_processors.debug",
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
        ]},
    }]
    django.setup()
    # register every collected tests/<dir> package as an app (mirrors
    # runtests.py's "Load all the test model apps" loop)
    here = Path(__file__).parent
    collected = set()
    # walk the file under test from the pytest args via the standard hook
    import sys
    for arg in list(sys.argv)[1:]:
        if arg.endswith(".py") and not arg.startswith("-"):
            p = Path(arg)
            if not p.is_absolute():
                p = here / arg
            if p.exists():
                rel = p.parent.relative_to(here)
                parts = rel.parts
                if parts and parts[0] not in ("__pycache__",):
                    # drop the file itself; keep the app chain
                    for i in range(1, len(parts) + 1):
                        collected.add(".".join(parts[:i]))
    for mod in sorted(collected):
        if (here / Path(*mod.split(".")) / "__init__.py").exists():
            settings.INSTALLED_APPS.append(mod)
    apps.set_available_apps = None  # noop guard, keep default behavior
