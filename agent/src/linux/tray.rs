//! The tray icon as a StatusNotifierItem with a `com.canonical.dbusmenu` menu,
//! which KDE, GNOME (AppIndicator extension), Xfce, Waybar and others show.

use std::path::PathBuf;

use crate::dbus::wire::{METHOD_CALL, NO_REPLY_EXPECTED, SIGNAL};
use crate::dbus::{Bus, Message, Value};
use crate::icon::Image;
use crate::menu::{self, Item};
use crate::{Action, View};

const ITEM: &str = "org.kde.StatusNotifierItem";
const MENU: &str = "com.canonical.dbusmenu";
const PROPERTIES: &str = "org.freedesktop.DBus.Properties";
const WATCHER: &str = "org.kde.StatusNotifierWatcher";
const DAEMON: &str = "org.freedesktop.DBus";
const ITEM_PATH: &str = "/StatusNotifierItem";
const MENU_PATH: &str = "/MenuBar";
const NAME: &str = "Cursor Shuffle";

/// Whether something that shows tray icons is on the bus.
pub fn host_present(bus: &mut Bus) -> bool {
    matches!(
        bus.daemon("NameHasOwner", vec![Value::str(WATCHER)])
            .as_deref(),
        Ok([Value::Bool(true)])
    )
}

pub struct Tray {
    pub bus: Bus,
    icon_roots: Vec<PathBuf>,
    view: Option<View>,
    image: Image,
    revision: u32,
    /// What we register with the watcher: our bus name, or the object path.
    service: String,
    host: bool,
    token: Option<String>,
    /// The last update notification we showed, for matching its click.
    notify_id: Option<u32>,
}

fn pixmaps(image: &Image) -> Value {
    // Network byte order: A, R, G, B.
    let bytes = image.argb.iter().flat_map(|p| p.to_be_bytes()).collect();
    Value::Array(
        "(iiay)".into(),
        vec![Value::Struct(vec![
            Value::I32(image.width as i32),
            Value::I32(image.height as i32),
            Value::Bytes(bytes),
        ])],
    )
}

fn no_pixmaps() -> Value {
    Value::Array("(iiay)".into(), Vec::new())
}

fn strings(items: &[&str]) -> Value {
    Value::Array("s".into(), items.iter().map(|s| Value::str(*s)).collect())
}

fn ints(items: impl IntoIterator<Item = i32>) -> Value {
    Value::Array("i".into(), items.into_iter().map(Value::I32).collect())
}

impl Tray {
    pub fn new(mut bus: Bus, icon_roots: Vec<PathBuf>) -> Tray {
        let name = format!("{ITEM}-{}-1", std::process::id());
        // Flag 4: do not queue. Sandboxes may refuse the name; the object path
        // then identifies us together with our unique name.
        let owned = bus.daemon("RequestName", vec![Value::str(&name), Value::U32(4)]);
        let service = match owned.as_deref() {
            Ok([Value::U32(1)]) => name,
            _ => ITEM_PATH.into(),
        };
        let rule = format!(
            "type='signal',sender='{DAEMON}',interface='{DAEMON}',\
             member='NameOwnerChanged',arg0='{WATCHER}'"
        );
        let _ = bus.daemon("AddMatch", vec![Value::str(rule)]);
        // Update notifications: a click on them must reach us.
        let notify_rule =
            "type='signal',interface='org.freedesktop.Notifications',member='ActionInvoked'";
        let _ = bus.daemon("AddMatch", vec![Value::str(notify_rule)]);
        let host = host_present(&mut bus);
        Tray {
            bus,
            icon_roots,
            view: None,
            image: crate::icon::default_image(),
            revision: 1,
            service,
            host,
            token: None,
            notify_id: None,
        }
    }

    pub fn has_host(&self) -> bool {
        self.host
    }

    fn register(&mut self) {
        // Not awaited: the watcher may call back into us before it replies.
        let mut call = Message::call(
            WATCHER,
            "/StatusNotifierWatcher",
            WATCHER,
            "RegisterStatusNotifierItem",
        )
        .with(vec![Value::str(&self.service)]);
        call.flags = NO_REPLY_EXPECTED;
        let _ = self.bus.send(&call);
    }

    fn signal(&mut self, path: &str, interface: &str, member: &str, body: Vec<Value>) {
        let signal = Message::signal(path, interface, member).with(body);
        let _ = self.bus.send(&signal);
    }

