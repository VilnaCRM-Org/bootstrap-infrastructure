//! The whole program against a made-up GitHub, metrics store and log store.

use std::{
    fs,
    path::PathBuf,
    sync::{Arc, Mutex},
    thread,
};

use alert_bridge::{
    evidence::Sources,
    github::App,
    http_agent,
    kill::Killer,
    server::{Bridge, Trouble, Work},
};
use aws_lc_rs::{
    encoding::AsDer,
    rsa::{KeyPair, KeySize},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use serde_json::{Value, json};
use tiny_http::{Response, Server};

/// Everything the fake got: method, path with query, body.
type Seen = Arc<Mutex<Vec<(String, String, String)>>>;

struct World {
    address: String,
    seen: Seen,
    issues: Arc<Mutex<Vec<Value>>>,
    /// Paths and methods that answer 500.
    broken: Arc<Mutex<Vec<&'static str>>>,
    /// New issues do not show in the list yet.
    slow_list: Arc<Mutex<bool>>,
    logs: Arc<Mutex<&'static str>>,
}

const RESULT: &str = r#"{"status":"success","data":{"resultType":"vector","result":[
    {"metric":{"service":"website","instance":"10.42.0.7:9100"},"value":[1,"0.25"]}]}}"#;
const COUNTS: &str = "{\"container\":\"web\",\"level\":\"error\",\"lines\":\"12\"}\n";

fn world() -> World {
    let server = Server::http("127.0.0.1:0").unwrap();
    let world = World {
        address: format!("http://{}", server.server_addr()),
        seen: Arc::default(),
        issues: Arc::default(),
        broken: Arc::default(),
        slow_list: Arc::default(),
        logs: Arc::new(Mutex::new(COUNTS)),
    };
    let (seen, issues) = (world.seen.clone(), world.issues.clone());
    let (broken, slow, logs) = (world.broken.clone(), world.slow_list.clone(), world.logs.clone());
    thread::spawn(move || {
        for mut request in server.incoming_requests() {
            let mut body = String::new();
            request.as_reader().read_to_string(&mut body).unwrap();
            let (method, url) = (request.method().to_string(), request.url().to_owned());
            seen.lock().unwrap().push((method.clone(), url.clone(), body.clone()));
            let path = url.split('?').next().unwrap();
            let last = path.rsplit('/').next().unwrap();
            let sent = || serde_json::from_str::<Value>(&body).unwrap();
            let mut issues = issues.lock().unwrap();
            let (status, answer) =
                if broken.lock().unwrap().iter().any(|part| path.contains(part) || method == *part)
                {
                    (500, "a secret text of the server".to_owned())
                } else if path == "/app" {
                    (200, json!({"slug": "made-up-app"}).to_string())
                } else if path.ends_with("/access_tokens") {
                    (201, json!({"token": "made-up"}).to_string())
                } else if path == "/api/v1/query" {
                    (200, RESULT.to_owned())
                } else if path == "/select/logsql/query" {
                    (200, logs.lock().unwrap().to_owned())
                } else if last == "dispatches" {
                    (204, String::new())
                } else if last == "comments" {
                    (201, "{}".to_owned())
                } else if method == "GET" && last == "issues" {
                    let open = url.contains("state=open");
                    let hidden = *slow.lock().unwrap();
                    let list: Vec<_> = issues
                        .iter()
                        .filter(|issue| !hidden && (!open || issue["state"] == "open"))
                        .collect();
                    (200, json!(list).to_string())
                } else if method == "POST" && last == "issues" {
                    let new = sent();
                    let issue = json!({
                        "number": issues.len() + 1, "state": "open", "title": new["title"],
                        "body": new["body"], "labels": [{"name": new["labels"][0]}],
                        "user": {"login": "made-up-app[bot]"},
                    });
                    issues.push(issue.clone());
                    (201, issue.to_string())
                } else {
                    let issue = &mut issues[last.parse::<usize>().unwrap() - 1];
                    if method == "PATCH" {
                        issue["body"] = sent()["body"].clone();
                    }
                    (200, issue.to_string())
                };
            let _ = request.respond(Response::from_string(answer).with_status_code(status));
        }
    });
    world
}

