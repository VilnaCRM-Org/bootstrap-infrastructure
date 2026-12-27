//! What the program answers. Each request is handled alone, so two reports about the same
//! thing cannot open two issues.

use std::{
    collections::BTreeMap,
    fmt::Write,
    io::Read,
    sync::{Mutex, MutexGuard, PoisonError},
};

use jiff::Timestamp;
use tiny_http::{Method, Request, Response, Server};

use crate::{
    Result,
    alert::Group,
    drill::{Report, Results},
    evidence::Sources,
    github::App,
    issue::{self, Entry, Known, Mark},
    kill::{Kill, Killer, namespace},
};

const MAX_BODY: u64 = 1024 * 1024;
/// GitHub refuses a longer issue.
const MAX_ISSUE: usize = 60_000;
/// Starts the last lines of every issue.
const END: &str = "\n---\nWritten by";

pub struct Bridge {
    /// `test` or `prod`.
    pub environment: String,
    pub app: App,
    pub sources: Sources,
    /// The drills that may report. Another name is refused.
    pub drills: Vec<String>,
    pub work: Mutex<Work>,
    /// Apart from `work`, so that a report never keeps a kill waiting.
    pub drill_issues: Mutex<Known>,
    pub numbers: Mutex<Numbers>,
}

/// Held during a whole request, also while GitHub answers.
#[derive(Default)]
pub struct Work {
    pub killer: Killer,
    pub known: Known,
}

/// What `/metrics` shows. Held only for a moment, so a slow GitHub delays no scrape.
#[derive(Default)]
pub struct Numbers {
    drills: Results,
    failures: BTreeMap<&'static str, u64>,
}

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Which requests a port takes. A program that may send a drill must not send an alert,
/// because an alert can stop a flag.
#[derive(Clone, Copy, PartialEq)]
pub enum Door {
    Alerts,
    Drills,
    /// Health and metrics.
    Numbers,
}

/// Why nothing was done: the request is wrong, or it should come again.
#[derive(Debug, PartialEq)]
pub enum Trouble {
    Bad(String),
    Later(String),
}

impl Bridge {
    /// The kill comes first: it matters more than the record of it.
    pub fn alerts(&self, body: &[u8]) -> std::result::Result<(), Trouble> {
        let group = Group::read(body).map_err(Trouble::Bad)?;
        let work = &mut *lock(&self.work);
        let mut failed: Option<String> = None;
        let mut kills = Vec::new();
        let mut asked: Vec<Kill> = Vec::new();
        for alert in group.firing().into_iter().filter(|alert| alert.wants_kill()) {
            // A rule that names no flag of its own is wrong for ever, so it is not asked again.
            let (result, again) = match Kill::new(&alert.labels, &self.environment) {
                Ok(kill) if asked.contains(&kill) => continue,
                Ok(kill) => {
                    asked.push(kill.clone());
                    (work.killer.ask(&kill), true)
                }
                Err(error) => (Err(error), false),
            };
            kills.push(result.unwrap_or_else(|error| {
                self.failed("kill");
                let text = format!("Flag Kill was not started: {error}. Start it by hand.");
                failed = failed.take().or(again.then_some(error));
                text
            }));
        }
        let firing = group.firing();
        let evidence = firing.first().map(|alert| {
            let namespace =
                group.service(&self.environment).map(|name| namespace(name, &self.environment));
            (self.sources.query(&alert.generator_url), self.sources.log(namespace.as_deref()))
        });
        let now = Timestamp::now();
        let entry = Entry {
            origin: group.origin(),
            label: issue::ALERT,
            key: group.key(&self.environment),
            title: group.title(&self.environment),
            bad: !firing.is_empty(),
            at: now.as_second(),
            body: &|mark, old| {
                let mut text = state_line(mark, "It fires", "It has ended", now);
                if let Some((query, logs)) = &evidence {
                    block(&mut text, "Alerts", &group.lines());
                    kills.iter().for_each(|line| {
                        let _ = write!(text, "\n**{line}**\n");
                    });
                    block(&mut text, "Result of the query, when the alert arrived", query);
                    block(&mut text, "Logs of the service", logs);
                } else if let Some(old) = old {
                    // What was found while it fired is what a person needs afterwards.
                    text.push_str(kept(old));
                }
                finish(text, "docs/alert-bridge.md")
            },
            again: "The alert fires again. The text above has the new numbers.",
        };
        let written = self.write(&mut work.known, &entry);
        // A kill that did not start is asked again, together with the issue.
        written.and(failed.map_or(Ok(()), Err)).map_err(Trouble::Later)
    }

    pub fn drill(&self, body: &[u8]) -> std::result::Result<(), Trouble> {
        let report = Report::read(body).map_err(Trouble::Bad)?;
        if !self.drills.contains(&report.drill) {
            return Err(Trouble::Bad("this drill may not report".to_owned()));
        }
        let known = &mut *lock(&self.drill_issues);
        let now = Timestamp::now();
        // Before the issue: the alert must also fire when GitHub is away.
        lock(&self.numbers).drills.set(&report.drill, !report.passed, now.as_second());
        let entry = Entry {
            origin: "drills",
            label: issue::DRILL,
            key: report.key(&self.environment),
            title: format!("[{}] Restore drill: {}", self.environment, report.drill),
            bad: !report.passed,
            at: now.as_second(),
            body: &|mark, _| {
                let mut text =
                    state_line(mark, "The last drill failed", "The last drill passed", now);
                block(&mut text, "Report", &report.shown());
                finish(text, "docs/runbooks/postgres-restore-drill.md")
            },
            again: "The restore drill failed. The text above has the report.",
        };
        self.write(known, &entry).map_err(Trouble::Later)
    }

