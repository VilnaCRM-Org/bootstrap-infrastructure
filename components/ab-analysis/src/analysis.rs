//! One run of the job.

use std::path::Path;

use jiff::{SignedDuration, Timestamp, civil::Date, tz::TimeZone};
use serde::Serialize;

use crate::{
    Result,
    event::{self, Event},
    experiment::{Experiment, MAX_USERS, Variant},
    github::{KillRequest, Platform, Post},
    metrics::Metrics,
    source::EventSource,
    state::{Kill, State, Tracked},
};

const BATCH: usize = 10_000;
/// The registry is written after a kill and every 30 minutes, but GitHub drops many runs.
const ASK_AGAIN: SignedDuration = SignedDuration::from_mins(60);
/// After so many requests without an effect a person has to look.
const TOO_MANY: u32 = 3;

/// What the run found out. `errors` is not empty when a person has to look at the job.
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Report {
    pub generated_at: Timestamp,
    pub events: Events,
    pub experiments: Vec<Finding>,
    pub errors: Vec<String>,
}

#[derive(Debug, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Events {
    pub read: u64,
    pub counted: u64,
    pub forced: u64,
    /// Records that break the schema.
    pub invalid: u64,
    /// No known experiment, no known variant, or outside the dates of the experiment.
    pub ignored: u64,
    /// Records that Kafka deleted before this job had read them.
    pub lost: u64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Outcome {
    Planned,
    /// Enough data, and no guardrail is broken.
    Running,
    /// Too little data or no answer. Nothing is ended because of it.
    Inconclusive,
    /// The workflow was asked to end it. Only the registry shows that it has ended.
    KillRequested,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Finding {
    pub key: String,
    pub environment: String,
    pub repository: String,
    pub owner: String,
    pub end_date: Date,
    pub outcome: Outcome,
    pub reason: String,
    pub minimum_sample_size: usize,
    pub enough_data: bool,
    pub forced: u64,
    pub variants: Vec<Summary>,
    pub kill: Option<Kill>,
}

#[derive(Debug, PartialEq, Serialize)]
pub struct Summary {
    pub name: String,
    pub control: bool,
    pub evaluations: u64,
    pub users: usize,
}

/// Reads all new events, judges every experiment and saves the state in `state_file`.
pub fn run(
    now: Timestamp,
    registry: Vec<Experiment>,
    state_file: &Path,
    source: &mut dyn EventSource,
    metrics: &dyn Metrics,
    platform: &dyn Platform,
) -> Result<Report> {
    let mut state = State::load(state_file)?;
    let today = now.to_zoned(TimeZone::UTC).date();
    update(&mut state, registry);
    let mut errors = Vec::new();
    let mut events = Events::default();
    // Without events the maximum duration still counts, so the run goes on.
    let read = read_events(&mut state, state_file, source, &mut events);
    let complete = read.is_ok();
    errors.extend(read.err());
    if events.lost > 0 {
        errors.push(format!("{} events were deleted before they were read", events.lost));
    }
    state.save(state_file)?;
    for tracked in std::mem::take(&mut state.ended) {
        // One that cannot be posted waits for the next run and stops no other.
        if let Err(error) = platform.post(&result(&tracked)) {
            errors.push(format!("result of {}: {error}", tracked.experiment.id()));
            state.ended.push(tracked);
        }
    }

    let mut findings = Vec::new();
    let ids: Vec<String> = state.experiments.keys().cloned().collect();
    for id in ids {
        let tracked = &state.experiments[&id];
        let (outcome, reason) = judge(tracked, today, complete, metrics, &mut errors);
        let (mut outcome, mut reason) = (outcome, reason);
        let requests = tracked.kill.as_ref().map_or(0, |kill| kill.requests);
        let waiting = tracked.kill.as_ref().is_some_and(|kill| now < kill.requested_at + ASK_AGAIN);
        if outcome == Outcome::KillRequested && !waiting {
            match platform.kill(&request(&tracked.experiment, &reason)) {
                Ok(()) => {
                    let kill =
                        Kill { requested_at: now, requests: requests + 1, reason: reason.clone() };
                    state.experiments.get_mut(&id).expect("the id is a key").kill = Some(kill);
                    // At once: after a crash the next run must not ask again.
                    state.save(state_file)?;
                }
                Err(error) => {
                    errors.push(format!("{id}: {error}"));
                    outcome = Outcome::Inconclusive;
                    reason = format!("{reason} The kill failed, and the next run tries again.");
                }
            }
        }
        let tracked = &state.experiments[&id];
        // In every run, not only when it asks again: the alert needs an error that stays.
        if let Some(kill) = tracked.kill.as_ref().filter(|kill| kill.requests > TOO_MANY) {
            let earlier = kill.requests - 1;
            errors.push(format!("{id}: still in the registry after {earlier} kills"));
        }
        findings.push(finding(tracked, outcome, reason));
    }
    state.save(state_file)?;
    Ok(Report { generated_at: now, events, experiments: findings, errors })
}

/// Takes the registry over. It lists an experiment as long as the flag can serve a variant,
/// also after the last day. So one that is gone from it has ended.
fn update(state: &mut State, registry: Vec<Experiment>) {
    let current: Vec<String> = registry.iter().map(Experiment::id).collect();
    let gone: Vec<String> =
        state.experiments.keys().filter(|id| !current.contains(id)).cloned().collect();
    for tracked in gone.iter().filter_map(|id| state.experiments.remove(id)) {
        // An experiment that nobody saw has no result.
        if !tracked.variants.is_empty() {
            state.ended.push(tracked);
        }
    }
    for experiment in registry {
        state
            .experiments
            .entry(experiment.id())
            .and_modify(|tracked| tracked.experiment = experiment.clone())
            .or_insert_with(|| Tracked {
                experiment: experiment.clone(),
                variants: Default::default(),
                forced: 0,
                kill: None,
            });
    }
}

fn read_events(
    state: &mut State,
    state_file: &Path,
    source: &mut dyn EventSource,
    events: &mut Events,
) -> Result<()> {
    loop {
        let batch = source.read(&state.offsets, BATCH)?;
        events.lost += batch.lost;
        if batch.payloads.is_empty() {
            state.offsets = batch.next;
            return Ok(());
        }
        for payload in &batch.payloads {
            events.read += 1;
            match event::parse(payload) {
                None => events.invalid += 1,
                Some(event) => count(state, &event, events),
            }
        }
        state.offsets = batch.next;
        state.save(state_file)?;
    }
}

fn count(state: &mut State, event: &Event, events: &mut Events) {
    let data = &event.data;
    let day = event.occurred_at.to_zoned(TimeZone::UTC).date();
    let tracked = state.experiments.values_mut().find(|tracked| {
        let experiment = &tracked.experiment;
        experiment.key == data.flag_key
            && experiment.environment == data.environment
            && experiment.has_variant(&data.variant)
            && (experiment.start_date..experiment.end_date).contains(&day)
    });
    let Some(tracked) = tracked else {
        events.ignored += 1;
        return;
    };
    if data.forced {
        events.forced += 1;
        tracked.forced += 1;
        return;
    }
    events.counted += 1;
    let count = tracked.variants.entry(data.variant.clone()).or_default();
    count.evaluations += 1;
    if count.users.len() < MAX_USERS {
        count.users.insert(data.targeting_key_hash[..16].to_owned());
    }
}

fn judge(
    tracked: &Tracked,
    today: Date,
    complete: bool,
    metrics: &dyn Metrics,
    errors: &mut Vec<String>,
) -> (Outcome, String) {
    let experiment = &tracked.experiment;
    let inconclusive = |reason: &str| (Outcome::Inconclusive, reason.to_owned());
    if let Some(kill) = &tracked.kill {
        return (Outcome::KillRequested, kill.reason.clone());
    }
    if today < experiment.start_date {
        return (Outcome::Planned, "The experiment has not started.".to_owned());
    }
    if today >= experiment.end_date {
        let reason =
            format!("The maximum duration of the experiment ended on {}.", experiment.end_date);
        return (Outcome::KillRequested, reason);
    }
    if !complete {
        return inconclusive("The events could not be read.");
    }
    if !enough(tracked) {
        return inconclusive("Too few users have seen a variant.");
    }
    if experiment.guardrails.is_empty() {
        return inconclusive("The registry names no guardrail query.");
    }
    let (mut broken, mut unknown) = (Vec::new(), false);
    for guardrail in &experiment.guardrails {
        match metrics.has_result(&guardrail.query) {
            Ok(true) => broken.push(guardrail.name.as_str()),
            Ok(false) => {}
            Err(error) => {
                errors.push(format!("{}: guardrail {}: {error}", experiment.id(), guardrail.name));
                unknown = true;
            }
        }
    }
    if !broken.is_empty() {
        return (Outcome::KillRequested, format!("Broken guardrail: {}.", broken.join(", ")));
    }
    if unknown {
        return inconclusive("A guardrail query has no answer.");
    }
    (Outcome::Running, "No guardrail is broken.".to_owned())
}

fn enough(tracked: &Tracked) -> bool {
    let experiment = &tracked.experiment;
    experiment.variants.iter().all(|variant| {
        let users = tracked.variants.get(&variant.name).map_or(0, |count| count.users.len());
        users >= experiment.sample()
    })
}

fn request(experiment: &Experiment, reason: &str) -> KillRequest {
    KillRequest {
        repository: experiment.repository.clone(),
        experiment: experiment.key.clone(),
        environment: experiment.environment.clone(),
        reason: reason.to_owned(),
    }
}

fn result(tracked: &Tracked) -> Post {
    let experiment = &tracked.experiment;
    let reason = match &tracked.kill {
        Some(kill) => kill.reason.as_str(),
        None => "Somebody else ended it, or its flag was removed.",
    };
    let enough = if enough(tracked) {
        "Every variant had enough users."
    } else {
        "**Inconclusive:** too few users have seen a variant."
    };
    let mut body = format!(
        "The experiment `{}` in {} has ended. {reason}\n\n{enough} The minimum is {} for each \
         variant.\n\n| Variant | Evaluations | Users |\n| --- | --- | --- |\n",
        experiment.key,
        experiment.environment,
        experiment.sample()
    );
    for summary in summaries(tracked) {
        let control = if summary.control { " (control)" } else { "" };
        let name = summary.name.replace(['`', '|', '\n'], " ");
        let more = if summary.users == MAX_USERS { " or more" } else { "" };
        body +=
            &format!("| `{name}`{control} | {} | {}{more} |\n", summary.evaluations, summary.users);
    }
    body += &format!(
        "\nForced evaluations of testers, not counted above: {}. This job names no winner: \
         {} decides with the metrics of the experiment.\n",
        tracked.forced, experiment.owner
    );
    Post {
        repository: experiment.repository.clone(),
        title: format!(
            "Result of the experiment {} ({}, started {})",
            experiment.key, experiment.environment, experiment.start_date
        ),
        body,
    }
}

fn summaries(tracked: &Tracked) -> Vec<Summary> {
    let experiment = &tracked.experiment;
    let summary = |variant: &Variant| {
        let count = tracked.variants.get(&variant.name);
        Summary {
            name: variant.name.clone(),
            control: variant.name == experiment.control,
            evaluations: count.map_or(0, |count| count.evaluations),
            users: count.map_or(0, |count| count.users.len()),
        }
    };
    experiment.variants.iter().map(summary).collect()
}

fn finding(tracked: &Tracked, outcome: Outcome, reason: String) -> Finding {
    let experiment = &tracked.experiment;
    Finding {
        key: experiment.key.clone(),
        environment: experiment.environment.clone(),
        repository: experiment.repository.clone(),
        owner: experiment.owner.clone(),
        end_date: experiment.end_date,
        outcome,
        reason,
        minimum_sample_size: experiment.sample(),
        enough_data: enough(tracked),
        forced: tracked.forced,
        variants: summaries(tracked),
        kill: tracked.kill.clone(),
    }
}
