// Asks the gateway of test for more than its limit for one address (docs/gateway-check.md,
// "The limit of the gateway itself"). scripts/gateway_limit.py starts it and judges the result.
import http from 'k6/http';
import exec from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';

// Fixed on purpose: no setting can point this load at another host.
const host = 'https://api.vilnacrmtest.com';
// The gateway counts this route and then refuses it, because no user is signed in. So
// user-service gets none of these requests.
const url = `${host}/api/users`;
const offered = 2600;
const login = __ENV.CF_ACCESS_TOKEN;

const kinds = [
  'passed', 'limited', 'cloudflare_limit', 'refused', 'login',
  'tunnel', 'edge', 'gateway', 'no_answer', 'foreign',
];
const all = Object.fromEntries(kinds.map((kind) => [kind, new Counter(`all_${kind}`)]));
const held = {
  passed: new Counter('hold_passed'),
  limited: new Counter('hold_limited'),
  at: new Trend('hold_at'),
  time: new Trend('hold_time'),
};
const startTime = new Trend('start_time');

const arrivals = { executor: 'ramping-arrival-rate', timeUnit: '1s', gracefulStop: '3s' };
const users = { preAllocatedVUs: 400, maxVUs: 800 };
export const options = {
  scenarios: {
    start: {
      ...arrivals, ...users, exec: 'start', startRate: 100,
      stages: [{ duration: '5s', target: 100 }],
    },
    // The last 5 seconds use up the burst that the gateway allows.
    ramp: {
      ...arrivals, ...users, exec: 'ramp', startTime: '5s', startRate: 100,
      stages: [{ duration: '10s', target: offered }, { duration: '5s', target: offered }],
    },
    hold: {
      ...arrivals, ...users, exec: 'hold', startTime: '20s', startRate: offered,
      stages: [{ duration: '20s', target: offered }],
    },
  },
  maxRedirects: 0,
  setupTimeout: '12s',
  summaryTrendStats: ['min', 'max', 'p(95)'],
  userAgent: 'VilnaCRM-Gateway-Limit/1.0',
};

// The gateway refuses with a problem document. Cloudflare can send one too, and names itself in it.
function byGateway(answer) {
  const problem = String(answer.headers['Content-Type']).startsWith('application/problem+json');
  return problem && !/cloudflare/i.test(String(answer.body));
}

function kindOf(answer) {
  const status = answer.status;
  if (status === 0) {
    return 'no_answer';
  }
  if (!answer.headers['Cf-Ray']) {
    return 'foreign';
  }
  if (byGateway(answer)) {
    if (status === 429 && String(answer.body).includes('/problems/rate_limited')) {
      return 'limited';
    }
    return status === 401 ? 'passed' : 'gateway';
  }
  if (status === 429) {
    return 'cloudflare_limit';
  }
  if (status >= 520) {
    return 'tunnel';
  }
  if (status === 302 || status === 401) {
    return 'login';
  }
  return status === 403 ? 'refused' : 'edge';
}

function ask() {
  const headers = { Accept: 'application/json', 'Cache-Control': 'no-cache', 'cf-access-token': login };
  const answer = http.get(url, { headers, timeout: '10s' });
  const kind = kindOf(answer);
  all[kind].add(1);
  if (kind !== 'passed' && kind !== 'limited') {
    exec.test.abort();
  }
  return { kind, time: answer.timings.duration };
}

// One request before the load: without the expected answer there is none.
export function setup() {
  ask();
}

export function start() {
  startTime.add(ask().time);
}

export function ramp() {
  ask();
}

export function hold() {
  const { kind, time } = ask();
  if (held[kind]) {
    held[kind].add(1);
    held.at.add(Date.now());
    held.time.add(time);
  }
}

export function handleSummary(data) {
  const value = (name, field) => (data.metrics[name] ? data.metrics[name].values[field] : 0);
  const result = {
    offered,
    elapsed: data.state.testRunDurationMs / 1000,
    all: Object.fromEntries(kinds.map((kind) => [kind, value(`all_${kind}`, 'count')])),
    passed: value('hold_passed', 'count'),
    limited: value('hold_limited', 'count'),
    seconds: (value('hold_at', 'max') - value('hold_at', 'min')) / 1000,
    p95: value('hold_time', 'p(95)'),
    startP95: value('start_time', 'p(95)'),
    notSent: value('dropped_iterations', 'count'),
  };
  return { stdout: JSON.stringify(result) };
}
