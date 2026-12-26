//! The topic `flags.evaluations.v1` as a source. The offsets stay in the state file, next
//! to the counts, so this reader has no consumer group and writes nothing to Kafka.

use std::{fmt::Display, fs, path::Path, sync::Arc, time::Duration};

use rskafka::client::{
    Client, ClientBuilder, Credentials, SaslConfig,
    partition::{OffsetAt, UnknownTopicHandling},
};
use rustls::pki_types::{CertificateDer, pem::PemObject};
use tokio::runtime::{Builder, Runtime};

use crate::{
    Result,
    source::{Batch, EventSource, Offsets},
};

const MAX_BYTES: i32 = 8 * 1024 * 1024;
/// The client tries again for ever, so this is the only limit.
const PATIENCE: Duration = Duration::from_secs(30);

/// `kafka://<user>@<host>:<port>/<topic>`, always over TLS.
#[derive(Debug, PartialEq)]
pub struct Address {
    pub user: String,
    pub broker: String,
    pub topic: String,
}

impl Address {
    pub fn parse(text: &str) -> Result<Self> {
        let parts = text
            .strip_prefix("kafka://")
            .and_then(|rest| rest.split_once('@'))
            .and_then(|(user, rest)| Some((user, rest.split_once('/')?)));
        match parts {
            Some((user, (broker, topic)))
                if ![user, broker, topic].contains(&"") && !topic.contains('/') =>
            {
                Ok(Self { user: user.into(), broker: broker.into(), topic: topic.into() })
            }
            _ => Err("the address of the events is not kafka://user@host:port/topic".to_owned()),
        }
    }
}

pub struct Kafka {
    runtime: Runtime,
    client: Client,
    topic: String,
    partitions: Vec<i32>,
    patience: Duration,
}

impl Kafka {
    /// `credentials` is a directory with the files `password` and `ca.crt`.
    pub fn connect(address: &Address, credentials: &Path) -> Result<Self> {
        let file = |name: &str| {
            fs::read(credentials.join(name))
                .map_err(|_| format!("the credential file {name} of Kafka is missing"))
        };
        let password = String::from_utf8(file("password")?)
            .map_err(|_| "the credential file password of Kafka is not text".to_owned())?;
        let bad = || "the credential file ca.crt of Kafka is not a certificate".to_owned();
        let mut roots = rustls::RootCertStore::empty();
        for certificate in CertificateDer::pem_slice_iter(&file("ca.crt")?) {
            roots.add(certificate.map_err(|_| bad())?).map_err(|_| bad())?;
        }
        if roots.is_empty() {
            return Err(bad());
        }
        let provider = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
        let tls = rustls::ClientConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .map_err(|_| "TLS for Kafka cannot be set up".to_owned())?
            .with_root_certificates(roots)
            .with_no_client_auth();
        let login = Credentials::new(address.user.clone(), password.trim_end().to_owned());
        let builder = ClientBuilder::new(vec![address.broker.clone()])
            .client_id("ab-analysis")
            .tls_config(Arc::new(tls))
            .sasl_config(SaslConfig::ScramSha512(login));
        Self::open(builder, &address.topic, PATIENCE)
    }

    /// For the tests, which have a broker without TLS and login.
    pub fn open(builder: ClientBuilder, topic: &str, patience: Duration) -> Result<Self> {
        let runtime = Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| "cannot start the runtime for Kafka".to_owned())?;
        let (client, topics) = wait(&runtime, patience, async {
            let client = builder.build().await?;
            let topics = client.list_topics().await?;
            Ok::<_, rskafka::client::error::Error>((client, topics))
        })?;
        // A user without the right to read the topic does not see it either.
        let found = topics
            .into_iter()
            .find(|item| item.name == topic)
            .ok_or_else(|| format!("Kafka shows no topic {topic}"))?;
        let partitions = found.partitions.into_iter().collect();
        Ok(Self { runtime, client, topic: topic.to_owned(), partitions, patience })
    }

    /// Reads one piece of one partition. No records means that its end is reached.
    fn read_partition(&self, partition: i32, saved: Option<u64>, limit: usize) -> Result<Piece> {
        let (records, first, end) = wait(&self.runtime, self.patience, async {
            let unknown = UnknownTopicHandling::Error;
            let client = self.client.partition_client(&self.topic, partition, unknown).await?;
            let first = client.get_offset(OffsetAt::Earliest).await?;
            let end = client.get_offset(OffsetAt::Latest).await?;
            let from = saved.map_or(first, |saved| first.max(signed(saved)));
            let records = if from < end {
                client.fetch_records(from, 1..MAX_BYTES, 1_000).await?.0
            } else {
                Vec::new()
            };
            Ok::<_, rskafka::client::error::Error>((records, first, end))
        })?;
        let from = saved.map_or(first, |saved| first.max(signed(saved)));
        if from > end {
            return Err(format!("partition {partition} ends before the saved offset"));
        }
        if records.is_empty() && from < end {
            return Err(format!("partition {partition} did not give its next record"));
        }
        let records: Vec<_> = records.into_iter().take(limit).collect();
        let next = records.last().map_or(from, |last| last.offset + 1);
        Ok(Piece {
            payloads: records.into_iter().map(|r| r.record.value.unwrap_or_default()).collect(),
            next: unsigned(next),
            lost: saved.map_or(0, |saved| unsigned(first).saturating_sub(saved)),
        })
    }
}

struct Piece {
    payloads: Vec<Vec<u8>>,
    next: u64,
    lost: u64,
}

impl EventSource for Kafka {
    fn read(&mut self, from: &Offsets, limit: usize) -> Result<Batch> {
        let mut batch = Batch { next: from.clone(), ..Batch::default() };
        for &partition in &self.partitions {
            let left = limit - batch.payloads.len();
            if left == 0 {
                break;
            }
            let piece = self.read_partition(partition, from.get(&partition).copied(), left)?;
            batch.payloads.extend(piece.payloads);
            batch.next.insert(partition, piece.next);
            batch.lost += piece.lost;
        }
        Ok(batch)
    }
}

fn signed(offset: u64) -> i64 {
    i64::try_from(offset).unwrap_or(i64::MAX)
}

fn unsigned(offset: i64) -> u64 {
    u64::try_from(offset).unwrap_or(0)
}

/// Runs one step with a time limit. The error of the client is left out: with a wrong
/// login it can hold what the broker said.
fn wait<T, E: Display>(
    runtime: &Runtime,
    patience: Duration,
    step: impl Future<Output = std::result::Result<T, E>>,
) -> Result<T> {
    match runtime.block_on(async { tokio::time::timeout(patience, step).await }) {
        Ok(Ok(value)) => Ok(value),
        Ok(Err(_)) => Err("Kafka refused to give the events".to_owned()),
        Err(_) => Err("Kafka did not answer in time".to_owned()),
    }
}
