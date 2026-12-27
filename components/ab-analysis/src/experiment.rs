//! `experiments.json` (S37.18), the registry that `experiments_registry.py` writes.

use jiff::{ToSpan, civil::Date};
use serde::{Deserialize, Serialize};

use crate::Result;

pub const ORGANISATION: &str = "VilnaCRM-Org";
/// So many users of a variant are remembered. Whoever may ask the relay can invent users,
/// and without a limit the state would grow until the job does not fit into its memory.
pub const MAX_USERS: usize = 50_000;

/// Distinct users that every variant needs when the registry names no number.
const DEFAULT_SAMPLE: usize = 100;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Registry {
    schema_version: u32,
    experiments: Vec<Experiment>,
}

/// One experiment in one environment. The registry has more fields; they are ignored.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Experiment {
    pub key: String,
    pub environment: String,
    pub repository: String,
    pub owner: String,
    pub control: String,
    pub variants: Vec<Variant>,
    pub start_date: Date,
    pub maximum_duration_days: u32,
    /// The first day (UTC) on which the experiment may not run any more.
    pub end_date: Date,
    #[serde(default)]
    pub guardrails: Vec<Guardrail>,
    #[serde(default)]
    pub minimum_sample_size: Option<usize>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Variant {
    pub name: String,
}

/// The query returns a result only while the guardrail is broken.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Guardrail {
    pub name: String,
    pub query: String,
}

impl Experiment {
    /// A key that starts again on another day is another experiment.
    pub fn id(&self) -> String {
        format!("{}/{}@{}", self.environment, self.key, self.start_date)
    }

    pub fn sample(&self) -> usize {
        self.minimum_sample_size.unwrap_or(DEFAULT_SAMPLE).max(1)
    }

    pub fn has_variant(&self, name: &str) -> bool {
        self.variants.iter().any(|variant| variant.name == name)
    }

    fn check(&self) -> Result<()> {
        let end = self.start_date.checked_add(i64::from(self.maximum_duration_days).days());
        let problem = if !is_slug(&self.repository) {
            "repository"
        } else if !self.key.split_once('.').is_some_and(|(a, b)| is_slug(a) && is_slug(b)) {
            "key"
        } else if self.environment != "test" && self.environment != "prod" {
            "environment"
        } else if !self.has_variant(&self.control) || self.variants.len() < 2 {
            "control and variants"
        } else if end.ok() != Some(self.end_date) {
            "end date"
        } else if self.sample() > MAX_USERS {
            "minimum sample size"
        } else if !self.guardrails.iter().all(|guardrail| is_slug(&guardrail.name)) {
            "guardrails"
        } else {
            return Ok(());
        };
        Err(format!("the registry has an experiment with a wrong {problem}: {:?}", self.key))
    }
}

fn is_slug(text: &str) -> bool {
    text.len() <= 100
        && text.starts_with(|c: char| c.is_ascii_lowercase() || c.is_ascii_digit())
        && text.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// Reads the registry. One wrong entry refuses the whole file.
pub fn parse(text: &str) -> Result<Vec<Experiment>> {
    let registry: Registry = serde_json::from_str(text)
        .map_err(|error| format!("the registry is not valid: {error}"))?;
    if registry.schema_version != 1 {
        return Err(format!("the registry has the unknown version {}", registry.schema_version));
    }
    let mut experiments = registry.experiments;
    for experiment in &mut experiments {
        let prefix = format!("{ORGANISATION}/");
        if let Some(short) = experiment.repository.strip_prefix(&prefix) {
            experiment.repository = short.to_owned();
        }
        experiment.check()?;
    }
    Ok(experiments)
}
