"""نقطة دخول WSGI للإنتاج: gunicorn -c gunicorn.conf.py wsgi:app"""
from app import app  # noqa: F401
