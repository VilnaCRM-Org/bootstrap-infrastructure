//! One issue for one subject, found again by a mark in its first line. The mark also holds
//! the last state, so that a restart of this program forgets nothing.

use std::{
    collections::{BTreeMap, BTreeSet},
    time::{Duration, Instant},
};

use serde::{Deserialize, Serialize};

use crate::{
    Result,
    github::{App, Issue, Token},
};

const OPEN: &str = "<!-- alert-bridge ";
const CLOSE: &str = " -->";

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Mark {
    /// `<environment>/<name>` or `<environment>/<name>/<service>`; only names in it.
    pub key: String,
    /// `true` while the alert fires, or after a failed drill.
    pub bad: bool,
    /// How often it became bad.
    pub times: u32,
    /// Unix time of the last change.
    pub at: i64,
}

impl Mark {
    /// Only the first line counts, so no text further down can pass for a mark.
    pub fn read(issue: &Issue) -> Option<Self> {
        let line = issue.body.as_deref()?.lines().next()?;
        serde_json::from_str(line.trim_end().strip_prefix(OPEN)?.strip_suffix(CLOSE)?).ok()
    }

    fn line(&self) -> String {
        let text = serde_json::to_string(self).expect("a mark has only plain fields");
        format!("{OPEN}{text}{CLOSE}")
    }
}

/// What [`put`] writes. `body` gets the mark and is the text below it.
pub struct Entry<'a> {
    /// The namespace that caused it. Each has its own limit of new issues.
    pub origin: &'a str,
    pub label: &'a str,
    pub key: String,
    pub title: String,
    pub bad: bool,
    pub at: i64,
    /// It also gets the old text of an open issue.
    pub body: &'a dyn Fn(&Mark, Option<&str>) -> String,
    /// The comment that tells the people who follow an open issue that it is bad again.
    pub again: &'a str,
}

/// The issues that this process wrote. GitHub may show a new issue in its list only after
/// some seconds, and a label can be missing; without this a second issue would open.
#[derive(Default)]
pub struct Known {
    issues: BTreeMap<String, Issue>,
    /// When new issues opened, for each origin.
    created: BTreeMap<String, Vec<Instant>>,
    /// Issues whose followers were told, while the new state is not written yet.
    told: BTreeSet<String>,
}

/// More new issues of one origin in an hour than this are a wrong rule, not news.
const MAX_NEW: usize = 20;
const HOUR: Duration = Duration::from_secs(3600);

/// Creates the issue, or edits the open one. Returns its number, or `None` when there was
/// nothing to say: something ended that has no open issue.
pub fn put(app: &App, token: &Token, known: &mut Known, entry: &Entry) -> Result<Option<u64>> {
    let mut found = app
        .issues(token, entry.label, true)?
        .into_iter()
        .filter(|issue| Mark::read(issue).is_some_and(|mark| mark.key == entry.key))
        .min_by_key(|issue| issue.number);
    if found.is_none()
        && let Some(issue) = known.issues.get(&entry.key)
    {
        found = app.issue(token, issue.number)?.filter(|issue| issue.state == "open");
    }
    let Some(issue) = found else {
        known.issues.remove(&entry.key);
        known.told.remove(&entry.key);
        if !entry.bad && entry.label == ALERT {
            return Ok(None);
        }
        let mark =
            Mark { key: entry.key.clone(), bad: entry.bad, times: entry.bad.into(), at: entry.at };
        let body = format!("{}\n{}", mark.line(), (entry.body)(&mark, None));
        let created = known.created.entry(entry.origin.to_owned()).or_default();
        created.retain(|at| at.elapsed() < HOUR);
        if created.len() >= MAX_NEW {
            return Err(format!("more than {MAX_NEW} new issues in an hour"));
        }
        let issue = app.create(token, &entry.title, &body, entry.label)?;
        if !issue.labels.iter().any(|label| label.name == entry.label) {
            eprintln!("warning: the issue {} has no label {}", issue.number, entry.label);
        }
        let number = issue.number;
        known.issues.insert(entry.key.clone(), issue);
        created.push(Instant::now());
        return Ok(Some(number));
    };
    let old = Mark::read(&issue);
    let again = entry.bad && !old.as_ref().is_some_and(|mark| mark.bad);
    let mark = Mark {
        key: entry.key.clone(),
        bad: entry.bad,
        times: old.map_or(0, |mark| mark.times) + u32::from(again),
        at: entry.at,
    };
    let body = (entry.body)(&mark, issue.body.as_deref());
    // Before the edit, which writes the new state: a comment that fails is then sent again.
    if again && !known.told.contains(&entry.key) {
        app.comment(token, issue.number, entry.again)?;
        known.told.insert(entry.key.clone());
    }
    app.edit(token, issue.number, &format!("{}\n{body}", mark.line()))?;
    known.told.remove(&entry.key);
    known.issues.insert(entry.key.clone(), issue.clone());
    Ok(Some(issue.number))
}

/// The labels must exist in the repository.
pub const ALERT: &str = "alert";
pub const DRILL: &str = "restore-drill";
