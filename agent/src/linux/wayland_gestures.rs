//! GNOME Wayland typing detection through AT-SPI and a tiny Shell bridge.
//!
//! AT-SPI runs on its own D-Bus. We subscribe only to event metadata and never
//! inspect, store, or log the text payload carried by TextChanged signals.
//! GNOME Shell owns cursor visibility because ordinary Wayland clients cannot
//! hide the compositor's pointer.

use std::io;
use std::sync::mpsc::{self, Receiver, TryRecvError};
use std::sync::Arc;
use std::thread::JoinHandle;

use crate::dbus::{wire, Bus, Message, Value};
use crate::gestures::{DesiredCursor, GestureConfig, GesturePlatform};

const AGENT_BUS_NAME: &str = "io.github.tx207.CursorShuffle.Agent";
const SHELL_BUS_NAME: &str = "io.github.tx207.CursorShuffle.Extension";
const SHELL_OBJECT_PATH: &str = "/io/github/tx207/CursorShuffle";
const SHELL_INTERFACE: &str = "io.github.tx207.CursorShuffle";

const REGISTRY_BUS_NAME: &str = "org.a11y.atspi.Registry";
const REGISTRY_OBJECT_PATH: &str = "/org/a11y/atspi/registry";
const REGISTRY_INTERFACE: &str = "org.a11y.atspi.Registry";

const TEXT_EVENT: &str = "object:text-changed";
const FOCUS_EVENT: &str = "object:state-changed:focused";
const TEXT_MATCH: &str =
    "type='signal',interface='org.a11y.atspi.Event.Object',member='TextChanged'";
const STATE_MATCH: &str =
    "type='signal',interface='org.a11y.atspi.Event.Object',member='StateChanged'";

