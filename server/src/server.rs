use std::sync::Arc;

use axum::Router;
use axum::extract::State;
use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use serde_json::Value;
use tokio::net::TcpListener;
use tokio::sync::mpsc;

use crate::protocol::{self, ApiError, Command};

struct AppState {
    token: String,
}

pub async fn run(
    listener: TcpListener,
    token: String,
    shutdown: impl Future<Output = ()> + Send + 'static,
) -> anyhow::Result<()> {
    let app = Router::new()
        .route("/ws", get(upgrade))
        .with_state(Arc::new(AppState { token }));
    axum::serve(listener, app)
        .with_graceful_shutdown(shutdown)
        .await?;
    Ok(())
}

async fn upgrade(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    ws: WebSocketUpgrade,
) -> Response {
    let given = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "));
    if !given.is_some_and(|t| same_secret(t, &state.token)) {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    ws.on_upgrade(move |socket| connection(socket, state))
}

// no early exit on the first different byte
fn same_secret(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0, |acc, (x, y)| acc | (x ^ y))
            == 0
}

async fn connection(mut socket: WebSocket, state: Arc<AppState>) {
    let (out_tx, mut out_rx) = mpsc::unbounded_channel::<Value>();
    if send(&mut socket, protocol::server_info()).await.is_err() {
        return;
    }
    loop {
        tokio::select! {
            incoming = socket.recv() => match incoming {
                Some(Ok(Message::Text(text))) => match protocol::parse(text.as_str()) {
                    Ok(cmd) => {
                        let (state, out) = (state.clone(), out_tx.clone());
                        // commands may take long (login): answer in any order
                        tokio::spawn(async move {
                            let id = cmd.id;
                            let msg = match dispatch(&state, cmd).await {
                                Ok(result) => protocol::result(id, result),
                                Err(err) => protocol::error(Some(id), &err),
                            };
                            let _ = out.send(msg);
                        });
                    }
                    Err((id, err)) => {
                        let _ = out_tx.send(protocol::error(id, &err));
                    }
                },
                Some(Ok(Message::Binary(_))) => {
                    let err = ApiError::new("invalid_message", "binary frames are not supported");
                    let _ = out_tx.send(protocol::error(None, &err));
                }
                Some(Ok(_)) => {}
                Some(Err(_)) | None => break,
            },
            Some(msg) = out_rx.recv() => {
                if send(&mut socket, msg).await.is_err() {
                    break;
                }
            }
        }
    }
}

async fn send(socket: &mut WebSocket, msg: Value) -> Result<(), axum::Error> {
    socket.send(Message::Text(msg.to_string().into())).await
}

async fn dispatch(_state: &AppState, cmd: Command) -> Result<Value, ApiError> {
    Err(ApiError::new(
        "unknown_command",
        format!("unknown command {}", cmd.command),
    ))
}

#[cfg(test)]
mod tests {
    use futures_util::{SinkExt, StreamExt};
    use tokio_tungstenite::tungstenite::client::IntoClientRequest;
    use tokio_tungstenite::tungstenite::{self, Message as WsMessage};

    use super::*;

    const TOKEN: &str = "test-token";

    async fn start() -> String {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(run(listener, TOKEN.into(), std::future::pending()));
        format!("ws://{addr}/ws")
    }

    async fn connect(
        url: &str,
        token: Option<&str>,
    ) -> Result<
        tokio_tungstenite::WebSocketStream<
            tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>,
        >,
        tungstenite::Error,
    > {
        let mut req = url.into_client_request().unwrap();
        if let Some(t) = token {
            req.headers_mut()
                .insert("Authorization", format!("Bearer {t}").parse().unwrap());
        }
        Ok(tokio_tungstenite::connect_async(req).await?.0)
    }

    async fn next_json<S>(ws: &mut S) -> Value
    where
        S: StreamExt<Item = Result<WsMessage, tungstenite::Error>> + Unpin,
    {
        match ws.next().await.unwrap().unwrap() {
            WsMessage::Text(t) => serde_json::from_str(t.as_str()).unwrap(),
            other => panic!("unexpected frame {other:?}"),
        }
    }

    #[test]
    fn secrets_compare() {
        assert!(same_secret("abc", "abc"));
        assert!(!same_secret("abc", "abd"));
        assert!(!same_secret("abc", "abcd"));
    }

    #[tokio::test]
    async fn rejects_missing_or_wrong_token() {
        let url = start().await;
        for token in [None, Some("wrong")] {
            match connect(&url, token).await {
                Err(tungstenite::Error::Http(resp)) => assert_eq!(resp.status(), 401),
                other => panic!("expected 401, got {other:?}"),
            }
        }
    }

    #[tokio::test]
    async fn handshake_and_errors() {
        let url = start().await;
        let mut ws = connect(&url, Some(TOKEN)).await.unwrap();

        let info = next_json(&mut ws).await;
        assert_eq!(info["type"], "server_info");
        assert_eq!(info["schema_version"], protocol::SCHEMA_VERSION);
        assert_eq!(info["min_schema_version"], protocol::MIN_SCHEMA_VERSION);

        ws.send(WsMessage::text(r#"{"id": 1, "command": "nope"}"#))
            .await
            .unwrap();
        let msg = next_json(&mut ws).await;
        assert_eq!(msg["type"], "error");
        assert_eq!(msg["id"], 1);
        assert_eq!(msg["code"], "unknown_command");

        ws.send(WsMessage::text("not json")).await.unwrap();
        let msg = next_json(&mut ws).await;
        assert_eq!(msg["code"], "invalid_message");
        assert!(msg["id"].is_null());
    }
}
