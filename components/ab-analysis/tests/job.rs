use std::{
    cell::{Cell, RefCell},
    collections::BTreeMap,
    fs,
    io::{BufRead, BufReader, Read, Write},
    net::TcpListener,
    path::PathBuf,
    sync::mpsc,
    thread,
    time::Duration,
};

use ab_analysis::{
    Result,
    analysis::{self, Outcome, Report},
    event, experiment,
    github::{GitHub, KillRequest, Platform, Post},
    http_agent,
    kafka::{Address, Kafka},
    metrics::{Metrics, Prometheus},
    source::{Batch, EventSource, JsonLines, Offsets},
};
use aws_lc_rs::{encoding::AsDer, rsa, signature::KeyPair};
use base64::{Engine, engine::general_purpose::STANDARD};
use jiff::Timestamp;
use rskafka::client::ClientBuilder;
use serde_json::{Value, json};

const EXAMPLE_HASH: &str = "1b541b2b994124e8407281afb618c6a5684eaade23db61d3ac33eb8a3637533b";
const BROKEN: &str = "broken";
const NO_ANSWER: &str = "no-answer";

/// A new directory for one test.
fn directory(name: &str) -> PathBuf {
    let path = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(name);
    let _ = fs::remove_dir_all(&path);
    fs::create_dir_all(&path).unwrap();
    path
}

fn registry(change: impl FnOnce(&mut Value)) -> Vec<experiment::Experiment> {
    let mut document = json!({
        "schemaVersion": 1, "generatedAt": "2027-01-11T00:00:00Z", "sources": {},
        "experiments": [{
            "key": "website.new-banner", "environment": "prod", "repository": "website",
            "owner": "@Kravalg", "state": "running", "control": "off",
            "variants": [{"name": "off", "header": {}, "qaContext": {}}, {"name": "blue"}],
            "startDate": "2027-01-11", "maximumDurationDays": 14, "endDate": "2027-01-25",
            "guardrails": [{"name": "error-rate", "query": "fine"}], "minimumSampleSize": 3
        }]
    });
    change(&mut document["experiments"][0]);
    experiment::parse(&document.to_string()).unwrap()
}

fn event(user: u32, variant: &str, change: impl FnOnce(&mut Value)) -> String {
    let hash = event::targeting_key_hash(b"salt", "website.new-banner", &user.to_string());
    let mut value = json!({
        "id": "0193f0a0-7c00-7000-8000-000000000001", "type": "flag.evaluated",
        "occurredAt": "2027-01-12T10:00:00Z",
        "data": {"flagKey": "website.new-banner", "variant": variant,
                 "targetingKeyHash": hash, "environment": "prod", "forced": false}
    });
    change(&mut value);
    value.to_string()
}

fn users(count: u32) -> Vec<String> {
    let both = |user| ["off", "blue"].map(|variant| event(user, variant, |_| {}));
    (0..count).flat_map(both).collect()
}

struct FakeMetrics(Cell<u32>);

impl Metrics for FakeMetrics {
    fn has_result(&self, query: &str) -> Result<bool> {
        self.0.set(self.0.get() + 1);
        match query {
            NO_ANSWER => Err("the metrics store is unreachable".to_owned()),
            _ => Ok(query == BROKEN),
        }
    }
}

#[derive(Default)]
struct FakePlatform {
    refuse: Cell<bool>,
    calls: RefCell<Vec<KillRequest>>,
    posts: RefCell<Vec<Post>>,
}

impl Platform for FakePlatform {
    fn kill(&self, request: &KillRequest) -> Result<()> {
        if self.refuse.get() {
            return Err("GitHub refused the dispatch (HTTP 403)".to_owned());
        }
        self.calls.borrow_mut().push(request.clone());
        Ok(())
    }

    fn post(&self, post: &Post) -> Result<()> {
        if self.refuse.get() {
            return Err("GitHub refused the issue (HTTP 403)".to_owned());
        }
        self.posts.borrow_mut().push(post.clone());
        Ok(())
    }
}

struct Job {
    folder: PathBuf,
    metrics: FakeMetrics,
    platform: FakePlatform,
}

impl Job {
    fn new(name: &str) -> Self {
        let folder = directory(name);
        Self { folder, metrics: FakeMetrics(Cell::new(0)), platform: FakePlatform::default() }
    }

    fn add(&self, lines: &[String]) {
        let mut file =
            fs::File::options().create(true).append(true).open(self.folder.join("events")).unwrap();
        lines.iter().for_each(|line| writeln!(file, "{line}").unwrap());
    }

    fn try_run(&self, now: &str, registry: Vec<experiment::Experiment>) -> Result<Report> {
        let mut source = JsonLines(self.folder.join("events"));
        self.run_from(now, registry, &mut source)
    }

