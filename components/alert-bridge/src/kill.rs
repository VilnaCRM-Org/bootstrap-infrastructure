//! The kill of a flag: a run of `flag-kill.yml` (S37.13). It is safe to ask twice, because
//! the workflow ends green for a flag that is already stopped.

use std::{
    collections::BTreeMap,
    time::{Duration, Instant},
};

use serde_json::json;

use crate::{Result, github::App, is_name};

const WORKFLOW: &str = "flag-kill.yml";
/// Alertmanager sends an alert again when an issue could not be written. The workflow
/// needs some minutes, and each run costs time of a runner.
const REST: Duration = Duration::from_secs(600);

/// The rules of the platform may name every service.
pub const PLATFORM: &str = "observability";

/// The namespaces of a service are `<name>` in prod and `<name>-test` in test.
pub fn namespace(service: &str, environment: &str) -> String {
    if environment == "prod" { service.to_owned() } else { format!("{service}-test") }
}

/// Whether the rule behind an alert may speak about the service in its labels. vmalert sets
/// `namespace` to the one of the rule.
pub fn may_name(labels: &BTreeMap<String, String>, environment: &str) -> bool {
    let get = |name: &str| labels.get(name).map_or("", String::as_str);
    [PLATFORM, &namespace(get("service"), environment)].contains(&get("namespace"))
}

/// The inputs of the workflow (scripts/schemas/flag-kill-inputs.schema.json).
#[derive(Clone, Debug, PartialEq)]
pub struct Kill {
    pub repository: String,
    pub flag: String,
    pub environment: String,
    /// It goes into a public pull request, so it is made of names only.
    pub reason: String,
}

impl Kill {
    /// Reads the labels of a guardrail alert. A service can stop only its own flags. The
    /// render refuses the same names, and the workflow checks the rest again.
    pub fn new(labels: &BTreeMap<String, String>, environment: &str) -> Result<Self> {
        let get = |name: &str| labels.get(name).map_or("", String::as_str);
        let (service, flag) = (get("service"), get("flag"));
        let word = |text: &str| {
            text.starts_with(|c: char| c.is_ascii_lowercase() || c.is_ascii_digit())
                && text.bytes().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
        };
        let name = flag.strip_prefix(service).and_then(|rest| rest.strip_prefix('.'));
        if !word(service) || !is_name(flag) || !name.is_some_and(word) {
            return Err("the alert names no flag of its service".to_owned());
        }
        if !may_name(labels, environment) {
            return Err("the rule belongs to another service than the flag".to_owned());
        }
        Ok(Self {
            repository: service.to_owned(),
            flag: flag.to_owned(),
            environment: environment.to_owned(),
            reason: format!("A guardrail of {flag} is broken in {environment}."),
        })
    }
}

/// Asks for kills, and not again for the same flag within [`REST`].
#[derive(Default)]
pub struct Killer {
    pub app: Option<App>,
    asked: BTreeMap<String, Instant>,
}

impl Killer {
    pub fn new(app: Option<App>) -> Self {
        Self { app, ..Self::default() }
    }

    /// Returns what the issue says about it.
    pub fn ask(&mut self, kill: &Kill) -> Result<String> {
        let Some(app) = &self.app else {
            return Ok(format!(
                "Nothing stops {} by itself, because the kill is not set up here. Start Flag Kill \
                 by hand.",
                kill.flag
            ));
        };
        if self.asked.get(&kill.flag).is_none_or(|at| at.elapsed() >= REST) {
            let inputs = json!({
                "repository": kill.repository,
                "experiment": kill.flag,
                "environment": kill.environment,
                "reason": kill.reason,
            });
            app.dispatch(&app.token("actions")?, WORKFLOW, &inputs)?;
            self.asked.insert(kill.flag.clone(), Instant::now());
        }
        Ok(format!("Flag Kill was started for {}. A started run is not yet a kill.", kill.flag))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn labels(service: &str, flag: &str) -> BTreeMap<String, String> {
        [("service", service), ("flag", flag), ("namespace", "observability")]
            .map(|(name, value)| (name.to_owned(), value.to_owned()))
            .into()
    }

    #[test]
    fn takes_only_a_flag_of_the_service() {
        let kill = Kill::new(&labels("website", "website.new-hero"), "prod").unwrap();
        assert_eq!((kill.repository.as_str(), kill.flag.as_str()), ("website", "website.new-hero"));
        assert!(Kill::new(&labels("website", "website.2hero"), "prod").is_ok());
        let long = |size: usize| format!("website.{}", "a".repeat(size - 8));
        assert!(Kill::new(&labels("website", &long(63)), "prod").is_ok());
        assert!(Kill::new(&labels("website", &long(64)), "prod").is_err());
        for (service, flag) in [
            ("website", "crm.new-hero"),
            ("website", "website."),
            ("website", "website"),
            ("website", "websites.x"),
            ("website", "website.a b"),
            ("", ".x"),
            ("../x", "../x.y"),
        ] {
            assert!(Kill::new(&labels(service, flag), "prod").is_err(), "{service} {flag}");
        }
    }

    #[test]
    fn a_service_stops_only_its_own_flags() {
        let mut labels = labels("website", "website.new-hero");
        for (namespace, environment, allowed) in [
            ("website", "prod", true),
            ("website-test", "test", true),
            ("website-test", "prod", false),
            ("crm", "prod", false),
            ("", "prod", false),
        ] {
            labels.insert("namespace".to_owned(), namespace.to_owned());
            assert_eq!(Kill::new(&labels, environment).is_ok(), allowed, "{namespace}");
        }
    }
}
