#include "terminal.h"

#include <vte/vte.h>
#define PCRE2_CODE_UNIT_WIDTH 8
#include <gdk/gdkwayland.h>
#include <linux/input-event-codes.h>
#include <pcre2.h>

#include <algorithm>

namespace {
struct Surface {
  GtkWidget *view, *widget;
  FlMethodChannel* channel;
  GdkRectangle rect{0, 0, 1, 1};
  bool active = false, covered = false;
  bool subsurface = false;
  int font = 0;
  gint64 last_input = 0;
  VteTerminal* terminal() { return VTE_TERMINAL(widget); }
  void send(const char* method, FlValue* args = nullptr) {
    fl_method_channel_invoke_method(channel, method, args, nullptr, nullptr,
                                    nullptr);
  }
  void activity() {
    auto now = g_get_monotonic_time();
    if (now - last_input < G_USEC_PER_SEC / 4) return;
    last_input = now;
    send("vteActivity");
  }
};

gboolean position(GtkOverlay*, GtkWidget*, GdkRectangle* rect, Surface* s) {
  *rect = s->rect;
  // Keep the terminal mapped for live previews behind Flutter dialogs.
  if (s->covered && !s->subsurface) rect->x = -rect->width - 1;
  return TRUE;
}

void commit(VteTerminal*, const gchar* data, guint size, Surface* s) {
  if (!s->active || !size) return;
  g_autoptr(FlValue) bytes =
      fl_value_new_uint8_list(reinterpret_cast<const guint8*>(data), size);
  s->send("vteInput", bytes);
}

void copy(VteTerminal* t) {
  if (vte_terminal_get_has_selection(t))
    vte_terminal_copy_clipboard_format(t, VTE_FORMAT_TEXT);
}

gboolean key_press(GtkWidget*, GdkEventKey* event, Surface* s) {
  if (!s->active || s->covered) return TRUE;
  auto mods = event->state & gtk_accelerator_get_default_mod_mask();
  bool ctrl = mods & GDK_CONTROL_MASK, shift = mods & GDK_SHIFT_MASK;
  bool alt = mods & GDK_MOD1_MASK;
  guint key = event->keyval;
  // Shortcuts stay on the same physical keys in Cyrillic layouts.
  // GTK on XKB and Wayland reports evdev codes with the XKB offset.
  int base = event->hardware_keycode - 8;
  const char* action = nullptr;
  if (!(mods & (GDK_SUPER_MASK | GDK_META_MASK))) {
    if (ctrl && !alt) {
      if ((shift && base == KEY_C) || key == GDK_KEY_Insert) {
        copy(s->terminal());
        return TRUE;
      }
      if (base == KEY_V) action = "paste";
      if (shift && base == KEY_E) action = "picker";
      if (shift && base == KEY_W) action = "close";
      if (shift && base == KEY_B) action = "sidebar";
      if (shift && base == KEY_T) action = "new";
      if (base == KEY_EQUAL || key == GDK_KEY_KP_Add) action = "larger";
      if (base == KEY_MINUS || key == GDK_KEY_KP_Subtract) action = "smaller";
      if (base == KEY_0 || key == GDK_KEY_KP_0) action = "reset";
    }
    if (!ctrl && !alt && shift && key == GDK_KEY_Insert) action = "paste";
    if (ctrl && (key == GDK_KEY_Tab || key == GDK_KEY_ISO_Left_Tab))
      action =
          alt ? (shift ? "prevGroup" : "nextGroup") : (shift ? "prev" : "next");
    if (!mods && key == GDK_KEY_F2) action = "rename";
    if (alt && !ctrl && !shift && key == GDK_KEY_Left) action = "back";
    if (alt && !ctrl && !shift && key == GDK_KEY_Right) action = "forward";
    if (alt && !shift && base >= KEY_1 && base <= KEY_0) {
      g_autoptr(FlValue) arg =
          fl_value_new_int((base - KEY_1 + 1) % 10 + (ctrl ? 10 : 0));
      s->send("vteDigit", arg);
      return TRUE;
    }
  }
  if (action) {
    g_autoptr(FlValue) arg = fl_value_new_string(action);
    s->send("vteAction", arg);
    return TRUE;
  }
  if (!event->is_modifier) s->activity();
  return FALSE;
}

gboolean button(GtkWidget* widget, GdkEventButton* event, Surface* s) {
  if (!s->active || s->covered) return TRUE;
  gtk_widget_grab_focus(widget);
  if (event->button != 1 || event->type != GDK_BUTTON_PRESS ||
      !(event->state & GDK_CONTROL_MASK))
    return FALSE;
  auto* e = reinterpret_cast<GdkEvent*>(event);
  g_autofree char* link = vte_terminal_hyperlink_check_event(s->terminal(), e);
  if (!link) link = vte_terminal_match_check_event(s->terminal(), e, nullptr);
  if (!link) return FALSE;
  g_autoptr(FlValue) value = fl_value_new_string(link);
  s->send("vteLink", value);
  return TRUE;
}

void menu_copy(GtkMenuItem*, Surface* s) { copy(s->terminal()); }
void menu_paste(GtkMenuItem*, Surface* s) {
  g_autoptr(FlValue) arg = fl_value_new_string("paste");
  s->send("vteAction", arg);
}

void size_changed(GtkWidget*, GtkAllocation*, Surface* s) {
  g_autoptr(FlValue) size = fl_value_new_list();
  fl_value_append_take(
      size, fl_value_new_int(vte_terminal_get_column_count(s->terminal())));
  fl_value_append_take(
      size, fl_value_new_int(vte_terminal_get_row_count(s->terminal())));
  s->send("vteSize", size);
}

FlValue* snapshot(Surface* s) {
  int w = gtk_widget_get_allocated_width(s->widget);
  int h = gtk_widget_get_allocated_height(s->widget);
  if (!s->active || !s->covered || w < 2 || h < 2) return nullptr;
  auto* image = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, w, h);
  auto* cr = cairo_create(image);
  gtk_widget_draw(s->widget, cr);
  cairo_destroy(cr);
  cairo_surface_flush(image);
  g_autoptr(GByteArray) bytes = g_byte_array_new();
  cairo_surface_write_to_png_stream(
      image,
      [](void* data, const unsigned char* buf, unsigned len) {
        g_byte_array_append(static_cast<GByteArray*>(data), buf, len);
        return CAIRO_STATUS_SUCCESS;
      },
      bytes);
  cairo_surface_destroy(image);
  return fl_value_new_uint8_list(bytes->data, bytes->len);
}
}  // namespace

