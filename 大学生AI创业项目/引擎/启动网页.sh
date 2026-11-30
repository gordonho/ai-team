#!/bin/sh
cd "$(dirname "$0")"
exec .venv/bin/python web.py
