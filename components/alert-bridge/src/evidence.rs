//! The numbers behind an alert at the time when it arrives: the result of its own query,
//! and what the service logged. A failure becomes a line of the issue and never stops it.

use std::collections::BTreeMap;

use serde::Deserialize;

use crate::{MAX_ANSWER, Result, is_name, redact};

const MAX_ROWS: usize = 10;
/// The level is a text of the service, so only these words are shown.
const LEVELS: [&str; 9] =
    ["trace", "debug", "info", "notice", "warn", "warning", "error", "critical", "fatal"];
/// Labels that may be public. Not `instance`, which is an address, nor `node` and `pod`.
pub const PUBLIC_LABELS: [&str; 17] = [
    "alertname",
    "severity",
    "service",
    "environment",
    "name",
    "job",
    "flag",
    "drill",
    "host",
    "revision",
    "source",
    "container",
    "exported_namespace",
    "resource",
    "probe",
    "guardrail",
    // Of `AlertBridgeFails`: `issue` or `kill`.
    "target",
];

pub struct Sources {
    pub metrics: String,
    /// Without an address the issue says that there are no logs.
    pub logs: Option<String>,
    /// Lines of the log, not only their number. The issues are public.
    pub log_lines: bool,
    pub agent: ureq::Agent,
}

/// The labels that everybody may see, as `name="value"`.
pub fn labels(all: &BTreeMap<String, String>) -> String {
    let shown = PUBLIC_LABELS.iter().filter_map(|name| {
        let value = all.get(*name)?;
        Some(format!("{name}=\"{}\"", redact::in_block(value)))
    });
    format!("{{{}}}", shown.collect::<Vec<_>>().join(", "))
}

/// The expression that vmalert puts into the address of the source of an alert
/// (`external.alert.source` in platform/addons/observability/templates/alerting.yaml).
pub fn expression(source: &str) -> Option<String> {
    let (_, query) = source.split_once('?')?;
    let value = query.split('&').find_map(|part| part.strip_prefix("expr="))?;
    let mut bytes = Vec::with_capacity(value.len());
    let mut rest = value.as_bytes();
    while let [first, tail @ ..] = rest {
        rest = tail;
        bytes.push(match (first, tail) {
            (b'+', _) => b' ',
            (b'%', [high, low, after @ ..]) => {
                rest = after;
                let digit = |c: &u8| (*c as char).to_digit(16);
                u8::try_from(digit(high)? * 16 + digit(low)?).ok()?
            }
            _ => *first,
        });
    }
    String::from_utf8(bytes).ok().filter(|text| !text.trim().is_empty())
}

impl Sources {
    /// The lines for the issue.
    pub fn query(&self, source: &str) -> Vec<String> {
        let Some(expression) = expression(source) else {
            return vec!["The alert names no query.".to_owned()];
        };
        let mut lines = vec![format!("Query: {}", redact::in_block(&expression))];
        match self.metrics(&expression) {
            Ok(rows) if rows.is_empty() => {
                lines.push("No result: the condition no longer holds.".to_owned());
            }
            Ok(rows) => lines.extend(rows),
            Err(error) => lines.push(format!("The evidence query failed: {error}.")),
        }
        lines
    }

    fn metrics(&self, expression: &str) -> Result<Vec<String>> {
        #[derive(Deserialize)]
        struct Answer {
            data: Data,
        }
        #[derive(Deserialize)]
        struct Data {
            result: Vec<Row>,
        }
        #[derive(Deserialize)]
        struct Row {
            metric: BTreeMap<String, String>,
            value: (f64, String),
        }
        let url = format!("{}/api/v1/query", self.metrics);
        let text = self.ask(&url, expression, "the metrics store")?;
        let answer: Answer = serde_json::from_str(&text)
            .map_err(|_| "the answer of the metrics store is not understood".to_owned())?;
        let rows = answer.data.result;
        let more = rows.len().saturating_sub(MAX_ROWS);
        let mut lines: Vec<String> = rows
            .iter()
            .take(MAX_ROWS)
            .map(|row| format!("{} {}", labels(&row.metric), redact::in_block(&row.value.1)))
            .collect();
        if more > 0 {
            lines.push(format!("and {more} more"));
        }
        Ok(lines)
    }

