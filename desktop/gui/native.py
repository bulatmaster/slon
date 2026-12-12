#!/usr/bin/python3
"""GTK/VTE desktop window for the existing SLON tmux session."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import queue
import shlex
import socket
import subprocess
import sys
import threading
import time

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('Vte', '2.91')
from gi.repository import Gdk, Gio, GLib, Gtk, Pango, Vte

import native_model as model

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
SOCKET = os.environ.get('AGENT_GUI_SOCKET', 'agent-terminal')
SESSION = os.environ.get('AGENT_GUI_SESSION', 'projects')
TABBY = HOME / '.local/share/agent-terminal/tabby/bin/tabby'
RUNTIME_PREFIX = os.environ.get('AGENT_GUI_RUNTIME_PREFIX', 'agent-terminal-')
SOCKET_DIR = Path(os.environ.get('AGENT_GUI_SOCKET_DIR', '/tmp'))
COLORS = {'red': '#ff453a', 'orange': '#ff9f0a', 'yellow': '#ffd60a',
          'green': '#32d74b', 'blue': '#0a84ff', 'purple': '#bf5af2',
          'gray': '#98989d'}
CSS = b'''
window { background: #232629; color: #dddddd; }
#sidebar { background: #252a28; color: #e4e8e3; }
#sidebar-rail { background: #252a28; border-right: 1px solid #444b46; }
#sidebar-divider { background: transparent; }
#sidebar-divider.hover { border-right: 2px solid #ffffff; }
.toolbar { padding: 4px 7px; border-bottom: 1px solid #444b46; }
.sidebar-button {
    min-width: 24px; min-height: 26px; padding: 1px 3px; border-radius: 5px;
    background-image: none; background-color: transparent; color: #e4e8e3;
    border: 1px solid transparent; box-shadow: none; text-shadow: none;
    -gtk-icon-shadow: none;
}
.sidebar-button:hover { background-color: #46534b; }
.sidebar-button:active { background-color: #526159; }
.sidebar-button:disabled { color: #78827b; }
.sidebar-button:focus { border-color: #8fbd89; }
.row { border-radius: 5px; margin: 1px 4px; padding: 3px 7px; }
.group { background: #2f3732; color: #cbd4ca; font-weight: bold; }
.group-active { background: #39453d; color: #e4f2e2; font-weight: bold; }
.tab { color: #e0e4df; }
.tab-active { background: #8fbd89; color: #172118; font-weight: bold; }
.tab-sleeping { color: #929b93; }
.row.hover { background: #46534b; }
.tab-active.hover { background: #a4cda0; }
.number-badge { background: #526159; color: #edf2ed; border-radius: 5px; font-size: 80%; font-weight: normal; }
.tab-active .number-badge { background: #668b67; color: #ffffff; }
'''


def file_drop_texts(uris):
    """Convert each local URI to one paste, so CLIs can recognize images."""
    paths = []
    for uri in uris:
        try:
            path, host = GLib.filename_from_uri(uri)
        except GLib.Error:
            continue
        if host not in (None, '', 'localhost') or not os.path.isabs(path):
            continue
        # A newline in a pathname is valid, but entering it into a CLI is
        # surprising; a shell-quoted newline is still a single argument.
        paths.append(shlex.quote(path) + ' ')
    return paths


class Window(Gtk.Window):
    def __init__(self):
        super().__init__(title='SLON')
        # Match the custom dark content with dark native menus and decorations.
        self.get_settings().set_property('gtk-application-prefer-dark-theme', True)
        self.closed = False
        self.refresh_timer = None
        self.set_default_size(1400, 850)
        icon = ROOT.parent / 'assets/icon.png'
        if icon.exists():
            self.set_icon_from_file(str(icon))
        self.connect('destroy', self.on_destroy)
        self.connect('key-press-event', self.on_key)
        self.state = None
        self.last_groups = None
        self.grouping = 'projects'
        self.fullscreened = False
        self.busy = False
        self.dragging = False
        self.pressed_sidebar_row = None
        self.popup_open = False
        self.sidebar_width = self.load_sidebar_width()
        self.sidebar_collapsed = False
        self.resize_start = None
        self.keyboard_follow_until = 0.0
        self.keyboard_refresh_until = 0.0
        self.keyboard_refresh_timer = None
        self.followed_window = None
        self.active_row = None
        self.pending_sidebar_scroll = None
        self.selections = queue.Queue()
        threading.Thread(target=self.selection_worker, daemon=True).start()
        self.terminal = Vte.Terminal()
        self.terminal.set_font(self.terminal_font())
        fg, bg = Gdk.RGBA(), Gdk.RGBA()
        fg.parse('#eff0f1'); bg.parse('#232629')
        self.terminal.set_colors(fg, bg, [])
        self.terminal.set_scrollback_lines(50000)
        self.terminal.set_audible_bell(False)
        self.terminal.connect('child-exited', lambda *_: self.close())
        self.terminal.connect('window-title-changed', self.update_title)
        self.terminal.drag_dest_set(Gtk.DestDefaults.ALL,
                                    [Gtk.TargetEntry.new('text/uri-list', 0, 0)],
                                    Gdk.DragAction.COPY)
        self.terminal.connect('drag-data-received', self.on_file_drop)
        self.layout = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.rail.set_name('sidebar-rail')
        self.rail.set_size_request(38, -1)
        self.rail.set_no_show_all(True)
        self.rail_button = self.toolbar_button('open-menu-symbolic', 'Развернуть боковую панель',
                                               self.toggle_sidebar)
        self.rail_button.set_relief(Gtk.ReliefStyle.NONE)
        self.rail.pack_start(self.rail_button, False, False, 4)
        self.rail_button.show_all()
        self.layout.pack_start(self.rail, False, False, 0)
        self.sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.sidebar.set_name('sidebar')
        self.sidebar.set_valign(Gtk.Align.FILL)
        self.sidebar.set_no_show_all(True)
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        toolbar.get_style_context().add_class('toolbar')
        self.collapse_button = self.toolbar_button('open-menu-symbolic', 'Свернуть боковую панель',
                                                   self.toggle_sidebar)
        self.back_button = self.toolbar_button('go-previous-symbolic', 'Назад по истории вкладок (Alt+←)',
                                               lambda: self.navigate_history(-1))
        self.forward_button = self.toolbar_button('go-next-symbolic', 'Вперёд по истории вкладок (Alt+→)',
                                                  lambda: self.navigate_history(1))
        self.new_button = self.toolbar_button('list-add-symbolic', 'Новая вкладка (Ctrl+Shift+T)',
                                              self.new_window)
        toolbar.pack_start(self.collapse_button, False, False, 0)
        toolbar.pack_start(self.back_button, False, False, 0)
        toolbar.pack_start(self.forward_button, False, False, 0)
        toolbar.pack_end(self.new_button, False, False, 0)
        self.back_button.set_sensitive(False)
        self.forward_button.set_sensitive(False)
        self.sidebar.pack_start(toolbar, False, False, 0)
        grouping = Gtk.ComboBoxText()
        grouping.append('projects', 'По проектам')
        grouping.append('activity', 'По активности')
        grouping.set_active_id(self.grouping)
        grouping.set_tooltip_text('Группировка вкладок')
        grouping.connect('changed', self.change_grouping)
        grouping.set_margin_start(7)
        grouping.set_margin_end(7)
        grouping.set_margin_top(4)
        grouping.set_margin_bottom(4)
        self.sidebar.pack_start(grouping, False, False, 0)
        grouping.show()
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.rows.set_valign(Gtk.Align.START)
        self.scroller.add(self.rows)
        self.sidebar.pack_start(self.scroller, True, True, 0)
        toolbar.show_all()
        self.scroller.show_all()
        self.sidebar.set_size_request(self.sidebar_width, -1)
        self.layout.pack_start(self.sidebar, False, False, 0)
        self.divider = Gtk.EventBox()
        self.divider.set_name('sidebar-divider')
        self.divider.set_visible_window(True)
        self.divider.set_valign(Gtk.Align.FILL)
        self.divider.set_size_request(12, -1)
        self.divider.set_no_show_all(True)
        self.divider.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                                Gdk.EventMask.POINTER_MOTION_MASK)
        self.divider.connect('button-press-event', self.start_resize)
        self.divider.connect('motion-notify-event', self.move_resize)
        self.divider.connect('button-release-event', self.end_resize)
        self.divider.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.divider.connect('realize', self.divider_realized)
        self.divider.connect('enter-notify-event', lambda widget, _event: widget.get_style_context().add_class('hover'))
        self.divider.connect('leave-notify-event', lambda widget, _event: widget.get_style_context().remove_class('hover'))
        self.layout.pack_start(self.divider, False, False, 0)
        self.layout.pack_start(self.terminal, True, True, 0)
        self.add(self.layout)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        command = os.environ.get('AGENT_GUI_TERMINAL_COMMAND')
        argv = shlex.split(command) if command else [str(ROOT / 'session')]
        child_environment = dict(os.environ)
        child_environment['TERM'] = 'xterm-256color'
        child_environment.pop('TMUX', None)
        child_environment.pop('TMUX_PANE', None)
        if not command:
            child_environment['SLON_NATIVE_GUI'] = '1'
        environment = [f"{key}={value}" for key, value in child_environment.items()]
        self.terminal.spawn_async(Vte.PtyFlags.DEFAULT, os.getcwd(), argv, environment,
                                  GLib.SpawnFlags.DEFAULT, None, None, -1, None,
                                  self.spawned, None)
        self.show_all()
        self.rail.hide()
        self.sidebar.show()
        self.divider.show()
        self.terminal.grab_focus()
        self.refresh_timer = GLib.timeout_add(650, self.refresh)

    def on_destroy(self, _window):
        self.closed = True
        self.selections.put(None)
        if self.refresh_timer is not None:
            GLib.source_remove(self.refresh_timer)
            self.refresh_timer = None
        if self.keyboard_refresh_timer is not None:
            GLib.source_remove(self.keyboard_refresh_timer)
            self.keyboard_refresh_timer = None
        Gtk.main_quit()

    def spawned(self, _terminal, _pid, error, _data):
        if error:
            self.show_error(str(error))
            self.close()

    def terminal_font(self):
        # A missing named font can resolve to a proportional face in VTE.
        families = {family.get_name() for family in self.terminal.get_pango_context().list_families()}
        if 'Hack' in families:
            return Pango.FontDescription('Hack 12')
        source = Gio.SettingsSchemaSource.get_default()
        schema = source.lookup('org.gnome.desktop.interface', True) if source else None
        if schema and schema.has_key('monospace-font-name'):
            settings = Gio.Settings.new_full(schema, None, None)
            font = Pango.FontDescription(settings.get_string('monospace-font-name'))
            if font.get_family() in families:
                return font
        return Pango.FontDescription('monospace 12')

    def toolbar_button(self, icon, tooltip, action):
        button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.MENU)
        button.get_style_context().add_class('sidebar-button')
        button.set_tooltip_text(tooltip)
        button.set_focus_on_click(False)
        button.connect('clicked', lambda *_: self.claim_then(action))
        return button

    def update_history_buttons(self):
        history = self.state.get('history', {}) if self.state else {}
        self.back_button.set_sensitive(history.get('back', False))
        self.forward_button.set_sensitive(history.get('forward', False))

    def navigate_history(self, direction):
        action = 'history-back' if direction < 0 else 'history-forward'
        self.selections.put(('history', action))
        self.terminal.grab_focus()

    def new_window(self):
        # The existing shortcut runs Tabby's new-window flow for this client.
        self.terminal.feed_child(b'\x1b[1;5R')
        self.terminal.grab_focus()

    @staticmethod
    def width_path():
        return Path(os.environ.get('AGENT_GUI_WIDTH_FILE', HOME / '.local/state/agent-terminal/native-sidebar-width'))

    @classmethod
    def load_sidebar_width(cls):
        try:
            return max(220, min(800, int(cls.width_path().read_text().strip())))
        except (OSError, ValueError):
            return 340

    def save_sidebar_width(self):
        try:
            path = self.width_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + '.tmp')
            temporary.write_text(str(self.sidebar_width))
            temporary.replace(path)
        except OSError as error:
            print(f'SLON: could not save sidebar width: {error}', file=sys.stderr, flush=True)

    def toggle_sidebar(self):
        self.sidebar_collapsed = not self.sidebar_collapsed
        self.update_sidebar_visibility()
        self.terminal.grab_focus()

    def update_sidebar_visibility(self):
        desktop = not self.state or self.state.get('device') != 'mobile'
        self.rail.set_visible(desktop and self.sidebar_collapsed)
        self.sidebar.set_visible(desktop and not self.sidebar_collapsed)
        self.divider.set_visible(desktop and not self.sidebar_collapsed)

    def divider_realized(self, widget):
        cursor = Gdk.Cursor.new_from_name(widget.get_display(), 'col-resize')
        if cursor and widget.get_window():
            widget.get_window().set_cursor(cursor)

    def show_error(self, message):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE, text=message)
        dialog.run()
        dialog.destroy()

    def update_title(self, terminal):
        title = terminal.get_window_title()
        self.set_title(f'SLON — {title}' if title else 'SLON')

    def on_file_drop(self, _widget, context, _x, _y, selection, _info, timestamp):
        texts = file_drop_texts(selection.get_uris() or [])
        for text in texts:
            self.terminal.paste_text(text)
        Gtk.drag_finish(context, bool(texts), False, timestamp)

    def refresh(self):
        if self.closed:
            return False
        if self.busy:
            return True
        self.busy = True
        def worker():
            try:
                config_dir = Path(os.environ.get('TABBY_CONFIG_DIR', HOME / '.config/agent-terminal/tabby'))
                state = model.snapshot(SOCKET, SESSION, config=config_dir / 'config.yaml',
                                       state_dir=os.environ.get('TABBY_STATE_DIR'))
            except (subprocess.SubprocessError, OSError, ValueError, TypeError):
                state = None
            GLib.idle_add(self.apply_state, state)
        threading.Thread(target=worker, daemon=True).start()
        return True

    def apply_state(self, state):
        self.busy = False
        if self.closed:
            return False
        if state is None:
            self.sidebar.hide()
            self.divider.hide()
            self.rail.hide()
            return False
        self.state = state
        windows = [item for group in state['groups'] for item in group['windows']]
        current = next((item['id'] for item in windows if item['active']), None)
        self.update_history_buttons()
        self.update_sidebar_visibility()
        groups = model.sidebar_groups(state, self.grouping)
        if groups != self.last_groups and not self.dragging and self.pressed_sidebar_row is None:
            follow = current != self.followed_window and (self.popup_open or time.monotonic() < self.keyboard_follow_until)
            if follow:
                self.followed_window = current
            self.last_groups = groups
            self.render_groups(groups, follow=follow)
        return False

    def change_grouping(self, combo):
        self.grouping = combo.get_active_id()
        self.last_groups = None
        self.pending_sidebar_scroll = None
        self.scroller.get_vadjustment().set_value(0)
        if self.state is not None:
            self.last_groups = model.sidebar_groups(self.state, self.grouping)
            self.render_groups(self.last_groups)
        self.terminal.grab_focus()

    def start_resize(self, _widget, event):
        if event.button != 1:
            return False
        self.resize_start = (event.x_root, self.sidebar_width)
        return True

    def move_resize(self, _widget, event):
        if not self.resize_start:
            return False
        start_x, width = self.resize_start
        available = max(220, self.get_allocated_width() - 180)
        self.sidebar_width = max(220, min(800, available, round(width + event.x_root - start_x)))
        self.sidebar.set_size_request(self.sidebar_width, -1)
        return True

    def end_resize(self, widget, event):
        if not self.resize_start or event.button != 1:
            return False
        self.move_resize(widget, event)
        self.resize_start = None
        self.save_sidebar_width()
        return True

    def setup_row(self, box, css_class):
        context = box.get_style_context()
        context.add_class('row')
        context.add_class(css_class)
        box.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        box.connect('enter-notify-event', lambda widget, _event: widget.get_style_context().add_class('hover'))
        box.connect('leave-notify-event', lambda widget, _event: widget.get_style_context().remove_class('hover'))
        def set_pointer(widget):
            cursor = Gdk.Cursor.new_from_name(widget.get_display(), 'pointer')
            if cursor and widget.get_window():
                widget.get_window().set_cursor(cursor)
        box.connect('realize', set_pointer)

    def number_badge(self, number):
        label = Gtk.Label(label=str(number))
        label.set_size_request(22, -1)
        label.set_valign(Gtk.Align.START)
        label.get_style_context().add_class('number-badge')
        return label

    def title_label(self, title, bold=False):
        label = Gtk.Label(label=title, xalign=0)
        label.set_line_wrap(True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_lines(3)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(45)
        label.set_hexpand(True)
        return label

    def group_row(self, group, number, active):
        box = Gtk.EventBox()
        self.setup_row(box, 'group-active' if active else 'group')
        box.set_tooltip_text(group['name'])
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        line.set_margin_start(group['depth'] * 14 + 4)
        line.set_margin_top(3)
        line.set_margin_bottom(3)
        arrow = Gtk.Label(label='▸' if group['collapsed'] else '▾')
        arrow.set_valign(Gtk.Align.START)
        line.pack_start(arrow, False, False, 0)
        line.pack_start(self.number_badge(number), False, False, 0)
        if group['tag'] in COLORS:
            dot = Gtk.Label()
            dot.set_markup(f'<span foreground="{COLORS[group["tag"]]}">●</span>')
            dot.set_valign(Gtk.Align.START)
            line.pack_start(dot, False, False, 0)
        line.pack_start(self.title_label(group['name'], bold=True), True, True, 0)
        box.add(line)
        return box

    def window_row(self, item, number, depth):
        box = Gtk.EventBox()
        context = box.get_style_context()
        self.setup_row(box, 'tab-active' if item['active'] else 'tab')
        box.set_tooltip_text(item['title'])
        if item['sleeping'] and not item['active']:
            context.add_class('tab-sleeping')
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        line.set_margin_start(depth * 14 + 30)
        line.set_margin_top(3)
        line.set_margin_bottom(3)
        marker = ('🔔 ' if item['attention'] else '⏸ ' if item['sleeping'] else '')
        if number is not None:
            line.pack_start(self.number_badge(number), False, False, 0)
        else:
            spacer = Gtk.Box()
            spacer.set_size_request(22, -1)
            line.pack_start(spacer, False, False, 0)
        prefix_label = Gtk.Label(label=marker, xalign=0)
        prefix_label.set_valign(Gtk.Align.START)
        if item['tag'] in COLORS:
            prefix_label.set_markup(GLib.markup_escape_text(marker) +
                                    f'<span foreground="{COLORS[item["tag"]]}">●</span> ')
        if marker or item['tag'] in COLORS:
            line.pack_start(prefix_label, False, False, 0)
        line.pack_start(self.title_label(item['title']), True, True, 0)
        box.add(line)
        return box

    def render_groups(self, groups, follow=False):
        adjustment = self.scroller.get_vadjustment()
        old_scroll = adjustment.get_value()
        if self.pending_sidebar_scroll is not None:
            old_scroll, pending_follow = self.pending_sidebar_scroll
            follow = follow or pending_follow
        pending = (old_scroll, follow)
        self.pending_sidebar_scroll = pending
        self.active_row = None
        for child in self.rows.get_children():
            self.rows.remove(child)
        for group_number, group in enumerate(groups, 1):
            active = any(w['active'] for w in group['windows'])
            if self.grouping == 'activity':
                row = self.title_label(group['name'], bold=True)
                row.set_margin_start(12)
                row.set_margin_top(8)
                row.set_margin_bottom(4)
            else:
                row = self.group_row(group, group_number, active)
                self.enable_reordering(row, 'group', group['name'])
                row.connect('button-press-event', self.on_group_press, group)
                row.connect('button-release-event', self.on_group_release, group)
            self.rows.pack_start(row, False, False, 0)
            if group['collapsed']:
                if active:
                    self.active_row = row
                continue
            for window_number, item in enumerate(group['windows'], 1):
                number = window_number if active and self.grouping == 'projects' else None
                row = self.window_row(item, number, group['depth'])
                if item['active']:
                    self.active_row = row
                if self.grouping == 'projects':
                    self.enable_reordering(row, 'window', item['id'])
                row.connect('button-press-event', self.on_window_press, item, group)
                row.connect('button-release-event', self.on_window_release, item)
                self.rows.pack_start(row, False, False, 0)
        def restore_scroll():
            if self.pending_sidebar_scroll is not pending or self.closed:
                return False
            self.pending_sidebar_scroll = None
            adjustment.set_value(max(0, min(old_scroll, adjustment.get_upper() - adjustment.get_page_size())))
            if follow and self.active_row:
                coords = self.active_row.translate_coordinates(self.rows, 0, 0)
                if coords:
                    top = coords[1]
                    bottom = top + self.active_row.get_allocated_height()
                    current = adjustment.get_value()
                    if top < current:
                        adjustment.set_value(top)
                    elif bottom > current + adjustment.get_page_size():
                        adjustment.set_value(bottom - adjustment.get_page_size())
            return False
        # Newly created rows have no reliable position until GTK allocates
        # them. Running at the next idle can precede layout and scroll to 0.
        children = self.rows.get_children()
        target = self.active_row or (children[-1] if children else self.rows)
        def allocated(widget, _allocation):
            widget.disconnect(handler[0])
            GLib.idle_add(restore_scroll)
        handler = [target.connect('size-allocate', allocated)]
        self.rows.show_all()

    def run_tmux(self, *args):
        try:
            model.tmux(SOCKET, *args)
        except (OSError, subprocess.SubprocessError) as error:
            self.show_error(str(error))

    def claim_then(self, callback):
        if self.state and self.state['device'] == 'mobile':
            self.terminal.feed_child(b'\r')
            GLib.timeout_add(450, lambda: (callback(), False)[1])
        else:
            callback()

    def on_group_press(self, widget, event, group):
        if event.button == 3:
            self.context_menu(event, group=group)
            return True
        if event.button == 1:
            self.pressed_sidebar_row = widget
        return False

    def finish_sidebar_press(self, widget, event, callback):
        if event.button != 1:
            return True
        pressed = self.pressed_sidebar_row
        self.pressed_sidebar_row = None
        inside = 0 <= event.x < widget.get_allocated_width() and 0 <= event.y < widget.get_allocated_height()
        if pressed is widget and inside and not self.dragging:
            self.claim_then(callback)
        # A refresh received while the button was down can now be rendered.
        if not self.dragging and self.state is not None:
            self.apply_state(self.state)
        return True

    def on_group_release(self, widget, event, group):
        return self.finish_sidebar_press(widget, event, lambda: self.toggle_group(group))

    def toggle_group(self, group):
        if SOCKET != 'agent-terminal':
            self.run_tmux('set-option', '-t', SESSION,
                          '@tabby_grp_collapsed_' + group['name'].replace(' ', '_'),
                          '0' if group['collapsed'] else '1')
        else:
            self.tabby_hook('toggle-group-collapse', group['name'],
                            'expand' if group['collapsed'] else 'collapse')
        self.terminal.grab_focus()
        GLib.timeout_add(200, self.refresh_once)

    def refresh_once(self):
        self.refresh()
        return False

    def tabby_hook(self, *args):
        try:
            env, _tty = self.client_environment()
            subprocess.Popen([str(TABBY), 'hook', *args], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as error:
            self.show_error(str(error))

    def client_environment(self):
        socket_path = model.tmux(SOCKET, 'display-message', '-p', '#{socket_path}')
        pid = model.tmux(SOCKET, 'display-message', '-p', '#{pid}')
        env = dict(os.environ, TMUX=f'{socket_path},{pid},0',
                   TABBY_RUNTIME_PREFIX=RUNTIME_PREFIX,
                   TABBY_CONFIG_DIR=os.environ.get('TABBY_CONFIG_DIR', str(HOME / '.config/agent-terminal/tabby')),
                   TABBY_STATE_DIR=os.environ.get('TABBY_STATE_DIR', str(HOME / '.local/state/agent-terminal/tabby')))
        pty = self.terminal.get_pty()
        if pty is None:
            raise OSError('Терминал ещё не подключён')
        tty = os.ptsname(pty.get_fd())
        env['TABBY_INVOKING_TTY'] = tty
        return env, tty

    def open_popup(self, kind):
        if self.popup_open:
            return
        try:
            env, tty = self.client_environment()
            if kind == 'search':
                command = [sys.executable, str(ROOT / 'find-tab.py'), tty]
            else:
                window = model.tmux(SOCKET, 'display-message', '-p', '-c', tty, '#{window_id}')
                command = [str(ROOT / 'close-window'), window, tty]
        except (OSError, subprocess.SubprocessError) as error:
            self.show_error(str(error))
            return
        self.popup_open = True
        grouping = self.grouping
        self.mark_follow_start()

        def worker():
            try:
                if kind == 'close':
                    model.close_popup_in_sidebar_order(SOCKET, SESSION, tty, window, command, env, grouping)
                else:
                    subprocess.run(command, env=env, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, check=False)
            except OSError:
                pass
            GLib.idle_add(self.popup_finished)
        threading.Thread(target=worker, daemon=True).start()

    def popup_finished(self):
        self.popup_open = False
        if not self.closed:
            self.refresh()
        return False

    def on_window_press(self, widget, event, item, group):
        if event.button == 3:
            self.context_menu(event, item=item, group=group)
            return True
        if event.button == 1:
            self.pressed_sidebar_row = widget
        return False

    def on_window_release(self, widget, event, item):
        def select():
            if any(w['id'] == item['id'] for group in (self.state or {}).get('groups', [])
                   for w in group['windows']):
                self.select_window(item)
        return self.finish_sidebar_press(widget, event, select)

    def enable_reordering(self, row, kind, target):
        atom = 'application/x-slon-' + kind
        entry = Gtk.TargetEntry.new(atom, Gtk.TargetFlags.SAME_APP, 0)
        row.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [entry], Gdk.DragAction.MOVE)
        row.drag_dest_set(Gtk.DestDefaults.ALL, [entry], Gdk.DragAction.MOVE)
        row.connect('drag-begin', lambda *_: setattr(self, 'dragging', True))
        row.connect('drag-end', self.drag_end)
        row.connect('drag-data-get', lambda _w, _c, selection, _i, _t:
                    selection.set(selection.get_target(), 8, target.encode()))
        row.connect('drag-data-received', self.receive_reorder, kind, target)

    def drag_end(self, *_args):
        # Release follows drag-end on some GTK backends; clear on the next loop.
        def finish():
            self.dragging = False
            self.pressed_sidebar_row = None
            if self.state is not None:
                self.apply_state(self.state)
            self.refresh()
            return False
        GLib.idle_add(finish)

    def receive_reorder(self, _row, context, _x, _y, selection, _info, timestamp, kind, target):
        try:
            source = bytes(selection.get_data()).decode('utf-8')
            ok = self.reorder(kind, source, target)
        except (UnicodeError, OSError, subprocess.SubprocessError):
            ok = False
        Gtk.drag_finish(context, ok, False, timestamp)

    def reorder(self, kind, source, target):
        if not self.state or source == target or kind not in ('group', 'window'):
            return False
        groups = self.state['groups']
        if kind == 'window':
            group = next((g for g in groups if any(w['id'] == source for w in g['windows'])), None)
            if not group or not any(w['id'] == target for w in group['windows']):
                return False
        else:
            first = next((g for g in groups if g['name'] == source), None)
            second = next((g for g in groups if g['name'] == target), None)
            if not first or not second or not first['path'] or not second['path'] or \
                    os.path.dirname(first['path']) != os.path.dirname(second['path']):
                return False
        sid = model.tmux(SOCKET, 'display-message', '-p', '-t', SESSION, '#{session_id}')
        message = {'type': 'input', 'target': {'kind': 'sidebar-popup', 'instance': 'native-gui'},
                   'payload': {'type': 'action', 'resolved_action': 'reorder_' + kind,
                               'resolved_target': source + '\x1f' + target}}
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(3)
            connection.connect(str(SOCKET_DIR / f'{RUNTIME_PREFIX}tabby-daemon-{sid}.sock'))
            connection.sendall((json.dumps(message) + '\n').encode())
        GLib.timeout_add(250, self.refresh_once)
        return True

    def select_window(self, item):
        # tmux can wait for hooks after selecting a window. Never wait for
        # those hooks on GTK's event loop: VTE needs it to paint the new pane.
        self.selections.put(item['id'])
        self.terminal.grab_focus()
        GLib.timeout_add(75, self.refresh_once)

    def cycle_sidebar_window(self, direction, tty):
        # Queue relative steps, not precomputed targets: rapid key presses must
        # advance from the result of the preceding switch.
        self.selections.put(('cycle', direction, tty, self.grouping))

    def selection_worker(self):
        while True:
            target = self.selections.get()
            if target is None or self.closed:
                return
            try:
                if isinstance(target, tuple) and target[0] == 'history':
                    subprocess.run(
                        [sys.executable, str(ROOT.parent / 'server/slon.py'), target[1]],
                        env=dict(os.environ, SLON_SOCKET=SOCKET, SLON_SESSION=SESSION),
                        capture_output=True, text=True, timeout=10, check=True,
                    )
                elif isinstance(target, tuple):
                    _, direction, tty, grouping = target
                    config_dir = Path(os.environ.get('TABBY_CONFIG_DIR', HOME / '.config/agent-terminal/tabby'))
                    state = model.snapshot(SOCKET, SESSION, config=config_dir / 'config.yaml',
                                           state_dir=os.environ.get('TABBY_STATE_DIR'))
                    current = model.tmux(SOCKET, 'display-message', '-c', tty, '-p', '#{window_id}')
                    next_window = model.adjacent_visible_window(model.sidebar_groups(state, grouping), current, direction)
                    if next_window and next_window != current:
                        model.tmux(SOCKET, 'switch-client', '-c', tty, '-t', SESSION + ':' + next_window)
                else:
                    model.tmux(SOCKET, 'select-window', '-t', target)
            except (OSError, subprocess.SubprocessError) as error:
                message = str(error)
                def report(message=message):
                    if not self.closed:
                        self.show_error(message)
                    return False
                GLib.idle_add(report)
            GLib.idle_add(self.refresh_once)

    def context_menu(self, event, item=None, group=None):
        menu = Gtk.Menu()
        if self.grouping == 'projects':
            for delta, title in [(-1, '↑'), (1, '↓')]:
                move = Gtk.MenuItem(label=title)
                move.connect('activate', lambda _, direction=delta: self.move_by_menu(direction, item, group))
                menu.append(move)
        tag_menu = Gtk.Menu()
        for tag, name in [('', 'Без метки'), ('red', 'Красный'), ('orange', 'Оранжевый'),
                          ('yellow', 'Жёлтый'), ('green', 'Зелёный'), ('blue', 'Синий'),
                          ('purple', 'Фиолетовый'), ('gray', 'Серый')]:
            choice = Gtk.MenuItem(label=name)
            choice.connect('activate', lambda _, value=tag: self.set_tag(value, item, group))
            tag_menu.append(choice)
        tag_item = Gtk.MenuItem(label='Цвет метки')
        tag_item.set_submenu(tag_menu)
        menu.append(tag_item)
        targets = [item] if item else [w for g in self.state['groups']
                                       if g['name'] == group['name'] or
                                       (group['path'] and g['path'] and
                                        g['path'].startswith(group['path'].rstrip('/') + '/'))
                                       for w in g['windows']]
        if targets:
            memory = Gtk.MenuItem(label='Вернуть в память' if any(w['sleeping'] for w in targets) else 'Выгрузить из памяти')
            memory.connect('activate', lambda _: self.memory(targets))
            menu.append(memory)
        menu.show_all()
        menu.popup_at_pointer(event)

    def set_tag(self, tag, item, group):
        if item:
            if tag:
                self.run_tmux('set-option', '-w', '-t', item['id'], '@slon_chat_tag', tag)
            else:
                self.run_tmux('set-option', '-wu', '-t', item['id'], '@slon_chat_tag')
        elif group['path']:
            spec = importlib.util.spec_from_file_location('slon_server', ROOT.parent / 'server/slon.py')
            server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(server)
            try:
                server.set_project_tag(group['path'], tag)
            except (ValueError, OSError) as error:
                self.show_error(str(error))
        GLib.timeout_add(150, self.refresh_once)

    def move_by_menu(self, direction, item, group):
        if item:
            peers = [w['id'] for w in group['windows']]
            source = item['id']
            kind = 'window'
        else:
            peers = [g['name'] for g in self.state['groups'] if g['path'] and group['path'] and
                     os.path.dirname(g['path']) == os.path.dirname(group['path'])]
            source = group['name']
            kind = 'group'
        if source in peers:
            index = peers.index(source) + direction
            if 0 <= index < len(peers):
                try:
                    self.reorder(kind, source, peers[index])
                except (OSError, subprocess.SubprocessError) as error:
                    self.show_error(str(error))

    def memory(self, items):
        def work():
            try:
                socket_path = model.tmux(SOCKET, 'display-message', '-p', '#{socket_path}')
                pid = model.tmux(SOCKET, 'display-message', '-p', '#{pid}')
                env = dict(os.environ, TMUX=f'{socket_path},{pid},0')
                action = 'wake' if any(item['sleeping'] for item in items) else 'sleep'
                result = subprocess.run([sys.executable, str(ROOT / 'memory.py'), action, *[i['id'] for i in items]],
                                        env=env, capture_output=True, text=True, timeout=180)
                if result.returncode:
                    GLib.idle_add(self.show_error, result.stderr.strip() or 'Не удалось изменить состояние вкладки')
            except (OSError, subprocess.SubprocessError) as error:
                GLib.idle_add(self.show_error, str(error))
        threading.Thread(target=work, daemon=True).start()

    def mark_follow_start(self):
        self.followed_window = next((w['id'] for group in (self.state or {}).get('groups', [])
                                     for w in group['windows'] if w['active']), None)

    def follow_keyboard_switch(self):
        now = time.monotonic()
        self.keyboard_follow_until = now + 3
        self.keyboard_refresh_until = now + .6
        self.mark_follow_start()
        if self.keyboard_refresh_timer is None:
            self.keyboard_refresh_timer = GLib.timeout_add(75, self.refresh_keyboard_switch)

    def refresh_keyboard_switch(self):
        if self.closed or time.monotonic() >= self.keyboard_refresh_until:
            self.keyboard_refresh_timer = None
            return False
        self.refresh()
        return True

    def on_key(self, _window, event):
        state = event.state
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.MOD1_MASK)
        super_key = bool(state & Gdk.ModifierType.SUPER_MASK)
        if alt and not (ctrl or shift or super_key) and event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            direction = -1 if event.keyval == Gdk.KEY_Left else 1
            button = self.back_button if direction < 0 else self.forward_button
            if button.get_sensitive():
                self.claim_then(lambda: self.navigate_history(direction))
            return True
        # Physical Linux key positions; GDK keycodes are evdev + 8.
        physical = event.hardware_keycode - 8
        if event.keyval == Gdk.KEY_F11 or (super_key and physical == 33):
            self.unfullscreen() if self.fullscreened else self.fullscreen()
            self.fullscreened = not self.fullscreened
            return True
        if ctrl and shift and physical in (46, 47):
            if physical == 46:
                self.terminal.copy_clipboard_format(Vte.Format.TEXT)
            else:
                self.terminal.paste_clipboard()
            return True
        sequence = None
        if ctrl and event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            self.follow_keyboard_switch()
            if not alt:
                pty = self.terminal.get_pty()
                if pty is not None:
                    tty = os.ptsname(pty.get_fd())
                    self.claim_then(lambda: self.cycle_sidebar_window(-1 if shift else 1, tty))
                    return True
            sequence = ('\x1b[18;5~' if shift else '\x1b[19;5~') if alt else ('\x1b[1;5Q' if shift else '\x1b[1;5P')
        elif ctrl and shift:
            sequence = {48: '\x1b[24~', 20: '\x1b[1;5R', 17: '\x1b[1;5S', 25: '\x1b[17;5~'}.get(physical)
            if physical == 48:
                self.toggle_sidebar()
                return True
            if physical in (17, 25):
                # tmux's existing picker/confirmation overlays must remain
                # entirely visible above the native sidebar.
                kind = 'close' if physical == 17 else 'search'
                self.claim_then(lambda: self.open_popup(kind))
                return True
        elif event.keyval == Gdk.KEY_F2:
            sequence = '\x1b[15;5~'
        elif alt and 2 <= physical <= 11:
            # Alt+number selects a tab, Ctrl+Alt+number selects a project.
            # Both use the same delayed tmux update as Ctrl+Tab.
            self.follow_keyboard_switch()
            suffixes = ['P', 'Q', 'R', 'S', '15~', '17~', '18~', '19~', '20~', '21~']
            suffix = suffixes[physical - 2]
            sequence = '\x1b[' + (('1;7' if ctrl else '1;4') + suffix if len(suffix) == 1
                                   else suffix[:-1] + (';7~' if ctrl else ';4~'))
        if sequence:
            self.terminal.feed_child(sequence.encode())
            return True
        return False


if __name__ == '__main__':
    GLib.set_prgname('slon')
    GLib.set_application_name('SLON')
    Gdk.set_program_class('slon')
    Window()
    Gtk.main()
