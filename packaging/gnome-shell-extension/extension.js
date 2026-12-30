import Gio from 'gi://Gio';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const EXTENSION_BUS_NAME = 'io.github.tx207.CursorShuffle.Extension';
const AGENT_BUS_NAME = 'io.github.tx207.CursorShuffle.Agent';
const OBJECT_PATH = '/io/github/tx207/CursorShuffle';

const DBUS_INTERFACE = `
<node>
  <interface name="io.github.tx207.CursorShuffle">
    <method name="Ping">
      <arg name="supported" type="b" direction="out"/>
    </method>
    <method name="SetHidden">
      <arg name="hidden" type="b" direction="in"/>
    </method>
  </interface>
</node>`;

export default class CursorShuffleExtension extends Extension {
    enable() {
        this._hidden = false;
        this._usingInhibitor = false;
        this._tracker = global.backend.get_cursor_tracker();

        this._exported = Gio.DBusExportedObject.wrapJSObject(DBUS_INTERFACE, this);
        this._ownerId = Gio.bus_own_name(
            Gio.BusType.SESSION,
            EXTENSION_BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            connection => this._exported.export(connection, OBJECT_PATH),
            null,
            () => this._restoreCursor()
        );

        // The agent owns this name only while it is alive. If it exits or
        // crashes, restore visibility even when no SetHidden(false) arrives.
        this._agentWatchId = Gio.bus_watch_name(
            Gio.BusType.SESSION,
            AGENT_BUS_NAME,
            Gio.BusNameWatcherFlags.NONE,
            () => {},
            () => this._restoreCursor()
        );
    }

    disable() {
        this._restoreCursor();

        if (this._agentWatchId) {
            Gio.bus_unwatch_name(this._agentWatchId);
            this._agentWatchId = 0;
        }

        if (this._exported) {
            this._exported.flush();
            this._exported.unexport();
            this._exported = null;
        }

        if (this._ownerId) {
            Gio.bus_unown_name(this._ownerId);
            this._ownerId = 0;
        }

        this._tracker = null;
    }

    Ping() {
        return this._supportsVisibilityControl();
    }

    SetHidden(hidden) {
        this._setHidden(Boolean(hidden));
    }

    _supportsVisibilityControl() {
        return Boolean(this._tracker) && (
            typeof this._tracker.inhibit_cursor_visibility === 'function' ||
            typeof this._tracker.set_pointer_visible === 'function'
        );
    }

    _setHidden(hidden) {
        if (this._hidden === hidden)
            return;

        if (!this._supportsVisibilityControl())
            throw new Error('This Mutter version has no cursor visibility API');

        if (hidden) {
            if (typeof this._tracker.inhibit_cursor_visibility === 'function') {
                // GNOME 49+: reference-counted, compositor-level inhibition
                // remains effective when the pointer moves.
                this._tracker.inhibit_cursor_visibility();
                this._usingInhibitor = true;
            } else {
                // Compatibility path for older GNOME Shell releases.
                this._tracker.set_pointer_visible(false);
                this._usingInhibitor = false;
            }
        } else if (this._usingInhibitor) {
            this._tracker.uninhibit_cursor_visibility();
            this._usingInhibitor = false;
        } else if (typeof this._tracker.set_pointer_visible === 'function') {
            this._tracker.set_pointer_visible(true);
        }

        this._hidden = hidden;
    }

    _restoreCursor() {
        try {
            this._setHidden(false);
        } catch (error) {
            console.error(`[Cursor Shuffle] Could not restore cursor: ${error}`);
        }
    }
}