    fn run_from(
        &self,
        now: &str,
        registry: Vec<experiment::Experiment>,
        source: &mut dyn EventSource,
    ) -> Result<Report> {
        let state = self.folder.join("state.json");
        analysis::run(now.parse().unwrap(), registry, &state, source, &self.metrics, &self.platform)
    }

    fn run(&self, now: &str, registry: Vec<experiment::Experiment>) -> Report {
        self.try_run(now, registry).unwrap()
    }

    fn kills(&self) -> usize {
        self.platform.calls.borrow().len()
    }
}

fn outcome(report: &Report) -> (Outcome, &str) {
    assert_eq!(report.experiments.len(), 1);
    (report.experiments[0].outcome, &report.experiments[0].reason)
}

fn guardrails(queries: &[&str]) -> impl FnOnce(&mut Value) {
    let list: Vec<Value> = (0..)
        .zip(queries)
        .map(|(number, query)| json!({"name": format!("guard-{number}"), "query": query}))
        .collect();
    move |experiment| experiment["guardrails"] = json!(list)
}

const DAY_2: &str = "2027-01-12T12:00:00Z";

#[test]
fn a_broken_guardrail_kills_the_experiment_once() {
    let job = Job::new("guardrail");
    job.add(&users(3));
    let rules = || registry(guardrails(&["fine", BROKEN]));
    let report = job.run(DAY_2, rules());
    assert_eq!(outcome(&report), (Outcome::KillRequested, "Broken guardrail: guard-1."));
    assert_eq!(report.experiments[0].kill.as_ref().unwrap().requested_at, DAY_2.parse().unwrap());
    assert_eq!(
        *job.platform.calls.borrow(),
        [KillRequest {
            repository: "website".to_owned(),
            experiment: "website.new-banner".to_owned(),
            environment: "prod".to_owned(),
            reason: "Broken guardrail: guard-1.".to_owned(),
        }]
    );
    let report = job.run("2027-01-12T12:05:00Z", rules());
    assert_eq!(outcome(&report), (Outcome::KillRequested, "Broken guardrail: guard-1."));
    job.run("2027-01-12T12:59:59Z", rules());
    assert_eq!(job.kills(), 1);
}

#[test]
fn a_kill_without_effect_is_requested_again_until_the_registry_shows_it() {
    let job = Job::new("no-effect");
    job.add(&users(3));
    // Two kills of one flag file at once: the workflow can lose the second one.
    let rules = || registry(guardrails(&[BROKEN]));
    for (hour, kills, errors) in [(12, 1, 0), (13, 2, 0), (14, 3, 0), (15, 4, 1)] {
        let report = job.run(&format!("2027-01-12T{hour}:00:00Z"), rules());
        assert_eq!(outcome(&report).0, Outcome::KillRequested);
        assert_eq!((job.kills(), report.errors.len()), (kills, errors), "{hour}");
    }
    // Between two requests the error stays, or no alert would ever see it.
    let report = job.run("2027-01-12T15:05:00Z", rules());
    assert_eq!((job.kills(), report.errors.len()), (4, 1));
    assert!(report.errors[0].contains("still in the registry after 3 kills"));
    assert!(job.run("2027-01-12T16:00:00Z", Vec::new()).experiments.is_empty());
    assert_eq!(job.kills(), 4);
}

/// tests/unit/test_experiments_registry.py compares the same file with the generator.
#[test]
fn the_registry_of_the_generator_is_understood_with_its_guardrails() {
    let text = include_str!("../../../tests/fixtures/experiments/experiments.json");
    let found = experiment::parse(text).unwrap();
    assert_eq!(found.len(), 1);
    assert!(!found[0].guardrails.is_empty());
    assert_eq!(found[0].sample(), 1000);
}

#[test]
fn a_healthy_experiment_runs_and_has_no_winner() {
    let job = Job::new("healthy");
    job.add(&users(3));
    job.add(&[event(1, "blue", |_| {})]);
    let report = job.run(DAY_2, registry(|_| {}));
    assert_eq!(outcome(&report), (Outcome::Running, "No guardrail is broken."));
    let text = serde_json::to_value(&report).unwrap();
    assert_eq!(
        text["experiments"][0]["variants"],
        json!([{"name": "off", "control": true, "evaluations": 3, "users": 3},
               {"name": "blue", "control": false, "evaluations": 4, "users": 3}])
    );
    assert!(!text.to_string().contains("winner"));
    assert_eq!(job.kills(), 0);
}

#[test]
fn the_maximum_duration_ends_the_experiment() {
    let job = Job::new("duration");
    job.add(&users(3));
    let last_day = job.run("2027-01-24T23:59:59Z", registry(|_| {}));
    assert_eq!(outcome(&last_day).0, Outcome::Running);
    // The registry still lists it, because the flag still serves the variant.
    let report = job.run("2027-01-25T00:00:00Z", registry(|_| {}));
    let reason = "The maximum duration of the experiment ended on 2027-01-25.";
    assert_eq!(outcome(&report), (Outcome::KillRequested, reason));
    assert_eq!(job.platform.calls.borrow()[0].reason, reason);
    job.run("2027-01-25T01:00:00Z", registry(|_| {}));
    assert_eq!(job.kills(), 2);
    assert!(job.run("2027-01-25T01:05:00Z", Vec::new()).experiments.is_empty());
}