GtkWidget* install_terminal(GtkWindow* window, GtkWidget* view,
                            FlMethodChannel* channel) {
  auto* overlay = gtk_overlay_new();
  gtk_container_add(GTK_CONTAINER(window), overlay);
  gtk_container_add(GTK_CONTAINER(overlay), view);
  gtk_widget_show(overlay);
  auto* widget = vte_terminal_new();
  auto* s = new Surface{view, widget, channel};
  g_object_set_data_full(G_OBJECT(window), "surface", s,
                         [](gpointer p) { delete static_cast<Surface*>(p); });
  // Flutter uses a transparent Wayland subsurface above GTK. Leave the live
  // terminal behind modal routes and pass pointer events to Flutter there.
  s->subsurface =
      GDK_IS_WAYLAND_DISPLAY(gtk_widget_get_display(widget)) &&
      g_strcmp0(g_getenv("FLUTTER_LINUX_RENDERER"), "software") != 0;
  gtk_overlay_add_overlay(GTK_OVERLAY(overlay), widget);
  g_signal_connect(overlay, "get-child-position", G_CALLBACK(position), s);
  auto* t = s->terminal();
  auto* css = gtk_css_provider_new();
  gtk_css_provider_load_from_data(css, "vte-terminal { padding: 6px 8px; }", -1,
                                  nullptr);
  gtk_style_context_add_provider(gtk_widget_get_style_context(widget),
                                 GTK_STYLE_PROVIDER(css),
                                 GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
  g_object_unref(css);
  vte_terminal_set_scrollback_lines(t, 50000);
  vte_terminal_set_audible_bell(t, FALSE);
  vte_terminal_set_allow_hyperlink(t, TRUE);
  vte_terminal_set_scroll_on_keystroke(t, TRUE);
  GdkRGBA bg, fg;
  gdk_rgba_parse(&bg, "#1f1f1f");
  gdk_rgba_parse(&fg, "#d4d4d4");
  vte_terminal_set_colors(t, &fg, &bg, nullptr, 0);
  auto* regex = vte_regex_new_for_match(
      R"re((?:https?://|file://|(?<![\w:/])/)[^\s<>"']*[^\s<>"'.,;:!?)\]])re",
      -1, VTE_REGEX_FLAGS_DEFAULT | PCRE2_MULTILINE, nullptr);
  if (regex) {
    int tag = vte_terminal_match_add_regex(t, regex, 0);
    vte_terminal_match_set_cursor_name(t, tag, "pointer");
    vte_regex_unref(regex);
  }
  auto* menu = gtk_menu_new();
  auto* c = gtk_menu_item_new_with_label("Копировать    Ctrl+Shift+C");
  auto* p = gtk_menu_item_new_with_label("Вставить    Ctrl+Shift+V");
  gtk_menu_shell_append(GTK_MENU_SHELL(menu), c);
  gtk_menu_shell_append(GTK_MENU_SHELL(menu), p);
  g_signal_connect(c, "activate", G_CALLBACK(menu_copy), s);
  g_signal_connect(p, "activate", G_CALLBACK(menu_paste), s);
  gtk_widget_show_all(menu);
  vte_terminal_set_context_menu(t, menu);
  g_signal_connect(t, "key-press-event", G_CALLBACK(key_press), s);
  g_signal_connect(t, "button-press-event", G_CALLBACK(button), s);
  g_signal_connect(t, "commit", G_CALLBACK(commit), s);
  g_signal_connect_after(t, "size-allocate", G_CALLBACK(size_changed), s);
  return widget;
}

