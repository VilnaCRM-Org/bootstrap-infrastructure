//! The webhook of Alertmanager. It sends one group for each alert name and service, and
//! sends it again until the answer is 200.

use std::collections::BTreeMap;

use jiff::Timestamp;
use serde::Deserialize;

use crate::{Result, evidence, is_name, redact};

/// More alerts of one group are only counted.
const MAX_ALERTS: usize = 10;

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

    /// The service that all alerts name.
    pub fn service(&self) -> Option<&str> {
        self.shared("service")
    }

    fn shared(&self, label: &str) -> Option<&str> {
        let first = self.alerts[0].label(label).filter(|name| is_name(name));
        first.filter(|_| self.alerts.iter().all(|alert| alert.label(label) == first))
    }

    /// The flag, else the service. The name of a flag holds the one of its service.
    fn subject(&self) -> Option<&str> {
        self.shared("flag").or(self.service())
    }

    pub fn firing(&self) -> Vec<&Alert> {
        self.alerts.iter().filter(|alert| alert.status == Status::Firing).collect()
    }

    pub fn key(&self, environment: &str) -> String {
        let parts = [Some(environment), Some(self.name()), self.subject()];
        parts.into_iter().flatten().collect::<Vec<_>>().join("/")
    }

    pub fn title(&self, environment: &str) -> String {
        let subject = self.subject().map(|name| format!(": {name}")).unwrap_or_default();
        format!("[{environment}] {}{subject}", self.name())
    }

    /// What fires, for the code block of the issue.
    pub fn lines(&self) -> Vec<String> {
        let firing = self.firing();
        let mut lines = Vec::new();
        for alert in firing.iter().take(MAX_ALERTS) {
            let summary = alert.annotations.get("summary").map_or("", String::as_str);
            lines.push(format!("since {:.0} {}", alert.starts_at, evidence::labels(&alert.labels)));
            lines.push(format!("  {}", redact::in_block(summary)));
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

    pub fn wants_kill(&self) -> bool {
        self.status == Status::Firing && self.label("action") == Some("flag-kill")
    }
}
