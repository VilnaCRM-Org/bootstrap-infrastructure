use std::{collections::BTreeMap, env, fs, path::Path, process::ExitCode};

use ab_analysis::{
    Result, analysis, download, experiment,
    github::GitHub,
    http_agent,
    kafka::{Address, Kafka},
    metrics::Prometheus,
    source::{Batch, EventSource, JsonLines, Offsets},
    state::write_json,
};
use jiff::Timestamp;

const OPTIONS: [&str; 7] = [
    "--environment",
    "--experiments",
    "--events",
    "--state",
    "--report",
    "--metrics-url",
    "--credentials",
];

const MORE: [&str; 2] = ["--api-url", "--kafka-credentials"];

fn main() -> ExitCode {
    match run(env::args().skip(1)) {
        Ok(errors) if errors.is_empty() => ExitCode::SUCCESS,
        Ok(errors) => {
            errors.iter().for_each(|error| eprintln!("error: {error}"));
            ExitCode::FAILURE
        }
        Err(error) => {
            eprintln!("error: {error}");
            ExitCode::FAILURE
        }
    }
}

fn run(args: impl Iterator<Item = String>) -> Result<Vec<String>> {
    let options = parse(args)?;
    let option = |name: &str| options[name].as_str();
    let registry = option("--experiments");
    let registry = if registry.starts_with("https://") {
        download(registry)?
    } else {
        fs::read_to_string(registry)
            .map_err(|error| format!("cannot read the registry: {error}"))?
    };
    let mut events: Box<dyn EventSource> = if option("--events").starts_with("kafka://") {
        let address = Address::parse(option("--events"))?;
        let credentials = options
            .get("--kafka-credentials")
            .ok_or_else(|| "--kafka-credentials is missing".to_owned())?;
        // Without Kafka the run goes on, because an experiment must still end on time.
        match Kafka::connect(&address, Path::new(credentials)) {
            Ok(kafka) => Box::new(kafka),
            Err(error) => Box::new(NoEvents(error)),
        }
    } else {
        Box::new(JsonLines(option("--events").into()))
    };
    let agent = http_agent();
    let metrics = Prometheus { address: option("--metrics-url").to_owned(), agent: agent.clone() };
    let github = GitHub {
        api: options.get("--api-url").cloned().unwrap_or("https://api.github.com".to_owned()),
        credentials: option("--credentials").into(),
        agent,
        now: Timestamp::now,
    };
    // The registry lists test and prod, and each cluster sees only its own events. Without
    // this the job of test would end an experiment of prod and post an empty result.
    let environment = option("--environment");
    if !["test", "prod"].contains(&environment) {
        return Err("--environment must be test or prod".to_owned());
    }
    let mut experiments = experiment::parse(&registry)?;
    experiments.retain(|experiment| experiment.environment == environment);
    let mut report = analysis::run(
        Timestamp::now(),
        experiments,
        Path::new(option("--state")),
        events.as_mut(),
        &metrics,
        &github,
    )?;
    if let Err(error) = metrics.push(&report) {
        report.errors.push(error);
    }
    write_json(Path::new(option("--report")), &report)?;
    Ok(report.errors)
}

struct NoEvents(String);

impl EventSource for NoEvents {
    fn read(&mut self, _from: &Offsets, _limit: usize) -> Result<Batch> {
        Err(self.0.clone())
    }
}

/// `--api-url` is for tests only.
fn parse(mut args: impl Iterator<Item = String>) -> Result<BTreeMap<String, String>> {
    let mut options = BTreeMap::new();
    while let Some(name) = args.next() {
        if !OPTIONS.contains(&name.as_str()) && !MORE.contains(&name.as_str()) {
            return Err(format!("unknown option {name}"));
        }
        let value = args.next().ok_or_else(|| format!("{name} needs a value"))?;
        options.insert(name, value);
    }
    match OPTIONS.iter().find(|name| !options.contains_key(**name)) {
        Some(name) => Err(format!("{name} is missing")),
        None => Ok(options),
    }
}
