# Tests the proxy of the uptime page in its own pinned image (make test-platform-tenancy).
# Only a good answer may be kept by a browser or by Cloudflare. An error on the path of a
# script would otherwise reach every visitor for five minutes.
set -eu

nginx -e stderr -c /test/upstream.conf
nginx -e stderr -c /etc/uptime-page/nginx.conf

# Prints "<status> <Cache-Control>" of one path. The wget of the image hides the headers of
# an error. The connection stays open for a moment, because nginx drops a request whose
# client has gone.
ask() {
  { printf 'GET %s HTTP/1.0\r\nHost: test\r\n\r\n' "$1"; sleep 1; } |
    nc 127.0.0.1 "${2:-8080}" | tr -d '\r' |
    awk '/^$/ { exit } NR == 1 { code = $2 } $1 == "Cache-Control:" { $1 = ""; cache = $0 }
         END { print code cache }'
}

expect() {
  got="$(ask "$1" "${3:-8080}")"
  if [ "${got}" != "$2" ]; then
    echo "FAIL $1: got '${got}', expected '$2'"
    exit 1
  fi
  echo "ok $1: ${got}"
}

expect / "200 no-store"
expect /js/app.js "200 public, max-age=300"
expect /js/missing.js "404 no-store"
expect /js/broken.js "503 no-store"
expect /api/v1/endpoints/x/health/badge.svg "200 no-store"

# The page is under vilnacrm.com: no cookie of that domain reaches Gatus, and none comes back.
cookies="$({ printf 'GET /cookie HTTP/1.0\r\nHost: test\r\nCookie: session=1\r\n\r\n'; sleep 1; } |
  nc 127.0.0.1 8080)"
case "${cookies}" in
  *Set-Cookie* | *session* | *own=*) echo "FAIL /cookie: a cookie passed"; exit 1 ;;
  *'got[]'*) echo "ok /cookie: no cookie passes" ;;
  *) echo "FAIL /cookie: no answer"; exit 1 ;;
esac

# A flood that goes on in the background until the limit has answered.
(while true; do wget -q -O /dev/null http://127.0.0.1:8080/ 2> /dev/null || true; done) &
flood=$!
tries=0
until got="$(ask /js/app.js)" && [ "${got%% *}" = 429 ]; do
  tries=$((tries + 1))
  if [ "${tries}" -ge 30 ]; then
    echo "FAIL: the limit never answered, the last answer was '${got}'"
    exit 1
  fi
done
if [ "${got}" != "429 no-store" ]; then
  echo "FAIL /js/app.js in a flood: got '${got}', expected '429 no-store'"
  exit 1
fi
echo "ok /js/app.js in a flood: ${got}"
expect /health 200 8082
kill "${flood}"
