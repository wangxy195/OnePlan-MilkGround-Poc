from pathlib import Path
import os
BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get('POC_SECRET_KEY','local-demo-only-not-for-network-deployment')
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
DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':os.environ.get('POC_DB_PATH',BASE_DIR/'poc.sqlite3'),'OPTIONS':{'timeout':10}}}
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
SECURE_REFERRER_POLICY='no-referrer'
MESSAGE_STORAGE='django.contrib.messages.storage.session.SessionStorage'
