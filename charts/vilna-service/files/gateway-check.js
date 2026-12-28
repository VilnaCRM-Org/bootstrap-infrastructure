// Sends real requests through the API gateway to user-service (docs/gateway-check.md).
// It touches only the accounts that it creates, and prints only step names and statuses:
// the log of k6 is off (K6_LOG_OUTPUT), because its warnings hold whole addresses.
import { check, sleep } from 'k6';
import crypto from 'k6/crypto';
import encoding from 'k6/encoding';
import http from 'k6/http';
import { Counter } from 'k6/metrics';

const gateway = __ENV.CHECK_GATEWAY_URL;
const host = __ENV.CHECK_HOST;
const origin = __ENV.CHECK_ORIGIN;
const mails = __ENV.CHECK_MAIL_CATCHER_URL;
const foreignOrigin = 'https://foreign.example';
const waitSeconds = 60;
// More than any limit of a sign-in for one address, and few enough for a small cluster.
const limitRequests = 25;

const finished = new Counter('finished');

export const options = {
  scenarios: {
    check: { executor: 'shared-iterations', vus: 1, iterations: 1, maxDuration: '8m' },
  },
  maxRedirects: 0,
  userAgent: 'VilnaCRM-Gateway-Check/1.0',
  // A run that stops early fails no step by itself, so it must also reach its end.
  thresholds: { checks: ['rate==1'], finished: ['count==1'] },
};

// `detail` is a status or a fixed word, never a part of an answer.
function judge(step, ok, detail) {
  return check(null, { [ok ? step : `${step} (${detail})`]: () => ok });
}

