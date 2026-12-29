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

// The app reads and deletes accounts over GraphQL, because the gateway asks no role there.
function graphql(query, variables, account, address) {
  return send('POST', '/api/graphql', { query, variables }, (account && account.login) || {}, address);
}

function iri(id) {
  return `/api/users/${id}`;
}

function readAccount(id, account) {
  return graphql('query($id: ID!) { user(id: $id) { id } }', { id: iri(id) }, account);
}

// GraphQL answers 200 and has the status of a refusal in the error. No error: undefined. It
// gets printed, so of the answer only a whole number may come back.
function refusal(answer) {
  if (answer.status !== 200) {
    return answer.status;
  }
  if (member(answer, 'errors') === undefined) {
    return undefined;
  }
  const status = member(answer, 'errors.0.extensions.status');
  return Number.isInteger(status) ? status : 'an error without a status';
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

// A new user has no role. So the gateway passes on only the calls that user-service judges
// alone: GraphQL, the photo and the sign-out.
function accounts(first, second) {
  if (!open(first) || !open(second)) {
    return;
  }
  const own = readAccount(first.id, first);
  judge('own account', member(own, 'data.user.id') === iri(first.id), refusal(own) || own.status);
  const other = readAccount(second.id, first);
  judge('other account', refusal(other) === 403 && !byGateway(other), refusal(other) || other.status);

  const photo = send('DELETE', `${iri(first.id)}/avatar`, null, first.login);
  judge('photo of the own account', photo.status === 204, photo.status);
  const foreign = [
    send('DELETE', `${iri(second.id)}/avatar`, null, first.login),
    upload(`${iri(second.id)}/avatar`, first.login),
  ];
  judge(
    'photo of the other account',
    foreign.every((answer) => answer.status === 403 && !byGateway(answer)),
    foreign.map((answer) => (byGateway(answer) ? 'by the gateway' : answer.status)).join(', '),
  );
  const rest = [iri(first.id), '/api/users', '/api/passkeys'].map((path) => send('GET', path, null, first.login));
  judge(
    'REST routes without a role',
    rest.every((answer) => answer.status === 403 && byGateway(answer)),
    rest.map((answer) => answer.status).join(', '),
  );
  signOut(second);
}

// Never stores a photo: it goes only to an account that must refuse it.
function upload(path, login) {
  return http.post(`${gateway}${path}`, { avatar: http.file('no photo', 'photo.png', 'image/png') }, {
    headers: { Host: host, Accept: 'application/json', 'CF-Connecting-IP': mainAddress, ...login },
    redirects: 0,
    timeout: '15s',
  });
}

function signOut(account) {
  const done = send('POST', '/api/signout', {}, account.login);
  judge('sign-out', done.status === 204, done.status);
  const after = [
    refusal(readAccount(account.id, account)),
    send('DELETE', `${iri(account.id)}/avatar`, null, account.login).status,
  ];
  judge('old token after the sign-out', after.every((status) => status === 401), after.join(', '));
  if (done.status === 204) {
    // The removal signs in again.
    account.login = undefined;
  }
}

function closedPaths(account) {
  const anonymous = send('GET', iri(account.id || 'x'), null);
  judge('no login on a closed route', anonymous.status === 401, anonymous.status);
  // The gateway passes these on without a login, so user-service must refuse them.
  const photo = send('DELETE', `${iri(account.id || 'x')}/avatar`, null);
  const out = send('POST', '/api/signout', {});
  judge(
    'no login on a route without a role',
    photo.status === 401 && out.status === 401,
    `${photo.status}, ${out.status}`,
  );
  // user-service answers 200 here, so a 404 comes from the gateway.
  const outside = send('GET', '/healthz', null);
  judge('path outside the list', outside.status === 404, outside.status);
  const method = send('DELETE', '/version.json', null);
  // And user-service 405, so this 404 as well.
  judge('method outside the list', method.status === 404, method.status);
}

function leaks(answer) {
  return /access_token|syntax error|sqlstate|postgres|root:/i.test(String(answer.body));
}

function refusedProbe(step, answer) {
  const leak = leaks(answer);
  const slow = answer.timings.duration > 10000;
  const refused = [400, 401, 403, 404, 422].includes(answer.status);
  judge(step, refused && !leak && !slow, leak ? 'leak' : slow ? 'slow' : answer.status);
}

function injections(account) {
  const login = account.login || {};
  const always = `' OR '1'='1' --`;
  refusedProbe('injection in a sign-in', send('POST', '/api/signin', { email: always, password: always }));
  // These paths reach user-service, because the gateway asks no role for the photo.
  const slow = `x' OR pg_sleep(20) IS NULL --`;
  const path = `${iri(encodeURIComponent(slow))}/avatar`;
  refusedProbe('injection in a path', send('DELETE', path, null, login));
  refusedProbe('path traversal', send('DELETE', '/api/users/..%2f..%2fhealthz/avatar', null, login));
  const query = readAccount(slow, account);
  // Without an error the answer must say that there is no such account. A 500, or an error
  // without a status, can be broken SQL.
  const status = refusal(query);
  const refused = status === undefined
    ? member(query, 'data.user') === null
    : [400, 401, 403, 404, 422].includes(status);
  const harmless = refused && query.status === 200 && !member(query, 'data.user') && !leaks(query);
  judge('injection in GraphQL', harmless && query.timings.duration < 10000, status || query.status);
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
  // Any answer but the expected 401 ends the loop, so that a hanging sign-in leaves time to
  // remove the accounts.
  do {
    answers.push(signIn(newAccount(), crowded).status);
  } while (answers.length < limitRequests && answers[answers.length - 1] === 401);
  const last = answers[answers.length - 1];
  judge('request limit', answers[0] === 401 && last === 429, last === 429 ? answers[0] : last);
  const other = signIn(newAccount(), newAddress());
  const health = send('GET', '/api/health', null);
  judge('request limit spares others', other.status === 401 && health.status === 204, other.status);
}

function deleted(account) {
  const mutation = 'mutation($id: ID!) { deleteUser(input: { id: $id }) { user { id } } }';
  const answer = patient(() => graphql(mutation, { id: iri(account.id) }, account));
  return answer.status === 200 && !member(answer, 'errors') && Boolean(member(answer, 'data.deleteUser'));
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
  if (deleted(account)) {
    return true;
  }
  // The answer to a removal can get lost; then the sign-in shows that the account is gone. Or
  // the answer to the sign-out did, and the old login no longer works, but a new one does.
  const again = patient(() => signIn(account));
  return entered(account, again) ? deleted(account) : again.status === 401;
}

export default function run() {
  const first = newAccount();
  const second = newAccount();
  let whole = false;
  try {
    // Without an answer from the gateway every other step would only wait.
    if (publicRoutes()) {
      accounts(first, second);
      closedPaths(first);
      injections(first);
      preflights();
      limit();
      whole = true;
    }
  } catch {
    judge('run to the end', false, 'an error in the script');
  } finally {
    const removed = [first, second].map(remove);
    judge('accounts removed', removed.every(Boolean), 'left behind');
    // Last, so that a run that is cut off during the removal fails too.
    finished.add(whole ? 1 : 0);
  }
}

export function handleSummary(data) {
  const lines = data.root_group.checks.map((step) => `${step.fails ? 'FAIL' : 'pass'}  ${step.name}`);
  const whole = data.metrics.finished && data.metrics.finished.values.count === 1;
  return { stdout: `${lines.join('\n')}\n${whole ? 'finished' : 'FAIL  not finished'}\n` };
}