bool terminal_method(GtkWindow* window, FlMethodCall* call, FlValue** result) {
  auto* s =
      static_cast<Surface*>(g_object_get_data(G_OBJECT(window), "surface"));
  auto* name = fl_method_call_get_name(call);
  auto* args = fl_method_call_get_args(call);
  auto* t = s->terminal();
  if (g_str_equal(name, "vteLayout")) {
    auto number = [args](int i) {
      return static_cast<int>(
          fl_value_get_int(fl_value_get_list_value(args, i)));
    };
    bool active = number(5), covered = number(6);
    bool focus = active && !covered && (!s->active || s->covered);
    s->rect = {number(0), number(1), std::max(1, number(2)),
               std::max(1, number(3))};
    s->active = active;
    s->covered = covered;
    // GtkOverlay pass-through still lets child windows (VTE's input
    // window) receive clicks. Clip the entire overlay child's input region
    // while Flutter owns a popup, keeping the live terminal visible.
    if (auto* layer = gtk_widget_get_parent_window(s->widget)) {
      auto* empty = covered ? cairo_region_create() : nullptr;
      gdk_window_input_shape_combine_region(layer, empty, 0, 0);
      if (empty) cairo_region_destroy(empty);
    }
    *result = fl_value_new_bool(!s->subsurface);
    if (s->font != number(4)) {
      s->font = number(4);
      auto* font = pango_font_description_from_string("Adwaita Mono");
      pango_font_description_set_absolute_size(font, s->font * PANGO_SCALE);
      vte_terminal_set_font(t, font);
      pango_font_description_free(font);
    }
    if (covered || !active) gtk_widget_grab_focus(s->view);
    gtk_widget_set_visible(s->widget, active);
    gtk_widget_queue_resize(gtk_widget_get_parent(s->widget));
    if (focus) gtk_widget_grab_focus(s->widget);
  } else if (g_str_equal(name, "vteFocus")) {
    if (s->active && !s->covered) gtk_widget_grab_focus(s->widget);
  } else if (g_str_equal(name, "flutterFocus")) {
    gtk_widget_grab_focus(s->view);
  } else if (g_str_equal(name, "vteReset")) {
    vte_terminal_reset(t, TRUE, TRUE);
  } else if (g_str_equal(name, "vteFeed")) {
    vte_terminal_feed(
        t, reinterpret_cast<const char*>(fl_value_get_uint8_list(args)),
        fl_value_get_length(args));
  } else if (g_str_equal(name, "vtePaste")) {
    if (s->active && !s->covered) {
      s->activity();
      vte_terminal_paste_text(t, fl_value_get_string(args));
    }
  } else if (g_str_equal(name, "vteSnapshot")) {
    *result = snapshot(s);
  } else
    return false;
  return true;
}
