//! One issue for one subject, found again by a mark in its first line. The mark also holds
//! the last state, so that a restart of this program forgets nothing.

use std::collections::BTreeMap;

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
    pub label: &'a str,
    pub key: String,
    pub title: String,
    pub bad: bool,
    pub at: i64,
    pub body: &'a dyn Fn(&Mark) -> String,
    /// The comment that tells the people who follow an open issue that it is bad again.
    pub again: &'a str,
}

/// The issues that this process wrote. GitHub may show a new issue in its list only after
/// some seconds, and a label can be missing; without this a second issue would open.
pub type Known = BTreeMap<String, Issue>;

/// Creates the issue, or edits the open one. Returns its number, or `None` when there was
/// nothing to say: something ended that has no open issue.
pub fn put(app: &App, token: &Token, known: &mut Known, entry: &Entry) -> Result<Option<u64>> {
    let mut found = app
        .issues(token, entry.label, true)?
        .into_iter()
        .filter(|issue| Mark::read(issue).is_some_and(|mark| mark.key == entry.key))
        .min_by_key(|issue| issue.number);
    if found.is_none()
        && let Some(issue) = known.get(&entry.key)
    {
        found = app.issue(token, issue.number)?.filter(|issue| issue.state == "open");
    }
    let Some(issue) = found else {
        known.remove(&entry.key);
        if !entry.bad && entry.label == ALERT {
            return Ok(None);
        }
        let mark =
            Mark { key: entry.key.clone(), bad: entry.bad, times: entry.bad.into(), at: entry.at };
        let body = format!("{}\n{}", mark.line(), (entry.body)(&mark));
        let issue = app.create(token, &entry.title, &body, entry.label)?;
        if !issue.labels.iter().any(|label| label.name == entry.label) {
            eprintln!("warning: the issue {} has no label {}", issue.number, entry.label);
        }
        let number = issue.number;
        known.insert(entry.key.clone(), issue);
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
    app.edit(token, issue.number, &format!("{}\n{}", mark.line(), (entry.body)(&mark)))?;
    if again {
        app.comment(token, issue.number, entry.again)?;
    }
    known.insert(entry.key.clone(), issue.clone());
    Ok(Some(issue.number))
}

/// The labels must exist in the repository.
pub const ALERT: &str = "alert";
pub const DRILL: &str = "restore-drill";