    /// Reflect a new state; the first call also registers the icon.
    pub fn show(&mut self, view: View) {
        if self.view.as_ref() == Some(&view) {
            return;
        }
        let first = self.view.is_none();
        let old = self.view.replace(view.clone());
        let icon_changed = old
            .as_ref()
            .is_none_or(|o| o.theme != view.theme || o.revision != view.revision);
        let menu_changed = old
            .as_ref()
            .is_none_or(|o| menu::items(o) != menu::items(&view));
        if icon_changed {
            let image = view.image(&self.icon_roots);
            if image != self.image {
                self.image = image;
                if !first {
                    self.signal(ITEM_PATH, ITEM, "NewIcon", Vec::new());
                }
            }
        }
        if first {
            if self.host {
                self.register();
            }
        } else if menu_changed {
            self.revision = self.revision.wrapping_add(1);
            let body = vec![Value::U32(self.revision), Value::I32(0)];
            self.signal(MENU_PATH, MENU, "LayoutUpdated", body);
        }
    }

    /// Answer a call from the tray host; returns what the user asked for.
    pub fn handle(&mut self, message: Message) -> Option<Action> {
        if message.kind == SIGNAL {
            self.watch(&message);
            return self.notification_clicked(&message);
        }
        if message.kind != METHOD_CALL {
            return None;
        }
        let path = message.path.as_deref().unwrap_or_default();
        let member = message.member.as_deref().unwrap_or_default();
        let mut action = None;
        let answer = match (path, message.interface.as_deref(), member) {
            (_, Some("org.freedesktop.DBus.Introspectable"), "Introspect") => {
                Some(vec![Value::str(introspect(path))])
            }
            (_, Some("org.freedesktop.DBus.Peer"), "Ping") => Some(Vec::new()),
            (ITEM_PATH | MENU_PATH, Some(PROPERTIES), "GetAll") => {
                Some(vec![Value::dict(self.properties(path))])
            }
            (ITEM_PATH | MENU_PATH, Some(PROPERTIES), "Get") => {
                let wanted = message.body.get(1).and_then(Value::as_str);
                self.properties(path)
                    .into_iter()
                    .find(|(name, _)| Some(*name) == wanted)
                    .map(|(_, value)| vec![Value::variant(value)])
            }
            (ITEM_PATH, _, "Activate") => {
                action = Some(Action::Open(self.token.take()));
                Some(Vec::new())
            }
            (ITEM_PATH, _, "ProvideXdgActivationToken") => {
                self.token = message
                    .body
                    .first()
                    .and_then(Value::as_str)
                    .map(str::to_owned);
                Some(Vec::new())
            }
            (
                ITEM_PATH,
                _,
                "ContextMenu" | "SecondaryActivate" | "XAyatanaSecondaryActivate" | "Scroll",
            ) => Some(Vec::new()),
            (MENU_PATH, _, _) => {
                let (answer, clicked) = self.menu_call(member, &message.body);
                action = clicked;
                answer
            }
            _ => None,
        };
        if message.flags & NO_REPLY_EXPECTED == 0 {
            let reply = match answer {
                Some(body) => message.reply(body),
                None => message.error("org.freedesktop.DBus.Error.UnknownMethod", "not supported"),
            };
            let _ = self.bus.send(&reply);
        }
        action
    }

    /// A panel (re)appeared or left.
    fn watch(&mut self, message: &Message) {
        if message.member.as_deref() != Some("NameOwnerChanged") {
            return;
        }
        let args: Vec<_> = message.body.iter().map(Value::as_str).collect();
        if let [Some(WATCHER), _, Some(new_owner)] = args[..] {
            self.host = !new_owner.is_empty();
            if self.host && self.view.is_some() {
                self.register();
            }
        }
    }

    /// Show the update notification; clicking it reports [`Action::OpenUpdate`].
    pub fn notify(&mut self, title: &str, body: &str) -> bool {
        let icon = "io.github.tx207.cursor-shuffle";
        let mut call = Message::call(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "Notify",
        );
        call.body = vec![
            Value::str(icon),
            Value::U32(0),
            Value::str(icon),
            Value::str(title),
            Value::str(body),
            Value::Array("s".into(), vec![Value::str("default"), Value::str("Open")]),
            Value::dict([]),
            Value::I32(10_000),
        ];
        if let Ok([Value::U32(id)]) = self.bus.call(call).as_deref() {
            self.notify_id = Some(*id);
            return true;
        }
        false
    }

    /// A click on our own update notification opens the update prompt.
    fn notification_clicked(&self, message: &Message) -> Option<Action> {
        if message.path.as_deref() != Some("/org/freedesktop/Notifications") {
            return None;
        }
        if message.member.as_deref() != Some("ActionInvoked") {
            return None;
        }
        let id = match message.body.as_slice() {
            [Value::U32(id), _] => *id,
            _ => return None,
        };
        (self.notify_id == Some(id)).then_some(Action::OpenUpdate)
    }

