use std::{collections::BTreeMap, env, process::ExitCode, sync::Mutex, thread, time::Duration};

use alert_bridge::{
    Result,
    evidence::Sources,
    github::App,
    http_agent,
    kill::Killer,
    server::{Bridge, Door, Work},
};
use tiny_http::Server;

const NEEDED: [&str; 4] = ["--environment", "--repository", "--credentials", "--metrics-url"];
/// `--kill-credentials` turns the kill on, `--log-lines true` puts lines of the log into
/// the issues, `--drills` names the drills that may report, with commas between them.
/// `--api-url` and the options that end in `-listen` are for tests.
const MORE: [&str; 9] = [
    "--kill-credentials",
    "--kill-repository",
    "--logs-url",
    "--log-lines",
    "--drills",
    "--api-url",
    "--alerts-listen",
    "--drills-listen",
    "--numbers-listen",
];

fn main() -> ExitCode {
    match run(env::args().skip(1)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("error: {error}");
            ExitCode::FAILURE
        }
    }
}

fn run(args: impl Iterator<Item = String>) -> Result<()> {
    let options = parse(args)?;
    let get = |name: &str| options.get(name).cloned();
    let environment = options["--environment"].clone();
    if !["test", "prod"].contains(&environment.as_str()) {
        return Err("--environment must be test or prod".to_owned());
    }
    let api = get("--api-url").unwrap_or("https://api.github.com".to_owned());
    let app = |repository: &str, credentials: &str| {
        let (owner, name) = repository
            .split_once('/')
            .filter(|(owner, name)| alert_bridge::is_name(owner) && alert_bridge::is_name(name))
            .ok_or("a repository must be <owner>/<name>")?;
        Ok::<_, String>(App {
            api: api.clone(),
            owner: owner.to_owned(),
            repository: name.to_owned(),
            credentials: credentials.into(),
            agent: http_agent(15),
        })
    };
    let kill = match (get("--kill-repository"), get("--kill-credentials")) {
        (Some(repository), Some(credentials)) => Some(app(&repository, &credentials)?),
        (None, None) => None,
        _ => return Err("--kill-repository and --kill-credentials go together".to_owned()),
    };
    let bridge = Bridge {
        environment,
        app: app(&options["--repository"], &options["--credentials"])?,
        sources: Sources {
            metrics: options["--metrics-url"].clone(),
            logs: get("--logs-url"),
            log_lines: get("--log-lines").as_deref() == Some("true"),
            agent: http_agent(5),
        },
        drills: get("--drills")
            .iter()
            .flat_map(|names| names.split(','))
            .map(str::to_owned)
            .collect(),
        drill_issues: Mutex::default(),
        work: Mutex::new(Work { killer: Killer::new(kill), ..Work::default() }),
        numbers: Mutex::default(),
    };
    let listen = |name: &str, address: &str| {
        let address = get(name).unwrap_or(address.to_owned());
        Server::http(&address).map_err(|error| format!("cannot listen on {address}: {error}"))
    };
    let alerts = listen("--alerts-listen", "0.0.0.0:8080")?;
    let drills = listen("--drills-listen", "0.0.0.0:8082")?;
    let numbers = listen("--numbers-listen", "0.0.0.0:8081")?;
    println!("alert-bridge is ready");
    thread::scope(|scope| {
        scope.spawn(|| bridge.serve(&alerts, Door::Alerts));
        scope.spawn(|| bridge.serve(&drills, Door::Drills));
        scope.spawn(|| bridge.serve(&numbers, Door::Numbers));
        while let Err(error) = bridge.remember() {
            eprintln!("error: the last drills are unknown: {error}");
            thread::sleep(Duration::from_secs(60));
        }
    });
    Ok(())
}

fn parse(mut args: impl Iterator<Item = String>) -> Result<BTreeMap<String, String>> {
    let mut options = BTreeMap::new();
    while let Some(name) = args.next() {
        if !NEEDED.contains(&name.as_str()) && !MORE.contains(&name.as_str()) {
            return Err(format!("unknown option {name}"));
        }
        let value = args.next().ok_or_else(|| format!("{name} needs a value"))?;
        options.insert(name, value);
    }
    match NEEDED.iter().find(|name| !options.contains_key(**name)) {
        Some(name) => Err(format!("{name} is missing")),
        None => Ok(options),
    }
}
