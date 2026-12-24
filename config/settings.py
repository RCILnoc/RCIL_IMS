"""
Django settings for the Railway Inventory Management System.
Supports SQLite for local development and PostgreSQL for production via .env.
"""

import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def _env_int(name: str, default: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


LOG_DIR = BASE_DIR / 'logs'
LOG_DIR.mkdir(exist_ok=True)

_DEFAULT_INSECURE_KEYS = {
    '',
    'django-insecure-change-me-for-production-railway-inventory',
    'change-this-to-a-secure-random-secret-key-in-production',
}

SECRET_KEY = os.getenv(
    'SECRET_KEY',
    'django-insecure-change-me-for-production-railway-inventory',
)

DEBUG = _env_bool('DEBUG', False)

if not DEBUG and SECRET_KEY.strip() in _DEFAULT_INSECURE_KEYS:
    raise ImproperlyConfigured(
        'SECRET_KEY must be set to a strong non-placeholder value when DEBUG is False.'
    )

ALLOWED_HOSTS = [
    h.strip()
    for h in os.getenv('ALLOWED_HOSTS', '127.0.0.1,localhost').split(',')
    if h.strip()
]

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv('CSRF_TRUSTED_ORIGINS', '').split(',')
    if origin.strip()
]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Railway Inventory Apps
    'divisions',
    'departments',
    'railway_lines',
    'accounts',
    'audit',
    'inventory',
    'outgoing',
    'inward',
    'returns',
    'transfers',
    'dashboard',
    'reports',
    'imports_exports',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'accounts.context_processors.system_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

DB_ENGINE = os.getenv('DB_ENGINE', 'sqlite3').lower()
DB_CONN_MAX_AGE = max(0, _env_int('DB_CONN_MAX_AGE', 600))
DB_CONN_HEALTH_CHECKS = _env_bool('DB_CONN_HEALTH_CHECKS', True)
DB_CONNECT_TIMEOUT = max(2, _env_int('DB_CONNECT_TIMEOUT', 10))
DB_STATEMENT_TIMEOUT_MS = max(0, _env_int('DB_STATEMENT_TIMEOUT_MS', 30000))
DB_SSLMODE = os.getenv('DB_SSLMODE', '').strip()

if DB_ENGINE == 'postgresql':
    pg_options = {
        'connect_timeout': DB_CONNECT_TIMEOUT,
    }
    if DB_STATEMENT_TIMEOUT_MS > 0:
        pg_options['options'] = f'-c statement_timeout={DB_STATEMENT_TIMEOUT_MS}'
    if DB_SSLMODE:
        pg_options['sslmode'] = DB_SSLMODE

    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.getenv('DB_NAME', 'railway_inventory'),
            'USER': os.getenv('DB_USER', 'rail_ims_app'),
            'PASSWORD': os.getenv('DB_PASSWORD', ''),
            'HOST': os.getenv('DB_HOST', '127.0.0.1'),
            'PORT': os.getenv('DB_PORT', '5432'),
            'CONN_MAX_AGE': DB_CONN_MAX_AGE,
            'CONN_HEALTH_CHECKS': DB_CONN_HEALTH_CHECKS,
            'OPTIONS': pg_options,
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / os.getenv('DB_NAME', 'db.sqlite3'),
            'OPTIONS': {
                'timeout': 20,
            },
        }
    }

AUTH_USER_MODEL = 'accounts.CustomUser'
LOGIN_URL = 'accounts:login'
LOGIN_REDIRECT_URL = 'dashboard:index'
LOGOUT_REDIRECT_URL = 'accounts:login'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = os.getenv('TIME_ZONE', 'Asia/Kolkata')
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
BACKUP_ROOT = Path(os.getenv('BACKUP_ROOT', str(BASE_DIR / 'backups')))
BACKUP_ENCRYPTION_KEY = os.getenv('BACKUP_ENCRYPTION_KEY', '').strip()
PG_BIN_DIR = os.getenv('PG_BIN_DIR', '').strip()
WAL_ARCHIVE_DIR = os.getenv('WAL_ARCHIVE_DIR', '').strip()

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Upload limits for large Excel files and supporting documents
MAX_UPLOAD_FILE_BYTES = max(1, _env_int('MAX_UPLOAD_FILE_MB', 20)) * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_FILE_BYTES
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_FILE_BYTES

# Cache backend: shared Redis when REDIS_URL is set, otherwise in-process LocMemCache
REDIS_URL = os.getenv('REDIS_URL', '').strip()
if REDIS_URL:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': REDIS_URL,
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'railway-inventory-cache',
        }
    }

# Authentication brute-force throttling
LOGIN_RATE_LIMIT_MAX_ATTEMPTS = max(3, _env_int('LOGIN_RATE_LIMIT_MAX_ATTEMPTS', 8))
LOGIN_RATE_LIMIT_WINDOW_SECONDS = max(60, _env_int('LOGIN_RATE_LIMIT_WINDOW_SECONDS', 300))

# Security & reverse proxy settings
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_HTTPONLY = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_COOKIE_AGE = 60 * 60 * 8  # 8 hours shift session
CSRF_COOKIE_SECURE = _env_bool('CSRF_COOKIE_SECURE', False)
SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', False)
SECURE_SSL_REDIRECT = _env_bool('SECURE_SSL_REDIRECT', False)
SECURE_HSTS_SECONDS = max(0, _env_int('SECURE_HSTS_SECONDS', 0))
SECURE_HSTS_INCLUDE_SUBDOMAINS = _env_bool('SECURE_HSTS_INCLUDE_SUBDOMAINS', False)
SECURE_HSTS_PRELOAD = _env_bool('SECURE_HSTS_PRELOAD', False)
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True

if _env_bool('BEHIND_REVERSE_PROXY', False):
    USE_X_FORWARDED_HOST = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} {name}: {message}',
            'style': '{',
        },
    },
    'handlers': {
        'file': {
            'level': 'WARNING',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOG_DIR / 'railway_inventory.log',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 3,
            'formatter': 'verbose',
        },
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'loggers': {
        'django': {
            'handlers': ['file', 'console'],
            'level': 'INFO',
            'propagate': True,
        },
        'railway_inventory': {
            'handlers': ['file', 'console'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}