#[test]
fn the_maximum_duration_needs_neither_events_nor_metrics() {
    struct Down;
    impl EventSource for Down {
        fn read(&mut self, _: &Offsets, _: usize) -> Result<Batch> {
            Err("the topic is unreachable".to_owned())
        }
    }
    let job = Job::new("duration-outage");
    let broken = || registry(guardrails(&[BROKEN]));
    let report = job.run_from(DAY_2, broken(), &mut Down).unwrap();
    assert_eq!(outcome(&report), (Outcome::Inconclusive, "The events could not be read."));
    assert_eq!((job.kills(), report.errors.len()), (0, 1));
    let report = job.run_from("2027-01-25T00:00:00Z", broken(), &mut Down).unwrap();
    assert_eq!(outcome(&report).0, Outcome::KillRequested);
    assert_eq!((job.kills(), job.metrics.0.get()), (1, 0));
}

#[test]
fn an_experiment_that_somebody_ended_is_forgotten() {
    let job = Job::new("gone");
    job.add(&users(3));
    job.run(DAY_2, registry(|_| {}));
    assert!(job.run("2027-01-13T00:00:00Z", Vec::new()).experiments.is_empty());
    assert!(job.run("2027-01-26T00:00:00Z", Vec::new()).experiments.is_empty());
    assert_eq!(job.kills(), 0);
}

#[test]
fn the_result_of_an_ended_experiment_is_posted_once() {
    let job = Job::new("result");
    job.add(&users(3));
    job.add(&[event(9, "blue", |e| e["data"]["forced"] = json!(true))]);
    job.run(DAY_2, registry(guardrails(&[BROKEN])));
    // GitHub is down when it ends, so the result waits.
    job.platform.refuse.set(true);
    let report = job.run("2027-01-12T13:00:00Z", Vec::new());
    let id = "prod/website.new-banner@2027-01-11";
    assert_eq!(report.errors, [format!("result of {id}: GitHub refused the issue (HTTP 403)")]);
    job.platform.refuse.set(false);
    assert!(job.run("2027-01-12T13:05:00Z", Vec::new()).errors.is_empty());
    job.run("2027-01-12T13:10:00Z", Vec::new());
    let posts = job.platform.posts.borrow();
    assert_eq!(posts.len(), 1);
    assert_eq!(posts[0].repository, "website");
    assert_eq!(
        posts[0].title,
        "Result of the experiment website.new-banner (prod, started 2027-01-11)"
    );
    for part in [
        "has ended. Broken guardrail: guard-0.",
        "Every variant had enough users. The minimum is 3",
        "| `off` (control) | 3 | 3 |\n| `blue` | 3 | 3 |\n",
        "not counted above: 1. This job names no winner: @Kravalg decides",
    ] {
        assert!(posts[0].body.contains(part), "{part}: {}", posts[0].body);
    }
}

#[test]
fn an_ended_experiment_with_few_users_is_inconclusive_and_one_without_any_is_silent() {
    let job = Job::new("result-few");
    job.add(&users(1));
    job.run(DAY_2, registry(|_| {}));
    job.run("2027-01-13T00:00:00Z", Vec::new());
    let body = job.platform.posts.borrow()[0].body.clone();
    assert!(body.contains("Somebody else ended it"), "{body}");
    assert!(body.contains("**Inconclusive:**"), "{body}");
    let job = Job::new("result-none");
    job.run(DAY_2, registry(|_| {}));
    // Also when its last day ended it.
    job.run("2027-01-25T00:00:00Z", registry(|_| {}));
    assert_eq!(job.kills(), 1);
    job.run("2027-01-25T01:00:00Z", Vec::new());
    assert!(job.platform.posts.borrow().is_empty());
}

#[test]
fn events_that_were_deleted_unread_are_an_error() {
    struct Short(bool);
    impl EventSource for Short {
        fn read(&mut self, _: &Offsets, _: usize) -> Result<Batch> {
            let lost = if std::mem::replace(&mut self.0, false) { 7 } else { 0 };
            Ok(Batch { next: [(0, 9)].into(), lost, ..Batch::default() })
        }
    }
    let job = Job::new("lost");
    let report = job.run_from(DAY_2, registry(|_| {}), &mut Short(true)).unwrap();
    assert_eq!(report.errors, ["7 events were deleted before they were read"]);
    let state = fs::read_to_string(job.folder.join("state.json")).unwrap();
    assert_eq!(serde_json::from_str::<Value>(&state).unwrap()["offsets"], json!({"0": 9}));
}

