"""Settings module the injected grader uses: auto-registers every tests/*
package as an app BEFORE django.setup(), mirroring runtests.py.

Written as tests/_bsettings.py in the repo; imported as `_bsettings`
because pytest runs from inside tests/ (cwd on sys.path).
"""
import os
from pathlib import Path

BASE = Path(__file__).parent

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sites",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.admin.apps.SimpleAdminConfig",
    "django.contrib.staticfiles",
]
# targeted registration: the grader tells us which app labels the test files
# live in (BOOSTAR_TEST_APPS=queries,model_fields,...); registering the whole
# tree pulls in deliberate breakage packages (validation, import_error_package)
_requested = os.environ.get("BOOSTAR_TEST_APPS", "").split(",")
for name in filter(None, _requested):
    INSTALLED_APPS.append(name.strip())

DATABASES = {
    "default": {"ENGINE": "django.db.backends.sqlite3"},
    "other": {"ENGINE": "django.db.backends.sqlite3"},
}
SECRET_KEY = "django_tests_secret_key"
ROOT_URLCONF = "urls"
STATIC_URL = "/static/"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [str(BASE / "templates")],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.debug",
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
USE_TZ = False
