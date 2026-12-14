import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const APP = 'ru.bulat.slon.flutter';

export default class SlonWindowState extends Extension {
    enable() {
        this.windows = new Map();
        this.pending = new Map();
        this.file = GLib.build_filenamev([GLib.get_user_state_dir(), 'slon', 'gnome-window.json']);
        this.created = global.display.connect('window-created', (_display, window) => this.watch(window, true));
        for (const actor of global.get_window_actors())
            this.watch(actor.meta_window, false);
    }

    matches(window) {
        const app = Shell.WindowTracker.get_default().get_window_app(window);
        return window.get_gtk_application_id() === APP ||
            window.get_wm_class() === APP ||
            window.get_wm_class_instance() === APP ||
            app?.get_id() === `${APP}.desktop`;
    }

    watch(window, restore) {
        if (this.pending.has(window) || this.windows.has(window) || window.is_override_redirect())
            return;
        let ids = [];
        const identify = () => {
            if (!this.matches(window)) return;
            for (const id of ids) window.disconnect(id);
            this.pending.delete(window);
            this.attach(window, restore);
        };
        ids = [window.connect('notify::wm-class', identify),
            window.connect('notify::gtk-application-id', identify),
            window.connect('unmanaged', () => {
                for (const id of ids) window.disconnect(id);
                this.pending.delete(window);
            })];
        this.pending.set(window, ids);
        identify();
    }

    attach(window, restore) {
        const state = {ids: [], timer: 0, restoring: restore, snapshot: null};
        this.windows.set(window, state);
        const changed = () => {
            if (state.restoring) return;
            state.snapshot = this.snapshot(window);
            if (state.timer) GLib.source_remove(state.timer);
            state.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 250, () => {
                state.timer = 0;
                this.write(state.snapshot);
                return GLib.SOURCE_REMOVE;
            });
        };
        for (const signal of ['position-changed', 'size-changed', 'notify::maximized-horizontally',
            'notify::maximized-vertically', 'notify::fullscreen'])
            state.ids.push(window.connect(signal, changed));
        state.ids.push(window.connect('unmanaged', () => {
            if (!state.restoring && state.timer && state.snapshot)
                this.write(state.snapshot);
            this.detach(window);
        }));
        if (restore) {
            state.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 600, () => {
                state.timer = 0;
                this.restore(window);
                state.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => {
                    state.timer = 0;
                    state.restoring = false;
                    this.save(window);
                    return GLib.SOURCE_REMOVE;
                });
                return GLib.SOURCE_REMOVE;
            });
        } else {
            changed();
        }
    }

    snapshot(window) {
        try {
            const rect = window.get_frame_rect();
            if (rect.width < 200 || rect.height < 150) return null;
            return {
                x: rect.x, y: rect.y, width: rect.width, height: rect.height,
                maximized: window.is_maximized(), fullscreen: window.is_fullscreen(),
            };
        } catch (error) {
            console.error(`SLON window snapshot: ${error.message}`);
            return null;
        }
    }

    write(snapshot) {
        if (!snapshot) return;
        try {
            GLib.mkdir_with_parents(GLib.path_get_dirname(this.file), 0o700);
            GLib.file_set_contents(this.file, JSON.stringify(snapshot));
        } catch (error) {
            console.error(`SLON window save: ${error.message}`);
        }
    }

    save(window) {
        this.write(this.snapshot(window));
    }

    restore(window) {
        try {
            if (!GLib.file_test(this.file, GLib.FileTest.IS_REGULAR)) return;
            const [ok, data] = GLib.file_get_contents(this.file);
            if (!ok) return;
            const saved = JSON.parse(new TextDecoder().decode(data));
            if (![saved.x, saved.y, saved.width, saved.height].every(Number.isFinite) ||
                saved.width < 200 || saved.height < 150) return;
            let visible = false;
            for (let i = 0; i < global.display.get_n_monitors(); i++) {
                const monitor = window.get_workspace().get_work_area_for_monitor(i);
                // A few visible pixels are not enough to reach the title bar.
                const horizontal = Math.min(saved.x + saved.width, monitor.x + monitor.width) -
                    Math.max(saved.x, monitor.x);
                if (horizontal >= Math.min(120, saved.width) && saved.y >= monitor.y &&
                    saved.y + 32 <= monitor.y + monitor.height)
                    visible = true;
            }
            if (!visible) {
                const primary = global.display.get_primary_monitor();
                const monitor = window.get_workspace().get_work_area_for_monitor(primary);
                saved.width = Math.min(saved.width, monitor.width);
                saved.height = Math.min(saved.height, monitor.height);
                saved.x = Math.max(monitor.x, Math.min(saved.x, monitor.x + monitor.width - saved.width));
                saved.y = Math.max(monitor.y, Math.min(saved.y, monitor.y + monitor.height - saved.height));
            }
            if (window.is_fullscreen()) window.unmake_fullscreen();
            if (window.is_maximized()) {
                if (window.unmaximize.length) window.unmaximize(Meta.MaximizeFlags.BOTH);
                else window.unmaximize();
            }
            window.move_resize_frame(true, saved.x, saved.y, saved.width, saved.height);
            if (saved.maximized) {
                if (window.maximize.length) window.maximize(Meta.MaximizeFlags.BOTH);
                else window.maximize();
            }
            if (saved.fullscreen) window.make_fullscreen();
        } catch (error) {
            console.error(`SLON window restore: ${error.message}`);
        }
    }

    detach(window) {
        const state = this.windows.get(window);
        if (!state) return;
        if (state.timer) GLib.source_remove(state.timer);
        for (const id of state.ids) window.disconnect(id);
        this.windows.delete(window);
    }

    disable() {
        global.display.disconnect(this.created);
        for (const [window, ids] of this.pending) {
            for (const id of ids) window.disconnect(id);
        }
        this.pending.clear();
        for (const window of this.windows.keys()) this.detach(window);
    }
}
