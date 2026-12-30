//! Approval broker — high-risk tool calls wait here until the user decides in
//! the UI (approval card over the WebSocket, or POST /api/security/approvals/{id}).

use crate::bus::{now, EventBus};
use crate::db::new_id;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Mutex;
use tokio::sync::oneshot;

struct Pending {
    id: String,
    tool: String,
    risk: String,
    summary: String,
    args: Value,
    mission_id: Option<String>,
    task_id: Option<String>,
    session_id: Option<String>,
    requested_at: f64,
    expires_at: f64,
    tx: oneshot::Sender<bool>,
}

impl Pending {
    fn to_dict(&self) -> Value {
        json!({
            "id": self.id,
            "tool": self.tool,
            "risk": self.risk,
            "summary": self.summary,
            "args": self.args,
            "mission_id": self.mission_id,
            "task_id": self.task_id,
            "requested_at": self.requested_at,
            "expires_at": self.expires_at,
            "context": "",
            "preview": self.summary,
        })
    }
}

#[derive(Default)]
pub struct ApprovalBroker {
    pending: Mutex<HashMap<String, Pending>>,
}

impl ApprovalBroker {
    pub fn new() -> Self {
        Self::default()
    }

    #[allow(clippy::too_many_arguments)]
    pub fn request(
        &self,
        bus: &EventBus,
        tool: &str,
        risk: &str,
        args: &Value,
        summary: &str,
        session_id: Option<&str>,
        mission_id: Option<&str>,
        task_id: Option<&str>,
        timeout_s: f64,
    ) -> (String, oneshot::Receiver<bool>) {
        let id = new_id("apr_");
        let (tx, rx) = oneshot::channel();
        let requested_at = now();
        let expires_at = requested_at + timeout_s;
        let pending = Pending {
            id: id.clone(),
            tool: tool.to_string(),
            risk: risk.to_string(),
            summary: summary.to_string(),
            args: args.clone(),
            mission_id: mission_id.map(String::from),
            task_id: task_id.map(String::from),
            session_id: session_id.map(String::from),
            requested_at,
            expires_at,
            tx,
        };
        let payload = pending.to_dict();
        if let Ok(mut map) = self.pending.lock() {
            map.insert(id.clone(), pending);
        }
        bus.publish("approval.requested", payload, session_id, mission_id);
        (id, rx)
    }

    pub fn decide(&self, bus: &EventBus, id: &str, granted: bool, reason: &str) -> Option<Value> {
        let pending = self.pending.lock().ok().and_then(|mut map| map.remove(id))?;
        let _ = pending.tx.send(granted);
        let decision = json!({
            "id": pending.id,
            "tool": pending.tool,
            "granted": granted,
            "reason": reason,
            "status": if granted { "granted" } else { "denied" },
            "decided_at": now(),
            "mission_id": pending.mission_id,
        });
        bus.publish(
            "approval.decided",
            decision.clone(),
            pending.session_id.as_deref(),
            pending.mission_id.as_deref(),
        );
        Some(decision)
    }

    pub fn expire(&self, bus: &EventBus, id: &str) {
        if let Some(pending) = self.pending.lock().ok().and_then(|mut map| map.remove(id)) {
            let _ = pending.tx.send(false);
            let decision = json!({
                "id": pending.id,
                "tool": pending.tool,
                "granted": false,
                "reason": "timed out waiting for the user",
                "status": "expired",
                "decided_at": now(),
                "mission_id": pending.mission_id,
            });
            bus.publish(
                "approval.decided",
                decision,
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
