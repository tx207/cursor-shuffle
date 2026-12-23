//! A session-bus connection: one thread reads, the owner writes.

pub mod wire;

use std::io::{self, BufRead, BufReader, Write};
use std::net::Shutdown;
use std::os::linux::net::SocketAddrExt;
use std::os::unix::net::{SocketAddr, UnixStream};
use std::sync::mpsc::{self, Receiver};
use std::thread;
use std::time::{Duration, Instant};

pub use wire::{Message, Value};

const DAEMON: &str = "org.freedesktop.DBus";
const CALL_TIMEOUT: Duration = Duration::from_secs(2);

pub struct Bus {
    stream: UnixStream,
    serial: u32,
    replies: Receiver<Message>,
}

impl Drop for Bus {
    fn drop(&mut self) {
        // Ends the reader thread too, so the bus forgets us (and our icon).
        let _ = self.stream.shutdown(Shutdown::Both);
    }
}

/// The first usable `unix:` entry of a D-Bus address list.
fn parse_address(list: &str) -> io::Result<SocketAddr> {
    for address in list.split(';') {
        let Some(options) = address.strip_prefix("unix:") else {
            continue;
        };
        for option in options.split(',') {
            match option.split_once('=') {
                Some(("path", path)) => return SocketAddr::from_pathname(unescape(path)),
                Some(("abstract", name)) => {
                    return SocketAddr::from_abstract_name(unescape(name).as_bytes())
                }
                _ => {}
            }
        }
    }
    Err(io::Error::new(
        io::ErrorKind::Unsupported,
        "no unix session bus address",
    ))
}

fn unescape(value: &str) -> String {
    let mut out = Vec::new();
    let mut bytes = value.bytes();
    while let Some(byte) = bytes.next() {
        if byte == b'%' {
            let hex: String = bytes.by_ref().take(2).map(char::from).collect();
            out.push(u8::from_str_radix(&hex, 16).unwrap_or(b'%'));
        } else {
            out.push(byte);
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn authenticate(stream: &mut UnixStream, uid: u32) -> io::Result<()> {
    let hex: String = uid
        .to_string()
        .bytes()
        .map(|b| format!("{b:02x}"))
        .collect();
    stream.write_all(format!("\0AUTH EXTERNAL {hex}\r\n").as_bytes())?;
    let mut line = String::new();
    // The server says nothing more until BEGIN, so buffering cannot eat messages.
    BufReader::new(&*stream).read_line(&mut line)?;
    if !line.starts_with("OK ") {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!("bus refused authentication: {}", line.trim()),
        ));
    }
    stream.write_all(b"BEGIN\r\n")
}

impl Bus {
    /// Connect and say hello. Calls and signals go to `incoming`; it gets `None`
    /// once when the connection ends.
    pub fn connect(
        address: &str,
        uid: u32,
        incoming: impl Fn(Option<Message>) + Send + 'static,
    ) -> io::Result<Bus> {
        let mut stream = UnixStream::connect_addr(&parse_address(address)?)?;
        stream.set_read_timeout(Some(CALL_TIMEOUT))?;
        authenticate(&mut stream, uid)?;
        stream.set_read_timeout(None)?;
        stream.set_write_timeout(Some(CALL_TIMEOUT))?;

        let (reply_tx, replies) = mpsc::channel();
        let mut reader = BufReader::with_capacity(4096, stream.try_clone()?);
        thread::Builder::new().name("dbus".into()).spawn(move || {
            while let Ok(message) = Message::read(&mut reader) {
                match message.kind {
                    wire::METHOD_RETURN | wire::ERROR => {
                        if reply_tx.send(message).is_err() {
                            break;
                        }
                    }
                    _ => incoming(Some(message)),
                }
            }
            incoming(None);
        })?;

        let mut bus = Bus {
            stream,
            serial: 0,
            replies,
        };
        bus.call(Message::call(
            DAEMON,
            "/org/freedesktop/DBus",
            DAEMON,
            "Hello",
        ))?;
        Ok(bus)
    }

    /// Send without waiting; returns the serial.
    pub fn send(&mut self, message: &Message) -> io::Result<u32> {
        self.serial = self.serial.wrapping_add(1).max(1);
        self.stream.write_all(&message.encode(self.serial))?;
        Ok(self.serial)
    }

    /// Send a method call and wait for its return values.
    pub fn call(&mut self, message: Message) -> io::Result<Vec<Value>> {
        let serial = self.send(&message)?;
        let deadline = Instant::now() + CALL_TIMEOUT;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let reply = self
                .replies
                .recv_timeout(left)
                .map_err(|e| io::Error::new(io::ErrorKind::TimedOut, e.to_string()))?;
            if reply.reply_serial != Some(serial) {
                continue;
            }
            return match reply.kind {
                wire::METHOD_RETURN => Ok(reply.body),
                _ => Err(io::Error::other(
                    reply.error_name.unwrap_or_else(|| "D-Bus error".into()),
                )),
            };
        }
    }

    /// A call to the bus daemon itself.
    pub fn daemon(&mut self, member: &str, body: Vec<Value>) -> io::Result<Vec<Value>> {
        self.call(Message::call(DAEMON, "/org/freedesktop/DBus", DAEMON, member).with(body))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_bus_addresses() {
        let path = |list| {
            parse_address(list)
                .unwrap()
                .as_pathname()
                .map(|p| p.to_string_lossy().into_owned())
        };
        assert_eq!(
            path("unix:path=/run/user/1/bus").unwrap(),
            "/run/user/1/bus"
        );
        assert_eq!(
            path("tcp:host=x;unix:guid=1,path=/tmp/a%20b").unwrap(),
            "/tmp/a b"
        );
        let abstract_ = parse_address("unix:abstract=/tmp/dbus-x,guid=2").unwrap();
        assert_eq!(abstract_.as_abstract_name(), Some(&b"/tmp/dbus-x"[..]));
        assert!(parse_address("launchd:env=X").is_err());
    }
}
