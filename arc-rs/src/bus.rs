//! Event bus — the live spine between the agent and the UI.
//!
//! Every event is numbered (`seq`), kept in a bounded replay ring so a late
//! WebSocket subscriber catches up, and fanned out to every live subscriber.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::VecDeque;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::sync::broadcast;

pub const REPLAY_CAPACITY: usize = 400;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Event {
    pub seq: u64,
    pub kind: String,
    pub ts: f64,
    pub session_id: Option<String>,
    pub mission_id: Option<String>,
    pub data: Value,
}

pub struct EventBus {
    tx: broadcast::Sender<Event>,
    replay: Mutex<VecDeque<Event>>,
    seq: AtomicU64,
}

impl EventBus {
    pub fn new() -> Self {
        let (tx, _) = broadcast::channel(2048);
        Self {
            tx,
            replay: Mutex::new(VecDeque::with_capacity(REPLAY_CAPACITY)),
            seq: AtomicU64::new(0),
        }
    }

    pub fn publish(
        &self,
        kind: &str,
        data: Value,
        session_id: Option<&str>,
        mission_id: Option<&str>,
    ) -> Event {
        let seq = self.seq.fetch_add(1, Ordering::SeqCst) + 1;
        let event = Event {
            seq,
            kind: kind.to_string(),
            ts: now(),
            session_id: session_id.map(String::from),
            mission_id: mission_id.map(String::from),
            data,
        };
        if let Ok(mut ring) = self.replay.lock() {
            if ring.len() >= REPLAY_CAPACITY {
                ring.pop_front();
            }
            ring.push_back(event.clone());
        }
        let _ = self.tx.send(event.clone());
        event
    }

    pub fn subscribe(&self) -> broadcast::Receiver<Event> {
        self.tx.subscribe()
    }

    pub fn recent(&self, limit: usize) -> Vec<Event> {
        let ring = self.replay.lock().unwrap();
        let skip = ring.len().saturating_sub(limit);
        ring.iter().skip(skip).cloned().collect()
    }

    pub fn subscriber_count(&self) -> usize {
        self.tx.receiver_count()
    }
}

pub fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}