/// A new key for the tests, never stored anywhere else.
fn credentials(name: &str) -> PathBuf {
    let path = std::env::temp_dir().join(format!("alert-bridge-{}-{name}", std::process::id()));
    fs::create_dir_all(&path).unwrap();
    let key = KeyPair::generate(KeySize::Rsa2048).unwrap();
    let der: aws_lc_rs::encoding::Pkcs8V1Der = key.as_der().unwrap();
    let title = "PRIVATE KEY";
    let pem = format!(
        "-----BEGIN {title}-----\n{}\n-----END {title}-----\n",
        STANDARD.encode(der.as_ref())
    );
    fs::write(path.join("private-key"), pem).unwrap();
    fs::write(path.join("app-id"), "1\n").unwrap();
    fs::write(path.join("installation-id"), "2\n").unwrap();
    path
}

fn bridge(world: &World, name: &str, kill: bool) -> Bridge {
    let app = |repository: &str| App {
        api: world.address.clone(),
        owner: "example".to_owned(),
        repository: repository.to_owned(),
        credentials: credentials(name),
        agent: http_agent(5),
    };
    Bridge {
        environment: "test".to_owned(),
        app: app("issues-here"),
        sources: Sources {
            metrics: world.address.clone(),
            logs: Some(world.address.clone()),
            log_lines: false,
            agent: http_agent(5),
        },
        drills: vec!["latest".to_owned()],
        drill_issues: Mutex::default(),
        work: Mutex::new(Work {
            killer: Killer::new(kill.then(|| app("platform"))),
            ..Work::default()
        }),
        numbers: Mutex::default(),
    }
}

fn group(status: &str, labels: Value) -> Vec<u8> {
    json!({
        "version": "4",
        "alerts": [{
            "status": status,
            "labels": labels,
            "annotations": {"summary": "Too many errors on node-7 from 10.42.0.9 ``` token=hunter2"},
            "startsAt": "2026-12-26T10:00:00.123Z",
            "endsAt": "0001-01-01T00:00:00Z",
            "generatorURL": "http://vmalert.example/q?expr=errors%7Bservice%3D%22website%22%7D+%3E+0",
        }],
    })
    .to_string()
    .into_bytes()
}

fn errors(status: &str) -> Vec<u8> {
    let labels = json!({"alertname": "ErrorBudgetBurnFast", "service": "website",
        "namespace": "observability", "node": "node-7", "alertgroup": "errors"});
    group(status, labels)
}

impl World {
    fn issue(&self, number: usize) -> (String, String) {
        let issue = self.issues.lock().unwrap()[number - 1].clone();
        let text = |name: &str| issue[name].as_str().unwrap().to_owned();
        (text("title"), text("body"))
    }

    fn count(&self, method: &str, end: &str) -> usize {
        let seen = self.seen.lock().unwrap();
        seen.iter().filter(|(m, url, _)| m == method && url.ends_with(end)).count()
    }
}

#[test]
fn an_alert_opens_one_issue_with_the_result_and_the_logs() {
    let world = world();
    let bridge = bridge(&world, "one", false);
    for _ in 0..3 {
        bridge.alerts(&errors("firing")).unwrap();
    }
    assert_eq!(world.issues.lock().unwrap().len(), 1);
    assert_eq!(world.count("POST", "/comments"), 0);
    let (title, body) = world.issue(1);
    assert_eq!(title, "[test] ErrorBudgetBurnFast: website");
    for part in [
        "**It fires.**",
        "since 2026-12-26T10:00:00Z {alertname=\"ErrorBudgetBurnFast\", service=\"website\"}",
        "Query: errors{service=\"website\"} > 0",
        "Too many errors on [node] from [address]",
        "{service=\"website\"} 0.25",
        "15 minutes: 12 lines, container web, level error",
    ] {
        assert!(body.contains(part), "{part} is not in {body}");
    }
    for part in ["hunter2", "10.42.0.", "vmalert.example", "made-up", "node-7"] {
        assert!(!body.contains(part), "{part} is in {body}");
    }
    // Three blocks, so the backticks of the summary ended none.
    assert_eq!(body.matches("```").count(), 6);
    let seen = world.seen.lock().unwrap();
    let query = &seen.iter().find(|(_, url, _)| url == "/select/logsql/query").unwrap().2;
    assert!(query.contains("website-test"), "{query}");
}

