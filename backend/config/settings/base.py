"""Configurações comuns do ApFood (Django 5.2 LTS)."""

from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parents[2]  # .../backend
REPO_DIR = BASE_DIR.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    CORS_ALLOWED_ORIGINS=(list, []),
)
environ.Env.read_env(REPO_DIR / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env("DJANGO_DEBUG")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")

INSTALLED_APPS = [
    "daphne",  # runserver ASGI (WebSocket) — precisa vir antes de staticfiles
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    # terceiros
    "rest_framework",
    "rest_framework_simplejwt",
    "corsheaders",
    "django_filters",
    "channels",
    # ApFood
    "apps.core",
    "apps.lojas",
    "apps.contas",
    "apps.cardapio",
    "apps.clientes",
    "apps.caixa",
    "apps.pedidos",
    "apps.estoque",
    "apps.financeiro",
    "apps.salao",
    "apps.fiscal",
    "apps.compras",
    "apps.marketing",
    "apps.plataforma",
    "apps.integracoes",
    "apps.api",
    "apps.realtime",
    "apps.vitrine",  # cardápio digital público (Passo 4)
    "apps.painel",  # painel web: gestão e operação pelo navegador
]
# E-mail (recuperação de senha). Ex.: EMAIL_URL=smtp+tls://usuario:senha@smtp.gmail.com:587
# Sem EMAIL_URL, os e-mails só aparecem no log do container.
vars().update(env.email_url("EMAIL_URL", default="consolemail://"))
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="ApFood <nao-responda@apfood.app>")
PASSWORD_RESET_TIMEOUT = 60 * 60 * 2  # link vale 2 horas
LOGIN_URL = "/painel/entrar/"
LOGIN_REDIRECT_URL = "/painel/"
LOGOUT_REDIRECT_URL = "/painel/entrar/"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Banco ------------------------------------------------------------------
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"  # nossos models usam UUID explícito

# --- Autenticação -----------------------------------------------------------
AUTH_USER_MODEL = "contas.Usuario"
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 6}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

# --- API (DRF + JWT) --------------------------------------------------------
REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "apps.api.excecoes.tratar",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["apps.core.permissoes_api.UsuarioLiberado"],
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.ScopedRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"publico": "60/min", "publico_pedido": "20/hour", "grupo": "240/min"},
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
    "PAGE_SIZE": 100,
}
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=12),  # um turno de caixa
    "REFRESH_TOKEN_LIFETIME": timedelta(days=30),
    "ROTATE_REFRESH_TOKENS": True,
}
CORS_ALLOWED_ORIGINS = env("CORS_ALLOWED_ORIGINS")

# --- Tempo real (Django Channels + Redis) -----------------------------------
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [env("REDIS_URL", default="redis://localhost:6379/0")]},
    }
}

# --- i18n -------------------------------------------------------------------
LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

# --- Arquivos ---------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

APFOOD = {
    "URL_PUBLICA": env("APFOOD_URL_PUBLICA", default="http://localhost:8000"),
    # APKs (app do cliente e app da empresa) publicados pela CI como "apps-v<versão>"
    "APPS_VERSAO": env("APFOOD_APPS_VERSAO", default="1.0.5"),
    "DEMO_SLUG": env("APFOOD_DEMO_SLUG", default="testehh"),
    # Push (Firebase): JSON da conta de serviço em base64. Vazio = sem push.
    "FCM_CREDENCIAIS": env("APFOOD_FCM_CREDENCIAIS", default=""),
    # IA para ler cardápio por foto/PDF (Claude API). Sem a chave: só pelo texto colado / PDF com texto.
    "IA_CHAVE": env("APFOOD_ANTHROPIC_KEY", default=""),
    "IA_MODELO": env("APFOOD_IA_MODELO", default="claude-sonnet-5-5"),
    # Atualização automática do PDV: versão publicada, link do .exe e SHA-256 (gerados pela CI)
    "PDV_VERSAO": env("APFOOD_PDV_VERSAO", default=""),
    "PDV_URL": env("APFOOD_PDV_URL", default=""),
    "PDV_SHA256": env("APFOOD_PDV_SHA256", default=""),
    "PDV_OBRIGATORIA_ATE": env("APFOOD_PDV_OBRIGATORIA_ATE", default=""),  # versões abaixo desta: atualizar já
}
# Dados de quem presta o serviço (aparecem nos Termos de uso e na Política de privacidade)
APFOOD_LEGAL = {
    "RAZAO_SOCIAL": env("APFOOD_LEGAL_RAZAO_SOCIAL", default=""),
    "CNPJ": env("APFOOD_LEGAL_CNPJ", default=""),
    "EMAIL": env("APFOOD_LEGAL_EMAIL", default=""),  # contato e encarregado de dados (LGPD)
    "CIDADE_FORO": env("APFOOD_LEGAL_CIDADE_FORO", default=""),  # ex.: "Recife/PE"
    "ATUALIZADO_EM": env("APFOOD_LEGAL_ATUALIZADO_EM", default="16/11/2026"),
}
APFOOD_CHAVE_CRIPTO = env("APFOOD_CHAVE_CRIPTO", default="")  # manage.py gerar_chave_cripto
APFOOD_IFOOD_CLIENT_ID = env("APFOOD_IFOOD_CLIENT_ID", default="")
APFOOD_IFOOD_CLIENT_SECRET = env("APFOOD_IFOOD_CLIENT_SECRET", default="")
APFOOD_MP_TOKEN_PLATAFORMA = env("APFOOD_MP_TOKEN_PLATAFORMA", default="")  # cobrança das empresas
# WhatsApp próprio (Evolution API): cada loja conecta o número lendo o QR Code no painel
APFOOD_WHATSAPP = {
    "URL": env("APFOOD_WHATSAPP_URL", default=""),
    "CHAVE": env("APFOOD_WHATSAPP_CHAVE", default=""),
    # endereço do web visto pelo servidor de WhatsApp (rede interna); vazio = URL pública
    "WEBHOOK_BASE": env("APFOOD_WHATSAPP_WEBHOOK_BASE", default=""),
}
APFOOD_DIAS_TOLERANCIA = env.int("APFOOD_DIAS_TOLERANCIA", default=10)
