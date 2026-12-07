#!/bin/sh
set -eu

if [ "$(id -u)" -eq 0 ]; then
    chown gymcraft:gymcraft /data
    chmod 0750 /data
    exec setpriv --reuid=gymcraft --regid=gymcraft --init-groups "$@"
fi

exec "$@"