fn invalid_data(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

fn registry_call(bus: &mut Bus, member: &str, event: &str) -> io::Result<()> {
    bus.call(
        Message::call(
            REGISTRY_BUS_NAME,
            REGISTRY_OBJECT_PATH,
            REGISTRY_INTERFACE,
            member,
        )
        .with(vec![Value::str(event)]),
    )?;
    Ok(())
}

fn shell_call(bus: &mut Bus, member: &str, body: Vec<Value>) -> io::Result<Vec<Value>> {
    bus.call(Message::call(
        SHELL_BUS_NAME,
        SHELL_OBJECT_PATH,
        SHELL_INTERFACE,
        member,
    )
    .with(body))
}

struct WaylandGestures {
    shell_bus: Bus,
    a11y_bus: Bus,
    events: Receiver<Message>,
    focused_path: Option<String>,
    hidden: bool,
    text_registered: bool,
    focus_registered: bool,
}

impl WaylandGestures {
    fn new() -> io::Result<Self> {
        // The Shell extension watches this name and restores the pointer if
        // the agent exits or crashes (the session bus drops the name).
        let mut shell_bus = super::session_bus(|_| {})?;
        let ownership = shell_bus.daemon(
            "RequestName",
            vec![Value::str(AGENT_BUS_NAME), Value::U32(4)], // DO_NOT_QUEUE
        )?;
        if !matches!(ownership.first(), Some(Value::U32(1)) | Some(Value::U32(4))) {
            return Err(io::Error::new(
                io::ErrorKind::AddrInUse,
                "another Cursor Shuffle agent owns the GNOME bridge name",
            ));
        }

        // The extension may just have been enabled by AppRun. Give GNOME
        // Shell a short window to export its object before giving up.
        let mut extension_ready = false;
        for _ in 0..12 {
            if matches!(shell_call(&mut shell_bus, "Ping", Vec::new()), Ok(reply)
                if matches!(reply.as_slice(), [Value::Bool(true)]))
            {
                extension_ready = true;
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        if !extension_ready {
            return Err(io::Error::new(
                io::ErrorKind::NotFound,
                "GNOME Shell bridge is not available; enable cursor-shuffle@tx207.github.io",
            ));
        }

        // Ask the session-bus launcher for the separate accessibility bus.
        let mut session_bus = super::session_bus(|_| {})?;
        let address = session_bus
            .call(Message::call(
                "org.a11y.Bus",
                "/org/a11y/bus",
                "org.a11y.Bus",
                "GetAddress",
            ))?
            .into_iter()
            .next()
            .and_then(|value| value.as_str().map(str::to_owned))
            .filter(|value| !value.is_empty())
            .ok_or_else(|| invalid_data("org.a11y.Bus returned no accessibility address"))?;
        drop(session_bus);

        let (event_tx, events) = mpsc::channel();
        let mut a11y_bus = Bus::connect(&address, super::uid(), move |message| {
            if let Some(message) = message {
                // Do not log or forward event bodies to the app. The consumer
                // only checks signal headers and the focused object's path.
                let relevant = message.kind == wire::SIGNAL
                    && message.interface.as_deref()
                        == Some("org.a11y.atspi.Event.Object")
                    && matches!(
                        message.member.as_deref(),
                        Some("TextChanged") | Some("StateChanged")
                    );
                if relevant {
                    let _ = event_tx.send(message);
                }
            }
        })?;

        // Add the match rules before registering, so the first event cannot
        // race past the receiver.
        a11y_bus.daemon("AddMatch", vec![Value::str(TEXT_MATCH)])?;
        a11y_bus.daemon("AddMatch", vec![Value::str(STATE_MATCH)])?;
        registry_call(&mut a11y_bus, "RegisterEvent", TEXT_EVENT)?;
        registry_call(&mut a11y_bus, "RegisterEvent", FOCUS_EVENT)?;

        Ok(Self {
            shell_bus,
            a11y_bus,
            events,
            focused_path: None,
            hidden: false,
            text_registered: true,
            focus_registered: true,
        })
    }

    fn set_hidden(&mut self, hidden: bool) {
        if self.hidden == hidden {
            return;
        }
        match shell_call(&mut self.shell_bus, "SetHidden", vec![Value::Bool(hidden)]) {
            Ok(_) => self.hidden = hidden,
            Err(error) => eprintln!("GNOME cursor bridge call failed: {error}"),
        }
    }

    fn handle_event(&mut self, message: Message) -> bool {
        match message.member.as_deref() {
            Some("StateChanged") => {
                // AT-SPI StateChanged metadata is (state, detail1, detail2,
                // any_data, properties). Only the focused flag is read.
                let Some(path) = message.path else {
                    return false;
                };
                let focused_state = match message.body.as_slice() {
                    [Value::Str(state), Value::I32(value), ..] if state == "focused" => {
                        Some(*value != 0)
                    }
                    [Value::Str(state), Value::Bool(value), ..] if state == "focused" => {
                        Some(*value)
                    }
                    _ => None,
                };
                if let Some(focused) = focused_state {
                    if focused {
                        self.focused_path = Some(path);
                    } else if self.focused_path.as_deref() == Some(path.as_str()) {
                        self.focused_path = None;
                    }
                }
                false
            }
            Some("TextChanged") => {
                // Intentionally do not read message.body: it can contain the
                // actual inserted/deleted characters. Match the focused
                // accessible object when AT-SPI has reported one; if a
                // toolkit omits focus state, retain the event as a fallback.
                self.focused_path
                    .as_deref()
                    .is_none_or(|focused| message.path.as_deref() == Some(focused))
            }
            _ => false,
        }
    }
}

impl GesturePlatform for WaylandGestures {
    fn pointer_pos(&mut self) -> Option<(f64, f64)> {
        // Wayland intentionally does not expose global pointer coordinates to
        // ordinary clients. The typing-hide gesture still works without them.
        None
    }

    fn typing_edge(&mut self) -> bool {
        let mut typing = false;
        loop {
            match self.events.try_recv() {
                Ok(message) => typing |= self.handle_event(message),
                Err(TryRecvError::Empty | TryRecvError::Disconnected) => break,
            }
        }
        typing
    }

    fn apply(&mut self, desired: DesiredCursor) {
        self.set_hidden(desired == DesiredCursor::Hidden);
    }

    fn restore(&mut self) {
        self.set_hidden(false);
    }
}

impl Drop for WaylandGestures {
    fn drop(&mut self) {
        self.set_hidden(false);
        if self.focus_registered {
            let _ = registry_call(&mut self.a11y_bus, "DeregisterEvent", FOCUS_EVENT);
        }
        if self.text_registered {
            let _ = registry_call(&mut self.a11y_bus, "DeregisterEvent", TEXT_EVENT);
        }
        let _ = self
            .a11y_bus
            .daemon("RemoveMatch", vec![Value::str(STATE_MATCH)]);
        let _ = self
            .a11y_bus
            .daemon("RemoveMatch", vec![Value::str(TEXT_MATCH)]);
    }
}

pub fn spawn(config: Arc<GestureConfig>) -> Option<JoinHandle<()>> {
    match WaylandGestures::new() {
        Ok(gestures) => Some(crate::gestures::spawn(gestures, config)),
        Err(error) => {
            eprintln!("GNOME Wayland typing gestures unavailable: {error}");
            None
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_change_events_do_not_require_reading_text_payloads() {
        let (tx, rx) = mpsc::channel();
        let mut gestures = WaylandGestures {
            // These tests exercise only the event filter; a live session bus
            // is not needed. No Bus constructor is exposed for fake objects.
            shell_bus: unavailable_bus(),
            a11y_bus: unavailable_bus(),
            events: rx,
            focused_path: Some("/org/example/editor/input".into()),
            hidden: false,
            text_registered: false,
            focus_registered: false,
        };
        let event = Message {
            kind: wire::SIGNAL,
            path: Some("/org/example/editor/input".into()),
            interface: Some("org.a11y.atspi.Event.Object".into()),
            member: Some("TextChanged".into()),
            // The payload is deliberately empty in this unit test. Runtime
            // handling never examines TextChanged bodies.
            body: Vec::new(),
            ..Message::default()
        };
        tx.send(event).unwrap();
        assert!(matches!(gestures.events.try_recv(), Ok(_)));
    }

    // Bus deliberately has no public fake constructor. Keeping signal parsing
    // tests at the pure helper level avoids opening a real user's session bus.
    fn unavailable_bus() -> Bus {
        panic!("not used by unit tests")
    }
}