function hex(bytes) {
  return [...new Uint8Array(bytes)].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

// A client address of the documentation range. Both services count a client by its /64.
function newAddress() {
  const part = hex(crypto.randomBytes(4));
  return `2001:db8:${part.slice(0, 4)}:${part.slice(4)}::1`;
}

const mainAddress = newAddress();

function send(method, path, body, headers = {}, address = mainAddress) {
  return http.request(method, `${gateway}${path}`, body === null ? null : JSON.stringify(body), {
    headers: {
      Host: host,
      Accept: 'application/json',
      // The gateway takes this header from the pod network only; at the edge Cloudflare sets it.
      'CF-Connecting-IP': address,
      ...(body === null ? {} : { 'Content-Type': 'application/json' }),
      ...headers,
    },
    redirects: 0,
    timeout: '15s',
  });
}

function member(answer, name) {
  try {
    return answer.json(name);
  } catch {
    return undefined;
  }
}

// The refusals of the gateway have a type below /problems/, those of user-service have not.
function byGateway(answer) {
  return String(member(answer, 'type') || '').startsWith('/problems/');
}

function until(ready) {
  // By the clock, because one request without an answer takes 15 seconds.
  const end = Date.now() + waitSeconds * 1000;
  let found = ready();
  while (!found && Date.now() < end) {
    sleep(1);
    found = ready();
  }
  return found || null;
}

// Tries again while the service has no answer or asks to wait.
function patient(request) {
  let answer = request();
  for (let turn = 1; turn < 4 && (answer.status === 0 || answer.status === 429 || answer.status >= 500); turn += 1) {
    sleep(5 * turn);
    answer = request();
  }
  return answer;
}

function mailedToken(email) {
  const found = http.get(`${mails}/api/v1/search?query=${encodeURIComponent(`to:"${email}"`)}`);
  for (const mail of (found.status === 200 && member(found, 'messages')) || []) {
    const text = http.get(`${mails}/api/v1/message/${mail.ID}`).body;
    const match = /confirm-email\?token=([A-Za-z0-9_-]+)/.exec(String(text));
    if (match) {
      return match[1];
    }
  }
  return null;
}

function signIn(account, address) {
  const body = { email: account.email, password: account.password };
  return send('POST', '/api/signin', body, {}, address);
}

function newAccount() {
  const secret = hex(crypto.randomBytes(12));
  // example.test is reserved, so no mail can reach a person.
  return { email: `gateway-check-${secret}@example.test`, password: `Aa1${hex(crypto.randomBytes(14))}` };
}

function open(account) {
  const created = send('POST', '/api/users', {
    email: account.email,
    initials: 'Gateway Check',
    password: account.password,
  });
  account.mayExist = created.status < 400 || created.status >= 500;
  if (!judge('sign-up', created.status === 201, created.status)) {
    return false;
  }
  return confirm(account) && enter(account);
}

function sendToken(token) {
  return send('PATCH', '/api/users/confirm', { token }, { 'Content-Type': 'application/merge-patch+json' });
}

function confirm(account) {
  const token = until(() => mailedToken(account.email));
  if (!judge('confirmation mail', token !== null, 'no mail')) {
    return false;
  }
  const done = sendToken(token);
  return judge('confirmation', done.status === 200, done.status);
}

// Takes the id and the login from the answer to a sign-in.
function entered(account, answer) {
  const token = member(answer, 'access_token');
  if (answer.status !== 200 || !token) {
    return false;
  }
  account.id = JSON.parse(encoding.b64decode(token.split('.')[1], 'rawurl', 's')).sub;
  account.login = { Authorization: `Bearer ${token}` };
  return true;
}

function enter(account) {
  const answer = signIn(account);
  return judge('sign-in', entered(account, answer), answer.status);
}

function publicRoutes() {
  // The network of a new pod can come some seconds after its container.
  until(() => send('GET', '/api/health', null).status === 204);
  const health = send('GET', '/api/health', null);
  if (!judge('health without a login', health.status === 204, health.status)) {
    return false;
  }
  const version = send('GET', '/version.json', null);
  judge('version without a login', version.status === 200 && String(version.body).startsWith('{'), version.status);
  return true;
}

function accounts(first, second) {
  if (!open(first) || !open(second)) {
    return;
  }
  // The role of a new user can come a moment after the account.
  let own = send('GET', `/api/users/${first.id}`, null, first.login);
  until(() => {
    own = own.status === 200 ? own : send('GET', `/api/users/${first.id}`, null, first.login);
    return own.status === 200;
  });
  judge('own account', own.status === 200 && member(own, 'id') === first.id, own.status);
  const other = send('GET', `/api/users/${second.id}`, null, first.login);
  // 404 would hide the account as well, but only 403 shows that the rule of the owner decided.
  judge('other account', other.status === 403 && !byGateway(other), byGateway(other) ? 'by the gateway' : other.status);
}

function closedPaths(account) {
  const anonymous = send('GET', `/api/users/${account.id || 'x'}`, null);
  judge('no login on a closed route', anonymous.status === 401, anonymous.status);
  // user-service answers 200 here, so a 404 comes from the gateway.
  const outside = send('GET', '/healthz', null);
  judge('path outside the list', outside.status === 404, outside.status);
  const method = send('DELETE', '/version.json', null);
  judge('method outside the list', [404, 405].includes(method.status), method.status);
}

function refusedProbe(step, answer) {
  const leak = /access_token|syntax error|sqlstate|postgres|root:/i.test(String(answer.body));
  const slow = answer.timings.duration > 10000;
  const refused = [400, 401, 403, 404, 422].includes(answer.status);
  judge(step, refused && !leak && !slow, leak ? 'leak' : slow ? 'slow' : answer.status);
}

function injections(account) {
  const login = account.login || {};
  const always = `' OR '1'='1' --`;
  refusedProbe('injection in a sign-in', send('POST', '/api/signin', { email: always, password: always }));
  const slow = encodeURIComponent(`x' OR pg_sleep(20) IS NULL --`);
  refusedProbe('injection in a path', send('GET', `/api/users/${slow}`, null, login));
  refusedProbe('path traversal', send('GET', '/api/users/..%2f..%2fhealthz', null, login));
}

function preflights() {
  const ask = (from) => send('OPTIONS', '/api/signin', null, {
    Origin: from,
    'Access-Control-Request-Method': 'POST',
    'Access-Control-Request-Headers': 'content-type',
  });
  const app = ask(origin);
  judge(
    'preflight of the app',
    [200, 204].includes(app.status) && app.headers['Access-Control-Allow-Origin'] === origin,
    app.status,
  );
  const foreign = ask(foreignOrigin);
  judge(
    'preflight of a foreign origin',
    foreign.status === 403 && !foreign.headers['Access-Control-Allow-Origin'],
    foreign.status,
  );
}

// A client address of its own reaches the limit, so the check blocks nobody: the load of a
// canary comes without an address and has another counter.
function limit() {
  const crowded = newAddress();
  const answers = [];
  while (answers.length < limitRequests && answers[answers.length - 1] !== 429) {
    answers.push(signIn(newAccount(), crowded).status);
  }
  const last = answers[answers.length - 1];
  judge('request limit', answers[0] === 401 && last === 429, last === 429 ? answers[0] : last);
  const other = signIn(newAccount(), newAddress());
  const health = send('GET', '/api/health', null);
  judge('request limit spares others', other.status === 401 && health.status === 204, other.status);
}

function remove(account) {
  if (!account.mayExist) {
    return true;
  }
  if (!account.login && !entered(account, patient(() => signIn(account)))) {
    // Perhaps the run stopped before the confirmation.
    const token = mailedToken(account.email);
    if (token) {
      sendToken(token);
    }
    if (!entered(account, patient(() => signIn(account)))) {
      return false;
    }
  }
  return patient(() => send('DELETE', `/api/users/${account.id}`, null, account.login)).status === 204;
}

export default function run() {
  const first = newAccount();
  const second = newAccount();
  try {
    // Without an answer from the gateway every other step would only wait.
    if (publicRoutes()) {
      accounts(first, second);
      closedPaths(first);
      injections(first);
      preflights();
      limit();
      finished.add(1);
    }
  } catch {
    judge('run to the end', false, 'an error in the script');
  } finally {
    const removed = [first, second].map(remove);
    judge('accounts removed', removed.every(Boolean), 'left behind');
  }
}

export function handleSummary(data) {
  const lines = data.root_group.checks.map((step) => `${step.fails ? 'FAIL' : 'pass'}  ${step.name}`);
  const whole = data.metrics.finished && data.metrics.finished.values.count === 1;
  return { stdout: `${lines.join('\n')}\n${whole ? 'finished' : 'FAIL  not finished'}\n` };
}
