//! The started program: its options and which port takes which request.

use std::{
    io::{BufRead, BufReader},
    process::{Child, Command, Stdio},
};

const PROGRAM: &str = env!("CARGO_BIN_EXE_alert-bridge");
const NEEDED: [&str; 8] = [
    "--environment",
    "test",
    "--repository",
    "example/issues-here",
    "--credentials",
    "/nowhere",
    "--metrics-url",
    "http://127.0.0.1:9",
];

struct Running(Child);

impl Drop for Running {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn free_address() -> String {
    std::net::TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().to_string()
}

#[test]
fn each_port_takes_only_its_own_requests() {
    let [alerts, drills, numbers] = std::array::from_fn(|_| free_address());
    let mut child = Command::new(PROGRAM)
        .args(NEEDED)
        .args(["--alerts-listen", &alerts, "--drills-listen", &drills])
        .args(["--numbers-listen", &numbers, "--api-url", "http://127.0.0.1:9"])
        .args(["--drills", "latest,other"])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let mut line = String::new();
    BufReader::new(child.stdout.take().unwrap()).read_line(&mut line).unwrap();
    let _running = Running(child);
    assert_eq!(line, "alert-bridge is ready\n");
    let agent = alert_bridge::http_agent(5);
    let get = |address: &str, path: &str| {
        agent.get(format!("http://{address}{path}")).call().unwrap().status().as_u16()
    };
    let post = |address: &str, path: &str, body: &str| {
        agent.post(format!("http://{address}{path}")).send(body).unwrap().status().as_u16()
    };
    assert_eq!((get(&numbers, "/healthz"), get(&numbers, "/metrics")), (200, 200));
    assert_eq!((get(&alerts, "/metrics"), get(&drills, "/metrics")), (404, 404));
    // 400: the port reads it, and the request is wrong. 404: not its request.
    assert_eq!((post(&alerts, "/alerts", "x"), post(&drills, "/drills", "x")), (400, 400));
    assert_eq!((post(&drills, "/alerts", "x"), post(&alerts, "/drills", "x")), (404, 404));
    assert_eq!((post(&numbers, "/alerts", "x"), post(&numbers, "/drills", "x")), (404, 404));
    assert_eq!(post(&drills, "/drills", r#"{"drill":"latest","passed":true}"#), 503);
    assert_eq!(post(&drills, "/drills", r#"{"drill":"unknown","passed":true}"#), 400);
    assert_eq!(post(&alerts, "/alerts", &" ".repeat(1024 * 1024 + 1)), 400);
}

#[test]
fn wrong_options_end_the_program() {
    let run = |args: &[&str]| {
        let result = Command::new(PROGRAM).args(args).output().unwrap();
        assert!(!result.status.success());
        String::from_utf8(result.stderr).unwrap()
    };
    let with = |more: &[&'static str]| [&NEEDED[..], more].concat();
    assert_eq!(run(&NEEDED[..6]), "error: --metrics-url is missing\n");
    assert_eq!(run(&["--x", "1"]), "error: unknown option --x\n");
    assert_eq!(run(&["--environment"]), "error: --environment needs a value\n");
    assert_eq!(
        run(&with(&["--environment", "dev"])),
        "error: --environment must be test or prod\n"
    );
    assert_eq!(
        run(&with(&["--repository", "example"])),
        "error: a repository must be <owner>/<name>\n"
    );
    assert_eq!(
        run(&with(&["--kill-repository", "a/b"])),
        "error: --kill-repository and --kill-credentials go together\n"
    );
}