#[test]
fn no_data_or_too_few_users_never_kills() {
    let one_user = |variant: &str| (0..50).map(|_| event(1, variant, |_| {})).collect::<Vec<_>>();
    for (name, lines) in [
        ("empty", Vec::new()),
        ("few", users(2)),
        ("one-user", [one_user("off"), one_user("blue")].concat()),
        ("one-variant", (0..50).map(|user| event(user, "blue", |_| {})).collect()),
    ] {
        let job = Job::new(name);
        job.add(&lines);
        let report = job.run(DAY_2, registry(guardrails(&[BROKEN])));
        assert_eq!(outcome(&report).0, Outcome::Inconclusive, "{name}");
        assert!(!report.experiments[0].enough_data, "{name}");
        // The query is not even asked, so nobody can act on it.
        assert_eq!((job.kills(), job.metrics.0.get()), (0, 0), "{name}");
    }
    let job = Job::new("no-file");
    assert_eq!(outcome(&job.run(DAY_2, registry(|_| {}))).0, Outcome::Inconclusive);
}

#[test]
fn no_answer_and_no_query_are_inconclusive() {
    let job = Job::new("no-answer");
    job.add(&users(3));
    let report = job.run(DAY_2, registry(guardrails(&["fine", NO_ANSWER])));
    assert_eq!(outcome(&report), (Outcome::Inconclusive, "A guardrail query has no answer."));
    assert_eq!(report.errors.len(), 1);
    let report = job.run(
        DAY_2,
        registry(|item| {
            item.as_object_mut().unwrap().remove("guardrails");
        }),
    );
    assert_eq!(outcome(&report), (Outcome::Inconclusive, "The registry names no guardrail query."));
    assert_eq!(job.kills(), 0);
    let report = job.run(DAY_2, registry(guardrails(&[NO_ANSWER, BROKEN])));
    assert_eq!(outcome(&report).0, Outcome::KillRequested);
}

#[test]
fn without_a_number_in_the_registry_a_variant_needs_100_users() {
    let job = Job::new("default-sample");
    let rules = || {
        registry(|item| {
            item.as_object_mut().unwrap().remove("minimumSampleSize");
        })
    };
    job.add(&users(99));
    assert_eq!(outcome(&job.run(DAY_2, rules())).0, Outcome::Inconclusive);
    job.add(&users(100));
    assert_eq!(outcome(&job.run(DAY_2, rules())).0, Outcome::Running);
}

#[test]
fn invented_users_do_not_fill_the_memory() {
    let job = Job::new("many_users");
    let count = u32::try_from(experiment::MAX_USERS).unwrap() + 5;
    let lines = (0..count).map(|user| event(user, "blue", |_| {})).collect::<Vec<_>>();
    job.add(&lines);
    job.run("2027-01-13T10:00:00Z", registry(|_| {}));
    let state = ab_analysis::state::State::load(&job.folder.join("state.json")).unwrap();
    let blue = &state.experiments.values().next().unwrap().variants["blue"];
    assert_eq!(blue.users.len(), experiment::MAX_USERS);
    assert_eq!(blue.evaluations, u64::from(count));
    job.run("2027-01-14T10:00:00Z", Vec::new());
    assert!(job.platform.posts.borrow()[0].body.contains("| 50005 | 50000 or more |"));
}

#[test]
fn an_experiment_before_its_start_is_left_alone() {
    let job = Job::new("planned");
    job.add(&users(3));
    let report = job.run("2027-01-10T23:59:59Z", registry(guardrails(&[BROKEN])));
    assert_eq!(outcome(&report).0, Outcome::Planned);
    assert_eq!(job.kills(), 0);
}

#[test]
fn a_job_that_was_down_catches_up_and_does_not_kill_twice() {
    let job = Job::new("catch-up");
    let rules = || registry(guardrails(&[BROKEN]));
    job.add(&users(2));
    assert_eq!(outcome(&job.run(DAY_2, rules())).0, Outcome::Inconclusive);
    let missed = users(4);
    job.add(&missed);
    let report = job.run("2027-01-13T12:00:00Z", rules());
    assert_eq!(report.events.read, missed.len() as u64);
    assert_eq!(outcome(&report).0, Outcome::KillRequested);
    assert_eq!(report.experiments[0].variants[1].evaluations, 6);
    assert_eq!(report.experiments[0].variants[1].users, 4);
    let report = job.run("2027-01-13T12:05:00Z", rules());
    assert_eq!((report.events.read, job.kills()), (0, 1));
}

