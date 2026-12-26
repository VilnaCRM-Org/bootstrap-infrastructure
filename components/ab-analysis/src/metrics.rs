//! The guardrail queries, asked from VictoriaMetrics (the Prometheus API).

use serde::Deserialize;
use serde_json::json;

use crate::{Result, analysis::Report};

pub trait Metrics {
    /// Returns whether the query has a result now.
    fn has_result(&self, query: &str) -> Result<bool>;
}

pub struct Prometheus {
    pub address: String,
    pub agent: ureq::Agent,
}

#[derive(Deserialize)]
struct Answer {
    status: String,
    data: Data,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Data {
    result_type: String,
    result: Vec<Sample>,
}

#[derive(Deserialize)]
struct Sample {
    value: (f64, String),
}

impl Metrics for Prometheus {
    fn has_result(&self, query: &str) -> Result<bool> {
        let mut response = self
            .agent
            .get(format!("{}/api/v1/query", self.address.trim_end_matches('/')))
            .query("query", query)
            .call()
            .map_err(|_| "the metrics store is unreachable".to_owned())?;
        if response.status() != 200 {
            return Err(format!("the metrics store answered HTTP {}", response.status().as_u16()));
        }
        let text = response
            .body_mut()
            .read_to_string()
            .map_err(|_| "the metrics store is unreachable".to_owned())?;
        parse(&text)
    }
}

fn parse(text: &str) -> Result<bool> {
    let odd = || "the answer of the metrics store is not understood".to_owned();
    let answer: Answer = serde_json::from_str(text).map_err(|_| odd())?;
    if answer.status != "success" || answer.data.result_type != "vector" {
        return Err(odd());
    }
    for sample in &answer.data.result {
        let value: f64 = sample.value.1.parse().map_err(|_| odd())?;
        // A division by zero traffic is no data, not a broken guardrail.
        if value.is_nan() {
            return Err("the query has no number as its result".to_owned());
        }
    }
    Ok(!answer.data.result.is_empty())
}

impl Prometheus {
    /// Sends the numbers of a run, so that an alert notices when there is no run.
    pub fn push(&self, report: &Report) -> Result<()> {
        let failed = |_| "the metrics store is unreachable for the numbers of the run".to_owned();
        let response = self
            .agent
            .post(format!("{}/api/v1/import/prometheus", self.address.trim_end_matches('/')))
            .send(exposition(report))
            .map_err(failed)?;
        if response.status().is_success() {
            return Ok(());
        }
        let code = response.status().as_u16();
        Err(format!("the metrics store refused the numbers of the run (HTTP {code})"))
    }
}

/// The text format of Prometheus. The quotes of JSON are the ones of a label value.
fn exposition(report: &Report) -> String {
    let mut text = format!(
        "ab_analysis_last_run_timestamp_seconds {}\nab_analysis_errors {}\n\
         ab_analysis_events_invalid {}\nab_analysis_events_lost {}\n",
        report.generated_at.as_second(),
        report.errors.len(),
        report.events.invalid,
        report.events.lost
    );
    for finding in &report.experiments {
        for variant in &finding.variants {
            text += &format!(
                "ab_experiment_users{{experiment={},environment={},variant={}}} {}\n",
                json!(finding.key),
                json!(finding.environment),
                json!(variant.name),
                variant.users
            );
        }
    }
    text
}

#[cfg(test)]
mod tests {
    use super::parse;

    fn answer(kind: &str, result: &str) -> String {
        format!(r#"{{"status":"success","data":{{"resultType":"{kind}","result":{result}}}}}"#)
    }

    #[test]
    fn a_result_is_a_broken_guardrail() {
        assert_eq!(parse(&answer("vector", "[]")), Ok(false));
        let one = r#"[{"metric":{},"value":[1767225600.1,"0.07"]}]"#;
        assert_eq!(parse(&answer("vector", one)), Ok(true));
    }

    #[test]
    fn everything_else_is_no_answer() {
        for text in [
            String::new(),
            r#"{"status":"error","data":{"resultType":"vector","result":[]}}"#.to_owned(),
            answer("matrix", "[]"),
            answer("vector", r#"[{"value":[1,"NaN"]}]"#),
            answer("vector", r#"[{"value":[1,"x"]}]"#),
        ] {
            assert!(parse(&text).is_err(), "{text}");
        }
    }
}