    fn properties(&self, path: &str) -> Vec<(&'static str, Value)> {
        if path == MENU_PATH {
            return vec![
                ("Version", Value::U32(3)),
                ("TextDirection", Value::str("ltr")),
                ("Status", Value::str("normal")),
                ("IconThemePath", strings(&[])),
            ];
        }
        vec![
            ("Category", Value::str("ApplicationStatus")),
            ("Id", Value::str("cursor-shuffle")),
            ("Title", Value::str(NAME)),
            ("Status", Value::str("Active")),
            ("WindowId", Value::I32(0)),
            ("IconThemePath", Value::str("")),
            ("Menu", Value::Path(MENU_PATH.into())),
            ("ItemIsMenu", Value::Bool(false)),
            ("IconName", Value::str("")),
            ("IconPixmap", pixmaps(&self.image)),
            ("OverlayIconName", Value::str("")),
            ("OverlayIconPixmap", no_pixmaps()),
            ("AttentionIconName", Value::str("")),
            ("AttentionIconPixmap", no_pixmaps()),
            ("AttentionMovieName", Value::str("")),
            (
                "ToolTip",
                Value::Struct(vec![
                    Value::str(""),
                    no_pixmaps(),
                    Value::str(NAME),
                    Value::str(""),
                ]),
            ),
        ]
    }

    fn items(&self) -> Vec<Item> {
        self.view.as_ref().map(menu::items).unwrap_or_default()
    }

    fn event(&self, id: i32, kind: Option<&str>) -> Option<Action> {
        if kind != Some("clicked") {
            return None;
        }
        menu::action(self.view.as_ref()?, id)
    }

    fn menu_call(&mut self, member: &str, body: &[Value]) -> (Option<Vec<Value>>, Option<Action>) {
        let int = |at: usize| body.get(at).and_then(Value::as_i32);
        let ids = |at: usize| -> Vec<i32> {
            body.get(at)
                .map(|v| v.items().iter().filter_map(Value::as_i32).collect())
                .unwrap_or_default()
        };
        let items = self.items();
        let known = |id: i32| id == 0 || menu::find(&items, id).is_some();
        let mut action = None;
        let answer = match member {
            "GetLayout" => match (int(0), int(1)) {
                (Some(parent), Some(depth)) if known(parent) => Some(vec![
                    Value::U32(self.revision),
                    layout(&items, parent, depth),
                ]),
                _ => None,
            },
            "GetGroupProperties" => {
                let mut wanted = ids(0);
                if wanted.is_empty() {
                    wanted = std::iter::once(0).chain(menu::ids(&items)).collect();
                }
                let properties = wanted
                    .into_iter()
                    .filter(|&id| known(id))
                    .map(|id| {
                        Value::Struct(vec![
                            Value::I32(id),
                            Value::dict(item_properties(&items, id)),
                        ])
                    })
                    .collect();
                Some(vec![Value::Array("(ia{sv})".into(), properties)])
            }
            "GetProperty" => int(0).and_then(|id| {
                let wanted = body.get(1).and_then(Value::as_str);
                item_properties(&items, id)
                    .into_iter()
                    .find(|(name, _)| Some(*name) == wanted)
                    .map(|(_, value)| vec![Value::variant(value)])
            }),
            "Event" => int(0).map(|id| {
                action = self.event(id, body.get(1).and_then(Value::as_str));
                Vec::new()
            }),
            "EventGroup" => {
                let mut missing = Vec::new();
                for event in body.first().map(Value::items).unwrap_or_default() {
                    let fields = event.items();
                    let Some(id) = fields.first().and_then(Value::as_i32) else {
                        continue;
                    };
                    if !known(id) {
                        missing.push(id);
                    }
                    action = action.or(self.event(id, fields.get(1).and_then(Value::as_str)));
                }
                Some(vec![ints(missing)])
            }
            "AboutToShow" => Some(vec![Value::Bool(false)]),
            "AboutToShowGroup" => Some(vec![
                ints([]),
                ints(ids(0).into_iter().filter(|&id| !known(id))),
            ]),
            _ => None,
        };
        // A host passes the activation token just before the click.
        if let Some(Action::Open(token)) = &mut action {
            *token = self.token.take();
        }
        (answer, action)
    }
}

/// The dbusmenu properties of entry `id`; 0 is the root.
fn item_properties(items: &[Item], id: i32) -> Vec<(&'static str, Value)> {
    let submenu = ("children-display", Value::str("submenu"));
    if id == 0 {
        return vec![submenu];
    }
    let Some(item) = menu::find(items, id) else {
        return Vec::new();
    };
    if item.label.is_empty() {
        return vec![("type", Value::str("separator"))];
    }
    // A single underscore would mark the next letter as a shortcut.
    let mut properties = vec![("label", Value::str(item.label.replace('_', "__")))];
    if !item.enabled {
        properties.push(("enabled", Value::Bool(false)));
    }
    if let Some(checked) = item.checked {
        properties.push(("toggle-type", Value::str("checkmark")));
        properties.push(("toggle-state", Value::I32(i32::from(checked))));
    }
    if item.submenu.is_some() {
        properties.push(submenu);
    }
    properties
}

