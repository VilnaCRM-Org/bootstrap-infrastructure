use std::{collections::BTreeMap, env, fs, path::Path, process::ExitCode};

use ab_analysis::{
    Result, analysis, experiment, github::GitHub, http_agent, metrics::Prometheus,
    source::JsonLines, state::write_json,
};
use jiff::Timestamp;

const OPTIONS: [&str; 6] =
    ["--experiments", "--events", "--state", "--report", "--metrics-url", "--credentials"];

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
    let registry = fs::read_to_string(option("--experiments"))
        .map_err(|error| format!("cannot read the registry: {error}"))?;
    let agent = http_agent();
    let metrics = Prometheus { address: option("--metrics-url").to_owned(), agent: agent.clone() };
    let github = GitHub {
        api: options.get("--api-url").cloned().unwrap_or("https://api.github.com".to_owned()),
        credentials: option("--credentials").into(),
        agent,
        now: Timestamp::now,
    };
    let report = analysis::run(
        Timestamp::now(),
        experiment::parse(&registry)?,
        Path::new(option("--state")),
        &mut JsonLines(option("--events").into()),
        &metrics,
        &github,
    )?;
    write_json(Path::new(option("--report")), &report)?;
    Ok(report.errors)
}

/// `--api-url` is for tests only.
fn parse(mut args: impl Iterator<Item = String>) -> Result<BTreeMap<String, String>> {
    let mut options = BTreeMap::new();
    while let Some(name) = args.next() {
        if !OPTIONS.contains(&name.as_str()) && name != "--api-url" {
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