#[test]
fn the_token_is_limited_to_one_repository_and_one_right() {
    let world = world();
    let bridge = bridge(&world, "token", true);
    let labels = json!({"alertname": "FlagGuardrailBroken", "service": "website",
        "flag": "website.hero", "action": "flag-kill", "namespace": "observability"});
    bridge.alerts(&group("firing", labels)).unwrap();
    let seen = world.seen.lock().unwrap();
    let asked: Vec<Value> = seen
        .iter()
        .filter(|(_, url, _)| url == "/app/installations/2/access_tokens")
        .map(|(_, _, body)| serde_json::from_str(body).unwrap())
        .collect();
    assert_eq!(
        asked,
        [
            json!({"repositories": ["platform"], "permissions": {"actions": "write"}}),
            json!({"repositories": ["issues-here"], "permissions": {"issues": "write"}}),
        ]
    );
}

#[test]
fn failing_evidence_is_noted_and_the_issue_still_opens() {
    let world = world();
    world.broken.lock().unwrap().extend(["/api/v1/query", "/select/logsql"]);
    bridge(&world, "evidence", false).alerts(&errors("firing")).unwrap();
    let body = world.issue(1).1;
    assert!(body.contains("The evidence query failed: the metrics store answers HTTP 500."));
    assert!(body.contains("The log query failed: the log store answers HTTP 500."));
    assert!(!body.contains("a secret text"));
}

#[test]
fn an_answer_that_is_not_understood_is_noted_too() {
    let world = world();
    *world.logs.lock().unwrap() = "no json";
    bridge(&world, "strange", false).alerts(&errors("firing")).unwrap();
    assert!(world.issue(1).1.contains("the answer of the log store is not understood"));
}

#[test]
fn lines_of_the_log_are_shown_only_when_turned_on_and_are_cleaned() {
    let world = world();
    *world.logs.lock().unwrap() =
        "{\"_time\":\"T1\",\"level\":\"error\",\"_msg\":\"no route password=hunter2\"}\n";
    let mut bridge = bridge(&world, "lines", false);
    bridge.sources.log_lines = true;
    bridge.alerts(&errors("firing")).unwrap();
    let body = world.issue(1).1;
    assert!(body.contains("T1 error no route password=[hidden]"), "{body}");
}

#[test]
fn the_end_is_noted_and_a_new_start_tells_the_followers() {
    let world = world();
    let bridge = bridge(&world, "end", false);
    bridge.alerts(&errors("firing")).unwrap();
    bridge.alerts(&errors("resolved")).unwrap();
    let ended = world.issue(1).1;
    assert!(ended.contains("**It has ended.**") && !ended.contains("It fires"));
    // The evidence stays, once, also when the end is told twice.
    bridge.alerts(&errors("resolved")).unwrap();
    for part in ["Query: errors", "15 minutes: 12 lines", "### Alerts", "Written by"] {
        assert_eq!(world.issue(1).1.matches(part).count(), 1, "{part}");
    }
    bridge.alerts(&errors("firing")).unwrap();
    assert!(world.issue(1).1.contains("It happened 2 times"));
    assert_eq!(world.count("POST", "/comments"), 1);
    assert_eq!(world.issues.lock().unwrap().len(), 1);
}

#[test]
fn a_closed_issue_stays_closed_and_an_end_opens_nothing() {
    let world = world();
    let bridge = bridge(&world, "closed", false);
    bridge.alerts(&errors("resolved")).unwrap();
    assert!(world.issues.lock().unwrap().is_empty());
    bridge.alerts(&errors("firing")).unwrap();
    world.issues.lock().unwrap()[0]["state"] = json!("closed");
    bridge.alerts(&errors("firing")).unwrap();
    assert_eq!(world.issues.lock().unwrap().len(), 2);
}

#[test]
fn a_new_issue_that_is_not_in_the_list_yet_is_not_opened_twice() {
    let world = world();
    *world.slow_list.lock().unwrap() = true;
    let bridge = bridge(&world, "slow", false);
    bridge.alerts(&errors("firing")).unwrap();
    bridge.alerts(&errors("firing")).unwrap();
    assert_eq!(world.issues.lock().unwrap().len(), 1);
}

