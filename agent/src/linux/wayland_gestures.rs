//! GNOME Wayland typing detection through AT-SPI and a tiny Shell bridge.
//!
//! AT-SPI runs on its own D-Bus. The shared wire decoder transiently parses
//! incoming signal bodies, but TextChanged contents are discarded in the callback
//! before queueing; gesture logic never examines or retains typed characters.
//! GNOME Shell owns cursor visibility because ordinary Wayland clients cannot
//! hide the compositor's pointer.

use std::io;
use std::sync::mpsc::{self, Receiver};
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
    bus.call(Message::call(SHELL_BUS_NAME, SHELL_OBJECT_PATH, SHELL_INTERFACE, member).with(body))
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
                // TextChanged carries text, so retain only its source path.
                // StateChanged keeps just the state name and its boolean detail.
                let relevant = message.kind == wire::SIGNAL
                    && message.interface.as_deref() == Some("org.a11y.atspi.Event.Object")
                    && matches!(
                        message.member.as_deref(),
                        Some("TextChanged") | Some("StateChanged")
                    );
                if relevant {
                    let _ = event_tx.send(sanitize_atspi_event(message));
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
        handle_atspi_event(&mut self.focused_path, message)
    }
}

/// Drop text-change contents before an event can enter the gesture queue.
/// The generic D-Bus decoder has already decoded the wire message, but this
/// prevents text values from being retained or passed to gesture logic.
fn sanitize_atspi_event(mut message: Message) -> Message {
    match message.member.as_deref() {
        Some("TextChanged") => message.body.clear(),
        Some("StateChanged") => message.body.truncate(2),
        _ => message.body.clear(),
    }
    message
}

/// Process only the accessibility event metadata needed by the gesture state
/// machine. TextChanged bodies are deliberately never inspected.
fn handle_atspi_event(focused_path: &mut Option<String>, message: Message) -> bool {
    match message.member.as_deref() {
        Some("StateChanged") => {
            let Some(path) = message.path else {
                return false;
            };
            let focused_state = match message.body.as_slice() {
                [Value::Str(state), Value::I32(value), ..] if state == "focused" => {
                    Some(*value != 0)
                }
                [Value::Str(state), Value::Bool(value), ..] if state == "focused" => Some(*value),
                _ => None,
            };
            if let Some(focused) = focused_state {
                if focused {
                    *focused_path = Some(path);
                } else if focused_path.as_deref() == Some(path.as_str()) {
                    *focused_path = None;
                }
            }
            false
        }
        Some("TextChanged") => {
            let Some(source) = message.path else {
                return false;
            };
            match focused_path.as_deref() {
                Some(focused) => source == focused,
                None => {
                    // On startup the currently focused widget may not emit
                    // a focus transition after registration. The first text
                    // event is therefore the best available focus hint.
                    *focused_path = Some(source);
                    true
                }
            }
        }
        _ => false,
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
        while let Ok(message) = self.events.try_recv() {
            typing |= self.handle_event(message);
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

    fn event(member: &str, path: &str, body: Vec<Value>) -> Message {
        Message {
            kind: wire::SIGNAL,
            path: Some(path.into()),
            interface: Some("org.a11y.atspi.Event.Object".into()),
            member: Some(member.into()),
            body,
            ..Message::default()
        }
    }

    #[test]
    fn text_changed_payload_is_discarded_before_queueing() {
        let message = event(
            "TextChanged",
            "/org/example/editor/input",
            vec![Value::str("typed text"), Value::I32(42)],
        );
        assert!(sanitize_atspi_event(message).body.is_empty());
    }

    #[test]
    fn state_changed_keeps_only_the_focus_metadata() {
        let message = event(
            "StateChanged",
            "/org/example/editor/input",
            vec![
                Value::str("focused"),
                Value::I32(1),
                Value::str("unneeded event data"),
            ],
        );
        assert_eq!(
            sanitize_atspi_event(message).body,
            vec![Value::str("focused"), Value::I32(1)]
        );
    }

    #[test]
    fn focused_text_change_is_detected_without_reading_its_body() {
        let mut focused = Some("/org/example/editor/input".to_owned());
        let text_changed = event("TextChanged", "/org/example/editor/input", Vec::new());
        assert!(handle_atspi_event(&mut focused, text_changed));
    }

    #[test]
    fn text_changes_from_background_widgets_are_ignored_when_focus_is_known() {
        let mut focused = Some("/org/example/editor/input".to_owned());
        let background_change = event(
            "TextChanged",
            "/org/example/background/notification",
            Vec::new(),
        );
        assert!(!handle_atspi_event(&mut focused, background_change));
    }

    #[test]
    fn focused_state_events_track_the_active_accessible_object() {
        let mut focused = None;
        let focus_event = event(
            "StateChanged",
            "/org/example/editor/input",
            vec![Value::str("focused"), Value::I32(1), Value::I32(0)],
        );
        assert!(!handle_atspi_event(&mut focused, focus_event));
        assert_eq!(focused.as_deref(), Some("/org/example/editor/input"));

        let text_changed = event("TextChanged", "/org/example/editor/input", Vec::new());
        assert!(handle_atspi_event(&mut focused, text_changed));
    }

    #[test]
    fn text_events_are_used_as_a_fallback_when_focus_events_are_unavailable() {
        let mut focused = None;
        let text_changed = event("TextChanged", "/org/example/editor/input", Vec::new());
        assert!(handle_atspi_event(&mut focused, text_changed));
    }
}