    /// `namespace` is the one of the service, or `None` when the alert is about none.
    pub fn log(&self, namespace: Option<&str>) -> Vec<String> {
        let Some(address) = &self.logs else {
            return vec!["No log store is connected.".to_owned()];
        };
        let Some(namespace) = namespace.filter(|name| is_name(name)) else {
            return vec!["The alert is about no service, so there are no logs.".to_owned()];
        };
        let url = format!("{address}/select/logsql/query");
        let lines = format!("{{kind=\"app\",namespace=\"{namespace}\"}} _time:15m");
        let count = format!("{lines} | stats by (container, level) count() lines | limit 20");
        let mut shown = match self.logs(&url, &count) {
            Ok(rows) if rows.is_empty() => vec!["Nothing was logged in 15 minutes.".to_owned()],
            Ok(rows) => rows,
            Err(error) => vec![format!("The log query failed: {error}.")],
        };
        if self.log_lines {
            let last = format!(
                "{lines} | sort by (_time desc) | limit {MAX_ROWS} | fields _time, level, _msg"
            );
            match self.logs(&url, &last) {
                Ok(rows) => shown.extend(rows),
                Err(error) => shown.push(format!("The log query failed: {error}.")),
            }
        }
        shown
    }

    /// Each line of the answer is one JSON object with texts.
    fn logs(&self, url: &str, query: &str) -> Result<Vec<String>> {
        let text = self.ask(url, query, "the log store")?;
        text.lines()
            .filter(|line| !line.is_empty())
            .map(|line| {
                let row: BTreeMap<String, String> = serde_json::from_str(line)
                    .map_err(|_| "the answer of the log store is not understood".to_owned())?;
                let get = |name: &str| row.get(name).map_or("-", String::as_str);
                let level = get("level").to_ascii_lowercase();
                let level = match row.get("level") {
                    Some(_) if !LEVELS.contains(&level.as_str()) => "other",
                    _ => level.as_str(),
                };
                Ok(match row.get("lines") {
                    Some(count) => redact::in_block(&format!(
                        "15 minutes: {count} lines, container {}, level {}",
                        Some(get("container")).filter(|name| is_name(name)).unwrap_or("-"),
                        level
                    )),
                    None => {
                        redact::in_block(&format!("{} {} {}", get("_time"), level, get("_msg")))
                    }
                })
            })
            .collect()
    }

    fn ask(&self, url: &str, query: &str, what: &str) -> Result<String> {
        let mut response = self
            .agent
            .post(url)
            .send_form([("query", query)])
            .map_err(|_| format!("{what} does not answer"))?;
        if !response.status().is_success() {
            return Err(format!("{what} answers HTTP {}", response.status().as_u16()));
        }
        let body = response.body_mut().with_config().limit(MAX_ANSWER);
        body.read_to_string().map_err(|_| format!("the answer of {what} is cut or too large"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_expression_of_the_source() {
        assert_eq!(
            expression("http://vmalert/q?expr=up%7Bjob%3D%22a%22%7D+%3E+0&x=1").as_deref(),
            Some("up{job=\"a\"} > 0")
        );
        for bad in ["", "http://vmalert/q", "http://v/q?expr=", "http://v/q?expr=%zz"] {
            assert_eq!(expression(bad), None);
        }
        assert_eq!(expression("http://v/q?expr=a%2").as_deref(), Some("a%2"));
    }

    #[test]
    fn shows_only_public_labels() {
        let all =
            [("service", "website"), ("instance", "10.42.0.7:9100"), ("pod", "x"), ("node", "n1")]
                .map(|(name, value)| (name.to_owned(), value.to_owned()));
        assert_eq!(labels(&all.into()), "{service=\"website\"}");
    }
}