#[test]
fn a_mark_that_somebody_else_wrote_further_down_does_not_count() {
    let world = world();
    let mark = r#"<!-- alert-bridge {"key":"test/ErrorBudgetBurnFast/website","bad":true,"times":1,"at":1} -->"#;
    world.issues.lock().unwrap().push(json!({
        "number": 1, "state": "open", "title": "x", "body": format!("quote:\n{mark}"),
        "labels": [{"name": "alert"}], "user": {"login": "made-up-app[bot]"},
    }));
    bridge(&world, "mark", false).alerts(&errors("firing")).unwrap();
    assert_eq!(world.issues.lock().unwrap().len(), 2);
}

#[test]
fn a_broken_guardrail_starts_the_kill_once() {
    let world = world();
    let bridge = bridge(&world, "kill", true);
    let labels = json!({"alertname": "FlagGuardrailBroken", "service": "website",
        "flag": "website.hero", "action": "flag-kill", "namespace": "observability"});
    bridge.alerts(&group("firing", labels.clone())).unwrap();
    bridge.alerts(&group("firing", labels.clone())).unwrap();
    bridge.alerts(&group("resolved", labels)).unwrap();
    let path = "/repos/example/platform/actions/workflows/flag-kill.yml/dispatches";
    let seen = world.seen.lock().unwrap();
    let sent: Vec<_> = seen.iter().filter(|(_, url, _)| url == path).collect();
    assert_eq!(sent.len(), 1);
    assert_eq!(
        serde_json::from_str::<Value>(&sent[0].2).unwrap(),
        json!({"ref": "main", "inputs": {
            "repository": "website", "experiment": "website.hero", "environment": "test",
            "reason": "A guardrail of website.hero is broken in test.",
        }})
    );
    // Before the issue, which matters less.
    let place = |end: &str| seen.iter().position(|(m, url, _)| m == "POST" && url.ends_with(end));
    assert!(place("/dispatches") < place("/issues"));
}

#[test]
fn a_kill_that_did_not_start_is_noted_and_asked_again() {
    let world = world();
    world.broken.lock().unwrap().push("/dispatches");
    let bridge = bridge(&world, "again", true);
    let labels = json!({"alertname": "FlagGuardrailBroken", "service": "website",
        "flag": "website.hero", "action": "flag-kill", "namespace": "observability"});
    for _ in 0..2 {
        let result = bridge.alerts(&group("firing", labels.clone()));
        assert_eq!(
            result,
            Err(Trouble::Later("GitHub refused the dispatch (HTTP 500)".to_owned()))
        );
    }
    assert_eq!(world.count("POST", "/dispatches"), 2);
    assert!(world.issue(1).1.contains("Flag Kill was not started"));
    assert!(bridge.metrics().contains("alert_bridge_failures_total{target=\"kill\"} 2"));
}

#[test]
fn without_the_right_to_kill_the_issue_says_so() {
    let world = world();
    let labels = json!({"alertname": "FlagGuardrailBroken", "service": "website",
        "flag": "website.hero", "action": "flag-kill", "namespace": "observability"});
    bridge(&world, "nokill", false).alerts(&group("firing", labels)).unwrap();
    assert_eq!(world.count("POST", "/dispatches"), 0);
    assert!(world.issue(1).1.contains("Start Flag Kill by hand."));
}

#[test]
fn a_rule_of_another_service_kills_nothing() {
    let world = world();
    let labels = json!({"alertname": "FlagGuardrailBroken", "service": "website",
        "flag": "website.hero", "action": "flag-kill", "namespace": "crm-test"});
    let bridge = bridge(&world, "foreign", true);
    bridge.alerts(&group("firing", labels)).unwrap();
    assert!(bridge.metrics().contains("alert_bridge_failures_total{target=\"kill\"} 1"));
    assert_eq!(world.count("POST", "/dispatches"), 0);
    let (title, body) = world.issue(1);
    assert_eq!(title, "[test] FlagGuardrailBroken (rule of crm-test)");
    assert!(body.contains("the rule belongs to another service than the flag"));
}