    fn write(&self, known: &mut Known, entry: &Entry) -> Result<()> {
        let result =
            self.app.token("issues").and_then(|token| issue::put(&self.app, &token, known, entry));
        result.map(|_| ()).inspect_err(|_| self.failed("issue"))
    }

    fn failed(&self, target: &'static str) {
        *lock(&self.numbers).failures.entry(target).or_default() += 1;
    }

    /// Reads the last drills from the issues. Called at the start until it works.
    pub fn remember(&self) -> Result<()> {
        let issues = self.app.issues(&self.app.token("issues")?, issue::DRILL, false)?;
        let prefix = format!("{}/", self.environment);
        let now = Timestamp::now().as_second();
        for mark in issues.iter().filter_map(Mark::read) {
            let name = mark.key.strip_prefix(&prefix);
            if let Some(drill) = self.drills.iter().find(|drill| name == Some(drill.as_str())) {
                // A time in the future would beat every later report.
                lock(&self.numbers).drills.set(drill, mark.bad, mark.at.min(now));
            }
        }
        Ok(())
    }

    pub fn metrics(&self) -> String {
        let numbers = lock(&self.numbers);
        let mut text = numbers.drills.metrics();
        for target in ["issue", "kill"] {
            let count = numbers.failures.get(target).unwrap_or(&0);
            let _ = writeln!(text, "alert_bridge_failures_total{{target=\"{target}\"}} {count}");
        }
        text
    }

    /// Answers one port for ever.
    pub fn serve(&self, server: &Server, door: Door) {
        for request in server.incoming_requests() {
            self.answer(request, door);
        }
    }

    fn answer(&self, mut request: Request, door: Door) {
        let path = request.url().to_owned();
        let (status, text) = match (request.method(), path.as_str(), door) {
            (Method::Get, "/healthz", Door::Numbers) => (200, "ok\n".to_owned()),
            (Method::Get, "/metrics", Door::Numbers) => (200, self.metrics()),
            (Method::Post, "/alerts", Door::Alerts) | (Method::Post, "/drills", Door::Drills) => {
                let mut body = Vec::new();
                let read = request.as_reader().take(MAX_BODY + 1).read_to_end(&mut body);
                let result = match read {
                    Ok(size) if size as u64 <= MAX_BODY && door == Door::Alerts => {
                        self.alerts(&body)
                    }
                    Ok(size) if size as u64 <= MAX_BODY => self.drill(&body),
                    _ => Err(Trouble::Bad("the request is cut or too large".to_owned())),
                };
                match result {
                    Ok(()) => (200, "ok\n".to_owned()),
                    Err(Trouble::Bad(error)) => (400, format!("{error}\n")),
                    Err(Trouble::Later(error)) => (503, format!("{error}\n")),
                }
            }
            _ => (404, "not found\n".to_owned()),
        };
        if status >= 400 {
            eprintln!("error: {} HTTP {status}: {}", request.method(), text.trim_end());
        }
        let _ = request.respond(Response::from_string(text).with_status_code(status));
    }
}

fn state_line(mark: &Mark, bad: &str, good: &str, now: Timestamp) -> String {
    let state = if mark.bad { bad } else { good };
    let times = match mark.times {
        0 | 1 => String::new(),
        times => format!(" It happened {times} times since this issue opened."),
    };
    format!("**{state}.** Last change: {now:.0}.{times}\n")
}

/// The lines are already clean and hold no backtick, so nothing can end the block.
fn block(text: &mut String, title: &str, lines: &[String]) {
    if !lines.is_empty() {
        let _ = write!(text, "\n### {title}\n\n```text\n{}\n```\n", lines.join("\n"));
    }
}

/// The blocks of an old text, without its state and its end.
fn kept(old: &str) -> &str {
    let start = old.find("\n### ").unwrap_or(old.len());
    let text = &old[start..];
    &text[..text.rfind(END).unwrap_or(text.len())]
}

fn finish(mut text: String, page: &str) -> String {
    if text.len() > MAX_ISSUE {
        text.truncate(text.floor_char_boundary(MAX_ISSUE));
        // An odd number of marks means that the cut is inside a block.
        let open = text.lines().filter(|line| line.starts_with("```")).count() % 2 == 1;
        text.push_str(if open { "\n```\n\nThe rest is cut.\n" } else { "\n\nThe rest is cut.\n" });
    }
    let _ = writeln!(
        text,
        "{END} [alert-bridge](https://github.com/VilnaCRM-Org/bootstrap-infrastructure/\
         blob/main/{page}). It edits this text; write into a comment. It never closes the issue."
    );
    text
}