#[test]
fn a_failed_kill_is_reported_and_tried_again() {
    let job = Job::new("retry");
    job.add(&users(3));
    let rules = || registry(guardrails(&[BROKEN]));
    job.platform.refuse.set(true);
    let report = job.run(DAY_2, rules());
    assert_eq!(outcome(&report).0, Outcome::Inconclusive);
    assert!(report.experiments[0].kill.is_none());
    assert!(report.errors[0].contains("HTTP 403"), "{:?}", report.errors);
    job.platform.refuse.set(false);
    assert_eq!(outcome(&job.run(DAY_2, rules())).0, Outcome::KillRequested);
    assert_eq!(job.kills(), 1);
}

#[test]
fn forced_and_foreign_events_do_not_count() {
    let job = Job::new("excluded");
    let forced = |user| event(user, "blue", |e| e["data"]["forced"] = json!(true));
    job.add(&(0..50).map(forced).collect::<Vec<_>>());
    job.add(&[
        event(1, "blue", |e| e["data"]["environment"] = json!("test")),
        event(1, "blue", |e| e["data"]["flagKey"] = json!("website.other")),
        event(1, "red", |_| {}),
        event(1, "blue", |e| e["occurredAt"] = json!("2027-01-10T23:59:59Z")),
        event(1, "blue", |e| e["occurredAt"] = json!("2027-01-25T00:00:00Z")),
        event(1, "blue", |e| e["data"]["targetingKeyHash"] = json!("user@example.com")),
        "no json".to_owned(),
        event(1, "blue", |_| {}),
    ]);
    let report = job.run(DAY_2, registry(guardrails(&[BROKEN])));
    let expected =
        analysis::Events { read: 58, counted: 1, forced: 50, invalid: 2, ignored: 5, lost: 0 };
    assert_eq!(report.events, expected);
    assert_eq!(report.experiments[0].forced, 50);
    assert_eq!(report.experiments[0].variants[1].users, 1);
    assert_eq!((outcome(&report).0, job.kills()), (Outcome::Inconclusive, 0));
}

#[test]
fn the_same_key_with_a_new_start_is_a_new_experiment() {
    let job = Job::new("again");
    job.add(&users(3));
    job.run(DAY_2, registry(guardrails(&[BROKEN])));
    let next = registry(|item| {
        item["startDate"] = json!("2027-02-01");
        item["endDate"] = json!("2027-02-15");
    });
    let report = job.run("2027-02-02T00:00:00Z", next);
    assert_eq!(outcome(&report).0, Outcome::Inconclusive);
    assert!(report.experiments[0].kill.is_none());
}

#[test]
fn a_broken_state_stops_the_job() {
    let job = Job::new("state");
    for text in ["{", r#"{"version":2,"offsets":{},"experiments":{}}"#] {
        fs::write(job.folder.join("state.json"), text).unwrap();
        assert!(job.try_run(DAY_2, registry(|_| {})).unwrap_err().contains("the state"));
    }
}

#[test]
fn json_lines_are_read_in_batches_and_only_when_complete() {
    let file = directory("lines").join("events");
    let mut source = JsonLines(file.clone());
    assert!(source.read(&Offsets::new(), 2).unwrap().payloads.is_empty());
    fs::write(&file, "a\nb\nc\nhalf").unwrap();
    let first = source.read(&Offsets::new(), 2).unwrap();
    assert_eq!(
        (first.payloads, &first.next),
        (vec![b"a".to_vec(), b"b".to_vec()], &[(0, 2)].into())
    );
    let second = source.read(&first.next, 2).unwrap();
    assert_eq!((second.payloads, &second.next), (vec![b"c".to_vec()], &[(0, 3)].into()));
    assert!(source.read(&second.next, 2).unwrap().payloads.is_empty());
    // A topic that was made again would otherwise be skipped without a word.
    fs::write(&file, "a\n").unwrap();
    assert!(source.read(&second.next, 2).is_err());
    fs::remove_file(&file).unwrap();
    assert!(source.read(&second.next, 2).is_err());
}

#[test]
fn a_wrong_registry_is_refused() {
    let good = json!({
        "key": "website.x", "environment": "test", "repository": "VilnaCRM-Org/website", "owner": "@a",
        "control": "off", "variants": [{"name": "off"}, {"name": "on"}],
        "startDate": "2027-01-11", "maximumDurationDays": 1, "endDate": "2027-01-12"
    });
    let parse = |version: u32, item: &Value| {
        experiment::parse(&json!({"schemaVersion": version, "experiments": [item]}).to_string())
    };
    assert_eq!(parse(1, &good).unwrap()[0].repository, "website");
    assert!(parse(2, &good).is_err());
    for (field, value) in [
        ("key", json!("x")),
        ("environment", json!("dev")),
        ("repository", json!("Other/website")),
        ("control", json!("red")),
        ("variants", json!([{"name": "off"}])),
        ("endDate", json!("2027-01-13")),
        ("startDate", json!("soon")),
        ("guardrails", json!([{"name": "A b", "query": "x"}])),
    ] {
        let mut bad = good.clone();
        bad[field] = value;
        assert!(parse(1, &bad).is_err(), "{field}");
    }
}