#[test]
fn an_ordinary_alert_kills_nothing() {
    let world = world();
    let labels = json!({"alertname": "X", "service": "website", "flag": "website.hero"});
    bridge(&world, "ordinary", true).alerts(&group("firing", labels)).unwrap();
    assert_eq!(world.count("POST", "/dispatches"), 0);
}

#[test]
fn a_lost_issue_is_counted_and_asked_again() {
    let world = world();
    world.broken.lock().unwrap().push("/issues");
    let bridge = bridge(&world, "lost", false);
    let result = bridge.alerts(&errors("firing"));
    assert_eq!(
        result,
        Err(Trouble::Later("GitHub refused the list of issues (HTTP 500)".to_owned()))
    );
    assert!(bridge.metrics().contains("alert_bridge_failures_total{target=\"issue\"} 1"));
}

#[test]
fn a_wrong_request_is_refused() {
    let world = world();
    let bridge = bridge(&world, "wrong", true);
    for body in [
        b"x".to_vec(),
        b"{\"alerts\":[]}".to_vec(),
        group("firing", json!({"service": "website"})),
        group("firing", json!({"alertname": "a b"})),
    ] {
        assert!(matches!(bridge.alerts(&body), Err(Trouble::Bad(_))));
    }
    for body in [&b"x"[..], b"{\"drill\":\"a b\",\"passed\":true}", b"{\"drill\":\"a\"}"] {
        assert!(matches!(bridge.drill(body), Err(Trouble::Bad(_))));
    }
    assert!(world.seen.lock().unwrap().is_empty());
}

