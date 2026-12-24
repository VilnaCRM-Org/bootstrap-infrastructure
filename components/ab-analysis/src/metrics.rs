//! The guardrail queries, asked from VictoriaMetrics (the Prometheus API).

use serde::Deserialize;

use crate::Result;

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
