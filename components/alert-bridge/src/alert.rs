//! The webhook of Alertmanager. It sends one group for each alert name and service, and
//! sends it again until the answer is 200.

use std::collections::BTreeMap;

use jiff::Timestamp;
use serde::Deserialize;

use crate::{Result, evidence, evidence::PUBLIC_LABELS, is_name, kill, redact};

/// More alerts of one group are only counted.
const MAX_ALERTS: usize = 10;
/// Labels that are not shown, and whose values are ordinary words of our own rules.
const HARMLESS: [&str; 3] = ["namespace", "alertgroup", "action"];

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Group {
    pub alerts: Vec<Alert>,
    #[serde(default)]
    pub truncated_alerts: u64,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Alert {
    pub status: Status,
    pub labels: BTreeMap<String, String>,
    #[serde(default)]
    pub annotations: BTreeMap<String, String>,
    pub starts_at: Timestamp,
    #[serde(default, rename = "generatorURL")]
    pub generator_url: String,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Status {
    Firing,
    Resolved,
}

impl Group {
    pub fn read(body: &[u8]) -> Result<Self> {
        let group: Self =
            serde_json::from_slice(body).map_err(|_| "this is no webhook of Alertmanager")?;
        let first = group.alerts.first().ok_or("the group has no alert")?;
        let name = first.name();
        if !is_name(name) || group.alerts.iter().any(|alert| alert.name() != name) {
            return Err("the group has no alert name, or several".to_owned());
        }
        Ok(group)
    }

    pub fn name(&self) -> &str {
        self.alerts[0].name()
    }

    /// The service that all alerts name, when their rules may speak about it. So a rule of
    /// one service writes nothing into the issue of another.
    pub fn service(&self, environment: &str) -> Option<&str> {
        let owned = |alert: &Alert| kill::may_name(&alert.labels, environment);
        self.shared("service").filter(|_| self.alerts.iter().all(owned))
    }

    fn shared(&self, label: &str) -> Option<&str> {
        let first = self.alerts[0].label(label).filter(|name| is_name(name));
        first.filter(|_| self.alerts.iter().all(|alert| alert.label(label) == first))
    }

    /// The namespace of the rule, which vmalert sets.
    pub fn origin(&self) -> &str {
        self.shared("namespace").unwrap_or("no-namespace")
    }

    /// The flag of the service, else the service.
    fn subject(&self, environment: &str) -> Option<&str> {
        let service = self.service(environment)?;
        let own =
            |flag: &&str| flag.strip_prefix(service).is_some_and(|rest| rest.starts_with('.'));
        self.shared("flag").filter(own).or(Some(service))
    }

    pub fn firing(&self) -> Vec<&Alert> {
        self.alerts.iter().filter(|alert| alert.status == Status::Firing).collect()
    }

    /// A rule that a service brought has its namespace in the key, so it never reaches the
    /// issue of the platform or of another service, whatever its labels say.
    pub fn key(&self, environment: &str) -> String {
        let mut key = format!("{environment}/{}", self.name());
        if self.origin() != kill::PLATFORM {
            key += &format!("/rule:{}", self.origin());
        }
        key + &self.subject(environment).map(|name| format!("/{name}")).unwrap_or_default()
    }

    pub fn title(&self, environment: &str) -> String {
        let mut title = format!("[{environment}] {}", self.name());
        if let Some(subject) = self.subject(environment) {
            title += &format!(": {subject}");
        }
        if self.origin() != kill::PLATFORM {
            title += &format!(" (rule of {})", self.origin());
        }
        title
    }

    /// What fires, for the code block of the issue.
    pub fn lines(&self) -> Vec<String> {
        let firing = self.firing();
        let mut lines = Vec::new();
        for alert in firing.iter().take(MAX_ALERTS) {
            let summary = alert.annotations.get("summary").map_or("", String::as_str);
            lines.push(format!("since {:.0} {}", alert.starts_at, evidence::labels(&alert.labels)));
            lines.push(format!("  {}", redact::in_block(&alert.without_private(summary))));
        }
        let more = firing.len().saturating_sub(MAX_ALERTS) as u64 + self.truncated_alerts;
        if more > 0 {
            lines.push(format!("and {more} more"));
        }
        lines
    }
}

impl Alert {
    pub fn label(&self, name: &str) -> Option<&str> {
        self.labels.get(name).map(String::as_str)
    }

    fn name(&self) -> &str {
        self.label("alertname").unwrap_or_default()
    }

    /// The text without the values of labels that are not public, such as the name of a node.
    fn without_private(&self, text: &str) -> String {
        let public = |name: &str| PUBLIC_LABELS.contains(&name) || HARMLESS.contains(&name);
        let shown: Vec<_> =
            self.labels.iter().filter(|(name, _)| public(name)).map(|(_, value)| value).collect();
        let mut hidden: Vec<_> = self
            .labels
            .iter()
            .filter(|(name, value)| !public(name) && value.len() > 2 && !shown.contains(value))
            .map(|(name, value)| (value, format!("[{name}]")))
            .collect();
        // The longest first, because one value can be a part of another.
        // Also inside a word: a word that is hidden for nothing does less harm than a name.
        hidden.sort_by_key(|(value, _)| std::cmp::Reverse(value.len()));
        hidden.iter().fold(text.to_owned(), |text, (value, name)| text.replace(*value, name))
    }

    pub fn wants_kill(&self) -> bool {
        self.status == Status::Firing && self.label("action") == Some("flag-kill")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hides_private_values_wherever_they_stand() {
        let labels = [
            ("node", "node-7"),
            ("mountpoint", "/var/lib/private"),
            ("device", "1-1"),
            ("alertgroup", "nodes"),
            ("target", "kill"),
        ];
        let alert = Alert {
            status: Status::Firing,
            labels: labels.map(|(name, value)| (name.to_owned(), value.to_owned())).into(),
            annotations: BTreeMap::new(),
            starts_at: Timestamp::UNIX_EPOCH,
            generator_url: String::new(),
        };
        for (text, shown) in [
            ("node-7/var/lib/private is full", "[node][mountpoint] is full"),
            ("disk_node-7, node-7_data, node-7s", "disk_[node], [node]_data, [node]s"),
            ("\u{432}node-7\u{432}node-7", "\u{432}[node]\u{432}[node]"),
            ("port 01-1-1", "port 0[device]-1"),
            ("the nodes, kill", "the nodes, kill"),
        ] {
            assert_eq!(alert.without_private(text), shown);
        }
    }
}
