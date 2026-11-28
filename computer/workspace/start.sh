#!/bin/bash
set -e

install -d -o root -g root -m 1777 /tmp/.X11-unix
exec /opt/skala/supervisor.py
