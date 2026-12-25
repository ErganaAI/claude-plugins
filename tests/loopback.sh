# Sourced by the shell suites that start a server of their own with tests/loopback.py's `serve`.

# loopback_wait <port file> <the server's pid>: sets `port` once the server listens. When the server ends first, or
# still does not listen after a minute, it says so on the standard error and returns 1. Not for a `$(...)`: only the
# shell that started the server sees it end.
loopback_wait() {
  loopback_n=0
  until [ -s "$1" ]; do
    if ! kill -0 "$2" 2>/dev/null && [ ! -s "$1" ]; then
      echo "FAIL the test's own server ended before it listened" >&2
      return 1
    fi
    if [ "$loopback_n" -ge 600 ]; then
      echo "FAIL the test's own server does not listen after a minute" >&2
      return 1
    fi
    sleep 0.1
    loopback_n=$((loopback_n + 1))
  done
  port=$(cat "$1")
}
