//! Question broker — the `question` tool pauses here until the user answers in
//! the UI (question card over the WebSocket, or POST /api/questions/{id}/answer).

use crate::bus::{now, EventBus};
use crate::db::new_id;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Mutex;
use tokio::sync::oneshot;

struct Pending {
    id: String,
    questions: Value,
    session_id: Option<String>,
    mission_id: Option<String>,
    requested_at: f64,
    expires_at: f64,
    tx: oneshot::Sender<Value>,
}

impl Pending {
    fn to_dict(&self) -> Value {
        json!({
            "id": self.id,
            "questions": self.questions,
            "session_id": self.session_id,
            "mission_id": self.mission_id,
            "requested_at": self.requested_at,
            "expires_at": self.expires_at,
        })
    }
}

#[derive(Default)]
pub struct QuestionBroker {
    pending: Mutex<HashMap<String, Pending>>,
}

impl QuestionBroker {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn request(
        &self,
        bus: &EventBus,
        questions: Value,
        session_id: Option<&str>,
        mission_id: Option<&str>,
        timeout_s: f64,
    ) -> (String, oneshot::Receiver<Value>) {
        let id = new_id("qst_");
        let (tx, rx) = oneshot::channel();
        let requested_at = now();
        let expires_at = requested_at + timeout_s;
        let pending = Pending {
            id: id.clone(),
            questions,
            session_id: session_id.map(String::from),
            mission_id: mission_id.map(String::from),
            requested_at,
            expires_at,
            tx,
        };
        let payload = pending.to_dict();
        if let Ok(mut map) = self.pending.lock() {
            map.insert(id.clone(), pending);
        }
        bus.publish("question.requested", payload, session_id, mission_id);
        (id, rx)
    }

    pub fn answer(&self, bus: &EventBus, id: &str, answers: Value) -> Option<Value> {
        let pending = self.pending.lock().ok().and_then(|mut map| map.remove(id))?;
        let _ = pending.tx.send(answers.clone());
        let payload = json!({
            "id": pending.id,
            "questions": pending.questions,
            "answers": answers,
            "status": "answered",
            "answered_at": now(),
            "session_id": pending.session_id,
            "mission_id": pending.mission_id,
        });
        bus.publish(
            "question.answered",
            payload.clone(),
            pending.session_id.as_deref(),
            pending.mission_id.as_deref(),
        );
        Some(payload)
    }

    pub fn expire(&self, bus: &EventBus, id: &str) {
        if let Some(pending) = self.pending.lock().ok().and_then(|mut map| map.remove(id)) {
            let _ = pending.tx.send(Value::Null);
            let payload = json!({
                "id": pending.id,
                "questions": pending.questions,
                "answers": Value::Null,
                "status": "expired",
                "answered_at": now(),
                "session_id": pending.session_id,
                "mission_id": pending.mission_id,
            });
            bus.publish(
                "question.answered",
                payload,
                pending.session_id.as_deref(),
                pending.mission_id.as_deref(),
            );
        }
    }

    pub fn pending_list(&self) -> Vec<Value> {
        self.pending
            .lock()
            .map(|map| map.values().map(Pending::to_dict).collect())
            .unwrap_or_default()
    }
}
