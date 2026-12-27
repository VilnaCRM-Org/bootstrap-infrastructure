//! The report of a restore drill (S9.11) and what is known about the last one of each
//! kind. The metrics feed the alerts, and the issue is the memory of this program.

use std::{collections::BTreeMap, fmt::Write};

use serde::Deserialize;

use crate::{Result, is_name, redact};

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Report {
    /// The name of the drill in the values of the chart `restore-drill`, such as `latest`.
    pub drill: String,
    pub passed: bool,
    /// How long the restore took.
    #[serde(default)]
    pub seconds: Option<u32>,
    /// What the drill printed, one text for each line.
    #[serde(default)]
    pub lines: Vec<String>,
}

impl Report {
    pub fn read(body: &[u8]) -> Result<Self> {
        let report: Self = serde_json::from_slice(body).map_err(|_| "this is no drill report")?;
        if !is_name(&report.drill) {
            return Err("the drill has no proper name".to_owned());
        }
        Ok(report)
    }

    pub fn key(&self, environment: &str) -> String {
        format!("{environment}/{}", self.drill)
    }

    pub fn shown(&self) -> Vec<String> {
        let time = self.seconds.map(|seconds| format!("Restored in {seconds} seconds."));
        time.into_iter().chain(self.lines.iter().take(20).map(|l| redact::in_block(l))).collect()
    }
}

/// The last result of each drill: whether it failed, and when.
#[derive(Default)]
pub struct Results(pub BTreeMap<String, (bool, i64)>);

impl Results {
    /// Keeps the newer one, so that the memory never replaces a fresh report.
    pub fn set(&mut self, drill: &str, failed: bool, at: i64) {
        let last = self.0.entry(drill.to_owned()).or_insert((failed, at));
        if at >= last.1 {
            *last = (failed, at);
        }
    }

    /// In the text format of Prometheus.
    pub fn metrics(&self) -> String {
        let mut text = String::new();
        for (drill, (failed, at)) in &self.0 {
            let failed = u8::from(*failed);
            let _ =
                writeln!(text, "alert_bridge_restore_drill_failed{{drill=\"{drill}\"}} {failed}");
            let _ = writeln!(
                text,
                "alert_bridge_restore_drill_timestamp_seconds{{drill=\"{drill}\"}} {at}"
            );
        }
        text
    }
}
