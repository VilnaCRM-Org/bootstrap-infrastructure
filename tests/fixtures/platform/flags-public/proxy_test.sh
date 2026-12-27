# Tests the proxy before the flag relay in its own pinned image (make test-platform-tenancy):
# only an evaluation of a listed origin may pass, and never with a field that chooses a variant.
set -eu

nginx -e stderr -c /test/upstream.conf
nginx -e stderr -c /etc/flags-public/nginx.conf 2> /tmp/proxy.log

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
  cat /tmp/proxy.log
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

# raw <lines before the body>: a question whose Origin lines are given as they are.
raw() {
  number=$((number + 1))
  {
    printf 'POST %s HTTP/1.0\r\nHost: test\r\n%b' "${evaluate}" "$1"
    printf 'Content-Length: %s\r\nCF-Connecting-IP: 192.0.2.%s\r\n\r\n%s' "${#question}" "${number}" "${question}"
    sleep 0.3
  } | nc 127.0.0.1 8080 | tr -d '\r'
}
answer="$(raw "Origin: ${page}\r\n")"
expect "one listed Origin line" "${answer}" "HTTP/1.1 200 "
for lines in "" "Origin: ${page}\r\nOrigin: https://evil.example\r\n" "Origin: https://evil.example\r\nOrigin: ${page}\r\n"; do
  answer="$(raw "${lines}")"
  expect "the Origin lines '${lines}' are refused" "${answer}" "HTTP/1.1 403 "
  refuse "the Origin lines '${lines}'" "${answer}" Access-Control "path["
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
# crowd <name> <visitor>: right after a flood fifteen questions of another visitor all pass.
# With a limit that both share, the flood has just used it up.
crowd() {
  rm -f /tmp/crowd.*
  for part in 1 2 3 4 5 6 7 8 9 a b c d e f; do
    ask POST "${evaluate}" "${page}" "${question}" "$2" > "/tmp/crowd.${part}" &
    questions="${questions:-} $!"
  done
  # shellcheck disable=SC2086 # one word for each process
  wait ${questions}
  questions=""
  passed="$(grep -l '^HTTP/1.1 200 ' /tmp/crowd.* | wc -l)"
  if [ "${passed}" != 15 ]; then fail "$1" "only ${passed} of 15 questions passed"; fi
  echo "ok $1"
}
flood 198.51.100.7 ""
crowd "another visitor in the flood" 198.51.100.8
flood 2001:db8:1:2:: 5:
crowd "another network in the flood" 2001:db8:1:3::1
flood 2001:db8:: 5:
crowd "another short network in the flood" 2001:db9::1

# All visitors together: 900 visitors with one question each, in one connection.
visitor=0
while [ "${visitor}" -lt 900 ]; do
  visitor=$((visitor + 1))
  printf 'POST %s HTTP/1.1\r\nHost: test\r\nOrigin: %s\r\nContent-Length: %s\r\n' "${evaluate}" "${page}" "${#question}"
  printf 'CF-Connecting-IP: 203.0.%s.%s\r\n\r\n%s' "$((visitor / 250))" "$((visitor % 250))" "${question}"
done > /tmp/visitors
{ cat /tmp/visitors; sleep 5; } | nc 127.0.0.1 8080 > /tmp/answers
expect "the limit of all visitors" "$(grep -a -m1 '^HTTP/1.1 429 ' /tmp/answers || true)" "HTTP/1.1 429 "
expect "a part of all visitors passes" "$(grep -a -m1 '^HTTP/1.1 200 ' /tmp/answers || true)" "HTTP/1.1 200 "

# Neither the long question nor the floods above may write a line.
if [ -s /tmp/proxy.log ]; then fail "the log" "it is not empty"; fi
echo "ok the log stays empty"
