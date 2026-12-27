//! Where the events come from: a file, or Kafka (`kafka.rs`).

use std::{
    collections::BTreeMap,
    fs::File,
    io::{BufRead, BufReader, ErrorKind},
    path::PathBuf,
};

use crate::Result;

/// The next offset to read for each partition of the topic.
pub type Offsets = BTreeMap<i32, u64>;

#[derive(Debug, Default)]
pub struct Batch {
    pub payloads: Vec<Vec<u8>>,
    /// Where the next read starts. The job saves it together with the counts.
    pub next: Offsets,
    /// Records that were deleted before anybody read them. The next batch does not repeat
    /// the number, because `next` is behind them.
    pub lost: u64,
}

pub trait EventSource {
    /// Returns at most `limit` records from `from` on. An empty batch means that the end
    /// of the topic is reached.
    fn read(&mut self, from: &Offsets, limit: usize) -> Result<Batch>;
}

/// A file with one event on each line: partition 0, and the offset is the line number.
pub struct JsonLines(pub PathBuf);

impl EventSource for JsonLines {
    fn read(&mut self, from: &Offsets, limit: usize) -> Result<Batch> {
        let fail = |error: std::io::Error| format!("cannot read the events: {error}");
        let start = from.get(&0).copied().unwrap_or(0);
        let mut batch = Batch { next: from.clone(), ..Batch::default() };
        let file = match File::open(&self.0) {
            Ok(file) => file,
            Err(error) if error.kind() == ErrorKind::NotFound && start == 0 => return Ok(batch),
            Err(error) => return Err(fail(error)),
        };
        let mut reader = BufReader::new(file);
        let mut line = Vec::new();
        for number in 0.. {
            line.clear();
            reader.read_until(b'\n', &mut line).map_err(fail)?;
            // Without its newline the last line is still being written.
            if line.pop() != Some(b'\n') {
                if number < start {
                    return Err("the events end before the saved offset".to_owned());
                }
                break;
            }
            if number < start {
                continue;
            }
            batch.payloads.push(line.clone());
            batch.next.insert(0, number + 1);
            if batch.payloads.len() == limit {
                break;
            }
        }
        Ok(batch)
    }
}
