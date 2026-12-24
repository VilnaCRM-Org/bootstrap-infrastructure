//! The event of `schema/evaluation-event.schema.json`.

use aws_lc_rs::hmac;
use jiff::Timestamp;
use serde::Deserialize;

pub const EVENT_TYPE: &str = "flag.evaluated";

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Event {
    #[serde(rename = "type")]
    pub kind: String,
    pub occurred_at: Timestamp,
    pub data: Evaluation,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Evaluation {
    pub flag_key: String,
    pub variant: String,
    pub targeting_key_hash: String,
    pub environment: String,
    pub forced: bool,
}

/// Returns `None` for a record that breaks the contract, also for a raw targeting key.
pub fn parse(payload: &[u8]) -> Option<Event> {
    let event: Event = serde_json::from_slice(payload).ok()?;
    let hash = event.data.targeting_key_hash.as_bytes();
    let hashed = hash.len() == 64 && hash.iter().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'));
    (hashed && event.kind == EVENT_TYPE).then_some(event)
}

/// The hashing rule of the SDK. The flag key is part of the text, so one user has
/// another hash in each experiment.
pub fn targeting_key_hash(salt: &[u8], flag_key: &str, targeting_key: &str) -> String {
    let text = format!("{flag_key}\n{targeting_key}");
    hmac::sign(&hmac::Key::new(hmac::HMAC_SHA256, salt), text.as_bytes())
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}
