//! Message format, see docs/protocol.md.

use serde::Deserialize;
use serde::de::DeserializeOwned;
use serde_json::{Map, Value, json};

pub const SCHEMA_VERSION: u32 = 2;
pub const MIN_SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Command {
    pub id: u64,
    pub command: String,
    #[serde(default)]
    pub args: Map<String, Value>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ApiError {
    pub code: &'static str,
    pub message: String,
    pub data: Option<Value>,
}

impl ApiError {
    pub fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
            data: None,
        }
    }
}

/// Parse one text frame. The error keeps the id when the frame had one.
pub fn parse(text: &str) -> Result<Command, (Option<u64>, ApiError)> {
    let value: Value = serde_json::from_str(text)
        .map_err(|e| (None, ApiError::new("invalid_message", e.to_string())))?;
    let id = value.get("id").and_then(Value::as_u64);
    serde_json::from_value(value).map_err(|e| (id, ApiError::new("invalid_message", e.to_string())))
}

/// Read the arguments of a command into `T`.
pub fn args<T: DeserializeOwned>(args: Map<String, Value>) -> Result<T, ApiError> {
    serde_json::from_value(Value::Object(args))
        .map_err(|e| ApiError::new("invalid_args", e.to_string()))
}

pub fn server_info() -> Value {
    json!({
        "type": "server_info",
        "server_version": env!("CARGO_PKG_VERSION"),
        "schema_version": SCHEMA_VERSION,
        "min_schema_version": MIN_SCHEMA_VERSION,
    })
}

pub fn result(id: u64, result: Value) -> Value {
    json!({"type": "result", "id": id, "result": result})
}

pub fn error(id: Option<u64>, err: &ApiError) -> Value {
    let mut msg = json!({"type": "error", "id": id, "code": err.code, "message": err.message});
    if let Some(data) = &err.data {
        msg["data"] = data.clone();
    }
    msg
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_command() {
        let c = parse(r#"{"id": 3, "command": "rooms.list"}"#).unwrap();
        assert_eq!((c.id, c.command.as_str()), (3, "rooms.list"));
        assert!(c.args.is_empty());
    }

    #[test]
    fn parse_errors_keep_the_id() {
        assert_eq!(parse("nope").unwrap_err().0, None);
        assert_eq!(parse(r#"{"id": 4}"#).unwrap_err().0, Some(4));
        let (id, err) = parse(r#"{"id": 5, "command": "x", "extra": 1}"#).unwrap_err();
        assert_eq!((id, err.code), (Some(5), "invalid_message"));
    }

    #[test]
    fn args_errors() {
        #[derive(Debug, Deserialize)]
        struct A {
            #[allow(dead_code)]
            x: u32,
        }
        let ok: Map<String, Value> = serde_json::from_str(r#"{"x": 1}"#).unwrap();
        assert!(args::<A>(ok).is_ok());
        assert_eq!(args::<A>(Map::new()).unwrap_err().code, "invalid_args");
    }

    #[test]
    fn error_with_data() {
        let mut err = ApiError::new("approval_required", "approve it");
        err.data = Some(json!({"url": "https://x"}));
        let msg = error(Some(1), &err);
        assert_eq!(msg["data"]["url"], "https://x");
        assert_eq!(msg["code"], "approval_required");
    }
}
