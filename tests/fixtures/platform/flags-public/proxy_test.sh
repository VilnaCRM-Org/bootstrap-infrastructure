# Tests the proxy before the flag relay in its own pinned image (make test-platform-tenancy):
# only an evaluation of a listed origin may pass, and never with a field that chooses a variant.
set -eu

nginx -e stderr -c /test/upstream.conf
nginx -e stderr -c /etc/flags-public/nginx.conf

readonly page="https://app.example.com" evaluate=/ofrep/v1/evaluate/flags
readonly question='{"context":{"targetingKey":"3b3b"}}'

# ask <method> <path> <origin> <body> [<header>]: prints the whole answer. The connection stays
# open for a moment, because nginx drops a request whose client has gone.
ask() {
  {
    printf '%s %s HTTP/1.0\r\nHost: test\r\nOrigin: %s\r\nContent-Length: %s\r\n' "$1" "$2" "$3" "${#4}"
    printf 'Cookie: session=1\r\nAuthorization: secret\r\nCF-Connecting-IP: %s\r\n\r\n%s' "${5:-192.0.2.1}" "$4"
    sleep 0.3
  } | nc 127.0.0.1 8080 | tr -d '\r'
}

fail() {
  echo "FAIL $1: $2"
  exit 1
}

# expect <name> <answer> <text that must be in it>...
expect() {
  name="$1" answer="$2"
  shift 2
  for text in "$@"; do
    case "${answer}" in
      *"${text}"*) ;;
      *) fail "${name}" "no '${text}' in: ${answer}" ;;
    esac
  done
  echo "ok ${name}"
}

# refuse <name> <answer> <text that must not be in it>...
refuse() {
  name="$1" answer="$2"
  shift 2
  for text in "$@"; do
    case "${answer}" in *"${text}"*) fail "${name}" "'${text}' in: ${answer}" ;; esac
  done
}

number=0
# Every question is of another visitor, so that only the flood below meets the limit.
status() {
  number=$((number + 1))
  answer="$(ask "$2" "$3" "$4" "$5" "192.0.2.${number}")"
  expect "$1" "${answer}" "HTTP/1.1 $6 "
}

for path in "${evaluate}" "${evaluate}/website.hero"; do
  status "a listed page evaluates ${path}" POST "${path}" "${page}" "${question}" 200
  expect "the relay gets only the question" "${answer}" \
    "path[${path}] body[${question}] cookie[] login[] visitor[]" \
    "Access-Control-Allow-Origin: ${page}" "Vary: Origin" "Cache-Control: no-store"
  refuse "the headers of the relay" "${answer}" "Origin: *" "Set-Cookie" "Gofeatureflag"
done

for origin in https://evil.example https://app.example.com.evil.example http://app.example.com null ""; do
  status "the origin '${origin}' is refused" POST "${evaluate}" "${origin}" "${question}" 403
  refuse "the origin '${origin}'" "${answer}" Access-Control "path["
  status "the browser of '${origin}' gets no permission" OPTIONS "${evaluate}" "${origin}" "" 403
  refuse "the origin '${origin}'" "${answer}" Access-Control
done

status "the browser of a listed page gets permission" OPTIONS "${evaluate}" "${page}" "" 204
expect "the permission" "${answer}" "Allow-Origin: ${page}" "Allow-Methods: POST" \
  "Allow-Headers: content-type, if-none-match" "Max-Age: 600"
refuse "the permission" "${answer}" Allow-Credentials

for path in / /v1/flag/configuration /v1/data/collector /v1/feature/x/eval /ofrep/v1/configuration \
  /info /ofrep/v1/evaluate "${evaluate}/" "${evaluate}/a/b" "${evaluate}/.." "${evaluate}/x%0a" \
  "${evaluate}/../../../../v1/flag/configuration" "${evaluate}/%2e%2e/%2e%2e/%2e%2e/%2e%2e/info"; do
  status "no way to ${path}" POST "${path}" "${page}" "${question}" 404
done
# The relay gets the path that was checked, never the one that was sent.
status "a detour" POST "/info/..${evaluate}?a=b" "${page}" "${question}" 200
expect "a detour reaches the checked path" "${answer}" "path[${evaluate}]"

for method in GET PUT DELETE; do
  status "${method} is no evaluation" "${method}" "${evaluate}" "${page}" "" 405
done

for field in '"qa":true' '"qa-agents":"a=b"' '"gofeatureflag":{}' '"QA" : true' '"\u0071a":true'; do
  body="{\"context\":{\"targetingKey\":\"a\",${field}}}"
  status "the field ${field}" POST "${evaluate}" "${page}" "${body}" 200
  expect "the field ${field} does not reach the relay" "${answer}" "body[{}]"
done
long="$(printf '%09000d' 0)"
status "a long question" POST "${evaluate}" "${page}" "${long}" 413

status "an error of the relay" POST "${evaluate}/broken" "${page}" "${question}" 503
refuse "an error of the relay" "${answer}" internals

# One visitor asks without a pause; another one is not touched. With IPv6 the visitor takes
# another address of the same network for each question.
flood() {
  tries=0
  until ask POST "${evaluate}" "${page}" "${question}" "$1" | grep -q '^HTTP/1.1 429 '; do
    tries=$((tries + 1))
    if [ "${tries}" -ge 40 ]; then fail "a flood" "the limit never answered $1"; fi
    for part in 1 2 3 4 5 6 7 8 9 a; do
      ask POST "${evaluate}" "${page}" "${question}" "$1$2${2:+${tries}${part}}" > /dev/null &
    done
  done
  echo "ok a flood of $1"
}
flood 198.51.100.7 ""
flood 2001:db8:1:2:: 5:
flood 2001:db8:: 5:
status "another visitor in the flood" POST "${evaluate}" "${page}" "${question}" 200
answer="$(ask POST "${evaluate}" "${page}" "${question}" 2001:db8:1:3::1)"
expect "another network in the flood" "${answer}" "HTTP/1.1 200 "
