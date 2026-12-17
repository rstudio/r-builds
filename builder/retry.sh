#!/bin/sh
# Retry commands that reach flaky distro mirrors or external services such as GitHub during image builds and tests.
# Use retry <command> [args...] or retry sh -c '...' for a compound command.
# Try up to four times with waits of 10, 20 and 40 seconds between failed attempts.
# Exit with the status of the last attempt.
for delay in 10 20 40; do
    "$@" && exit 0
    printf '%s failed. Retrying in %ss.\n' "$1" "$delay" >&2
    sleep "$delay"
done
exec "$@"
