"""
Settings for the HarshPandya site.

Two environment variables matter on hosting:
  SITE_HOSTS   the domains of the live site, like "harshpandya.com,www.harshpandya.com"
  STORAGE_DIR  where uploads and the database are kept; the project folder if unset
Without SITE_HOSTS the site answers only on this computer.
"""
import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = Path(os.environ.get('STORAGE_DIR', BASE_DIR))
DATA_DIR = STORAGE_DIR / 'data'
DATA_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_ROOT = STORAGE_DIR / 'media'
MEDIA_ROOT.mkdir(exist_ok=True)
MEDIA_URL = '/media/'

# --- What the site accepts --------------------------------------------------

# Smallest long side accepted for uploads, in pixels. 3840 = 4K UHD.
# Vertical reels pass too: 2160 x 3840 has a long side of 3840.
MIN_LONG_SIDE = 1920

# Big files are sent in pieces of this size.
CHUNK_BYTES = 16 * 1024 * 1024

# Storage included in the hosting plan, in GB. Shown in the admin page. 0 = unknown.
STORAGE_GB = int(os.environ.get('STORAGE_GB', 0)) 

# --- Security ---------------------------------------------------------------


def secret_key():
    """Made on first start and kept with the site's data."""
    file = DATA_DIR / 'secret-key.txt'
    try:
        with open(file, 'x', opener=lambda path, flags: os.open(path, flags, 0o600)) as new:
            new.write(get_random_secret_key())
    except FileExistsError:
        pass
    return file.read_text()


SECRET_KEY = os.environ.get('SECRET_KEY') or secret_key()
DEBUG = os.environ.get('DEBUG') == '1'

LIVE_HOSTS = [host.strip() for host in os.environ.get('SITE_HOSTS', '').split(',') if host.strip()]
LIVE = bool(LIVE_HOSTS)
ALLOWED_HOSTS = LIVE_HOSTS or ['localhost', '127.0.0.1', '[::1]']
if LIVE:
    # A live site runs behind the hosting's own web server, which handles HTTPS.
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    CSRF_TRUSTED_ORIGINS = [f'https://{host}' for host in LIVE_HOSTS]
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True

SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = 'Strict'
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_FAILURE_VIEW = 'portfolio.api.csrf_failure'
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'SAMEORIGIN'
# Stills and film indexes are read whole. Films are streamed in pieces and never reach this.
DATA_UPLOAD_MAX_MEMORY_SIZE = 128 * 1024 * 1024

# --- Django -----------------------------------------------------------------

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.staticfiles',
    'portfolio',
]
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]
ROOT_URLCONF = 'harshpandya.urls'
WSGI_APPLICATION = 'harshpandya.wsgi.application'
TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'APP_DIRS': True,
    'OPTIONS': {'context_processors': ['django.template.context_processors.request', 'django.contrib.auth.context_processors.auth']},
}]
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': DATA_DIR / 'site.sqlite3',
        'OPTIONS': {'timeout': 20, 'transaction_mode': 'IMMEDIATE'},
    },
}
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LANGUAGE_CODE = 'en'
TIME_ZONE = 'Asia/Kolkata'
USE_TZ = True

# WhiteNoise serves the design files straight from the app, so there is no collectstatic step.
STATIC_URL = '/static/'
WHITENOISE_USE_FINDERS = True
WHITENOISE_MAX_AGE = 86400

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'WARNING'},
}
