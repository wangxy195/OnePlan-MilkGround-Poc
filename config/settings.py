from pathlib import Path
import os
BASE_DIR = Path(__file__).resolve().parent.parent
from secrets import token_urlsafe
SECRET_KEY = os.environ.get('POC_SECRET_KEY') or token_urlsafe(48)
if os.environ.get('POC_TEAM_PORT'):
    SESSION_COOKIE_NAME = 'oneplan_session_' + os.environ['POC_TEAM_PORT']
    CSRF_COOKIE_NAME = 'oneplan_csrf_' + os.environ['POC_TEAM_PORT']
DEBUG = False
ALLOWED_HOSTS = ['127.0.0.1','localhost','testserver']
ROOT_URLCONF='config.urls'
INSTALLED_APPS=[
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'poc',
    'platform_core',
]
MIDDLEWARE=[
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]
DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':os.environ.get('POC_DB_PATH',BASE_DIR/'poc.sqlite3'),'OPTIONS':{'timeout':10, 'transaction_mode':'IMMEDIATE'}}}
TEMPLATES=[{'BACKEND':'django.template.backends.django.DjangoTemplates','DIRS':[BASE_DIR/'templates'],'APP_DIRS':True,
    'OPTIONS':{'context_processors':[
        'django.template.context_processors.request',
        'django.contrib.messages.context_processors.messages',
        'platform_core.context_processors.platform_context',
    ]}}]
DEFAULT_AUTO_FIELD='django.db.models.BigAutoField'
LANGUAGE_CODE='zh-hans'
TIME_ZONE='Asia/Shanghai'
USE_TZ=True
SECURE_CONTENT_TYPE_NOSNIFF=True
SECURE_REFERRER_POLICY='same-origin'
MESSAGE_STORAGE='django.contrib.messages.storage.session.SessionStorage'