#[test]
fn the_examples_follow_the_contract() {
    let hash = event::targeting_key_hash(
        b"example-salt-that-is-public-and-never-used",
        "website.new-banner",
        "user-1",
    );
    assert_eq!(hash, EXAMPLE_HASH);
    for (kind, valid) in [("valid", true), ("invalid", false)] {
        let folder = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("schema/examples").join(kind);
        let files: Vec<_> =
            fs::read_dir(folder).unwrap().map(|entry| entry.unwrap().path()).collect();
        assert!(files.len() > 1);
        for file in files {
            assert_eq!(event::parse(&fs::read(&file).unwrap()).is_some(), valid, "{file:?}");
        }
    }
}

type Request = (String, BTreeMap<String, String>, Value);

/// An HTTP server that gives the answers in order.
fn server(answers: Vec<(u16, String)>) -> (String, mpsc::Receiver<Request>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    let (sender, receiver) = mpsc::channel();
    thread::spawn(move || {
        for (code, text) in answers {
            let (stream, _) = listener.accept().unwrap();
            let mut reader = BufReader::new(stream);
            let mut lines = Vec::new();
            loop {
                let mut line = String::new();
                reader.read_line(&mut line).unwrap();
                if line.trim().is_empty() {
                    break;
                }
                lines.push(line.trim().to_owned());
            }
            let headers: BTreeMap<String, String> = lines[1..]
                .iter()
                .filter_map(|line| line.split_once(": "))
                .map(|(name, value)| (name.to_lowercase(), value.to_owned()))
                .collect();
            let length = headers.get("content-length").map_or(0, |n| n.parse().unwrap());
            let mut body = vec![0; length];
            reader.read_exact(&mut body).unwrap();
            let body = serde_json::from_slice(&body)
                .unwrap_or_else(|_| json!(String::from_utf8_lossy(&body)));
            sender.send((lines[0].clone(), headers, body)).unwrap();
            let head =
                format!("HTTP/1.1 {code} X\r\nConnection: close\r\nContent-Length: {}", text.len());
            write!(reader.get_mut(), "{head}\r\n\r\n{text}").unwrap();
        }
    });
    (address, receiver)
}

fn github(folder: &str, api: String) -> (GitHub, rsa::KeyPair) {
    let credentials = directory(folder);
    let key = rsa::KeyPair::generate(rsa::KeySize::Rsa2048).unwrap();
    let der = STANDARD.encode(key.as_der().unwrap().as_ref());
    let pem = format!("-----BEGIN PRIVATE KEY-----\n{der}\n-----END PRIVATE KEY-----\n");
    fs::write(credentials.join("app-id"), "12345\n").unwrap();
    fs::write(credentials.join("installation-id"), "67890").unwrap();
    fs::write(credentials.join("private-key"), pem).unwrap();
    let now = || "2027-01-12T12:00:00Z".parse::<Timestamp>().unwrap();
    (GitHub { api, credentials, agent: http_agent(), now }, key)
}

fn kill_request() -> KillRequest {
    KillRequest {
        repository: "website".to_owned(),
        experiment: "website.new-banner".to_owned(),
        environment: "prod".to_owned(),
        reason: "Broken guardrail: error-rate.".to_owned(),
    }
}

#[test]
fn the_kill_is_a_dispatch_of_flag_kill() {
    let token = r#"{"token":"ghs_stub","expires_at":"2027-01-12T13:00:00Z"}"#.to_owned();
    let (api, requests) = server(vec![(201, token), (204, String::new())]);
    let (github, key) = github("app", api);
    github.kill(&kill_request()).unwrap();

    let (line, headers, body) = requests.recv().unwrap();
    assert_eq!(line, "POST /app/installations/67890/access_tokens HTTP/1.1");
    let expected =
        json!({"repositories": ["bootstrap-infrastructure"], "permissions": {"actions": "write"}});
    assert_eq!(body, expected);
    let jwt = headers["authorization"].strip_prefix("Bearer ").unwrap();
    let (text, signature) = jwt.rsplit_once('.').unwrap();
    let decode =
        |part: &str| base64::engine::general_purpose::URL_SAFE_NO_PAD.decode(part).unwrap();
    aws_lc_rs::signature::UnparsedPublicKey::new(
        &aws_lc_rs::signature::RSA_PKCS1_2048_8192_SHA256,
        key.public_key().as_ref(),
    )
    .verify(text.as_bytes(), &decode(signature))
    .unwrap();
    let claims: Value = serde_json::from_slice(&decode(text.split_once('.').unwrap().1)).unwrap();
    let noon = "2027-01-12T12:00:00Z".parse::<Timestamp>().unwrap().as_second();
    assert_eq!(claims, json!({"iat": noon - 60, "exp": noon + 480, "iss": "12345"}));

    let (line, headers, body) = requests.recv().unwrap();
    let path =
        "/repos/VilnaCRM-Org/bootstrap-infrastructure/actions/workflows/flag-kill.yml/dispatches";
    assert_eq!(line, format!("POST {path} HTTP/1.1"));
    assert_eq!(headers["authorization"], "Bearer ghs_stub");
    assert_eq!(
        body,
        json!({"ref": "refs/heads/main", "inputs": {
            "repository": "website", "experiment": "website.new-banner",
            "environment": "prod", "reason": "Broken guardrail: error-rate."
        }})
    );
}