/// The entry `id` with its children down to `depth` levels; -1 means all.
fn layout(items: &[Item], id: i32, depth: i32) -> Value {
    let below = match id {
        0 => Some(items),
        _ => menu::find(items, id).and_then(|item| item.submenu.as_deref()),
    };
    let children = below
        .filter(|_| depth != 0)
        .unwrap_or_default()
        .iter()
        .map(|child| Value::variant(layout(items, child.id, depth.saturating_sub(1))))
        .collect();
    Value::Struct(vec![
        Value::I32(id),
        Value::dict(item_properties(items, id)),
        Value::Array("v".into(), children),
    ])
}

/// Enough for hosts and `busctl` to see the interfaces.
fn introspect(path: &str) -> String {
    let body = match path {
        ITEM_PATH => concat!(
            "<interface name=\"org.kde.StatusNotifierItem\">",
            "<property name=\"Category\" type=\"s\" access=\"read\"/>",
            "<property name=\"Id\" type=\"s\" access=\"read\"/>",
            "<property name=\"Title\" type=\"s\" access=\"read\"/>",
            "<property name=\"Status\" type=\"s\" access=\"read\"/>",
            "<property name=\"WindowId\" type=\"i\" access=\"read\"/>",
            "<property name=\"IconThemePath\" type=\"s\" access=\"read\"/>",
            "<property name=\"Menu\" type=\"o\" access=\"read\"/>",
            "<property name=\"ItemIsMenu\" type=\"b\" access=\"read\"/>",
            "<property name=\"IconName\" type=\"s\" access=\"read\"/>",
            "<property name=\"IconPixmap\" type=\"a(iiay)\" access=\"read\"/>",
            "<property name=\"ToolTip\" type=\"(sa(iiay)ss)\" access=\"read\"/>",
            "<method name=\"Activate\"><arg type=\"i\" direction=\"in\"/><arg type=\"i\" direction=\"in\"/></method>",
            "<method name=\"SecondaryActivate\"><arg type=\"i\" direction=\"in\"/><arg type=\"i\" direction=\"in\"/></method>",
            "<method name=\"ContextMenu\"><arg type=\"i\" direction=\"in\"/><arg type=\"i\" direction=\"in\"/></method>",
            "<method name=\"Scroll\"><arg type=\"i\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/></method>",
            "<method name=\"ProvideXdgActivationToken\"><arg type=\"s\" direction=\"in\"/></method>",
            "<signal name=\"NewIcon\"/>",
            "</interface>",
        ),
        MENU_PATH => concat!(
            "<interface name=\"com.canonical.dbusmenu\">",
            "<property name=\"Version\" type=\"u\" access=\"read\"/>",
            "<property name=\"Status\" type=\"s\" access=\"read\"/>",
            "<method name=\"GetLayout\"><arg type=\"i\" direction=\"in\"/><arg type=\"i\" direction=\"in\"/><arg type=\"as\" direction=\"in\"/><arg type=\"u\" direction=\"out\"/><arg type=\"(ia{sv}av)\" direction=\"out\"/></method>",
            "<method name=\"GetGroupProperties\"><arg type=\"ai\" direction=\"in\"/><arg type=\"as\" direction=\"in\"/><arg type=\"a(ia{sv})\" direction=\"out\"/></method>",
            "<method name=\"GetProperty\"><arg type=\"i\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/><arg type=\"v\" direction=\"out\"/></method>",
            "<method name=\"Event\"><arg type=\"i\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/><arg type=\"v\" direction=\"in\"/><arg type=\"u\" direction=\"in\"/></method>",
            "<method name=\"EventGroup\"><arg type=\"a(isvu)\" direction=\"in\"/><arg type=\"ai\" direction=\"out\"/></method>",
            "<method name=\"AboutToShow\"><arg type=\"i\" direction=\"in\"/><arg type=\"b\" direction=\"out\"/></method>",
            "<method name=\"AboutToShowGroup\"><arg type=\"ai\" direction=\"in\"/><arg type=\"ai\" direction=\"out\"/><arg type=\"ai\" direction=\"out\"/></method>",
            "<signal name=\"LayoutUpdated\"><arg type=\"u\"/><arg type=\"i\"/></signal>",
            "</interface>",
        ),
        "/" => "<node name=\"StatusNotifierItem\"/><node name=\"MenuBar\"/>",
        _ => "",
    };
    format!("<node>{body}</node>")
}
