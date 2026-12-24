//! A private real TCP boundary fixture; it is not the native host or authentication.
#![forbid(unsafe_code)]

use axum::extract::Request;
use axum::http::{header::HOST, StatusCode};
use axum::response::IntoResponse;
use axum::{routing::get, Json, Router};
use std::net::Ipv4Addr;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::oneshot;
use vaibify_app::hostHeaderBoundary::fbIsAllowedHostHeader;
use vaibify_app::journalJsonNumber::JournalIntegerDigitPolicy;

async fn ftRequestBoundary(iPort: u16, baHost: &[u8]) -> Result<(u16, Vec<u8>), String> {
    let resultReply = tokio::time::timeout(Duration::from_secs(10), async {
        let mut recordStream = TcpStream::connect((Ipv4Addr::LOCALHOST, iPort))
            .await.map_err(|errorConnect| errorConnect.to_string())?;
        let mut baRequest = b"GET /boundary HTTP/1.1\r\nHost: ".to_vec();
        baRequest.extend_from_slice(baHost);
        baRequest.extend_from_slice(b"\r\nConnection: close\r\n\r\n");
        recordStream.write_all(&baRequest).await.map_err(|errorWrite| errorWrite.to_string())?;
        let mut baResponse = Vec::new();
        recordStream.take(4097).read_to_end(&mut baResponse)
            .await.map_err(|errorRead| errorRead.to_string())?;
        if baResponse.len() > 4096 { return Err(String::from("private response exceeded 4096 bytes")); }
        let iLineEnd = baResponse.windows(2).position(|baPair| baPair == b"\r\n")
            .ok_or_else(|| String::from("private response has no status line"))?;
        let sStatus = std::str::from_utf8(&baResponse[..iLineEnd])
            .map_err(|errorUtf8| errorUtf8.to_string())?;
        let iStatus = sStatus.split_whitespace().nth(1)
            .ok_or_else(|| String::from("private response has no status code"))?
            .parse::<u16>().map_err(|errorStatus| errorStatus.to_string())?;
        Ok((iStatus, baResponse))
    }).await;
    resultReply.map_err(|errorTimeout| errorTimeout.to_string())?
}

#[tokio::test]
async fn fnExerciseLatin1HostBytesThroughTheSameHeldPrivateListener() {
    let recordListener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await.expect("private listener");
    let iPort = recordListener.local_addr().expect("held listener address").port();
    let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
    let recordRouter = Router::new().route("/boundary", get(move |recordRequest: Request| async move {
        let baHost = recordRequest.headers().get(HOST).map(|recordValue| recordValue.as_bytes())
            .unwrap_or(b"");
        if fbIsAllowedHostHeader(baHost, iPort, recordPolicy) {
            StatusCode::NO_CONTENT.into_response()
        } else {
            (StatusCode::BAD_REQUEST, Json(serde_json::json!({"detail":"Invalid Host header"})))
                .into_response()
        }
    }));
    let (recordStop, recordStopped) = oneshot::channel::<()>();
    let mut taskServer = tokio::spawn(async move {
        axum::serve(recordListener, recordRouter).with_graceful_shutdown(async {
            let _ = recordStopped.await;
        }).await
    });
    let iOtherPort = if iPort == 65535 { 65534 } else { iPort + 1 };
    let mut baNonAsciiHost = vec![0xa0];
    baNonAsciiHost.extend_from_slice(format!("localhost:{iPort}").as_bytes());
    let mut baNonAsciiPort = b"localhost:".to_vec();
    baNonAsciiPort.push(0x85);
    baNonAsciiPort.extend_from_slice(iPort.to_string().as_bytes());
    let mut baCommaTail = format!("localhost:{iPort},").into_bytes();
    baCommaTail.push(0xff);
    let listCases = [
        (format!("127.0.0.1:{iPort}").into_bytes(), 204_u16),
        (b"localhost".to_vec(), 204),
        (format!("foreign.invalid:{iPort}").into_bytes(), 400),
        (format!("localhost:{iOtherPort}").into_bytes(), 400),
        (baNonAsciiHost, 204), (baNonAsciiPort, 204), (baCommaTail, 204),
    ];
    let mut listObserved = Vec::new();
    for (baHost, iExpected) in listCases {
        listObserved.push((baHost.clone(), iExpected, ftRequestBoundary(iPort, &baHost).await));
    }
    let bShutdownSent = recordStop.send(()).is_ok();
    let resultSettled = tokio::time::timeout(Duration::from_secs(10), &mut taskServer).await;
    if resultSettled.is_err() {
        taskServer.abort();
        let resultCancelled = taskServer.await;
        panic!("private server failed to settle; cancellation={resultCancelled:?}");
    }
    assert!(bShutdownSent, "private server stopped before its shutdown signal");
    resultSettled.unwrap().expect("private server task joined").expect("private server completed");
    for (baHost, iExpected, resultReply) in listObserved {
        let (iStatus, baResponse) = resultReply.unwrap_or_else(|sError|
            panic!("private Host bytes {baHost:?}: {sError}"));
        assert_eq!(iStatus, iExpected, "private Host bytes {baHost:?}");
        if iExpected == 400 {
            let iBody = baResponse.windows(4).position(|baPart| baPart == b"\r\n\r\n")
                .expect("private response headers") + 4;
            assert_eq!(&baResponse[iBody..], b"{\"detail\":\"Invalid Host header\"}");
        }
    }
}