#[test]
fn an_issue_is_opened_only_when_the_app_has_none_with_the_title() {
    let post = Post {
        repository: "website".to_owned(),
        title: "Result of x".to_owned(),
        body: "text".to_owned(),
    };
    let token = || (201, r#"{"token":"ghs_stub"}"#.to_owned());
    let (api, requests) = server(vec![
        token(),
        (200, r#"[{"title":"Result of y"}]"#.to_owned()),
        (201, "{}".to_owned()),
        token(),
        (200, r#"[{"title":"Result of x"}]"#.to_owned()),
    ]);
    let (github, _) = github("issue", api);
    github.post(&post).unwrap();
    github.post(&post).unwrap();
    let seen: Vec<_> = requests.iter().take(5).collect();
    let rights = json!({"repositories": ["website"], "permissions": {"issues": "write"}});
    assert_eq!((&seen[0].2, &seen[3].2), (&rights, &rights));
    let list = "/repos/VilnaCRM-Org/website/issues";
    let query = "?state=all&creator=vilna-dispatch%5Bbot%5D&per_page=100";
    assert_eq!(seen[1].0, format!("GET {list}{query} HTTP/1.1"));
    assert_eq!(seen[2].0, format!("POST {list} HTTP/1.1"));
    assert_eq!(seen[2].2, json!({"title": "Result of x", "body": "text"}));
    assert_eq!(seen[4].0, seen[1].0);
}

#[test]
fn an_error_of_github_holds_no_secret() {
    let token = r#"{"token":"ghs_stub"}"#.to_owned();
    for (name, answers, message) in [
        (
            "refused",
            vec![(201, token), (403, "no ghs_stub".to_owned())],
            "refused the dispatch (HTTP 403)",
        ),
        ("no-token", vec![(201, "{}".to_owned())], "not understood"),
        ("moved", vec![(307, String::new())], "refused the App token (HTTP 307)"),
        ("down", vec![], "unreachable"),
    ] {
        let (api, _requests) = server(answers);
        let error = github(name, api).0.kill(&kill_request()).unwrap_err();
        assert!(error.contains(message), "{name}: {error}");
        assert!(!error.contains("ghs_stub"), "{error}");
    }
    for file in ["app-id", "installation-id", "private-key"] {
        let (github, _) = github("bad-file", "http://127.0.0.1:1".to_owned());
        fs::write(github.credentials.join(file), "secret-text").unwrap();
        let error = github.kill(&kill_request()).unwrap_err();
        assert!(error.contains(file) && !error.contains("secret-text"), "{error}");
        fs::remove_file(github.credentials.join(file)).unwrap();
        assert!(github.kill(&kill_request()).unwrap_err().contains("is missing"));
    }
}

#[test]
fn the_guardrail_query_goes_to_the_metrics_store() {
    let answer = r#"{"status":"success","data":{"resultType":"vector","result":[{"metric":{},"value":[1,"1"]}]}}"#;
    let (address, requests) = server(vec![(200, answer.to_owned()), (503, String::new())]);
    let metrics = Prometheus { address, agent: http_agent() };
    assert_eq!(metrics.has_result("up > 0"), Ok(true));
    let line = requests.recv().unwrap().0;
    assert!(line.starts_with("GET /api/v1/query?query=up%20"), "{line}");
    assert!(metrics.has_result("up").unwrap_err().contains("HTTP 503"));
    assert!(metrics.has_result("up").unwrap_err().contains("unreachable"));
}

#[test]
fn the_numbers_of_a_run_go_to_the_metrics_store() {
    let job = Job::new("push");
    job.add(&users(3));
    let report = job.run(DAY_2, registry(|_| {}));
    let (address, requests) = server(vec![(204, String::new()), (400, String::new())]);
    let metrics = Prometheus { address, agent: http_agent() };
    metrics.push(&report).unwrap();
    let (line, _, body) = requests.recv().unwrap();
    assert_eq!(line, "POST /api/v1/import/prometheus HTTP/1.1");
    let second = DAY_2.parse::<Timestamp>().unwrap().as_second();
    let labels = r#"experiment="website.new-banner",environment="prod""#;
    let expected = format!(
        "ab_analysis_last_run_timestamp_seconds {second}\nab_analysis_errors 0\n\
         ab_analysis_events_invalid 0\nab_analysis_events_lost 0\n\
         ab_experiment_users{{{labels},variant=\"off\"}} 3\n\
         ab_experiment_users{{{labels},variant=\"blue\"}} 3\n"
    );
    assert_eq!(body, json!(expected));
    assert!(metrics.push(&report).unwrap_err().contains("HTTP 400"));
    assert!(metrics.push(&report).unwrap_err().contains("unreachable"));
}

#[test]
fn the_program_writes_its_report() {
    let job = Job::new("program");
    job.add(&users(1));
    let path = |name: &str| job.folder.join(name).display().to_string();
    let today = Timestamp::now().to_zoned(jiff::tz::TimeZone::UTC).date();
    let registry = json!({"schemaVersion": 1, "experiments": [{
        "key": "website.new-banner", "environment": "prod", "repository": "website", "owner": "@a",
        "control": "off", "variants": [{"name": "off"}, {"name": "blue"}],
        "startDate": today, "maximumDurationDays": 1, "endDate": today.tomorrow().unwrap()
    }]});
    fs::write(path("experiments.json"), registry.to_string()).unwrap();
    let run = |arguments: &[&str]| {
        std::process::Command::new(env!("CARGO_BIN_EXE_ab-analysis"))
            .args(arguments)
            .output()
            .unwrap()
    };
    let (experiments, events) = (path("experiments.json"), path("events"));
    let (state, report) = (path("state.json"), path("report.json"));
    let (store, _requests) = server(vec![(204, String::new())]);
    let arguments = [
        "--environment",
        "prod",
        "--experiments",
        &experiments,
        "--events",
        &events,
        "--state",
        &state,
        "--report",
        &report,
        "--metrics-url",
        &store,
        "--credentials",
        "/does/not/exist",
    ];
    let output = run(&arguments);
    assert!(output.status.success(), "{output:?}");
    let written: Value = serde_json::from_str(&fs::read_to_string(&report).unwrap()).unwrap();
    assert_eq!(written["experiments"][0]["outcome"], "inconclusive");
    // The store has gone away since.
    assert_eq!(run(&arguments).status.code(), Some(1));
    // Kafka that cannot be reached is an error of the run, but the run goes on.
    let folder = job.folder.display().to_string();
    let mut kafka = arguments.to_vec();
    kafka[5] = "kafka://reader@127.0.0.1:1/flags.evaluations.v1";
    assert_eq!(run(&kafka).status.code(), Some(1));
    kafka.extend(["--kafka-credentials", folder.as_str()]);
    fs::remove_file(&report).unwrap();
    assert_eq!(run(&kafka).status.code(), Some(1));
    let written: Value = serde_json::from_str(&fs::read_to_string(&report).unwrap()).unwrap();
    assert_eq!(written["errors"][0], "the credential file password of Kafka is missing");
    let mut other = arguments.to_vec();
    other[1] = "test";
    fs::remove_file(&state).unwrap();
    run(&other);
    let written: Value = serde_json::from_str(&fs::read_to_string(&report).unwrap()).unwrap();
    assert_eq!(written["experiments"], json!([]));
    other[1] = "local";
    let output = String::from_utf8(run(&other).stderr).unwrap();
    assert!(output.contains("--environment must be test or prod"));
    assert_eq!(run(&arguments[..13]).status.code(), Some(1));
    assert_eq!(run(&arguments[..12]).status.code(), Some(1));
    assert_eq!(run(&["--odd"]).status.code(), Some(1));
}

#[test]
fn the_address_and_the_credentials_of_kafka_are_checked() {
    let address = Address::parse("kafka://reader@kafka.kafka.svc:9093/flags.v1").unwrap();
    assert_eq!(
        (address.user.as_str(), address.broker.as_str(), address.topic.as_str()),
        ("reader", "kafka.kafka.svc:9093", "flags.v1")
    );
    for bad in ["http://a@b/c", "kafka://b/c", "kafka://a@b", "kafka://a@b/", "kafka://a@b/c/d"] {
        assert!(Address::parse(bad).is_err(), "{bad}");
    }
    let folder = directory("kafka");
    let connect = || Kafka::connect(&address, &folder).err().unwrap();
    assert!(connect().contains("password of Kafka is missing"));
    fs::write(folder.join("password"), "secret-text").unwrap();
    assert!(connect().contains("ca.crt of Kafka is missing"));
    for text in ["", "secret-text", "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"]
    {
        fs::write(folder.join("ca.crt"), text).unwrap();
        assert!(connect().contains("ca.crt of Kafka is not a certificate"), "{text}");
    }
}

#[test]
fn a_broker_that_does_not_answer_ends_the_wait() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let builder = ClientBuilder::new(vec![listener.local_addr().unwrap().to_string()]);
    let error = Kafka::open(builder, "flags.v1", Duration::from_millis(200)).err().unwrap();
    assert_eq!(error, "Kafka did not answer in time");
}