#[test]
fn drills_share_one_issue_and_survive_a_restart() {
    let world = world();
    let first = bridge(&world, "drill", false);
    first.drill(br#"{"drill":"latest","passed":true,"seconds":321,"lines":["42 rows"]}"#).unwrap();
    let (title, body) = world.issue(1);
    assert_eq!(title, "[test] Restore drill: latest");
    assert!(body.contains("**The last drill passed.**"));
    assert!(body.contains("Restored in 321 seconds.\n42 rows"));
    let failed = br#"{"drill":"latest","passed":false,"lines":["no backup at 10.0.0.1"]}"#;
    first.drill(failed).unwrap();
    assert_eq!(world.issues.lock().unwrap().len(), 1);
    assert_eq!(world.count("POST", "/comments"), 1);
    assert!(world.issue(1).1.contains("no backup at [address]"));
    let failing = "alert_bridge_restore_drill_failed{drill=\"latest\"} 1";
    assert!(first.metrics().contains(failing));
    // A person closes the issue and the pod starts again: the drill still failed.
    world.issues.lock().unwrap()[0]["state"] = json!("closed");
    let second = bridge(&world, "drill", false);
    assert!(!second.metrics().contains("restore_drill"));
    second.remember().unwrap();
    assert!(second.metrics().contains(failing));
}

#[test]
fn a_failed_drill_counts_also_while_github_is_away() {
    let world = world();
    world.broken.lock().unwrap().push("/access_tokens");
    let bridge = bridge(&world, "away", false);
    let result = bridge.drill(br#"{"drill":"latest","passed":false}"#);
    assert_eq!(result, Err(Trouble::Later("GitHub refused the App token (HTTP 500)".to_owned())));
    assert!(bridge.metrics().contains("restore_drill_failed{drill=\"latest\"} 1"));
}

#[test]
fn a_bad_credential_is_named_without_its_content() {
    let world = world();
    let bridge = bridge(&world, "credential", false);
    for (file, content, error) in [
        ("app-id", "hunter2", "the credential file app-id is not a number"),
        ("private-key", "hunter2", "the credential file private-key is not an RSA key"),
    ] {
        fs::write(bridge.app.credentials.join(file), content).unwrap();
        assert_eq!(bridge.alerts(&errors("firing")), Err(Trouble::Later(error.to_owned())));
    }
    fs::remove_file(bridge.app.credentials.join("installation-id")).unwrap();
    let error = "the credential file installation-id is missing";
    assert_eq!(bridge.alerts(&errors("firing")), Err(Trouble::Later(error.to_owned())));
}

#[test]
fn a_comment_that_failed_is_sent_again() {
    let world = world();
    let bridge = bridge(&world, "comment", false);
    for status in ["firing", "resolved"] {
        bridge.alerts(&errors(status)).unwrap();
    }
    world.broken.lock().unwrap().push("/comments");
    assert!(bridge.alerts(&errors("firing")).is_err());
    world.broken.lock().unwrap().clear();
    bridge.alerts(&errors("firing")).unwrap();
    bridge.alerts(&errors("firing")).unwrap();
    assert_eq!(world.count("POST", "/comments"), 2);
    assert!(world.issue(1).1.contains("It happened 2 times"));
}

#[test]
fn a_comment_is_not_repeated_while_the_edit_fails() {
    let world = world();
    let bridge = bridge(&world, "edit", false);
    for status in ["firing", "resolved"] {
        bridge.alerts(&errors(status)).unwrap();
    }
    world.broken.lock().unwrap().push("PATCH");
    for _ in 0..3 {
        assert!(bridge.alerts(&errors("firing")).is_err());
    }
    world.broken.lock().unwrap().clear();
    bridge.alerts(&errors("firing")).unwrap();
    assert_eq!(world.count("POST", "/comments"), 1);
    // The next time tells them again.
    bridge.alerts(&errors("resolved")).unwrap();
    bridge.alerts(&errors("firing")).unwrap();
    assert_eq!(world.count("POST", "/comments"), 2);
}

#[test]
fn an_issue_of_somebody_else_holds_no_state() {
    let world = world();
    let forged = |label: &str, key: &str| {
        let mark = format!(
            "<!-- alert-bridge {{\"key\":\"{key}\",\"bad\":false,\"times\":1,\"at\":9999999999}} -->"
        );
        json!({"number": 1, "state": "open", "title": "x", "body": mark,
            "labels": [{"name": label}], "user": {"login": "somebody"}})
    };
    let bridge = bridge(&world, "forged", false);
    *world.issues.lock().unwrap() = vec![forged("restore-drill", "test/latest")];
    bridge.remember().unwrap();
    assert!(!bridge.metrics().contains("restore_drill"));
    *world.issues.lock().unwrap() = vec![forged("alert", "test/ErrorBudgetBurnFast/website")];
    bridge.alerts(&errors("firing")).unwrap();
    assert_eq!(world.issues.lock().unwrap().len(), 2);
}

#[test]
fn a_time_in_the_future_does_not_beat_a_report() {
    let world = world();
    let bridge = bridge(&world, "future", false);
    bridge.drill(br#"{"drill":"latest","passed":true}"#).unwrap();
    let body = world.issue(1).1;
    let at = body.split("\"at\":").nth(1).unwrap().split('}').next().unwrap().to_owned();
    world.issues.lock().unwrap()[0]["body"] = json!(body.replace(&at, "9999999999"));
    bridge.remember().unwrap();
    assert!(!bridge.metrics().contains("9999999999"));
}

#[test]
fn a_rule_of_another_service_gets_an_issue_of_its_own_and_no_logs() {
    let world = world();
    let bridge = bridge(&world, "other", false);
    let labels = json!({"alertname": "ErrorBudgetBurnFast", "service": "website",
        "namespace": "crm-test"});
    bridge.alerts(&group("firing", labels)).unwrap();
    let (title, body) = world.issue(1);
    assert_eq!(title, "[test] ErrorBudgetBurnFast (rule of crm-test)");
    assert!(body.contains("so there are no logs"));
    assert_eq!(world.count("POST", "/select/logsql/query"), 0);
}

#[test]
fn a_flood_of_new_issues_stops() {
    let world = world();
    let bridge = bridge(&world, "flood", false);
    let results: Vec<_> = (0..21)
        .map(|n| bridge.alerts(&group("firing", json!({"alertname": format!("A{n}")}))))
        .collect();
    assert!(results[..20].iter().all(Result::is_ok));
    let error = "more than 20 new issues in an hour".to_owned();
    assert_eq!(results[20], Err(Trouble::Later(error)));
    assert_eq!(world.issues.lock().unwrap().len(), 20);
    // The flood of one namespace leaves room for the others.
    let platform = json!({"alertname": "NodeDiskLow", "namespace": "observability"});
    bridge.alerts(&group("firing", platform)).unwrap();
}

#[test]
fn a_text_that_github_would_refuse_is_cut() {
    let world = world();
    let bridge = bridge(&world, "long", false);
    bridge.alerts(&errors("firing")).unwrap();
    let body = world.issue(1).1.replace("Query: errors", &"\u{e9} ".repeat(60_000));
    world.issues.lock().unwrap()[0]["body"] = json!(body);
    bridge.alerts(&errors("resolved")).unwrap();
    let body = world.issue(1).1;
    assert!(body.len() < 62_000 && body.contains("The rest is cut."));
    assert_eq!(body.matches("```").count() % 2, 0);
}

#[test]
fn the_level_of_a_log_shows_only_known_words() {
    let world = world();
    *world.logs.lock().unwrap() =
        "{\"container\":\"web\",\"level\":\"jane is here\",\"lines\":\"1\"}\n";
    bridge(&world, "level", false).alerts(&errors("firing")).unwrap();
    assert!(world.issue(1).1.contains("container web, level other"));
}

#[test]
fn an_unknown_drill_is_refused() {
    let world = world();
    let result = bridge(&world, "name", false).drill(br#"{"drill":"mine","passed":true}"#);
    assert_eq!(result, Err(Trouble::Bad("this drill may not report".to_owned())));
}

#[test]
fn a_rule_of_a_service_reaches_no_issue_of_others() {
    for (theirs, foreign) in [
        (
            json!({"alertname": "FlagGuardrailBroken", "service": "crm", "flag": "crm.hero",
                "namespace": "observability"}),
            json!({"alertname": "FlagGuardrailBroken", "service": "website", "flag": "crm.hero",
                "namespace": "website-test"}),
        ),
        (
            json!({"alertname": "ServerErrors", "service": "crm", "namespace": "observability"}),
            json!({"alertname": "ServerErrors", "service": "website", "flag": "crm",
                "namespace": "website-test"}),
        ),
        (
            json!({"alertname": "NodeDiskLow", "namespace": "observability"}),
            json!({"alertname": "NodeDiskLow", "namespace": "website-test"}),
        ),
        (
            json!({"alertname": "NodeDiskLow", "namespace": "observability"}),
            json!({"alertname": "NodeDiskLow"}),
        ),
        (
            json!({"alertname": "TunnelDown", "namespace": "crm-test"}),
            json!({"alertname": "TunnelDown", "namespace": "website-test"}),
        ),
        (
            json!({"alertname": "ServerErrors", "service": "website", "namespace": "observability"}),
            json!({"alertname": "ServerErrors", "service": "website", "namespace": "website-test"}),
        ),
        (
            json!({"alertname": "ServerErrors", "service": "website", "namespace": "website-test"}),
            json!({"alertname": "ServerErrors", "service": "crm", "namespace": "website-test"}),
        ),
    ] {
        let world = world();
        let bridge = bridge(&world, "reach", false);
        bridge.alerts(&group("firing", theirs)).unwrap();
        bridge.alerts(&group("firing", foreign.clone())).unwrap();
        bridge.alerts(&group("resolved", foreign.clone())).unwrap();
        assert_eq!(world.issues.lock().unwrap().len(), 2, "{foreign}");
        assert!(world.issue(1).1.contains("**It fires.**"), "{foreign}");
    }
}

#[test]
fn a_reopened_issue_tells_its_followers_after_a_failed_edit() {
    let world = world();
    let bridge = bridge(&world, "reopen", false);
    for status in ["firing", "resolved"] {
        bridge.alerts(&errors(status)).unwrap();
    }
    world.broken.lock().unwrap().push("PATCH");
    assert!(bridge.alerts(&errors("firing")).is_err());
    world.broken.lock().unwrap().clear();
    world.issues.lock().unwrap()[0]["state"] = json!("closed");
    bridge.alerts(&errors("resolved")).unwrap();
    world.issues.lock().unwrap()[0]["state"] = json!("open");
    bridge.alerts(&errors("firing")).unwrap();
    assert_eq!(world.count("POST", "/comments"), 2);
}

#[test]
fn an_issue_about_a_failed_kill_says_so() {
    let world = world();
    let labels = json!({"alertname": "AlertBridgeFails", "namespace": "observability",
        "target": "kill"});
    bridge(&world, "target", false).alerts(&group("firing", labels)).unwrap();
    assert!(world.issue(1).1.contains("target=\"kill\""));
}
